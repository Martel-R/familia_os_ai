import base64
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, Response, UploadFile
from fastapi.concurrency import run_in_threadpool

from app.agents import muse_actions
from app.agents.ev_tts import (
    VOZ_PADRAO_ID,
    dividir_primeira_frase_para_streaming,
    listar_vozes_ev,
    sintetizar_voz_ev_mp3,
)
from app.agents.google_workspace_client import google_workspace_client
from app.agents.home_assistant_client import ha_client
from app.agents.muse_agent import muse_agent
from app.agents.muse_store import muse_store
from app.agents.openfinance_client import openfinance_client
from app.config import settings
from app.models.schemas import (
    MuseAgentRequest,
    MuseApprovalDecideRequest,
    MuseConfigRequest,
    MuseCryptoShredRequest,
    MuseHomeControlRequest,
    MuseMemoryCreateRequest,
    MuseMissionCreateRequest,
    MuseSpaceCreateRequest,
    MuseSpaceUpdateRequest,
    MuseTtsRequest,
    OpenFinanceConfigRequest,
    OpenFinanceSyncRequest,
)

muse_router = APIRouter(prefix="/api/muse", tags=["Ev Soberana & Criptografia E2EE"])


def _sanitize_cfg_public(cfg_in: dict) -> dict:
    cfg = dict(cfg_in)
    cfg.pop("shred_salt_familia", None)
    ha_enc = cfg.pop("ha_token_enc", "")
    cfg["zk_configurado"] = bool(cfg.get("verificador_zk"))
    cfg["ha_conectado"] = bool(ha_enc or settings.HA_TOKEN)
    return cfg


@muse_router.get("/overview", summary="Visão consolidada da Ev Soberana (Pessoal ou Família)")
def obter_overview_muse(
    familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID),
    usuario_id: Optional[str] = Query(default=None),
    escopo: str = Query(default="familia"),
):
    escopo_norm = "pessoal" if (escopo == "pessoal" and usuario_id) else "familia"
    bundle = muse_store.get_config_and_salts(familia_id, usuario_id)
    cfg = _sanitize_cfg_public(bundle["config"])

    pessoal = None
    if bundle["pessoal"]:
        pessoal = dict(bundle["pessoal"])
        pessoal.pop("shred_salt_pessoal", None)

    aprovacoes_pend = muse_actions.list_pending_approvals(familia_id)
    conversas = muse_store.list_conversations(
        familia_id, escopo=escopo_norm, usuario_id=usuario_id
    )
    return {
        "escopo_ativo": escopo_norm,
        "config": cfg,
        "perfil_pessoal": pessoal,
        "aprovacoes_pendentes": aprovacoes_pend,
        "missoes": muse_actions.list_missions(familia_id, escopo=escopo_norm, usuario_id=usuario_id),
        "espacos": muse_actions.list_spaces(familia_id, escopo=escopo_norm, usuario_id=usuario_id),
        "memorias": muse_store.list_memories(familia_id, escopo=escopo_norm, usuario_id=usuario_id),
        "conversas_recentes": conversas,
        "conversas": conversas,
        "aprovacoes": aprovacoes_pend,
        "auditoria": muse_actions.get_audit_summary(familia_id),
    }


@muse_router.post("/config", summary="Atualizar configurações da Ev, Avatar Personalizável e Chave Zero-Knowledge")
def salvar_config_muse(req: MuseConfigRequest):
    bundle = muse_store.save_config(req.model_dump(exclude_none=True))
    cfg = _sanitize_cfg_public(bundle["config"])
    pessoal = None
    if bundle["pessoal"]:
        pessoal = dict(bundle["pessoal"])
        pessoal.pop("shred_salt_pessoal", None)
    return {"salvo": True, "config": cfg, "perfil_pessoal": pessoal}


@muse_router.get("/config", summary="Obter configurações e Avatar Personalizável da Ev")
def obter_config_muse(
    familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID),
    usuario_id: Optional[str] = Query(default=None),
):
    bundle = muse_store.get_config_and_salts(familia_id, usuario_id)
    cfg = _sanitize_cfg_public(bundle["config"])
    pessoal = None
    if bundle["pessoal"]:
        pessoal = dict(bundle["pessoal"])
        pessoal.pop("shred_salt_pessoal", None)
    return {"config": cfg, "perfil_pessoal": pessoal}


@muse_router.get("/home/devices", summary="Listar dispositivos reais da Casa Inteligente (Home Assistant)")
def listar_dispositivos_casa(familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID)):
    conectado = ha_client.is_configured(familia_id)
    dispositivos = ha_client.list_smart_devices(familia_id) if conectado else []
    return {
        "conectado": conectado,
        "total": len(dispositivos),
        "dispositivos": dispositivos,
    }


