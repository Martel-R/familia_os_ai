import json
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.agents.muse_store import muse_store
from app.config import settings
from app.security.audit_chain import (
    registrar_evento_auditoria,
    verificar_integridade_auditoria,
)
from app.security.crypto_engine import decrypt_enclave, encrypt_enclave


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_approval(
    familia_id: str,
    tipo_acao: str,
    titulo_acao: str,
    descricao_impacto: str,
    payload_acao: Dict[str, Any],
    nivel_risco: str = "medio",
    solicitante_usuario_id: Optional[str] = None,
    solicitante_nome: str = "Membro",
    solicitante_perfil: str = "pai_admin",
    escopo: str = "familia",
    missao_id: Optional[str] = None,
) -> Dict[str, Any]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    aid = str(uuid.uuid4())
    now_iso = _utc_now()
    eng = muse_store.get_engine()

    item = {
        "id": aid,
        "familia_id": fid,
        "solicitante_usuario_id": solicitante_usuario_id,
        "solicitante_nome": solicitante_nome,
        "solicitante_perfil": solicitante_perfil,
        "escopo": escopo,
        "missao_id": missao_id,
        "tipo_acao": tipo_acao,
        "titulo_acao": titulo_acao,
        "descricao_impacto": descricao_impacto,
        "nivel_risco": nivel_risco,
        "payload_acao": payload_acao,
        "status": "pendente",
        "decidido_por": None,
        "resultado_execucao": None,
        "criado_em": now_iso,
    }

    if eng is None:
        muse_store.mem["aprovacoes"].append(item)
        registrar_evento_auditoria(
            muse_store.mem,
            fid,
            "ACAO_PROPOSTA_APROVACAO",
            f"{titulo_acao} (solicitante: {solicitante_nome}, risco: {nivel_risco})",
            ator=solicitante_nome,
            escopo=escopo,
            usuario_id=solicitante_usuario_id,
        )
        return item

    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO familialm.muse_aprovacoes (
                    id, familia_id, solicitante_usuario_id, solicitante_nome, solicitante_perfil,
                    escopo, missao_id, tipo_acao, titulo_acao, descricao_impacto,
                    nivel_risco, payload_acao, status
                )
                VALUES (
                    :id, :fid, :suid, :snome, :sperf, :esc, :mid,
                    :tipo, :tit, :desc, :risco, CAST(:pay AS jsonb), 'pendente'
                )
                """
            ),
            {
                "id": aid,
                "fid": fid,
                "suid": solicitante_usuario_id,
                "snome": solicitante_nome,
                "sperf": solicitante_perfil,
                "esc": escopo,
                "mid": missao_id,
                "tipo": tipo_acao,
                "tit": titulo_acao,
                "desc": descricao_impacto,
                "risco": nivel_risco,
                "pay": json.dumps(payload_acao),
            },
        )
        registrar_evento_auditoria(
            conn,
            fid,
            "ACAO_PROPOSTA_APROVACAO",
            f"{titulo_acao} (solicitante: {solicitante_nome}, risco: {nivel_risco})",
            ator=solicitante_nome,
            escopo=escopo,
            usuario_id=solicitante_usuario_id,
        )
    return item


def list_pending_approvals(familia_id: str) -> List[Dict[str, Any]]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    eng = muse_store.get_engine()
    if eng is None:
        return [
            a
            for a in reversed(muse_store.mem["aprovacoes"])
            if a["familia_id"] == fid and a["status"] == "pendente"
        ]

    with eng.begin() as conn:
        rows = (
            conn.execute(
                text(
                    """
                    SELECT * FROM familialm.muse_aprovacoes
                    WHERE familia_id = :fid AND status = 'pendente'
                    ORDER BY criado_em DESC LIMIT 30
                    """
                ),
                {"fid": fid},
            )
            .mappings()
            .all()
        )
        out = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            d["familia_id"] = str(d["familia_id"])
            if d.get("solicitante_usuario_id"):
                d["solicitante_usuario_id"] = str(d["solicitante_usuario_id"])
            if d.get("missao_id"):
                d["missao_id"] = str(d["missao_id"])
            if isinstance(d.get("payload_acao"), str):
                d["payload_acao"] = json.loads(d["payload_acao"])
            if hasattr(d.get("criado_em"), "isoformat"):
                d["criado_em"] = d["criado_em"].isoformat()
            if hasattr(d.get("decidido_em"), "isoformat") and d["decidido_em"]:
                d["decidido_em"] = d["decidido_em"].isoformat()
            out.append(d)
        return out


def execute_domain_action(
    familia_id: str, tipo_acao: str, payload: Dict[str, Any]
) -> str:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    eng = muse_store.get_engine()
    hoje = date.today().isoformat()

    if eng is None:
        if tipo_acao == "criar_transacao":
            muse_store.mem["transacoes"].append({"familia_id": fid, **payload})
            return f"Transação '{payload.get('descricao', 'Lançamento')}' de R$ {float(payload.get('valor', 0)):.2f} registrada."
        if tipo_acao == "criar_evento":
            muse_store.mem["eventos"].append({"familia_id": fid, **payload})
            return f"Evento '{payload.get('nome', 'Compromisso')}' agendado."
        if tipo_acao == "criar_tarefa_rotina":
            muse_store.mem["tarefas"].append({"familia_id": fid, **payload})
            return f"Rotina '{payload.get('titulo', 'Tarefa')}' criada."
        if tipo_acao == "adicionar_item_inventario":
            muse_store.mem["inventario"].append({"familia_id": fid, **payload})
            return f"Item '{payload.get('nome', 'Item')}' adicionado ao inventário."
        return f"Ação '{tipo_acao}' executada."

    with eng.begin() as conn:
        if tipo_acao == "criar_transacao":
            tipo = payload.get("tipo", "despesa_variavel")
            if tipo not in ("receita", "despesa_fixa", "despesa_variavel", "assinatura"):
                tipo = "despesa_variavel"
            desc = payload.get("descricao") or "Lançamento via Ev IA"
            valor = float(payload.get("valor") or 0.0)
            venc = payload.get("data_vencimento") or hoje
            conn.execute(
                text(
                    """
                    INSERT INTO familialm.transacoes_financeiras (
                        familia_id, tipo, descricao, valor, data_vencimento, status
                    )
                    VALUES (:fid, CAST(:tipo AS familialm.tipo_transacao), :desc, :val, CAST(:venc AS date), 'pendente')
                    """
                ),
                {"fid": fid, "tipo": tipo, "desc": desc, "val": valor, "venc": venc},
            )
            return f"Transação '{desc}' (R$ {valor:.2f}) lançada em Finanças."

        if tipo_acao == "criar_evento":
            nome = payload.get("nome") or "Evento via Ev IA"
            dt = payload.get("data_evento") or f"{hoje}T19:00:00Z"
            local = payload.get("local") or ""
            orc = payload.get("orcamento_estimado")
            conn.execute(
                text(
                    """
                    INSERT INTO familialm.eventos (familia_id, nome, data_evento, tipo, local, orcamento_estimado)
                    VALUES (:fid, :nome, CAST(:dt AS timestamptz), :tipo, :loc, :orc)
                    """
                ),
                {
                    "fid": fid,
                    "nome": nome,
                    "dt": dt,
                    "tipo": payload.get("tipo") or "outro",
                    "loc": local,
                    "orc": float(orc) if orc is not None else None,
                },
            )
            return f"Evento '{nome}' criado na Agenda da Família."

        if tipo_acao == "criar_tarefa_rotina":
            tit = payload.get("titulo") or "Nova rotina via Ev"
            rec = payload.get("recorrencia") or "diaria"
            if rec not in ("unica", "diaria", "semanal", "mensal"):
                rec = "diaria"
            moedas = int(payload.get("moedas_recompensa") or 10)
            conn.execute(
                text(
                    """
                    INSERT INTO familialm.tarefas_rotinas (
                        familia_id, titulo, aberta_para_todos, recorrencia, moedas_recompensa
                    )
                    VALUES (:fid, :tit, TRUE, CAST(:rec AS familialm.recorrencia_tarefa), :moedas)
                    """
                ),
                {"fid": fid, "tit": tit, "rec": rec, "moedas": moedas},
            )
            return f"Rotina '{tit}' (+{moedas} moedas) criada em Rotinas."

        if tipo_acao == "adicionar_item_inventario":
            nome = payload.get("nome") or "Item"
            cat = payload.get("categoria") or "Geral"
            loc = payload.get("localizacao") or "Casa"
            conn.execute(
                text(
                    """
                    INSERT INTO familialm.inventario_itens (familia_id, nome, categoria, localizacao)
                    VALUES (:fid, :nome, :cat, :loc)
                    """
                ),
                {"fid": fid, "nome": nome, "cat": cat, "loc": loc},
            )
            return f"Item '{nome}' cadastrado no Inventário ({loc})."

    return f"Ação '{tipo_acao}' concluída."


def decide_approval(
    aprovacao_id: str,
    familia_id: str,
    decisao: str,
    decidido_por: str = "Admin",
    perfil_decisor: str = "pai_admin",
) -> Dict[str, Any]:
    if perfil_decisor == "filho_membro":
        raise PermissionError(
            "Apenas pais/administradores da família podem aprovar ou recusar ações sensíveis."
        )

    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    dec_norm = "aprovar" if decisao.lower().startswith("aprov") else "recusar"
    eng = muse_store.get_engine()

    if eng is None:
        alvo = next(
            (
                a
                for a in muse_store.mem["aprovacoes"]
                if a["id"] == aprovacao_id and a["familia_id"] == fid
            ),
            None,
        )
        if not alvo:
            raise KeyError("Solicitação de aprovação não encontrada.")
        if dec_norm == "aprovar":
            res_msg = execute_domain_action(
                fid, alvo["tipo_acao"], alvo.get("payload_acao") or {}
            )
            alvo["status"] = "executada"
            alvo["resultado_execucao"] = res_msg
            ev = "ACAO_APROVADA_EXECUTADA"
        else:
            res_msg = "Ação recusada pelo administrador da família."
            alvo["status"] = "recusada"
            alvo["resultado_execucao"] = res_msg
            ev = "ACAO_RECUSADA"
        alvo["decidido_por"] = decidido_por
        alvo["decidido_em"] = _utc_now()
        h = registrar_evento_auditoria(
            muse_store.mem,
            fid,
            ev,
            f"{alvo['titulo_acao']} -> {alvo['status']} por {decidido_por}",
            ator=decidido_por,
        )
        return {**alvo, "comprovante_sha256": h}

    with eng.begin() as conn:
        row = (
            conn.execute(
                text(
                    "SELECT * FROM familialm.muse_aprovacoes WHERE id = :aid AND familia_id = :fid"
                ),
                {"aid": aprovacao_id, "fid": fid},
            )
            .mappings()
            .first()
        )
        if not row:
            raise KeyError("Solicitação de aprovação não encontrada.")
        payload = row["payload_acao"]
        if isinstance(payload, str):
            payload = json.loads(payload)

    if dec_norm == "aprovar":
        res_msg = execute_domain_action(fid, row["tipo_acao"], payload or {})
        novo_status = "executada"
        ev = "ACAO_APROVADA_EXECUTADA"
    else:
        res_msg = "Ação recusada pelo administrador da família."
        novo_status = "recusada"
        ev = "ACAO_RECUSADA"

    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE familialm.muse_aprovacoes
                SET status = :st,
                    decidido_por = :dec,
                    resultado_execucao = :res,
                    decidido_em = timezone('utc'::text, now())
                WHERE id = :aid AND familia_id = :fid
                """
            ),
            {
                "st": novo_status,
                "dec": decidido_por,
                "res": res_msg,
                "aid": aprovacao_id,
                "fid": fid,
            },
        )
        h = registrar_evento_auditoria(
            conn,
            fid,
            ev,
            f"{row['titulo_acao']} -> {novo_status} por {decidido_por}",
            ator=decidido_por,
        )
    return {
        "id": aprovacao_id,
        "status": novo_status,
        "resultado_execucao": res_msg,
        "decidido_por": decidido_por,
        "comprovante_sha256": h,
    }


