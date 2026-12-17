import calendar
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx

from app.config import settings

_TZ_BELEM = ZoneInfo("America/Belem")
_SECURO_TX_RE = re.compile(r"\[SECURO_TX:([0-9a-fA-F-]{36})\]")
_LIMITE_FALSO_RE = re.compile(
    r"(atualizar alguns limites|aumento de limite|novo limite dispon[ií]vel)",
    re.IGNORECASE,
)
_ASSINATURA_RE = re.compile(
    r"(netflix|spotify|icloud|youtube|prime video|amazon prime|disney|hbo|chatgpt|openai|claude|google one|seguro\s+transacoes|cap\s+pic)",
    re.IGNORECASE,
)
_HTTP = httpx.Client(timeout=20.0)


def is_openfinance_sync_query(mensagem: str) -> bool:
    low = (mensagem or "").lower()
    termos = (
        "pluggy",
        "usesecuro",
        "use securo",
        "open finance",
        "openfinance",
        "sincronizar banco",
        "sincronize o banco",
        "sincroniza o banco",
        "sincronizar minhas contas",
        "sincroniza minhas contas",
        "sincronizar finanças",
        "sincroniza finanças",
        "atualizar extrato",
    )
    return any(t in low for t in termos)


def _mes_atual_belem() -> str:
    return datetime.now(_TZ_BELEM).strftime("%Y-%m")


def _hoje_belem() -> str:
    return datetime.now(_TZ_BELEM).strftime("%Y-%m-%d")


def _intervalo_mes(mes_ym: Optional[str]) -> Tuple[str, str, str]:
    ym = (mes_ym or "").strip()
    if not re.match(r"^\d{4}-\d{2}$", ym):
        ym = _mes_atual_belem()
    ano, mes = int(ym[:4]), int(ym[5:7])
    ultimo_dia = calendar.monthrange(ano, mes)[1]
    return ym, f"{ym}-01", f"{ym}-{ultimo_dia:02d}"


def _supa_headers(prefer: Optional[str] = None) -> Dict[str, str]:
    key = settings.SUPABASE_SERVICE_ROLE_KEY or settings.SUPABASE_ANON_KEY
    h = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Accept-Profile": "familialm",
        "Content-Profile": "familialm",
    }
    if prefer:
        h["Prefer"] = prefer
    return h


def _supa_url(path: str) -> str:
    return f"{settings.SUPABASE_URL.rstrip('/')}/rest/v1/{path.lstrip('/')}"


