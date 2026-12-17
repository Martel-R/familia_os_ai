import os
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.agents.muse_store import muse_store
from app.config import settings
from app.security.crypto_engine import SHREDDED_PLACEHOLDER, decrypt_enclave

# Sufixos/termos técnicos de câmeras/roteadores que NÃO são lâmpadas do ambiente
_TECHNICAL_ENTITY_PATTERNS = (
    "_detect",
    "_motion",
    "_recordings",
    "_snapshots",
    "_review_alerts",
    "_review_detections",
    "_alarme_de_movimento",
    "_deteccao_de_som",
    "_gravacao_de_",
    "_marca_d_agua",
    "_modo_de_privacidade",
    "_rastreamento_de_movimento",
    "_use_motion_detection_zone",
    "_virar",
    "_ampla_faixa_dinamica",
    "_auto_trigger_siren",
    "indicator_light",
    "starlink_",
    "escritorio_starlink",
    "bomba_bloqueio",
    "_economia_de_energia",
)

_ROOM_HINTS = [
    ("sala", "Sala de Estar", "Luz da Sala"),
    ("quarto", "Quarto", "Luz do Quarto"),
    ("cozinha", "Cozinha", "Luz da Cozinha"),
    ("garagem", "Garagem", "Luz da Garagem"),
    ("escritorio", "Escritório", "Luz do Escritório"),
    ("perna", "Quarto Perna", "Luz do Perna"),
    ("lateral", "Área Lateral", "Luz da Lateral"),
    ("varanda", "Varanda", "Refletor da Varanda"),
    ("quintal", "Quintal", "Refletor do Quintal"),
    ("banheiro", "Banheiro", "Luz do Banheiro"),
    ("pisca", "Decoração", "Pisca-Pisca"),
]


def _norm(texto: str) -> str:
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def is_home_automation_query(mensagem: str) -> bool:
    m = _norm(mensagem)
    gatilhos = (
        "luz",
        "luzes",
        "lampada",
        "iluminacao",
        "interruptor",
        "pisca",
        "refletor",
        "apaga",
        "apagar",
        "apague",
        "acende",
        "acender",
        "acenda",
        "desliga",
        "desligar",
        "desligue",
        "liga ",
        "ligar ",
        "ligue ",
        "ar-condicionado",
        "ar condicionado",
        "climatiza",
        "portao",
        "garagem",
        "automacao",
        "home assistant",
    )
    return any(g in m for g in gatilhos)