def create_or_save_space(data: Dict[str, Any]) -> Dict[str, Any]:
    fid = data.get("familia_id") or settings.DEFAULT_FAMILIA_ID
    escopo = "pessoal" if (data.get("escopo") == "pessoal" and data.get("usuario_id")) else "familia"
    uid = data.get("usuario_id")
    sid = str(uuid.uuid4())
    titulo = data.get("titulo") or "Novo Espaço Ev"
    icone = data.get("icone") or "✨"
    cor = data.get("cor_tema") or "#10b981"
    desc = data.get("descricao") or ""
    prompt_orig = data.get("prompt") or data.get("prompt_origem") or ""
    is_e2ee = bool(data.get("criptografado_e2ee")) or str(data.get("conteudo_e2ee") or "").startswith("enc:v1:")
    conteudo_e2ee = data.get("conteudo_e2ee")
    estruturado = data.get("dados_estruturados") or {
        "checklist": data.get("checklist") or [],
        "orcamento_meta": data.get("orcamento_meta") or 0.0,
        "notas": data.get("notas") or "",
    }
    if is_e2ee and conteudo_e2ee:
        estruturado = {}

    now_iso = _utc_now()
    eng = muse_store.get_engine()
    item = {
        "id": sid,
        "familia_id": fid,
        "usuario_id": uid,
        "escopo": escopo,
        "titulo": titulo,
        "icone": icone,
        "cor_tema": cor,
        "descricao": desc,
        "prompt_origem": prompt_orig,
        "criptografado_e2ee": is_e2ee,
        "dados_estruturados": estruturado,
        "conteudo_e2ee": conteudo_e2ee,
        "criado_em": now_iso,
        "atualizado_em": now_iso,
    }

    if eng is None:
        muse_store.mem["espacos"].append(item)
        return item

    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO familialm.muse_espacos (
                    id, familia_id, usuario_id, escopo, titulo, icone, cor_tema,
                    descricao, prompt_origem, criptografado_e2ee, dados_estruturados, conteudo_e2ee
                )
                VALUES (
                    :id, :fid, :uid, :esc, :tit, :ico, :cor, :desc, :po, :e2ee, CAST(:est AS jsonb), :ce2ee
                )
                """
            ),
            {
                "id": sid,
                "fid": fid,
                "uid": uid,
                "esc": escopo,
                "tit": titulo,
                "ico": icone,
                "cor": cor,
                "desc": desc,
                "po": prompt_orig,
                "e2ee": is_e2ee,
                "est": json.dumps(estruturado),
                "ce2ee": conteudo_e2ee,
            },
        )
    return item


def update_space(espaco_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
    eng = muse_store.get_engine()
    if eng is None:
        alvo = next((s for s in muse_store.mem["espacos"] if s["id"] == espaco_id), None)
        if not alvo:
            raise KeyError("Espaço não encontrado.")
        for k in ("titulo", "icone", "cor_tema", "descricao", "criptografado_e2ee", "dados_estruturados", "conteudo_e2ee"):
            if patch.get(k) is not None:
                alvo[k] = patch[k]
        alvo["atualizado_em"] = _utc_now()
        return alvo

    with eng.begin() as conn:
        row = (
            conn.execute(
                text("SELECT * FROM familialm.muse_espacos WHERE id = :id"),
                {"id": espaco_id},
            )
            .mappings()
            .first()
        )
        if not row:
            raise KeyError("Espaço não encontrado.")
        atual = dict(row)
        est = patch.get("dados_estruturados")
        if est is None:
            est = atual["dados_estruturados"]
            if isinstance(est, str):
                est = json.loads(est)
        conn.execute(
            text(
                """
                UPDATE familialm.muse_espacos
                SET titulo = :tit,
                    icone = :ico,
                    cor_tema = :cor,
                    descricao = :desc,
                    criptografado_e2ee = :e2ee,
                    dados_estruturados = CAST(:est AS jsonb),
                    conteudo_e2ee = :ce2ee,
                    atualizado_em = timezone('utc'::text, now())
                WHERE id = :id
                """
            ),
            {
                "id": espaco_id,
                "tit": patch.get("titulo") if patch.get("titulo") is not None else atual["titulo"],
                "ico": patch.get("icone") if patch.get("icone") is not None else atual["icone"],
                "cor": patch.get("cor_tema") if patch.get("cor_tema") is not None else atual["cor_tema"],
                "desc": patch.get("descricao") if patch.get("descricao") is not None else atual["descricao"],
                "e2ee": patch.get("criptografado_e2ee") if patch.get("criptografado_e2ee") is not None else atual["criptografado_e2ee"],
                "est": json.dumps(est or {}),
                "ce2ee": patch.get("conteudo_e2ee") if patch.get("conteudo_e2ee") is not None else atual["conteudo_e2ee"],
            },
        )
    return {"id": espaco_id, "atualizado": True}


def delete_space(espaco_id: str, familia_id: Optional[str] = None) -> Dict[str, Any]:
    eng = muse_store.get_engine()
    if eng is None:
        muse_store.mem["espacos"] = [
            s for s in muse_store.mem["espacos"] if s["id"] != espaco_id
        ]
        return {"removido": True}
    with eng.begin() as conn:
        conn.execute(
            text("DELETE FROM familialm.muse_espacos WHERE id = :id"),
            {"id": espaco_id},
        )
    return {"removido": True}


def list_spaces(
    familia_id: str, escopo: str = "familia", usuario_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    esc = "pessoal" if escopo == "pessoal" else "familia"
    if esc == "pessoal" and not usuario_id:
        return []
    eng = muse_store.get_engine()
    if eng is None:
        return [
            s
            for s in reversed(muse_store.mem["espacos"])
            if s["familia_id"] == fid
            and s["escopo"] == esc
            and (esc == "familia" or s.get("usuario_id") == usuario_id)
        ]

    with eng.begin() as conn:
        if esc == "pessoal":
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT * FROM familialm.muse_espacos
                        WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid
                        ORDER BY atualizado_em DESC LIMIT 30
                        """
                    ),
                    {"fid": fid, "uid": usuario_id},
                )
                .mappings()
                .all()
            )
        else:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT * FROM familialm.muse_espacos
                        WHERE familia_id = :fid AND escopo = 'familia'
                        ORDER BY atualizado_em DESC LIMIT 30
                        """
                    ),
                    {"fid": fid},
                )
                .mappings()
                .all()
            )
        out = []
        for r in rows:
            d = dict(r)
            d["id"] = str(d["id"])
            d["familia_id"] = str(d["familia_id"])
            if d.get("usuario_id"):
                d["usuario_id"] = str(d["usuario_id"])
            if isinstance(d.get("dados_estruturados"), str):
                d["dados_estruturados"] = json.loads(d["dados_estruturados"])
            for tk in ("criado_em", "atualizado_em"):
                if hasattr(d.get(tk), "isoformat"):
                    d[tk] = d[tk].isoformat()
            out.append(d)
        return out


def create_mission_record(
    familia_id: str,
    titulo: str,
    objetivo: str,
    escopo: str = "familia",
    usuario_id: Optional[str] = None,
    criado_por_nome: str = "Família",
    tipo_missao: str = "plano_acao",
    origem: str = "web",
    passos: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    esc = "pessoal" if (escopo == "pessoal" and usuario_id) else "familia"
    mid = str(uuid.uuid4())
    passos_init = passos or [
        {"ordem": 1, "titulo": "Analisar objetivo e contexto seguro", "status": "em_andamento"},
        {"ordem": 2, "titulo": "Pesquisar opções e consolidar dados", "status": "pendente"},
        {"ordem": 3, "titulo": "Sintetizar plano de ação criptografado", "status": "pendente"},
    ]
    now_iso = _utc_now()
    item = {
        "id": mid,
        "familia_id": fid,
        "usuario_id": usuario_id,
        "escopo": esc,
        "criado_por_nome": criado_por_nome,
        "titulo": titulo,
        "objetivo": objetivo,
        "status": "em_andamento",
        "tipo_missao": tipo_missao,
        "passos_json": passos_init,
        "resultado_final": None,
        "origem": origem,
        "criado_em": now_iso,
        "atualizado_em": now_iso,
    }
    eng = muse_store.get_engine()
    if eng is None:
        muse_store.mem["missoes"].append(item)
        return item

    with eng.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO familialm.muse_missoes (
                    id, familia_id, usuario_id, escopo, criado_por_nome,
                    titulo, objetivo, status, tipo_missao, passos_json, origem
                )
                VALUES (
                    :id, :fid, :uid, :esc, :cnome, :tit, :obj,
                    'em_andamento', :tipo, CAST(:passos AS jsonb), :orig
                )
                """
            ),
            {
                "id": mid,
                "fid": fid,
                "uid": usuario_id,
                "esc": esc,
                "cnome": criado_por_nome,
                "tit": titulo,
                "obj": objetivo,
                "tipo": tipo_missao,
                "passos": json.dumps(passos_init),
                "orig": origem,
            },
        )
    return item


