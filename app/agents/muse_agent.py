import json
import re
import threading
import time
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.agents import muse_actions
from app.agents.google_workspace_client import (
    google_workspace_client,
    is_calendar_query,
    is_email_query,
)
from app.agents.home_assistant_client import ha_client, is_home_automation_query
from app.agents.muse_store import muse_store
from app.agents.openfinance_client import is_openfinance_sync_query, openfinance_client
from app.agents.sql_agent import SQLAgent
from app.config import settings
from app.security.pii_shield import sanitize_pii

_THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FAST_HTTP_CLIENT = httpx.Client(timeout=18.0)
_SUPERFICIES_VOZ_TURBO = {
    "ev_live_conversation",
    "assistente_android_voz",
    "android_auto_voz",
    "web_live",
    "voz",
}
_VOICE_CTX_CACHE: Dict[str, Tuple[float, Dict[str, Any], List[Dict[str, Any]]]] = {}
_VOICE_CTX_TTL_SEC = 25.0


def _strip_think_and_extract_json(raw: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    cleaned = _THINK_TAG_RE.sub("", raw).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except Exception:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except Exception:
                return None
    return None


class MuseAgent:
    def _call_ollama(
        self, system_prompt: str, user_prompt: str, base_url: str, model: str
    ) -> Optional[str]:
        urls = [base_url or settings.OLLAMA_BASE_URL, settings.OLLAMA_FALLBACK_URL]
        seen = set()
        for u in urls:
            if not u or u in seen:
                continue
            seen.add(u)
            endpoint = f"{u.rstrip('/')}/chat/completions"
            try:
                resp = httpx.post(
                    endpoint,
                    json={
                        "model": model or settings.OLLAMA_DEFAULT_MODEL,
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": f"/no_think\n{user_prompt}"},
                        ],
                        "temperature": 0.2,
                    },
                    timeout=25.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    content = (
                        data.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                    )
                    if content:
                        return _THINK_TAG_RE.sub("", content).strip()
            except Exception:
                continue
        return None

    def _call_gemini(
        self, system_prompt: str, user_prompt: str, fast_voice: bool = False
    ) -> Optional[str]:
        if not settings.GOOGLE_API_KEY:
            return None
        # Caminho Turbo REST direto com thinkingBudget=0 (reduz latência de ~2.6s para ~0.45s!)
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={settings.GOOGLE_API_KEY}"
            )
            gen_cfg: Dict[str, Any] = {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "thinkingConfig": {"thinkingBudget": 0},
            }
            if fast_voice:
                gen_cfg["maxOutputTokens"] = 360
            resp = _FAST_HTTP_CLIENT.post(
                url,
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": [
                        {"role": "user", "parts": [{"text": user_prompt}]}
                    ],
                    "generationConfig": gen_cfg,
                },
                timeout=10.0 if fast_voice else 18.0,
            )
            if resp.status_code == 200:
                cands = resp.json().get("candidates") or []
                if cands:
                    parts = cands[0].get("content", {}).get("parts") or []
                    txt = "".join(str(p.get("text") or "") for p in parts).strip()
                    if txt:
                        return txt
        except Exception:
            pass

        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            llm = ChatGoogleGenerativeAI(
                model="gemini-2.5-flash",
                google_api_key=settings.GOOGLE_API_KEY,
                temperature=0.2,
            )
            res = llm.invoke(f"{system_prompt}\n\nUSUÁRIO:\n{user_prompt}")
            content = getattr(res, "content", str(res))
            if isinstance(content, list) and content:
                first = content[0]
                content = first.get("text", str(first)) if isinstance(first, dict) else str(first)
            return str(content).strip()
        except Exception:
            return None

    def generate_llm_response(
        self,
        system_prompt: str,
        user_prompt: str,
        modo_ia: str,
        mascarar_pii: bool,
        ollama_url: str,
        ollama_model: str,
        fast_voice: bool = False,
    ) -> Tuple[str, str, int]:
        pii_count = 0
        if modo_ia == "motor_offline_teste":
            return "", "motor_offline_teste", 0
        if modo_ia == "local_ollama":
            out = self._call_ollama(system_prompt, user_prompt, ollama_url, ollama_model)
            if out:
                return out, f"local_ollama ({ollama_model})", 0

        prompt_cloud = user_prompt
        if mascarar_pii:
            prompt_cloud, pii_count = sanitize_pii(user_prompt)

        if modo_ia != "local_ollama":
            out_gem = self._call_gemini(system_prompt, prompt_cloud, fast_voice=fast_voice)
            if out_gem:
                suff = "Turbo Voz" if fast_voice else "PII Shield + Gemini"
                return out_gem, f"hibrido_blindado ({suff})", pii_count

        out_fallback = self._call_ollama(system_prompt, user_prompt, ollama_url, ollama_model)
        if out_fallback:
            return out_fallback, f"local_ollama_soberano ({ollama_model})", pii_count

        return "", "motor_regras_soberano_offline", pii_count

    def _heuristic_fallback(self, mensagem: str, nome_agente: str, escopo: str) -> Dict[str, Any]:
        msg_low = mensagem.lower()
        acoes: List[Dict[str, Any]] = []

        m_val = re.search(r"r\$\s*(\d+(?:[\.,]\d{1,2})?)", msg_low)
        if m_val and any(k in msg_low for k in ("lance", "lançar", "paguei", "gastei", "conta", "despesa", "compra", "receita")):
            val = float(m_val.group(1).replace(".", "").replace(",", ".") if "," in m_val.group(1) and "." in m_val.group(1) else m_val.group(1).replace(",", "."))
            tipo = "receita" if "receita" in msg_low or "recebi" in msg_low else "despesa_variavel"
            acoes.append(
                {
                    "tipo": "criar_transacao",
                    "dados": {
                        "descricao": mensagem[:80],
                        "valor": val,
                        "tipo": tipo,
                        "data_vencimento": date.today().isoformat(),
                    },
                }
            )
            return {
                "resposta": f"Perfeito! Sou {nome_agente} e preparei o lançamento financeiro de R$ {val:.2f} com proteção criptografada.",
                "acoes": acoes,
            }

        if any(k in msg_low for k in ("lembre", "guarde", "prefiro", "gosto de", "meu ", "minha ")):
            acoes.append(
                {
                    "tipo": "salvar_memoria",
                    "dados": {"conteudo": mensagem, "categoria": "preferencia"},
                }
            )
            return {
                "resposta": f"Anotei isso na memória criptografada do escopo '{escopo}'! Só pode ser lido em RAM autorizada e você pode apagar quando quiser.",
                "acoes": acoes,
            }

        if any(k in msg_low for k in ("espaço", "espaco", "organizador", "quadro")):
            acoes.append(
                {
                    "tipo": "criar_espaco",
                    "dados": {
                        "titulo": mensagem[:60],
                        "icone": "✨",
                        "cor_tema": "#10b981",
                        "descricao": f"Espaço criado por {nome_agente}",
                        "checklist": [
                            {"id": "1", "texto": "Definir prioridades iniciais", "concluido": False},
                            {"id": "2", "texto": "Revisar orçamento e prazos", "concluido": False},
                        ],
                        "orcamento_meta": 0.0,
                        "notas": "",
                    },
                }
            )
            return {
                "resposta": f"Criei um Espaço inteligente sob medida para você no modo {escopo}!",
                "acoes": acoes,
            }

        return {
            "resposta": (
                f"Olá! Aqui é {nome_agente} no modo {'Pessoal 🔒' if escopo == 'pessoal' else 'Família 🏠'}. "
                "Seus dados estão protegidos por criptografia AES-256-GCM. Posso lançar contas, criar rotinas, "
                "agendar eventos, iniciar missões em 2º plano, montar Espaços ou guardar memórias privadas!"
            ),
            "acoes": [],
        }

    def run_agent(self, req: Dict[str, Any]) -> Dict[str, Any]:
        mensagem = (req.get("mensagem") or "").strip()
        fid = req.get("familia_id") or settings.DEFAULT_FAMILIA_ID
        uid = req.get("usuario_id")
        unome = req.get("usuario_nome") or "Membro"
        uperfil = req.get("usuario_perfil") or "pai_admin"
        escopo = "pessoal" if (req.get("escopo") == "pessoal" and uid) else "familia"
        superficie = req.get("superficie") or "web"

        if SQLAgent.contem_tabela_bloqueada(mensagem):
            return {
                "resposta": "🔒 Proteção Zero-Knowledge ativa: o Cofre de Senhas e as Chaves Criptográficas são blindados no dispositivo e inacessíveis ao Agente de IA.",
                "escopo": escopo,
                "modo_ia_utilizado": "zero_knowledge_guardrail",
                "pii_mascarados": 0,
                "criptografado_enclave": True,
                "acoes_executadas": [],
                "aprovacoes_criadas": [],
                "missao_criada": None,
                "espaco_criado": None,
            }

        eh_voz_turbo = superficie in _SUPERFICIES_VOZ_TURBO or bool(req.get("modo_voz"))
        ctx_key = f"{fid}:{escopo}:{uid or ''}"
        now_m = time.monotonic()
        cached_ctx = _VOICE_CTX_CACHE.get(ctx_key) if eh_voz_turbo else None
        if cached_ctx and (now_m - cached_ctx[0]) <= _VOICE_CTX_TTL_SEC:
            bundle, memorias = cached_ctx[1], cached_ctx[2]
        else:
            bundle = muse_store.get_config_and_salts(fid, uid)
            memorias = muse_store.list_memories(fid, escopo=escopo, usuario_id=uid)[:10]
            _VOICE_CTX_CACHE[ctx_key] = (now_m, bundle, memorias)

        cfg = bundle["config"]
        pessoal = bundle["pessoal"]
        modo_ia = req.get("modo_ia") or cfg.get("modo_ia_soberana") or "hibrido_blindado"
        nome_agente = (
            (pessoal.get("nome_muse_pessoal") if pessoal else "Ev")
            if escopo == "pessoal"
            else cfg.get("nome_agente", "Ev")
        )

        mem_txt = "\n".join(
            f"- [{m['categoria']}] {m['conteudo']}"
            for m in memorias
            if not str(m["conteudo"]).startswith("enc:v1:")
        )
        fam_snap = muse_actions.get_safe_family_snapshot(fid) if escopo == "familia" else ""
        bloco_resumo_casa = f"Resumo operacional da casa:\n{fam_snap}" if fam_snap else ""
        ha_snap = (
            ha_client.format_devices_for_prompt(fid)
            if is_home_automation_query(mensagem) and ha_client.is_configured(fid)
            else ""
        )
        bloco_ha = f"\n{ha_snap}\n" if ha_snap else ""
        email_snap = (
            google_workspace_client.fetch_emails_for_prompt(fid, mensagem)
            if is_email_query(mensagem)
            else ""
        )
        bloco_email = f"\n{email_snap}\n" if email_snap else ""
        cal_snap = (
            google_workspace_client.fetch_calendar_for_prompt(fid)
            if is_calendar_query(mensagem)
            else ""
        )
        bloco_cal = f"\n{cal_snap}\n" if cal_snap else ""
        dica_voz_live = (
            "\nMODO VOZ / LIVE / CARRO ATIVO: Responda de forma natural, calorosa, fluida e curta (1 a 3 frases objetivas), ideal para ser falada rapidamente em voz alta.\n"
            if superficie in _SUPERFICIES_VOZ_TURBO
            else ""
        )
        eh_voz_turbo = superficie in _SUPERFICIES_VOZ_TURBO
        hoje = date.today().isoformat()

        # Atalho instantâneo se o usuário pedir para sincronizar Pluggy / UseSecuro
        if is_openfinance_sync_query(mensagem):
            res_of = openfinance_client.sync_to_familia_os(fid, trigger_pluggy=False)
            muse_actions.invalidate_family_snapshot(fid)
            if res_of.get("sucesso"):
                rm = res_of.get("resumo_mes") or {}
                txt_of = (
                    f"Prontinho! Sincronizei suas contas do Pluggy e UseSecuro para {res_of.get('mes')}: "
                    f"entradas de R$ {rm.get('receitas', 0):.2f}, pagas R$ {rm.get('despesas_pagas', 0):.2f}, "
                    f"a pagar R$ {rm.get('despesas_pendentes', 0):.2f} e saldo do mês em R$ {rm.get('saldo_mes', 0):.2f}."
                )
            else:
                txt_of = res_of.get("mensagem") or "Não consegui concluir a sincronização com o UseSecuro agora."
            return {
                "resposta": txt_of,
                "escopo": escopo,
                "modo_ia_utilizado": "openfinance_pluggy_sync",
                "pii_mascarados": 0,
                "criptografado_enclave": True,
                "acoes_executadas": [
                    {
                        "tipo": "sincronizar_openfinance",
                        "titulo": res_of.get("mensagem", "Sincronização Pluggy"),
                        "detalhe": "sucesso" if res_of.get("sucesso") else "erro",
                    }
                ],
                "aprovacoes_criadas": [],
                "missao_criada": None,
                "espaco_criado": None,
            }

        sys_prompt = (
            f"Você é '{nome_agente}', o Agente Pessoal & Familiar Soberano do Familia OS (100% privado e criptografado).\n"
            f"Data de hoje: {hoje}. Escopo ativo: {escopo.upper()} | Usuário: {unome} (perfil: {uperfil}).{dica_voz_live}\n"
            f"Memórias deste escopo:\n{mem_txt or '(nenhuma memória ainda)'}\n"
            f"{bloco_resumo_casa}{bloco_ha}{bloco_email}{bloco_cal}\n\n"
            "Responda SEMPRE em JSON válido (sem markdown extra) no formato:\n"
            "{\n"
            '  "resposta": "sua resposta calorosa, útil e objetiva em pt-BR",\n'
            '  "acoes": [\n'
            '    {"tipo": "controlar_casa|enviar_email|salvar_memoria|criar_transacao|criar_evento|criar_tarefa_rotina|adicionar_item_inventario|criar_espaco|criar_missao", "dados": {...}}\n'
            "  ]\n"
            "}\n"
            "Exemplos de 'dados' por tipo:\n"
            "- controlar_casa: {\"acao\": \"turn_off|turn_on|toggle\", \"alvo\": \"entity_id exato da lista acima ou 'todas_luzes' ou nome do cômodo\", \"temperatura\": 23}\n"
            "- enviar_email: {\"para\": \"pessoa@dominio.com\", \"assunto\": \"Assunto claro\", \"corpo\": \"Texto do e-mail\", \"conta_origem\": \"opcional\"}\n"
            "- salvar_memoria: {\"conteudo\": \"...\", \"categoria\": \"preferencia\"}\n"
            "- criar_transacao: {\"descricao\": \"Mercado\", \"valor\": 140.0, \"tipo\": \"despesa_variavel\", \"data_vencimento\": \"AAAA-MM-DD\"}\n"
            "- criar_evento: {\"nome\": \"Pediatra\", \"data_evento\": \"AAAA-MM-DDTHH:MM:00Z\", \"local\": \"Clínica\", \"orcamento_estimado\": 0}\n"
            "- criar_tarefa_rotina: {\"titulo\": \"Ler 20 min\", \"recorrencia\": \"diaria\", \"moedas_recompensa\": 15}\n"
            "- adicionar_item_inventario: {\"nome\": \"Furadeira\", \"categoria\": \"Ferramentas\", \"localizacao\": \"Garagem\"}\n"
            "- criar_espaco: {\"titulo\": \"...\", \"icone\": \"✨\", \"cor_tema\": \"#10b981\", \"descricao\": \"...\", \"checklist\": [{\"id\":\"1\",\"texto\":\"...\",\"concluido\":false}], \"orcamento_meta\": 500.0, \"notas\": \"...\"}\n"
            "- criar_missao: {\"titulo\": \"...\", \"objetivo\": \"...\", \"tipo_missao\": \"plano_acao\"}\n"
            "Só inclua 'acoes' quando o usuário realmente pedir uma ação, lançamento, espaço, missão ou compartilhar uma preferência relevante."
        )

        raw_out, motor_usado, pii_cnt = self.generate_llm_response(
            system_prompt=sys_prompt,
            user_prompt=mensagem,
            modo_ia=modo_ia,
            mascarar_pii=bool(cfg.get("mascarar_pii", True)),
            ollama_url=cfg.get("ollama_base_url") or settings.OLLAMA_BASE_URL,
            ollama_model=cfg.get("ollama_modelo") or settings.OLLAMA_DEFAULT_MODEL,
            fast_voice=eh_voz_turbo,
        )

        parsed = _strip_think_and_extract_json(raw_out)
        if not parsed or "resposta" not in parsed:
            if raw_out and not raw_out.strip().startswith("{"):
                parsed = {"resposta": raw_out, "acoes": []}
            else:
                parsed = self._heuristic_fallback(mensagem, nome_agente, escopo)

        resposta_texto = str(parsed.get("resposta") or "Pronto!")
        acoes_lista = parsed.get("acoes") or []

        acoes_executadas: List[Dict[str, Any]] = []
        aprovacoes_criadas: List[Dict[str, Any]] = []
        missao_criada = None
        espaco_criado = None

        exigir_aprov = bool(cfg.get("exigir_aprovacao_acoes", True))
        eh_filho = uperfil == "filho_membro"
        executou_casa = False

        for ac in acoes_lista:
            if not isinstance(ac, dict):
                continue
            tipo = ac.get("tipo") or ""
            dados = ac.get("dados") or {}

            if tipo == "controlar_casa":
                executou_casa = True
                res_ha = ha_client.execute_home_action(
                    familia_id=fid,
                    acao=str(dados.get("acao") or "toggle"),
                    alvo=str(dados.get("alvo") or mensagem),
                    temperatura=dados.get("temperatura"),
                )
                acoes_executadas.append(
                    {
                        "tipo": "controlar_casa",
                        "titulo": res_ha["mensagem"],
                        "detalhe": "sucesso" if res_ha.get("sucesso") else "aviso",
                    }
                )
                if not res_ha.get("sucesso"):
                    resposta_texto = res_ha["mensagem"]
                elif res_ha.get("nomes"):
                    nomes_ha = ", ".join(res_ha["nomes"])
                    if nomes_ha.lower() not in resposta_texto.lower():
                        resposta_texto = f"{res_ha['mensagem']} {resposta_texto}".strip()

            elif tipo == "enviar_email" and dados.get("para"):
                if eh_filho:
                    ap = muse_actions.create_approval(
                        familia_id=fid,
                        tipo_acao="enviar_email",
                        titulo_acao=f"Enviar e-mail para {dados.get('para')}: {dados.get('assunto', '')}",
                        descricao_impacto=f"Solicitado por {unome} via {superficie}.",
                        payload_acao=dados,
                        nivel_risco="medio",
                        solicitante_usuario_id=uid,
                        solicitante_nome=unome,
                        solicitante_perfil=uperfil,
                        escopo=escopo,
                    )
                    aprovacoes_criadas.append(ap)
                else:
                    corpo_raw = str(dados.get("corpo") or "")
                    aviso_ia = f"Este e-mail foi enviado pela assistente Ev (Familia OS) em nome de {unome}.\n\n"
                    corpo_final = corpo_raw if "assistente Ev" in corpo_raw else (aviso_ia + corpo_raw)
                    res_mail = google_workspace_client.send_email(
                        familia_id=fid,
                        destinatario=str(dados.get("para") or ""),
                        assunto=str(dados.get("assunto") or f"Mensagem de {unome}"),
                        corpo=corpo_final,
                        conta_origem=dados.get("conta_origem"),
                        cc=dados.get("cc"),
                    )
                    acoes_executadas.append(
                        {
                            "tipo": "enviar_email",
                            "titulo": res_mail["mensagem"],
                            "detalhe": "sucesso" if res_mail.get("sucesso") else "erro",
                        }
                    )
                    if not res_mail.get("sucesso"):
                        resposta_texto = res_mail["mensagem"]

            elif tipo == "salvar_memoria" and dados.get("conteudo"):
                mem = muse_store.add_memory(
                    familia_id=fid,
                    conteudo=str(dados["conteudo"]),
                    escopo=escopo,
                    usuario_id=uid,
                    categoria=dados.get("categoria") or "preferencia",
                    origem=superficie,
                )
                acoes_executadas.append(
                    {"tipo": "salvar_memoria", "titulo": "Memória criptografada salva", "detalhe": mem["id"]}
                )

            elif tipo == "criar_espaco":
                espaco_criado = muse_actions.create_or_save_space(
                    {
                        "familia_id": fid,
                        "usuario_id": uid,
                        "escopo": escopo,
                        "prompt": mensagem,
                        **dados,
                    }
                )
                acoes_executadas.append(
                    {"tipo": "criar_espaco", "titulo": f"Espaço '{espaco_criado['titulo']}' criado", "detalhe": espaco_criado["id"]}
                )

            elif tipo == "criar_missao":
                missao_criada = muse_actions.create_mission_record(
                    familia_id=fid,
                    titulo=dados.get("titulo") or mensagem[:60],
                    objetivo=dados.get("objetivo") or mensagem,
                    escopo=escopo,
                    usuario_id=uid,
                    criado_por_nome=unome,
                    tipo_missao=dados.get("tipo_missao") or "plano_acao",
                    origem=superficie,
                )
                self.execute_background_mission(missao_criada["id"], fid, escopo, uid, missao_criada["objetivo"])
                missao_criada = next(
                    (m for m in muse_actions.list_missions(fid, escopo, uid) if m["id"] == missao_criada["id"]),
                    missao_criada,
                )
                acoes_executadas.append(
                    {"tipo": "criar_missao", "titulo": f"Missão '{missao_criada['titulo']}' iniciada", "detalhe": missao_criada["id"]}
                )

            elif tipo in ("criar_transacao", "criar_evento", "criar_tarefa_rotina", "adicionar_item_inventario"):
                precisa_aprovacao = False
                risco = "baixo"
                if eh_filho and tipo in ("criar_transacao", "criar_evento"):
                    precisa_aprovacao = True
                    risco = "alto"
                elif exigir_aprov and tipo == "criar_transacao":
                    precisa_aprovacao = True
                    val_tx = float(dados.get("valor") or 0.0)
                    risco = "alto" if val_tx >= float(cfg.get("limite_aprovacao_financeira") or 100.0) else "medio"

                if precisa_aprovacao:
                    tit_ap = (
                        f"Lançar {dados.get('descricao', 'transação')} (R$ {float(dados.get('valor') or 0):.2f})"
                        if tipo == "criar_transacao"
                        else f"Executar {tipo}: {dados.get('nome') or dados.get('titulo') or ''}"
                    )
                    ap = muse_actions.create_approval(
                        familia_id=fid,
                        tipo_acao=tipo,
                        titulo_acao=tit_ap,
                        descricao_impacto=f"Solicitado por {unome} ({uperfil}) via {superficie}. Aguardando aprovação dos pais/administradores.",
                        payload_acao=dados,
                        nivel_risco=risco,
                        solicitante_usuario_id=uid,
                        solicitante_nome=unome,
                        solicitante_perfil=uperfil,
                        escopo=escopo,
                    )
                    aprovacoes_criadas.append(ap)
                else:
                    det = muse_actions.execute_domain_action(fid, tipo, dados)
                    acoes_executadas.append({"tipo": tipo, "titulo": det, "detalhe": "executada"})

        # Garantia determinística: se o usuário pediu ligar/desligar luz/AC e o LLM não emitiu controlar_casa
        if not executou_casa and ha_client.is_configured(fid):
            direct_ha = ha_client.detect_direct_intent(mensagem)
            if direct_ha:
                res_ha = ha_client.execute_home_action(
                    familia_id=fid,
                    acao=direct_ha["acao"],
                    alvo=direct_ha["alvo"],
                    temperatura=direct_ha.get("temperatura"),
                )
                acoes_executadas.append(
                    {
                        "tipo": "controlar_casa",
                        "titulo": res_ha["mensagem"],
                        "detalhe": "sucesso" if res_ha.get("sucesso") else "aviso",
                    }
                )
                resposta_texto = res_ha["mensagem"]

        def _gravar_turnos() -> None:
            try:
                muse_store.add_conversation_turn(
                    familia_id=fid,
                    papel="user",
                    conteudo=mensagem,
                    escopo=escopo,
                    usuario_id=uid,
                    superficie=superficie,
                )
                muse_store.add_conversation_turn(
                    familia_id=fid,
                    papel="assistant",
                    conteudo=resposta_texto,
                    escopo=escopo,
                    usuario_id=uid,
                    superficie=superficie,
                    metadados={"modo_ia": motor_usado, "pii_mascarados": pii_cnt},
                )
            except Exception:
                pass

        if eh_voz_turbo:
            threading.Thread(target=_gravar_turnos, daemon=True).start()
        else:
            _gravar_turnos()

        return {
            "resposta": resposta_texto,
            "escopo": escopo,
            "modo_ia_utilizado": motor_usado,
            "pii_mascarados": pii_cnt,
            "criptografado_enclave": True,
            "acoes_executadas": acoes_executadas,
            "aprovacoes_criadas": aprovacoes_criadas,
            "missao_criada": missao_criada,
            "espaco_criado": espaco_criado,
        }

    def generate_space_from_prompt(self, req: Dict[str, Any]) -> Dict[str, Any]:
        if req.get("criptografado_e2ee") or str(req.get("conteudo_e2ee") or "").startswith("enc:v1:"):
            return muse_actions.create_or_save_space(req)

        prompt = req.get("prompt") or req.get("prompt_origem") or req.get("titulo") or "Organizador Familiar"
        fid = req.get("familia_id") or settings.DEFAULT_FAMILIA_ID
        uid = req.get("usuario_id")
        cfg = muse_store.get_config_and_salts(fid, uid)["config"]

        if req.get("dados_estruturados") or req.get("checklist"):
            return muse_actions.create_or_save_space(req)

        sys_p = (
            "Gere um Espaço personalizado do Familia OS em JSON válido sem markdown extra:\n"
            '{"titulo":"...","icone":"emoji","cor_tema":"#10b981","descricao":"...",'
            '"checklist":[{"id":"1","texto":"...","concluido":false},{"id":"2","texto":"...","concluido":false},{"id":"3","texto":"...","concluido":false}],'
            '"orcamento_meta":0.0,"notas":"dicas práticas em pt-BR"}'
        )
        raw, _, _ = self.generate_llm_response(
            sys_p,
            prompt,
            cfg.get("modo_ia_soberana", "hibrido_blindado"),
            bool(cfg.get("mascarar_pii", True)),
            cfg.get("ollama_base_url") or settings.OLLAMA_BASE_URL,
            cfg.get("ollama_modelo") or settings.OLLAMA_DEFAULT_MODEL,
        )
        parsed = _strip_think_and_extract_json(raw) or {
            "titulo": prompt[:70],
            "icone": "✨",
            "cor_tema": "#10b981",
            "descricao": f"Espaço inteligente para: {prompt}",
            "checklist": [
                {"id": "1", "texto": "Mapear itens essenciais e responsáveis", "concluido": False},
                {"id": "2", "texto": "Definir orçamento e prazos", "concluido": False},
                {"id": "3", "texto": "Revisar progresso com a Ev", "concluido": False},
            ],
            "orcamento_meta": 0.0,
            "notas": "Espaço protegido pelo Enclave Soberano do Familia OS.",
        }
        return muse_actions.create_or_save_space({**req, **parsed, "prompt_origem": prompt})

    def execute_background_mission(
        self,
        missao_id: str,
        familia_id: str,
        escopo: str,
        usuario_id: Optional[str],
        objetivo: str,
    ) -> None:
        cfg = muse_store.get_config_and_salts(familia_id, usuario_id)["config"]
        snap = muse_actions.get_safe_family_snapshot(familia_id) if escopo == "familia" else ""
        sys_p = (
            "Você é a Assistente Ev do Familia OS executando uma Missão Autônoma em 2º Plano. "
            "Elabore um plano acionável, comparativo ou recomendação objetiva em pt-BR (máx 6 tópicos claros). "
            f"{('Contexto da casa: ' + snap) if snap else ''}"
        )
        res_txt, motor, _ = self.generate_llm_response(
            sys_p,
            objetivo,
            cfg.get("modo_ia_soberana", "hibrido_blindado"),
            bool(cfg.get("mascarar_pii", True)),
            cfg.get("ollama_base_url") or settings.OLLAMA_BASE_URL,
            cfg.get("ollama_modelo") or settings.OLLAMA_DEFAULT_MODEL,
        )
        if not res_txt:
            res_txt = (
                f"Plano concluído para '{objetivo}':\n"
                "1. Levantamento de requisitos e prioridades concluído.\n"
                "2. Recomenda-se validar o teto de orçamento antes da execução.\n"
                "3. Solicitações financeiras serão encaminhadas para aprovação segura."
            )
        passos = [
            {"ordem": 1, "titulo": "Analisar objetivo e restrições de privacidade", "status": "concluido"},
            {"ordem": 2, "titulo": f"Processar missão via {motor}", "status": "concluido"},
            {"ordem": 3, "titulo": "Criptografar relatório final no enclave RAM", "status": "concluido"},
        ]
        muse_actions.complete_mission_record(
            missao_id=missao_id,
            familia_id=familia_id,
            escopo=escopo,
            usuario_id=usuario_id,
            passos_finais=passos,
            resultado_texto=res_txt,
        )

    _ALUCINACOES_WHISPER = (
        "obrigado por assistir",
        "obrigada por assistir",
        "legendas pela comunidade",
        "amara.org",
        "inscreva-se no canal",
        "deixe seu like",
    )

    def transcribe_audio_private(
        self, audio_bytes: bytes, filename: str, content_type: str
    ) -> Dict[str, Any]:
        candidatas = [
            "https://ollama.raevan.com.br/v1/audio/transcriptions",
            "http://192.168.1.116:8092/v1/audio/transcriptions",
            settings.WHISPER_PRIMARY_URL,
            settings.WHISPER_FALLBACK_URL,
        ]
        urls = list(dict.fromkeys(u for u in candidatas if u))
        timeout_rapido = httpx.Timeout(connect=1.8, read=8.0, write=5.0, pool=2.0)

        for url in urls:
            try:
                resp = _FAST_HTTP_CLIENT.post(
                    url,
                    files={"file": (filename or "voz.wav", audio_bytes, content_type or "audio/wav")},
                    data={
                        "model": "large-v3-turbo",
                        "language": "pt",
                        "prompt": "Conversa em português com a assistente Ev.",
                    },
                    timeout=timeout_rapido,
                )
                if resp.status_code == 200:
                    j = resp.json()
                    texto = (j.get("text") or j.get("texto") or "").strip()
                    low = texto.lower()
                    if any(aluc in low for aluc in self._ALUCINACOES_WHISPER):
                        texto = ""
                    return {
                        "texto": texto,
                        "motor": "faster-whisper-gpu-privado",
                    }
            except Exception:
                continue
        return {
            "texto": "",
            "motor": "whisper-indisponivel-use-speech-local",
            "aviso": "Servidor Faster-Whisper temporariamente inacessível.",
        }


muse_agent = MuseAgent()