@muse_router.post("/home/control", summary="Acionar dispositivo real da Casa Inteligente (Home Assistant)")
def controlar_dispositivo_casa(req: MuseHomeControlRequest):
    fid = req.familia_id or settings.DEFAULT_FAMILIA_ID
    return ha_client.execute_home_action(
        familia_id=fid,
        acao=req.acao,
        alvo=req.alvo,
        temperatura=req.temperatura,
    )


@muse_router.post("/agent", summary="Conversa Agêntica da Ev com Escopo Pessoal/Família, Guardrails e Voz Turbo Inline")
async def conversar_agente_muse(req: MuseAgentRequest):
    if not req.mensagem or not req.mensagem.strip():
        raise HTTPException(status_code=400, detail="A mensagem não pode estar vazia.")
    resultado = await run_in_threadpool(muse_agent.run_agent, req.model_dump())

    quer_tts_inline = req.incluir_audio_tts or req.superficie in (
        "ev_live_conversation",
        "assistente_android_voz",
        "android_auto_voz",
    )
    if quer_tts_inline and resultado.get("resposta"):
        try:
            primeira, restante = dividir_primeira_frase_para_streaming(
                str(resultado["resposta"])
            )
            if primeira:
                mp3_bytes = await sintetizar_voz_ev_mp3(
                    primeira, voz_id=req.voz_id or VOZ_PADRAO_ID
                )
                if mp3_bytes:
                    resultado["audio_primeira_frase_b64"] = base64.b64encode(
                        mp3_bytes
                    ).decode("ascii")
                    resultado["texto_primeira_frase_tts"] = primeira
                    resultado["texto_restante_tts"] = restante
        except Exception:
            pass
    return resultado


@muse_router.post("/approvals/{aprovacao_id}/decide", summary="Aprovar ou recusar ação sensível pendente")
def decidir_aprovacao(aprovacao_id: str, req: MuseApprovalDecideRequest):
    try:
        return muse_actions.decide_approval(
            aprovacao_id=aprovacao_id,
            familia_id=req.familia_id or settings.DEFAULT_FAMILIA_ID,
            decisao=req.decisao,
            decidido_por=req.decidido_por or "Admin",
            perfil_decisor=req.perfil_decisor or "pai_admin",
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@muse_router.post("/missions", summary="Criar e iniciar Missão em 2º Plano da Ev")
def criar_missao_muse(req: MuseMissionCreateRequest, background_tasks: BackgroundTasks):
    if not req.objetivo.strip():
        raise HTTPException(status_code=400, detail="O objetivo da missão é obrigatório.")
    fid = req.familia_id or settings.DEFAULT_FAMILIA_ID
    escopo_norm = "pessoal" if (req.escopo == "pessoal" and req.usuario_id) else "familia"
    missao = muse_actions.create_mission_record(
        familia_id=fid,
        titulo=req.titulo or req.objetivo[:70],
        objetivo=req.objetivo,
        escopo=escopo_norm,
        usuario_id=req.usuario_id,
        criado_por_nome=req.criado_por_nome or "Família",
        tipo_missao=req.tipo_missao,
        origem=req.origem,
    )
    background_tasks.add_task(
        muse_agent.execute_background_mission,
        missao["id"],
        fid,
        escopo_norm,
        req.usuario_id,
        req.objetivo,
    )
    return missao


@muse_router.post("/spaces", summary="Criar Espaço Inteligente sob medida (IA ou E2EE Zero-Knowledge)")
def criar_espaco_muse(req: MuseSpaceCreateRequest):
    return muse_agent.generate_space_from_prompt(req.model_dump())


@muse_router.patch("/spaces/{espaco_id}", summary="Atualizar checklist/conteúdo de um Espaço Inteligente")
def atualizar_espaco_muse(espaco_id: str, req: MuseSpaceUpdateRequest):
    try:
        return muse_actions.update_space(espaco_id, req.model_dump(exclude_none=True))
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))


@muse_router.delete("/spaces/{espaco_id}", summary="Remover um Espaço Inteligente")
def excluir_espaco_muse(
    espaco_id: str, familia_id: Optional[str] = Query(default=None)
):
    return muse_actions.delete_space(espaco_id, familia_id=familia_id)


@muse_router.post("/memories", summary="Registrar memória manual ou E2EE no escopo Pessoal ou Família")
def criar_memoria_muse(req: MuseMemoryCreateRequest):
    if not req.conteudo.strip():
        raise HTTPException(status_code=400, detail="O conteúdo da memória não pode estar vazio.")
    return muse_store.add_memory(
        familia_id=req.familia_id or settings.DEFAULT_FAMILIA_ID,
        conteudo=req.conteudo,
        escopo=req.escopo,
        usuario_id=req.usuario_id,
        categoria=req.categoria,
        criptografado_e2ee=req.criptografado_e2ee,
        origem=req.origem,
    )