class HomeAssistantClient:
    def resolve_credentials(self, familia_id: str) -> Tuple[List[str], str]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        bundle = muse_store.get_config_and_salts(fid)
        cfg = bundle["config"]

        base_cfg = (cfg.get("ha_base_url") or "").strip()
        token = ""
        enc_tok = (cfg.get("ha_token_enc") or "").strip()
        if enc_tok:
            dec = decrypt_enclave(
                enc_tok,
                familia_id=fid,
                escopo="familia",
                shred_salt=cfg.get("shred_salt_familia") or "default",
            )
            if dec and dec != SHREDDED_PLACEHOLDER:
                token = dec.strip()

        if not token:
            token = (settings.HA_TOKEN or os.getenv("HA_TOKEN", "")).strip()

        urls: List[str] = []
        for candidate in [base_cfg, settings.HA_BASE_URL, settings.HA_FALLBACK_URL]:
            c = (candidate or "").strip().rstrip("/")
            if c and c not in urls:
                urls.append(c)

        return urls, token

    def is_configured(self, familia_id: str) -> bool:
        urls, token = self.resolve_credentials(familia_id)
        return bool(urls and token)

    def _request(
        self,
        familia_id: str,
        path: str,
        method: str = "GET",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        urls, token = self.resolve_credentials(familia_id)
        if not urls or not token:
            return None

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "FamiliaOS-Ev-Soberano/2.1",
        }
        for base in urls:
            full_url = f"{base}{path}"
            try:
                resp = httpx.request(
                    method=method,
                    url=full_url,
                    headers=headers,
                    json=payload,
                    timeout=10.0,
                )
                if 200 <= resp.status_code < 300:
                    return resp.json()
            except Exception:
                continue
        return None

    def _classify_entity(self, raw_state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        eid = str(raw_state.get("entity_id") or "")
        if "." not in eid:
            return None
        domain = eid.split(".", 1)[0]
        if domain not in ("light", "switch", "climate", "cover", "scene"):
            return None

        attrs = raw_state.get("attributes") or {}
        fname = str(attrs.get("friendly_name") or eid).strip()
        eid_low = eid.lower()
        combined_norm = _norm(f"{eid} {fname}")

        if any(pat in eid_low for pat in _TECHNICAL_ENTITY_PATTERNS):
            return None

        state_val = str(raw_state.get("state") or "unknown").lower()
        disponivel = state_val not in ("unavailable", "unknown") or domain == "scene"

        tipo = "outro"
        comodo = "Casa"
        nome_exibicao = re.sub(r"\s*Interruptor\s*\d*\s*$", "", fname, flags=re.IGNORECASE).strip() or fname

        for slug, room_label, smart_light_name in _ROOM_HINTS:
            if slug in combined_norm:
                comodo = room_label
                if _norm(nome_exibicao) in ("luz branca", "interruptor", "switch", ""):
                    nome_exibicao = smart_light_name
                elif slug == "lateral" and "lateral" in combined_norm:
                    nome_exibicao = "Luz da Lateral"
                break

        if domain == "light":
            tipo = "luz"
            if "floodlight" in eid_low:
                nome_exibicao = nome_exibicao.replace("Floodlight", "Refletor").strip()
        elif domain == "switch":
            if "ar_condicionado_iluminacao" in eid_low:
                tipo = "luz_display"
                comodo = "Climatização"
                nome_exibicao = "LED/Display do Ar-Condicionado"
            elif "ar_condicionado_power" in eid_low:
                tipo = "climatizacao"
                comodo = "Climatização"
                nome_exibicao = "Ar-Condicionado (Energia)"
            elif any(k in combined_norm for k in ("luz", "lamp", "led", "pisca", "single_gang_switch", "interruptor")):
                tipo = "luz"
            else:
                return None
        elif domain == "climate":
            tipo = "climatizacao"
            comodo = "Climatização"
            nome_exibicao = fname or "Ar-Condicionado"
        elif domain == "cover":
            tipo = "portao"
            comodo = "Garagem"
            nome_exibicao = "Portão da Garagem"
        elif domain == "scene":
            tipo = "cena"
            comodo = "Cenas Rápidas"

        esta_ligado = state_val in ("on", "open", "opening", "cool", "heat", "auto", "fan_only", "dry")
        if not disponivel:
            valor_status = "Offline no Wi-Fi"
        elif domain == "climate":
            temp = attrs.get("temperature") or attrs.get("current_temperature") or ""
            valor_status = f"Ligado ({state_val.upper()} {temp}°C)".strip() if esta_ligado else "Desligado"
        elif domain == "cover":
            valor_status = "Aberto" if esta_ligado else "Fechado"
        elif domain == "scene":
            valor_status = "Cena pronta"
        else:
            valor_status = "Ligada" if esta_ligado else "Desligada"

        return {
            "id": eid,
            "entity_id": eid,
            "dominio": domain,
            "nome": nome_exibicao,
            "friendly_name_original": fname,
            "comodo": comodo,
            "tipo": tipo,
            "estado_bruto": state_val,
            "esta_ligado": esta_ligado,
            "disponivel": disponivel,
            "valor_status": valor_status,
        }

    def list_smart_devices(self, familia_id: str) -> List[Dict[str, Any]]:
        states = self._request(familia_id, "/api/states", method="GET")
        if not isinstance(states, list):
            return []

        devices: List[Dict[str, Any]] = []
        for s in states:
            if not isinstance(s, dict):
                continue
            item = self._classify_entity(s)
            if item:
                devices.append(item)

        ordem_tipo = {"luz": 0, "climatizacao": 1, "portao": 2, "luz_display": 3, "cena": 4}
        devices.sort(
            key=lambda d: (
                ordem_tipo.get(d["tipo"], 9),
                0 if d["disponivel"] else 1,
                0 if d["esta_ligado"] else 1,
                d["nome"],
            )
        )
        return devices

    def format_devices_for_prompt(self, familia_id: str) -> str:
        devs = self.list_smart_devices(familia_id)
        if not devs:
            return ""
        linhas = ["Dispositivos reais da Casa Inteligente (Home Assistant ao vivo):"]
        for d in devs:
            linhas.append(
                f"- {d['nome']} [{d['entity_id']}] ({d['comodo']}, tipo={d['tipo']}): {d['valor_status']}"
            )
        return "\n".join(linhas)

    def _match_targets(
        self, devices: List[Dict[str, Any]], alvo: str, acao: str
    ) -> List[Dict[str, Any]]:
        alvo_n = _norm(alvo or "")
        luzes = [d for d in devices if d["tipo"] == "luz"]
        luzes_disp = [d for d in luzes if d["disponivel"]]

        # 1. Entity ID exato
        exatos = [d for d in devices if d["entity_id"].lower() == alvo.strip().lower()]
        if exatos:
            return exatos

        # 2. Todas as luzes / luzes acesas
        if alvo_n in ("todas_luzes", "todas as luzes", "tudo", "casa toda", "todas"):
            if acao == "turn_off":
                ligadas = [d for d in luzes_disp if d["esta_ligado"]]
                return ligadas or luzes_disp
            return [d for d in luzes_disp if "refletor" not in _norm(d["nome"])] or luzes_disp

        if alvo_n in ("luz", "a luz", "luzes", "lampada", "luzes_ligadas", ""):
            if acao in ("turn_off", "toggle"):
                ligadas = [d for d in luzes_disp if d["esta_ligado"]]
                if ligadas:
                    return ligadas

        # 3. Busca por palavras-chave inteiras no nome, cômodo ou entity_id
        stop_words = {
            "a", "o", "as", "os", "da", "do", "de", "na", "no", "em", "um", "uma",
            "luz", "luzes", "lampada", "lampadas", "interruptor", "por", "favor", "pra", "mim",
            "ev", "eve", "evi", "eva", "oi", "ei", "ok", "ola", "muse", "casa", "agora", "ja",
            "desliga", "desligar", "desligue", "apaga", "apagar", "apague",
            "liga", "ligar", "ligue", "acende", "acender", "acenda",
        }
        tokens = [t for t in re.split(r"[^a-z0-9]+", alvo_n) if len(t) >= 3 and t not in stop_words]

        if tokens:
            pediu_refletor = any(t in ("refletor", "camera", "floodlight") for t in tokens)
            scored: List[Tuple[int, Dict[str, Any]]] = []
            for d in devices:
                nome_tokens = set(re.split(r"[^a-z0-9]+", _norm(d["nome"])))
                comodo_tokens = set(re.split(r"[^a-z0-9]+", _norm(d["comodo"])))
                all_tokens = nome_tokens | comodo_tokens | set(
                    re.split(r"[^a-z0-9]+", _norm(f"{d['entity_id']} {d['friendly_name_original']}"))
                )
                score = 0
                for tok in tokens:
                    if tok in nome_tokens:
                        score += 4
                    elif tok in comodo_tokens:
                        score += 3
                    elif tok in all_tokens:
                        score += 2
                    elif len(tok) >= 4 and any(w.startswith(tok) for w in all_tokens):
                        score += 1
                if score > 0:
                    eh_refletor = "refletor" in nome_tokens or "floodlight" in all_tokens
                    if eh_refletor and not pediu_refletor:
                        score -= 2
                    if d["tipo"] == "luz" and ("luz" in alvo_n or "lampada" in alvo_n):
                        score += 2
                    if score > 0:
                        scored.append((score, d))
            if scored:
                scored.sort(key=lambda x: (x[0], 1 if x[1]["disponivel"] else 0), reverse=True)
                return [scored[0][1]]

        # 4. Fallback inteligente quando o usuário diz apenas "Ev, desliga a luz" sem cômodo
        if acao in ("turn_off", "toggle"):
            ligadas = [d for d in luzes_disp if d["esta_ligado"]]
            if ligadas:
                return ligadas

        return []

    def execute_home_action(
        self,
        familia_id: str,
        acao: str,
        alvo: str,
        temperatura: Optional[float] = None,
    ) -> Dict[str, Any]:
        if not self.is_configured(familia_id):
            return {
                "sucesso": False,
                "mensagem": "O Home Assistant ainda não está conectado para esta família.",
                "dispositivos": [],
            }

        devices = self.list_smart_devices(familia_id)
        if not devices:
            return {
                "sucesso": False,
                "mensagem": "Não consegui alcançar o Home Assistant da casa neste momento.",
                "dispositivos": [],
            }

        acao_norm = (acao or "toggle").strip().lower()
        if acao_norm in ("desligar", "off", "apagar", "turn_off"):
            acao_norm = "turn_off"
        elif acao_norm in ("ligar", "on", "acender", "turn_on"):
            acao_norm = "turn_on"
        elif acao_norm in ("alternar", "toggle"):
            acao_norm = "toggle"
        elif acao_norm in ("abrir", "open", "open_cover"):
            acao_norm = "open_cover"
        elif acao_norm in ("fechar", "close", "close_cover"):
            acao_norm = "close_cover"

        targets = self._match_targets(devices, alvo, acao_norm)
        if not targets:
            luzes_ligadas = [d["nome"] for d in devices if d["tipo"] == "luz" and d["esta_ligado"]]
            if acao_norm == "turn_off" and not luzes_ligadas:
                return {
                    "sucesso": True,
                    "mensagem": "Verifiquei no Home Assistant e todas as luzes disponíveis da casa já estão desligadas!",
                    "dispositivos": [],
                }
            nomes_disp = ", ".join(d["nome"] for d in devices if d["tipo"] in ("luz", "climatizacao") and d["disponivel"])
            return {
                "sucesso": False,
                "mensagem": f"Não encontrei '{alvo}'. Dispositivos online agora: {nomes_disp or 'nenhum online'}.",
                "dispositivos": [],
            }

        indisponiveis = [t for t in targets if not t["disponivel"]]
        ativos = [t for t in targets if t["disponivel"]]
        if not ativos and indisponiveis:
            nomes_off = ", ".join(t["nome"] for t in indisponiveis)
            return {
                "sucesso": False,
                "mensagem": f"{nomes_off} está offline/sem conexão Wi-Fi no Home Assistant neste momento.",
                "dispositivos": [t["entity_id"] for t in indisponiveis],
            }

        acionados: List[str] = []
        ids_acionados: List[str] = []
        for t in ativos:
            eid = t["entity_id"]
            dom = t["dominio"]

            if dom == "cover":
                srv = "open_cover" if acao_norm in ("turn_on", "open_cover") else "close_cover"
                res = self._request(familia_id, f"/api/services/cover/{srv}", method="POST", payload={"entity_id": eid})
            elif dom == "scene":
                res = self._request(familia_id, "/api/services/scene/turn_on", method="POST", payload={"entity_id": eid})
            elif dom == "climate":
                if temperatura is not None:
                    self._request(
                        familia_id,
                        "/api/services/climate/turn_on",
                        method="POST",
                        payload={"entity_id": eid},
                    )
                    res = self._request(
                        familia_id,
                        "/api/services/climate/set_temperature",
                        method="POST",
                        payload={"entity_id": eid, "temperature": float(temperatura)},
                    )
                else:
                    srv = "turn_off" if acao_norm == "turn_off" else "turn_on"
                    res = self._request(
                        familia_id,
                        f"/api/services/climate/{srv}",
                        method="POST",
                        payload={"entity_id": eid},
                    )
            else:
                srv = acao_norm if acao_norm in ("turn_on", "turn_off", "toggle") else "toggle"
                res = self._request(
                    familia_id,
                    f"/api/services/homeassistant/{srv}",
                    method="POST",
                    payload={"entity_id": eid},
                )

            if res is not None:
                acionados.append(t["nome"])
                ids_acionados.append(eid)

        if not acionados:
            return {
                "sucesso": False,
                "mensagem": "Falha ao enviar comando para o Home Assistant.",
                "dispositivos": [],
            }

        verbo = (
            "Desliguei"
            if acao_norm == "turn_off"
            else ("Liguei" if acao_norm == "turn_on" else "Acionei")
        )
        lista_txt = ", ".join(acionados)
        return {
            "sucesso": True,
            "mensagem": f"{verbo}: {lista_txt}.",
            "dispositivos": ids_acionados,
            "nomes": acionados,
            "acao": acao_norm,
        }

    def detect_direct_intent(self, mensagem: str) -> Optional[Dict[str, Any]]:
        """Fallback determinístico caso o LLM não emita o bloco JSON controlar_casa."""
        m = _norm(mensagem)
        if not is_home_automation_query(m):
            return None

        # Ignora perguntas puramente financeiras ("conta de luz", "paguei a luz")
        if any(f in m for f in ("conta de luz", "fatura", "paguei", "gastei", "boleto", "valor da luz", "r$")):
            return None

        # Ignora perguntas de consulta de status ("quais luzes estão ligadas?", "a luz está ligada?", "status")
        if re.search(
            r"\b(quais|qual|quantas|como estao|como esta|status|me diga|sem alterar|estao ligadas|esta ligada|estao desligadas|estao acesas|esta acesa)\b",
            m,
        ):
            return None

        acao = None
        if re.search(r"\b(desliga|desligar|desligue|apaga|apagar|apague|fechar|fecha|feche)\b", m):
            acao = "turn_off"
        elif re.search(r"\b(liga|ligar|ligue|acende|acender|acenda)\b", m):
            acao = "turn_on"

        if not acao:
            return None

        # Não acionar portão sem confirmação explícita
        if "portao" in m and acao == "turn_on":
            return None

        if any(t in m for t in ("todas as luzes", "tudo", "casa toda")):
            alvo = "todas_luzes"
        elif "ar condicionado" in m or "ar-condicionado" in m:
            if "led" in m or "display" in m or "iluminacao" in m:
                alvo = "switch.ar_condicionado_iluminacao"
            else:
                alvo = "climate.ar_condicionado"
        else:
            alvo = mensagem

        m_temp = re.search(r"(\d{2})\s*graus", m)
        temp = float(m_temp.group(1)) if m_temp else None
        return {"acao": acao, "alvo": alvo, "temperatura": temp}


ha_client = HomeAssistantClient()