def complete_mission_record(
    missao_id: str,
    familia_id: str,
    escopo: str,
    usuario_id: Optional[str],
    passos_finais: List[Dict[str, Any]],
    resultado_texto: str,
) -> None:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    esc = "pessoal" if (escopo == "pessoal" and usuario_id) else "familia"
    shred = muse_store.resolve_shred_salt(fid, esc, usuario_id)
    enc_res = encrypt_enclave(
        resultado_texto,
        familia_id=fid,
        escopo=esc,
        usuario_id=usuario_id if esc == "pessoal" else None,
        shred_salt=shred,
    )
    eng = muse_store.get_engine()
    if eng is None:
        alvo = next((m for m in muse_store.mem["missoes"] if m["id"] == missao_id), None)
        if alvo:
            alvo["status"] = "concluida"
            alvo["passos_json"] = passos_finais
            alvo["resultado_final"] = enc_res
            alvo["atualizado_em"] = _utc_now()
        registrar_evento_auditoria(
            muse_store.mem,
            fid,
            "MISSAO_CONCLUIDA",
            f"Missão {missao_id[:8]} finalizada em background.",
            escopo=esc,
            usuario_id=usuario_id,
        )
        return

    with eng.begin() as conn:
        conn.execute(
            text(
                """
                UPDATE familialm.muse_missoes
                SET status = 'concluida',
                    passos_json = CAST(:passos AS jsonb),
                    resultado_final = :res,
                    atualizado_em = timezone('utc'::text, now())
                WHERE id = :id AND familia_id = :fid
                """
            ),
            {
                "id": missao_id,
                "fid": fid,
                "passos": json.dumps(passos_finais),
                "res": enc_res,
            },
        )
        registrar_evento_auditoria(
            conn,
            fid,
            "MISSAO_CONCLUIDA",
            f"Missão {missao_id[:8]} finalizada em background.",
            escopo=esc,
            usuario_id=usuario_id,
        )