class OpenFinanceUseSecuroClient:
    def get_config(self, familia_id: str) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        cfg: Dict[str, Any] = {}
        chave_fam = f"usesecuro_openfinance:{fid}"
        try:
            r = _HTTP.get(
                _supa_url("configuracoes_casa"),
                params={
                    "select": "id,valor",
                    "id": f"in.({chave_fam},usesecuro_openfinance)",
                },
                headers=_supa_headers(),
                timeout=8.0,
            )
            if r.status_code == 200:
                rows = r.json() or []
                rows.sort(key=lambda x: 0 if x.get("id") == chave_fam else 1)
                if rows:
                    raw = rows[0].get("valor")
                    if isinstance(raw, str):
                        cfg = json.loads(raw)
                    elif isinstance(raw, dict):
                        cfg = dict(raw)
        except Exception:
            cfg = {}

        base_url = (
            cfg.get("base_url")
            or os.getenv("USESECURO_BASE_URL", "")
            or "https://bank.raevan.com.br"
        ).rstrip("/")
        pat_token = cfg.get("pat_token") or os.getenv("USESECURO_PAT_TOKEN", "")
        workspace_id = cfg.get("workspace_id") or os.getenv("USESECURO_WORKSPACE_ID", "")
        return {
            "enabled": bool(pat_token and workspace_id),
            "base_url": base_url,
            "workspace_id": workspace_id,
            "pat_token": pat_token,
            "last_sync_at": cfg.get("last_sync_at"),
        }

    def save_config(
        self,
        familia_id: str,
        base_url: str,
        workspace_id: str,
        pat_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        atual = self.get_config(fid)
        token_final = (pat_token or "").strip() or atual.get("pat_token", "")
        url_final = (base_url or "https://bank.raevan.com.br").strip().rstrip("/")
        ws_final = (workspace_id or "").strip() or atual.get("workspace_id", "")

        payload = {
            "enabled": bool(token_final and ws_final),
            "provider": "pluggy_usesecuro",
            "base_url": url_final,
            "workspace_id": ws_final,
            "pat_token": token_final,
            "last_sync_at": atual.get("last_sync_at"),
        }
        chave_id = (
            "usesecuro_openfinance"
            if fid == settings.DEFAULT_FAMILIA_ID
            else f"usesecuro_openfinance:{fid}"
        )
        _HTTP.post(
            _supa_url("configuracoes_casa"),
            headers=_supa_headers("resolution=merge-duplicates,return=minimal"),
            json={"id": chave_id, "familia_id": fid, "valor": payload},
            timeout=10.0,
        )
        return self.get_status(fid)

    def _update_last_sync_timestamp(self, familia_id: str, iso_ts: str) -> None:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        atual = self.get_config(fid)
        if not atual.get("pat_token"):
            return
        payload = {
            "enabled": True,
            "provider": "pluggy_usesecuro",
            "base_url": atual["base_url"],
            "workspace_id": atual["workspace_id"],
            "pat_token": atual["pat_token"],
            "last_sync_at": iso_ts,
        }
        chave_id = (
            "usesecuro_openfinance"
            if fid == settings.DEFAULT_FAMILIA_ID
            else f"usesecuro_openfinance:{fid}"
        )
        try:
            _HTTP.post(
                _supa_url("configuracoes_casa"),
                headers=_supa_headers("resolution=merge-duplicates,return=minimal"),
                json={"id": chave_id, "familia_id": fid, "valor": payload},
                timeout=8.0,
            )
        except Exception:
            pass

    def _headers(self, cfg: Dict[str, Any]) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {cfg['pat_token']}",
            "X-Workspace-Id": cfg["workspace_id"],
        }

    def _request(
        self,
        method: str,
        path: str,
        cfg: Dict[str, Any],
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        timeout: float = 20.0,
    ) -> httpx.Response:
        candidatos = [cfg["base_url"], "http://192.168.1.116:8030", "https://bank.raevan.com.br"]
        vistos = set()
        ultimo_erro: Optional[Exception] = None
        for base in candidatos:
            b = (base or "").rstrip("/")
            if not b or b in vistos:
                continue
            vistos.add(b)
            try:
                resp = _HTTP.request(
                    method,
                    f"{b}{path}",
                    headers=self._headers(cfg),
                    params=params,
                    json=json_body,
                    timeout=timeout,
                )
                if resp.status_code < 502:
                    return resp
            except Exception as exc:
                ultimo_erro = exc
                continue
        if ultimo_erro:
            raise ultimo_erro
        raise RuntimeError("Não foi possível alcançar o servidor UseSecuro / Pluggy.")

    def get_status(self, familia_id: str) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        cfg = self.get_config(fid)
        if not cfg["enabled"]:
            return {
                "configurado": False,
                "online": False,
                "public_url": cfg["base_url"],
                "workspace_id": cfg["workspace_id"],
                "last_sync_at": None,
                "conexoes_pluggy": [],
                "contas_caixa": [],
                "cartoes_credito": [],
                "emprestimos": [],
                "resumo_remoto": None,
            }

        try:
            r_conns = self._request("GET", "/api/connections", cfg, timeout=10.0)
            conexoes = r_conns.json() if r_conns.status_code == 200 else []
            r_accs = self._request("GET", "/api/accounts", cfg, timeout=10.0)
            accs_raw = r_accs.json() if r_accs.status_code == 200 else []
            if isinstance(accs_raw, dict):
                accs_raw = accs_raw.get("items") or accs_raw.get("accounts") or []
            r_sum = self._request("GET", "/api/dashboard/summary", cfg, timeout=10.0)
            resumo = r_sum.json() if r_sum.status_code == 200 else {}

            contas_caixa = []
            cartoes = []
            emprestimos = []
            for a in accs_raw:
                item = {
                    "id": a.get("id"),
                    "nome": a.get("name"),
                    "tipo": a.get("type"),
                    "saldo": float(a.get("balance") or 0.0),
                    "moeda": a.get("currency") or "BRL",
                    "conectado_pluggy": bool(a.get("connection_id")),
                }
                t = (a.get("type") or "").lower()
                if t == "credit_card":
                    cartoes.append(item)
                elif t == "loan":
                    emprestimos.append(item)
                else:
                    contas_caixa.append(item)

            return {
                "configurado": True,
                "online": r_conns.status_code == 200,
                "public_url": cfg["base_url"],
                "workspace_id": cfg["workspace_id"],
                "last_sync_at": cfg.get("last_sync_at"),
                "conexoes_pluggy": [
                    {
                        "id": c.get("id"),
                        "provider": c.get("provider") or "pluggy",
                        "instituicao": c.get("institution_name") or "Pluggy Open Finance",
                        "status": c.get("status") or "active",
                        "last_sync_at": c.get("last_sync_at"),
                    }
                    for c in (conexoes if isinstance(conexoes, list) else [])
                ],
                "contas_caixa": contas_caixa,
                "cartoes_credito": cartoes,
                "emprestimos": emprestimos,
                "resumo_remoto": {
                    "saldo_caixa": float(resumo.get("cash_balance_primary") or 0.0),
                    "entradas_mes": float(resumo.get("monthly_income_primary") or 0.0),
                    "despesas_pagas_mes": float(resumo.get("monthly_expenses_primary") or 0.0),
                    "despesas_projetadas_mes": float(resumo.get("projected_expenses_primary") or 0.0),
                    "patrimonio_ativos": float(resumo.get("assets_value_primary") or 0.0),
                    "data_referencia": resumo.get("balance_date"),
                },
            }
        except Exception as exc:
            return {
                "configurado": True,
                "online": False,
                "erro": str(exc),
                "public_url": cfg["base_url"],
                "workspace_id": cfg["workspace_id"],
                "last_sync_at": cfg.get("last_sync_at"),
                "conexoes_pluggy": [],
                "contas_caixa": [],
                "cartoes_credito": [],
                "emprestimos": [],
                "resumo_remoto": None,
            }

    def sync_to_familia_os(
        self,
        familia_id: str,
        mes: Optional[str] = None,
        trigger_pluggy: bool = False,
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        cfg = self.get_config(fid)
        if not cfg["enabled"]:
            return {
                "sucesso": False,
                "mensagem": "Integração Pluggy / UseSecuro ainda não configurada para esta família.",
            }

        mes_ym, inicio_mes, fim_mes = _intervalo_mes(mes)
        hoje_iso = _hoje_belem()

        pluggy_acionadas = 0
        try:
            r_conns = self._request("GET", "/api/connections", cfg, timeout=12.0)
            conns = r_conns.json() if r_conns.status_code == 200 else []
            if trigger_pluggy and isinstance(conns, list):
                for c in conns:
                    cid = c.get("id")
                    if cid and c.get("status") == "active":
                        try:
                            rs = self._request(
                                "POST",
                                f"/api/connections/{cid}/sync",
                                cfg,
                                timeout=25.0,
                            )
                            if rs.status_code < 400:
                                pluggy_acionadas += 1
                        except Exception:
                            continue
        except Exception:
            pass

        r_accs = self._request("GET", "/api/accounts", cfg, timeout=15.0)
        if r_accs.status_code != 200:
            return {
                "sucesso": False,
                "mensagem": f"Falha ao consultar contas no UseSecuro (HTTP {r_accs.status_code}).",
            }
        accs_raw = r_accs.json()
        if isinstance(accs_raw, dict):
            accs_raw = accs_raw.get("items") or accs_raw.get("accounts") or []

        mapa_nome_conta_securo: Dict[str, str] = {}
        contas_caixa_remotas: List[Dict[str, Any]] = []
        emprestimos_remotos: List[Dict[str, Any]] = []
        cartoes_remotos: List[Dict[str, Any]] = []

        contagem_nomes: Dict[str, int] = {}
        for a in accs_raw:
            nm = (a.get("name") or "Conta").strip()
            contagem_nomes[nm.lower()] = contagem_nomes.get(nm.lower(), 0) + 1

        indice_nomes: Dict[str, int] = {}
        for a in accs_raw:
            aid = str(a.get("id") or "")
            nm_orig = (a.get("name") or "Conta").strip()
            t_acc = (a.get("type") or "checking").lower()
            bal = float(a.get("balance") or 0.0)
            mapa_nome_conta_securo[aid] = nm_orig

            if t_acc == "loan":
                emprestimos_remotos.append({"nome": nm_orig, "saldo": bal})
            elif t_acc == "credit_card":
                cartoes_remotos.append({"id": aid, "nome": nm_orig, "fatura_atual": bal})
            else:
                if bal == 0.0 and contagem_nomes.get(nm_orig.lower(), 0) > 1:
                    continue
                idx = indice_nomes.get(nm_orig.lower(), 0) + 1
                indice_nomes[nm_orig.lower()] = idx
                nome_exibicao = (
                    f"{nm_orig} ({idx})"
                    if contagem_nomes.get(nm_orig.lower(), 0) > 1 and bal > 0
                    else nm_orig
                )
                if nome_exibicao.lower() == "itau":
                    nome_exibicao = "Itaú (Pluggy)"
                contas_caixa_remotas.append(
                    {
                        "securo_id": aid,
                        "nome": nome_exibicao,
                        "nome_orig": nm_orig,
                        "instituicao": (
                            "Pluggy Open Finance"
                            if a.get("connection_id")
                            else nm_orig.split("-")[0].strip()
                        ),
                        "saldo": bal,
                    }
                )

        r_tx = self._request(
            "GET",
            "/api/transactions",
            cfg,
            params={
                "from": inicio_mes,
                "to": fim_mes,
                "exclude_transfers": True,
                "exclude_ignored": True,
                "user_pnl_only": True,
                "limit": 500,
            },
            timeout=20.0,
        )
        if r_tx.status_code != 200:
            return {
                "sucesso": False,
                "mensagem": f"Falha ao consultar lançamentos de {mes_ym} no UseSecuro (HTTP {r_tx.status_code}).",
            }
        tx_payload = r_tx.json()
        tx_items = (
            tx_payload.get("items")
            if isinstance(tx_payload, dict)
            else (tx_payload if isinstance(tx_payload, list) else [])
        ) or []

        # 1. Sincronizar contas_bancarias via Supabase PostgREST
        contas_upserted = 0
        novas_tx = 0
        atualizadas_tx = 0
        falsos_removidos = 0
        mapa_securo_acc_para_local_id: Dict[str, str] = {}

        r_cb = _HTTP.get(
            _supa_url("contas_bancarias"),
            params={"select": "id,nome,instituicao,saldo_atual", "familia_id": f"eq.{fid}"},
            headers=_supa_headers(),
        )
        contas_existentes = r_cb.json() if r_cb.status_code == 200 else []
        nomes_emprestimos_cartoes = {e["nome"].lower() for e in emprestimos_remotos} | {
            c["nome"].lower() for c in cartoes_remotos
        }
        mapa_conta_local_por_nome: Dict[str, str] = {}
        for ce in contas_existentes:
            nm_low = (ce.get("nome") or "").strip().lower()
            inst_low = (ce.get("instituicao") or "").strip().lower()
            cid_loc = str(ce.get("id"))
            if nm_low in nomes_emprestimos_cartoes or (inst_low == "meupluggy" and nm_low == "gold"):
                _HTTP.patch(
                    _supa_url("transacoes_financeiras"),
                    params={"conta_id": f"eq.{cid_loc}"},
                    headers=_supa_headers("return=minimal"),
                    json={"conta_id": None},
                )
                _HTTP.delete(
                    _supa_url("contas_bancarias"),
                    params={"id": f"eq.{cid_loc}"},
                    headers=_supa_headers("return=minimal"),
                )
            else:
                mapa_conta_local_por_nome[nm_low] = cid_loc

        for cr in contas_caixa_remotas:
            chave_nm = cr["nome"].lower()
            chave_orig = cr["nome_orig"].lower()
            cid_existente = mapa_conta_local_por_nome.get(chave_nm) or mapa_conta_local_por_nome.get(
                chave_orig
            )
            if cid_existente:
                _HTTP.patch(
                    _supa_url("contas_bancarias"),
                    params={"id": f"eq.{cid_existente}"},
                    headers=_supa_headers("return=minimal"),
                    json={"saldo_atual": cr["saldo"], "instituicao": cr["instituicao"]},
                )
                mapa_securo_acc_para_local_id[cr["securo_id"]] = cid_existente
            else:
                r_ins_c = _HTTP.post(
                    _supa_url("contas_bancarias"),
                    headers=_supa_headers("return=representation"),
                    json={
                        "nome": cr["nome"],
                        "instituicao": cr["instituicao"],
                        "saldo_atual": cr["saldo"],
                        "cor": "#10b981",
                        "familia_id": fid,
                    },
                )
                if r_ins_c.status_code in (200, 201) and r_ins_c.json():
                    novo_cid = str(r_ins_c.json()[0]["id"])
                    mapa_conta_local_por_nome[chave_nm] = novo_cid
                    mapa_securo_acc_para_local_id[cr["securo_id"]] = novo_cid
            contas_upserted += 1

        # 2. Atualizar saldo devedor dos empréstimos em despesas_recorrentes
        r_dr = _HTTP.get(
            _supa_url("despesas_recorrentes"),
            params={"select": "id,nome", "familia_id": f"eq.{fid}"},
            headers=_supa_headers(),
        )
        if r_dr.status_code == 200:
            mapa_dr = {
                (d.get("nome") or "").strip().lower(): d.get("id")
                for d in (r_dr.json() or [])
            }
            for emp in emprestimos_remotos:
                dr_id = mapa_dr.get(emp["nome"].lower())
                if dr_id:
                    _HTTP.patch(
                        _supa_url("despesas_recorrentes"),
                        params={"id": f"eq.{dr_id}"},
                        headers=_supa_headers("return=minimal"),
                        json={"saldo_devedor_total": emp["saldo"]},
                    )

        # 3. Buscar transações locais do mês (usando and=(data_vencimento.gte...,data_vencimento.lte...) no PostgREST!)
        r_tl = _HTTP.get(
            _supa_url("transacoes_financeiras"),
            params={
                "select": "id,descricao,valor,tipo,data_vencimento,status,observacoes",
                "familia_id": f"eq.{fid}",
                "and": f"(data_vencimento.gte.{inicio_mes},data_vencimento.lte.{fim_mes})",
                "limit": "1000",
            },
            headers=_supa_headers(),
        )
        tx_locais = r_tl.json() if r_tl.status_code == 200 else []
        mapa_tx_por_securo_id: Dict[str, Dict[str, Any]] = {}

        for tl in tx_locais:
            desc_tl = str(tl.get("descricao") or "")
            if _LIMITE_FALSO_RE.search(desc_tl):
                _HTTP.delete(
                    _supa_url("transacoes_financeiras"),
                    params={"id": f"eq.{tl['id']}"},
                    headers=_supa_headers("return=minimal"),
                )
                falsos_removidos += 1
                continue

            obs_tl = str(tl.get("observacoes") or "")
            matches = _SECURO_TX_RE.findall(obs_tl)
            for m_uid in matches:
                mapa_tx_por_securo_id[m_uid.lower()] = tl

            if len(matches) > 1:
                _HTTP.patch(
                    _supa_url("transacoes_financeiras"),
                    params={"id": f"eq.{tl['id']}"},
                    headers=_supa_headers("return=minimal"),
                    json={
                        "observacoes": f"🏦 Open Finance (Pluggy / UseSecuro) [SECURO_TX:{matches[0]}]"
                    },
                )

        # 4. Upsert em lote / individual dos lançamentos do Pluggy / UseSecuro
        lote_novas: List[Dict[str, Any]] = []
        for t in tx_items:
            sec_id = str(t.get("id") or "").strip()
            if not sec_id:
                continue
            desc = (
                t.get("description") or t.get("original_description") or "Lançamento Bancário"
            ).strip()
            if _LIMITE_FALSO_RE.search(desc):
                continue

            valor = round(abs(float(t.get("amount") or 0.0)), 2)
            if valor <= 0:
                continue

            data_tx = str(t.get("date") or inicio_mes)[:10]
            eh_credito = (t.get("type") or "").lower() == "credit"
            if eh_credito:
                tipo_local = "receita"
            elif bool(t.get("recurring_transaction_id")) or _ASSINATURA_RE.search(desc):
                tipo_local = "assinatura"
            else:
                tipo_local = "despesa_variavel"

            status_sec = (t.get("status") or "posted").lower()
            eh_pago = (status_sec == "posted" and data_tx <= hoje_iso) or eh_credito
            status_local = "pago" if eh_pago else "pendente"
            data_pag_local = data_tx if eh_pago else None

            acc_sec_id = str(t.get("account_id") or "")
            nome_conta_sec = mapa_nome_conta_securo.get(acc_sec_id, "Open Finance")
            conta_local_id = mapa_securo_acc_para_local_id.get(acc_sec_id)
            obs_limpa = f"🏦 Pluggy • {nome_conta_sec} [SECURO_TX:{sec_id}]"

            existente = mapa_tx_por_securo_id.get(sec_id.lower())
            if existente:
                precisa_patch = (
                    round(float(existente.get("valor") or 0), 2) != valor
                    or existente.get("status") != status_local
                    or existente.get("observacoes") != obs_limpa
                )
                if precisa_patch:
                    _HTTP.patch(
                        _supa_url("transacoes_financeiras"),
                        params={"id": f"eq.{existente['id']}"},
                        headers=_supa_headers("return=minimal"),
                        json={
                            "descricao": desc[:180],
                            "valor": valor,
                            "tipo": tipo_local,
                            "data_vencimento": data_tx,
                            "data_pagamento": data_pag_local,
                            "status": status_local,
                            "observacoes": obs_limpa,
                        },
                    )
                atualizadas_tx += 1
            else:
                lote_novas.append(
                    {
                        "familia_id": fid,
                        "tipo": tipo_local,
                        "descricao": desc[:180],
                        "valor": valor,
                        "data_vencimento": data_tx,
                        "data_pagamento": data_pag_local,
                        "status": status_local,
                        "conta_id": conta_local_id,
                        "observacoes": obs_limpa,
                    }
                )

        if lote_novas:
            r_batch = _HTTP.post(
                _supa_url("transacoes_financeiras"),
                headers=_supa_headers("return=minimal"),
                json=lote_novas,
                timeout=20.0,
            )
            if r_batch.status_code in (200, 201, 204):
                novas_tx = len(lote_novas)

        # 5. Calcular resumo consolidado pós-sync
        r_pos = _HTTP.get(
            _supa_url("transacoes_financeiras"),
            params={
                "select": "tipo,valor,status,descricao",
                "familia_id": f"eq.{fid}",
                "and": f"(data_vencimento.gte.{inicio_mes},data_vencimento.lte.{fim_mes})",
                "limit": "1000",
            },
            headers=_supa_headers(),
        )
        pos_rows = r_pos.json() if r_pos.status_code == 200 else []
        rec = round(
            sum(float(x.get("valor") or 0) for x in pos_rows if x.get("tipo") == "receita"),
            2,
        )
        pag = round(
            sum(
                float(x.get("valor") or 0)
                for x in pos_rows
                if x.get("tipo") != "receita" and x.get("status") == "pago"
            ),
            2,
        )
        pen = round(
            sum(
                float(x.get("valor") or 0)
                for x in pos_rows
                if x.get("tipo") != "receita" and x.get("status") != "pago"
            ),
            2,
        )

        agora_iso = datetime.now(_TZ_BELEM).isoformat()
        self._update_last_sync_timestamp(fid, agora_iso)

        return {
            "sucesso": True,
            "mes": mes_ym,
            "synced_at": agora_iso,
            "conexoes_pluggy_acionadas": pluggy_acionadas,
            "contas_sincronizadas": contas_upserted,
            "novas_transacoes": novas_tx,
            "transacoes_atualizadas": atualizadas_tx,
            "falsos_positivos_removidos": falsos_removidos,
            "cartoes_credito": cartoes_remotos,
            "resumo_mes": {
                "receitas": rec,
                "despesas_pagas": pag,
                "despesas_pendentes": pen,
                "saldo_mes": round(rec - pag - pen, 2),
            },
            "mensagem": (
                f"Sincronização Pluggy / UseSecuro concluída ({mes_ym}): "
                f"{novas_tx} novos lançamentos, {atualizadas_tx} conciliados e {contas_upserted} contas atualizadas."
            ),
        }


openfinance_client = OpenFinanceUseSecuroClient()
