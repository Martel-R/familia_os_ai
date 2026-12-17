import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

import httpx

from app.config import settings

_TERMOS_EMAIL = (
    "e-mail",
    "email",
    "emails",
    "e-mails",
    "gmail",
    "caixa de entrada",
    "inbox",
    "não lido",
    "nao lido",
    "não lidos",
    "nao lidos",
    "remetente",
    "correio",
    "mandar email",
    "manda um email",
    "mandar e-mail",
    "manda um e-mail",
    "enviar email",
    "enviar e-mail",
    "envia um email",
    "envia um e-mail",
    "responder email",
    "responder e-mail",
)

_TERMOS_AGENDA = (
    "agenda",
    "calendario",
    "calendário",
    "compromisso",
    "compromissos",
    "reunião",
    "reuniao",
    "reuniões",
    "reunioes",
    "evento",
    "eventos",
    "google calendar",
    "marcar na agenda",
    "agendar",
)


def is_email_query(mensagem: str) -> bool:
    if not mensagem:
        return False
    low = mensagem.lower()
    return any(t in low for t in _TERMOS_EMAIL)


def is_calendar_query(mensagem: str) -> bool:
    if not mensagem:
        return False
    low = mensagem.lower()
    return any(t in low for t in _TERMOS_AGENDA)


def _internal_service_token() -> str:
    seed = settings.SUPABASE_SERVICE_ROLE_KEY or ""
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _supabase_headers() -> Dict[str, str]:
    return {
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "Accept-Profile": "familialm",
        "Content-Profile": "familialm",
        "Content-Type": "application/json",
    }