def list_missions(
    familia_id: str, escopo: str = "familia", usuario_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    esc = "pessoal" if escopo == "pessoal" else "familia"
    if esc == "pessoal" and not usuario_id:
        return []
    shred = muse_store.resolve_shred_salt(fid, esc, usuario_id)
    eng = muse_store.get_engine()

    if eng is None:
        raw = [
            dict(m)
            for m in reversed(muse_store.mem["missoes"])
            if m["familia_id"] == fid
            and m["escopo"] == esc
            and (esc == "familia" or m.get("usuario_id") == usuario_id)
        ]
    else:
        with eng.begin() as conn:
            if esc == "pessoal":
                rows = (
                    conn.execute(
                        text(
                            """
                            SELECT * FROM familialm.muse_missoes
                            WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid
                            ORDER BY criado_em DESC LIMIT 20
                            """
                        ),
                        {"fid": fid, "uid": usuario_id},
                    )
                    .mappings()
                    .all()
                )
            else:
                rows = (
                    conn.execute(
                        text(
                            """
                            SELECT * FROM familialm.muse_missoes
                            WHERE familia_id = :fid AND escopo = 'familia'
                            ORDER BY criado_em DESC LIMIT 20
                            """
                        ),
                        {"fid": fid},
                    )
                    .mappings()
                    .all()
                )
            raw = [dict(r) for r in rows]

    out = []
    for d in raw:
        d["id"] = str(d["id"])
        d["familia_id"] = str(d["familia_id"])
        if d.get("usuario_id"):
            d["usuario_id"] = str(d["usuario_id"])
        if isinstance(d.get("passos_json"), str):
            d["passos_json"] = json.loads(d["passos_json"])
        if d.get("resultado_final"):
            d["resultado_final"] = decrypt_enclave(
                d["resultado_final"],
                familia_id=fid,
                escopo=esc,
                usuario_id=usuario_id if esc == "pessoal" else None,
                shred_salt=shred,
            )
        for tk in ("criado_em", "atualizado_em"):
            if hasattr(d.get(tk), "isoformat"):
                d[tk] = d[tk].isoformat()
        out.append(d)
    return out


def get_audit_summary(familia_id: str) -> Dict[str, Any]:
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    eng = muse_store.get_engine()
    if eng is None:
        return verificar_integridade_auditoria(muse_store.mem, fid)
    with eng.begin() as conn:
        return verificar_integridade_auditoria(conn, fid)


import time as _time_snap

_SNAPSHOT_CACHE: Dict[str, tuple[float, str]] = {}
_SNAPSHOT_TTL_SEC = 20.0


def invalidate_family_snapshot(familia_id: Optional[str] = None) -> None:
    if not familia_id:
        _SNAPSHOT_CACHE.clear()
    else:
        _SNAPSHOT_CACHE.pop(familia_id, None)


def get_safe_family_snapshot(familia_id: str) -> str:
    """Resumo somente-leitura das tabelas operacionais da família focado SEMPRE no mês atual (JAMAIS acessa cofre_credenciais)."""
    eng = muse_store.get_engine()
    if eng is None:
        return "Modo enclave em memória ativo."
    fid = familia_id or settings.DEFAULT_FAMILIA_ID
    now_m = _time_snap.monotonic()
    cached = _SNAPSHOT_CACHE.get(fid)
    if cached and (now_m - cached[0]) < _SNAPSHOT_TTL_SEC:
        return cached[1]
    partes = []
    try:
        with eng.begin() as conn:
            resumo_mes = (
                conn.execute(
                    text(
                        """
                        SELECT
                            TO_CHAR((NOW() AT TIME ZONE 'America/Belem')::date, 'MM/YYYY') AS mes_ano,
                            COALESCE(SUM(CASE WHEN tipo = 'receita' THEN valor ELSE 0 END), 0) AS receitas_mes,
                            COALESCE(SUM(CASE WHEN tipo != 'receita' AND status = 'pago' THEN valor ELSE 0 END), 0) AS despesas_pagas_mes,
                            COALESCE(SUM(CASE WHEN tipo != 'receita' AND status != 'pago'
                                AND descricao NOT ILIKE '%atualizar alguns limites%'
                                AND descricao NOT ILIKE '%aumento de limite%'
                                AND descricao NOT ILIKE '%novo limite%'
                            THEN valor ELSE 0 END), 0) AS despesas_pendentes_mes
                        FROM familialm.transacoes_financeiras
                        WHERE familia_id = :fid
                          AND data_vencimento >= date_trunc('month', (NOW() AT TIME ZONE 'America/Belem')::date)::date
                          AND data_vencimento < (date_trunc('month', (NOW() AT TIME ZONE 'America/Belem')::date) + INTERVAL '1 month')::date
                        """
                    ),
                    {"fid": fid},
                )
                .mappings()
                .first()
            )
            if resumo_mes:
                rec = float(resumo_mes["receitas_mes"] or 0.0)
                pagas = float(resumo_mes["despesas_pagas_mes"] or 0.0)
                pend = float(resumo_mes["despesas_pendentes_mes"] or 0.0)
                saldo_mes = rec - pagas - pend
                partes.append(
                    f"Financeiro do Mês Atual ({resumo_mes['mes_ano']}): "
                    f"Entradas R$ {rec:.2f} | Pagas R$ {pagas:.2f} | Pendentes R$ {pend:.2f} | Saldo Livre do Mês R$ {saldo_mes:.2f}"
                )

            contas = (
                conn.execute(
                    text(
                        """
                        SELECT descricao, valor, data_vencimento, status
                        FROM familialm.transacoes_financeiras
                        WHERE familia_id = :fid
                          AND status != 'pago'
                          AND descricao NOT ILIKE '%atualizar alguns limites%'
                          AND descricao NOT ILIKE '%aumento de limite%'
                          AND descricao NOT ILIKE '%novo limite%'
                          AND data_vencimento >= date_trunc('month', (NOW() AT TIME ZONE 'America/Belem')::date)::date
                          AND data_vencimento < (date_trunc('month', (NOW() AT TIME ZONE 'America/Belem')::date) + INTERVAL '1 month')::date
                        ORDER BY data_vencimento ASC LIMIT 8
                        """
                    ),
                    {"fid": fid},
                )
                .mappings()
                .all()
            )
            if contas:
                partes.append(
                    "Contas pendentes neste mês: "
                    + "; ".join(
                        f"{c['descricao']} R$ {float(c['valor']):.2f} (venc. {c['data_vencimento']})"
                        for c in contas
                    )
                )

            tarefas = (
                conn.execute(
                    text(
                        """
                        SELECT titulo, moedas_recompensa
                        FROM familialm.tarefas_rotinas
                        WHERE familia_id = :fid AND esta_concluida = FALSE
                        LIMIT 5
                        """
                    ),
                    {"fid": fid},
                )
                .mappings()
                .all()
            )
            if tarefas:
                partes.append(
                    "Rotinas abertas: "
                    + "; ".join(f"{t['titulo']} ({t['moedas_recompensa']} moedas)" for t in tarefas)
                )

            eventos = (
                conn.execute(
                    text(
                        """
                        SELECT nome, data_evento, local
                        FROM familialm.eventos
                        WHERE familia_id = :fid
                        ORDER BY data_evento DESC LIMIT 4
                        """
                    ),
                    {"fid": fid},
                )
                .mappings()
                .all()
            )
            if eventos:
                partes.append(
                    "Eventos da família: "
                    + "; ".join(f"{e['nome']} em {e['data_evento']}" for e in eventos)
                )
    except Exception:
        return ""
    res_snap = "\n".join(partes)
    _SNAPSHOT_CACHE[fid] = (_time_snap.monotonic(), res_snap)
    return res_snap