@muse_router.delete("/memories/{memoria_id}", summary="Esquecimento Real (Hard Delete com comprovante SHA-256)")
def esquecer_memoria_muse(
    memoria_id: str,
    familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID),
    usuario_id: Optional[str] = Query(default=None),
):
    return muse_store.delete_memory(memoria_id, familia_id=familia_id, usuario_id=usuario_id)


@muse_router.post("/security/crypto-shred", summary="Autodestruição Criptográfica (Rotação de Chave + Purge Físico)")
def executar_crypto_shredding(req: MuseCryptoShredRequest):
    return muse_store.crypto_shred(
        familia_id=req.familia_id or settings.DEFAULT_FAMILIA_ID,
        alvo=req.alvo,
        usuario_id=req.usuario_id,
        ator=req.ator or "usuario_soberano",
    )


@muse_router.get("/security/verify-audit", summary="Verificação matemática da trilha Hash-Chain SHA-256")
def verificar_auditoria(familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID)):
    return muse_actions.get_audit_summary(familia_id)


@muse_router.post("/transcribe", summary="Transcrição privada de voz via Faster-Whisper GPU Local")
async def transcrever_voz_muse(file: UploadFile = File(...)):
    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Arquivo de áudio vazio.")
    return muse_agent.transcribe_audio_private(
        audio_bytes=audio_bytes,
        filename=file.filename or "voz.webm",
        content_type=file.content_type or "audio/webm",
    )


@muse_router.get("/voices", summary="Listar vozes neurais fofinhas e acolhedoras da Ev em Português-BR")
def obter_vozes_ev():
    return {
        "voz_padrao": VOZ_PADRAO_ID,
        "vozes": listar_vozes_ev(),
    }


@muse_router.post("/tts", summary="Sintetizar fala neural fofinha da Ev em MP3 (PT-BR)")
async def sintetizar_fala_ev(req: MuseTtsRequest):
    if not req.texto or not req.texto.strip():
        raise HTTPException(status_code=400, detail="Texto vazio para síntese de voz.")
    voz_escolhida = req.voz_id
    if not voz_escolhida:
        try:
            bundle = muse_store.get_config_and_salts(
                req.familia_id or settings.DEFAULT_FAMILIA_ID,
                req.usuario_id,
            )
            if req.escopo == "pessoal" and bundle.get("pessoal"):
                voz_escolhida = bundle["pessoal"].get("voz_muse_pessoal")
            if not voz_escolhida:
                voz_escolhida = bundle["config"].get("voz_preferida") or VOZ_PADRAO_ID
        except Exception:
            voz_escolhida = VOZ_PADRAO_ID

    try:
        audio_mp3 = await sintetizar_voz_ev_mp3(req.texto, voz_escolhida)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Falha ao sintetizar voz da Ev: {e}")

    if not audio_mp3:
        raise HTTPException(status_code=400, detail="Nenhum conteúdo falável após limpeza.")

    return Response(
        content=audio_mp3,
        media_type="audio/mpeg",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@muse_router.get(
    "/email/status",
    summary="Diagnóstico multi-conta de E-mail (Gmail) e Google Agenda vinculados à Ev",
)
def obter_status_email_ev(
    familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID),
):
    return google_workspace_client.get_public_status(familia_id)


@muse_router.get(
    "/finance/openfinance/status",
    summary="Status das conexões Pluggy Open Finance e contas no UseSecuro",
)
def obter_status_openfinance(
    familia_id: str = Query(default=settings.DEFAULT_FAMILIA_ID),
):
    return openfinance_client.get_status(familia_id)


@muse_router.post(
    "/finance/openfinance/sync",
    summary="Sincronizar lançamentos e contas do Pluggy / UseSecuro com o Familia OS",
)
def sincronizar_openfinance(req: OpenFinanceSyncRequest):
    fid = req.familia_id or settings.DEFAULT_FAMILIA_ID
    res = openfinance_client.sync_to_familia_os(
        familia_id=fid,
        mes=req.mes,
        trigger_pluggy=req.trigger_pluggy,
    )
    muse_actions.invalidate_family_snapshot(fid)
    return res


@muse_router.post(
    "/finance/openfinance/config",
    summary="Salvar credenciais de integração do UseSecuro / Pluggy no cofre da família",
)
def salvar_config_openfinance(req: OpenFinanceConfigRequest):
    if not req.workspace_id or not req.workspace_id.strip():
        raise HTTPException(status_code=400, detail="O workspace_id do UseSecuro é obrigatório.")
    return openfinance_client.save_config(
        familia_id=req.familia_id or settings.DEFAULT_FAMILIA_ID,
        base_url=req.base_url,
        workspace_id=req.workspace_id,
        pat_token=req.pat_token,
    )