def _parse_iso_dt(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    try:
        cleaned = val.replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _extract_plain_body_from_gmail_payload(payload: Dict[str, Any], max_chars: int = 420) -> str:
    if not payload:
        return ""

    def _decode_b64url(data_str: str) -> str:
        if not data_str:
            return ""
        pad = "=" * (-len(data_str) % 4)
        try:
            raw = base64.urlsafe_b64decode(data_str + pad)
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return ""

    mime = payload.get("mimeType", "")
    body_data = (payload.get("body") or {}).get("data", "")
    if mime == "text/plain" and body_data:
        txt = _decode_b64url(body_data)
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt[:max_chars]

    for part in payload.get("parts") or []:
        sub = _extract_plain_body_from_gmail_payload(part, max_chars=max_chars)
        if sub:
            return sub

    if body_data:
        txt = _decode_b64url(body_data)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        return txt[:max_chars]

    return ""


class GoogleWorkspaceClient:
    """
    Cliente unificado e soberano de Google Workspace (Gmail + Google Calendar) para a Ev,
    integrado à tabela multi-conta `familialm.integracoes_google` com renovação automática OAuth2.
    """

    def list_db_integrations(self, familia_id: str) -> List[Dict[str, Any]]:
        if not settings.SUPABASE_URL or not settings.SUPABASE_SERVICE_ROLE_KEY:
            return []
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        try:
            resp = httpx.get(
                f"{settings.SUPABASE_URL}/rest/v1/integracoes_google",
                params={
                    "select": "*",
                    "ativo": "eq.true",
                    "order": "atualizado_em.desc",
                },
                headers=_supabase_headers(),
                timeout=8.0,
            )
            if resp.status_code != 200:
                return []
            rows = resp.json() or []
            filtradas = [
                r
                for r in rows
                if not r.get("familia_id")
                or r.get("familia_id") == fid
                or fid == settings.DEFAULT_FAMILIA_ID
            ]
            return filtradas
        except Exception:
            return []

    def _update_db_token(
        self, row_id: str, access_token: str, expires_in: int = 3500
    ) -> None:
        if not row_id:
            return
        novo_exp = (
            datetime.now(timezone.utc) + timedelta(seconds=max(300, expires_in))
        ).isoformat()
        try:
            httpx.patch(
                f"{settings.SUPABASE_URL}/rest/v1/integracoes_google",
                params={"id": f"eq.{row_id}"},
                headers=_supabase_headers(),
                json={
                    "access_token": access_token,
                    "token_expires_at": novo_exp,
                    "atualizado_em": datetime.now(timezone.utc).isoformat(),
                },
                timeout=6.0,
            )
        except Exception:
            pass

    def _trigger_portal_refresh(self, familia_id: str) -> Optional[Dict[str, Dict[str, Any]]]:
        """
        Pede ao Portal Web (que detém GOOGLE_CLIENT_ID e GOOGLE_CLIENT_SECRET em runtime)
        para renovar os access_tokens no banco familialm.integracoes_google.
        """
        portal = (settings.WEB_PORTAL_URL or "https://familia.martel.page").rstrip("/")
        try:
            resp = httpx.post(
                f"{portal}/api/google-calendar/refresh",
                headers={"x-familia-internal-token": _internal_service_token()},
                json={"familiaId": familia_id},
                timeout=10.0,
            )
            if resp.status_code == 200:
                data = resp.json() or {}
                by_email: Dict[str, Dict[str, Any]] = {}
                for acc in data.get("accounts") or []:
                    em = (acc.get("email") or "").lower()
                    if em:
                        by_email[em] = acc
                return by_email
        except Exception:
            pass

        # Fallback: GET /api/google-calendar/status também renova tokens no banco
        try:
            httpx.get(
                f"{portal}/api/google-calendar/status",
                params={"familiaId": familia_id},
                timeout=10.0,
            )
        except Exception:
            pass
        return None

    def get_accounts_with_tokens(self, familia_id: str) -> List[Dict[str, Any]]:
        rows = self.list_db_integrations(familia_id)
        if not rows:
            return []

        now = datetime.now(timezone.utc)
        needs_portal_refresh = False
        for r in rows:
            exp = _parse_iso_dt(r.get("token_expires_at"))
            if not exp or (exp - now).total_seconds() < 180:
                if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
                    needs_portal_refresh = True
                    break

        portal_map: Optional[Dict[str, Dict[str, Any]]] = None
        if needs_portal_refresh:
            portal_map = self._trigger_portal_refresh(familia_id)
            rows = self.list_db_integrations(familia_id) or rows

        accounts: List[Dict[str, Any]] = []
        for r in rows:
            email_addr = (r.get("email") or "").strip()
            at = (r.get("access_token") or "").strip()
            rt = (r.get("refresh_token") or "").strip()
            exp = _parse_iso_dt(r.get("token_expires_at"))
            valid = False
            scopes = ""
            error_msg = ""

            # 1. Se portal_map já renovou e validou agora mesmo:
            p_acc = (portal_map or {}).get(email_addr.lower())
            if p_acc and p_acc.get("valid") and p_acc.get("accessToken"):
                at = p_acc["accessToken"]
                scopes = p_acc.get("scopes") or ""
                valid = True

            # 2. Se GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET disponíveis localmente e token perto de vencer:
            if (
                not valid
                and rt
                and settings.GOOGLE_CLIENT_ID
                and settings.GOOGLE_CLIENT_SECRET
                and (not exp or (exp - now).total_seconds() < 180)
            ):
                try:
                    tr = httpx.post(
                        "https://oauth2.googleapis.com/token",
                        data={
                            "client_id": settings.GOOGLE_CLIENT_ID,
                            "client_secret": settings.GOOGLE_CLIENT_SECRET,
                            "refresh_token": rt,
                            "grant_type": "refresh_token",
                        },
                        timeout=8.0,
                    )
                    if tr.status_code == 200:
                        td = tr.json()
                        at = td["access_token"]
                        scopes = td.get("scope") or ""
                        valid = True
                        self._update_db_token(r.get("id", ""), at, int(td.get("expires_in", 3500)))
                    else:
                        error_msg = "Autorização expirada ou revogada no Google"
                except Exception as exc:
                    error_msg = str(exc)

            # 3. Inspecionar access_token atual via tokeninfo se ainda não validado
            if not valid and at:
                try:
                    ti = httpx.get(
                        "https://oauth2.googleapis.com/tokeninfo",
                        params={"access_token": at},
                        timeout=6.0,
                    )
                    if ti.status_code == 200:
                        tid = ti.json()
                        scopes = tid.get("scope") or ""
                        valid = True
                    else:
                        error_msg = error_msg or "Token expirado — requer reconexão"
                except Exception as exc:
                    error_msg = error_msg or str(exc)

            has_gmail = ("gmail" in scopes) or ("mail.google.com" in scopes)
            has_calendar = "calendar" in scopes
            accounts.append(
                {
                    "id": r.get("id"),
                    "email": email_addr,
                    "access_token": at if valid else "",
                    "valid": valid,
                    "scopes": scopes,
                    "has_gmail": valid and has_gmail,
                    "has_calendar": valid and has_calendar,
                    "error": "" if valid else (error_msg or "Requer reconexão OAuth"),
                }
            )
        return accounts

    def get_public_status(self, familia_id: str) -> Dict[str, Any]:
        accs = self.get_accounts_with_tokens(familia_id)
        public_accs = []
        for a in accs:
            needs_reconnect = (not a["valid"]) or (not a["has_gmail"]) or (not a["has_calendar"])
            if not a["valid"]:
                reason = "Autorização expirada no Google — toque em Reconectar"
            elif not a["has_gmail"] and not a["has_calendar"]:
                reason = "Faltam permissões de Gmail e Google Agenda"
            elif not a["has_gmail"]:
                reason = "Agenda ativa, mas falta liberar permissão de E-mail (Gmail)"
            elif not a["has_calendar"]:
                reason = "Gmail ativo, mas falta liberar permissão de Google Agenda"
            else:
                reason = "Gmail e Google Agenda 100% ativos"
            public_accs.append(
                {
                    "email": a["email"],
                    "valid": a["valid"],
                    "hasGmail": a["has_gmail"],
                    "hasCalendar": a["has_calendar"],
                    "needsReconnect": needs_reconnect,
                    "reason": reason,
                }
            )
        return {
            "connected": any(a["valid"] for a in accs),
            "hasAnyGmail": any(a["has_gmail"] for a in accs),
            "hasAnyCalendar": any(a["has_calendar"] for a in accs),
            "accounts": public_accs,
        }

    def _build_gmail_search_query(self, mensagem: str) -> str:
        low = (mensagem or "").lower()
        if "não lido" in low or "nao lido" in low or "novos" in low or "novo" in low:
            return "in:inbox is:unread"
        m_de = re.search(r"(?:de|do|da|sobre)\s+([a-zA-Z0-9À-ÿ@._-]{3,40})", mensagem)
        if m_de:
            termo = m_de.group(1).strip()
            if termo.lower() not in ("hoje", "ontem", "mim", "meu", "meus", "minha", "caixa", "entrada", "email", "e-mail"):
                return f"in:inbox {termo}"
        return "in:inbox"

    def fetch_emails_for_prompt(
        self, familia_id: str, mensagem: str = "", max_per_account: int = 6
    ) -> str:
        accs = self.get_accounts_with_tokens(familia_id)
        if not accs:
            return (
                "STATUS E-MAIL DA FAMÍLIA: Nenhuma conta Google vinculada ainda. "
                "Oriente o usuário a abrir 'Vínculos de Contas' e tocar em 'Conectar com Google'."
            )

        blocos: List[str] = ["=== CAIXAS DE E-MAIL (GMAIL) CONECTADAS À EV ==="]
        q = self._build_gmail_search_query(mensagem)

        for a in accs:
            em = a["email"]
            if not a["valid"]:
                blocos.append(
                    f"- Conta {em}: ⚠️ Autorização expirada no Google (peça ao usuário tocar em 'Reconectar' na tela Vínculos de Contas se quiser ler esta caixa)."
                )
                continue
            if not a["has_gmail"]:
                blocos.append(
                    f"- Conta {em}: ⚠️ Conectada apenas para Agenda (falta permissão de Gmail — peça para tocar em 'Reconectar' em Vínculos de Contas)."
                )
                continue

            headers = {"Authorization": f"Bearer {a['access_token']}"}
            try:
                # 1. Contagem rápida da INBOX (mensagens não lidas)
                lbl = httpx.get(
                    "https://gmail.googleapis.com/gmail/v1/users/me/labels/INBOX",
                    headers=headers,
                    timeout=6.0,
                )
                unread_total = (
                    lbl.json().get("messagesUnread", 0) if lbl.status_code == 200 else "?"
                )

                # 2. Listar mensagens
                lr = httpx.get(
                    "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                    params={"q": q, "maxResults": max_per_account},
                    headers=headers,
                    timeout=8.0,
                )
                msgs = (lr.json().get("messages") or []) if lr.status_code == 200 else []
                if not msgs and q != "in:inbox":
                    lr2 = httpx.get(
                        "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                        params={"q": "in:inbox", "maxResults": max_per_account},
                        headers=headers,
                        timeout=8.0,
                    )
                    msgs = (lr2.json().get("messages") or []) if lr2.status_code == 200 else []

                blocos.append(
                    f"\n📧 Conta ativa: {em} (Não lidos na Caixa de Entrada: {unread_total})"
                )
                if not msgs:
                    blocos.append("  (Nenhum e-mail encontrado para este filtro.)")
                    continue

                for idx, m_ref in enumerate(msgs[:max_per_account], 1):
                    mid = m_ref.get("id")
                    if not mid:
                        continue
                    mr = httpx.get(
                        f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                        params={"format": "full"},
                        headers=headers,
                        timeout=7.0,
                    )
                    if mr.status_code != 200:
                        continue
                    md = mr.json()
                    payload = md.get("payload") or {}
                    hdrs = {
                        (h.get("name") or "").lower(): (h.get("value") or "")
                        for h in (payload.get("headers") or [])
                    }
                    subj = hdrs.get("subject") or "(Sem assunto)"
                    sender = hdrs.get("from") or "Desconhecido"
                    dt_str = hdrs.get("date") or ""
                    unread_flag = " [NÃO LIDO]" if "UNREAD" in (md.get("labelIds") or []) else ""
                    snippet = (md.get("snippet") or "").strip()
                    corpo_curto = _extract_plain_body_from_gmail_payload(payload, max_chars=320)
                    resumo_msg = corpo_curto or snippet
                    blocos.append(
                        f"  {idx}.{unread_flag} De: {sender} | Assunto: {subj} | Data: {dt_str}\n"
                        f"     Resumo: {resumo_msg}"
                    )
            except Exception as exc:
                blocos.append(f"- Conta {em}: erro temporário ao consultar Gmail ({exc}).")

        return "\n".join(blocos)

    def send_email(
        self,
        familia_id: str,
        destinatario: str,
        assunto: str,
        corpo: str,
        conta_origem: Optional[str] = None,
        cc: Optional[str] = None,
    ) -> Dict[str, Any]:
        destinatario = (destinatario or "").strip()
        if not destinatario or "@" not in destinatario:
            return {"sucesso": False, "mensagem": "Informe um e-mail de destinatário válido."}

        accs = [a for a in self.get_accounts_with_tokens(familia_id) if a["has_gmail"]]
        if not accs:
            return {
                "sucesso": False,
                "mensagem": "Nenhuma conta Google com permissão de envio de Gmail está ativa. Reconecte sua conta em Vínculos de Contas.",
            }

        escolhida = accs[0]
        if conta_origem:
            for a in accs:
                if a["email"].lower() == conta_origem.strip().lower():
                    escolhida = a
                    break

        msg = EmailMessage()
        msg["To"] = destinatario
        msg["From"] = escolhida["email"]
        msg["Subject"] = assunto or "Mensagem enviada pela Ev"
        if cc:
            msg["Cc"] = cc
        msg.set_content(corpo or "")

        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        try:
            resp = httpx.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={
                    "Authorization": f"Bearer {escolhida['access_token']}",
                    "Content-Type": "application/json",
                },
                json={"raw": raw_b64},
                timeout=12.0,
            )
            if resp.status_code in (200, 201):
                return {
                    "sucesso": True,
                    "conta": escolhida["email"],
                    "mensagem": f"E-mail enviado com sucesso para {destinatario} pela conta {escolhida['email']}!",
                }
            return {
                "sucesso": False,
                "mensagem": f"O Gmail recusou o envio (HTTP {resp.status_code}). Verifique a permissão de envio em Vínculos de Contas.",
            }
        except Exception as exc:
            return {"sucesso": False, "mensagem": f"Falha ao enviar e-mail: {exc}"}

    def fetch_calendar_for_prompt(self, familia_id: str, days_ahead: int = 7) -> str:
        accs = self.get_accounts_with_tokens(familia_id)
        cal_accs = [a for a in accs if a["has_calendar"]]
        if not cal_accs:
            if any(a["valid"] and not a["has_calendar"] for a in accs):
                return (
                    "GOOGLE AGENDA: A conta Google está conectada apenas com Gmail; "
                    "peça ao usuário tocar em 'Reconectar' em Vínculos de Contas para liberar também a Google Agenda."
                )
            return ""

        now = datetime.now(timezone.utc)
        time_min = now.isoformat()
        time_max = (now + timedelta(days=days_ahead)).isoformat()
        linhas: List[str] = [f"=== COMPROMISSOS REAIS DO GOOGLE CALENDAR (PRÓXIMOS {days_ahead} DIAS) ==="]

        for a in cal_accs:
            try:
                r = httpx.get(
                    "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                    params={
                        "timeMin": time_min,
                        "timeMax": time_max,
                        "singleEvents": "true",
                        "orderBy": "startTime",
                        "maxResults": 12,
                    },
                    headers={"Authorization": f"Bearer {a['access_token']}"},
                    timeout=8.0,
                )
                if r.status_code != 200:
                    continue
                items = r.json().get("items") or []
                linhas.append(f"📅 Agenda Google ({a['email']}):")
                if not items:
                    linhas.append("  (Nenhum compromisso agendado nos próximos dias.)")
                for ev in items:
                    titulo = ev.get("summary") or "(Sem título)"
                    inicio = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
                    local = ev.get("location") or ""
                    loc_txt = f" | Local: {local}" if local else ""
                    linhas.append(f"  - {inicio}: {titulo}{loc_txt}")
            except Exception:
                continue
        return "\n".join(linhas)


google_workspace_client = GoogleWorkspaceClient()
