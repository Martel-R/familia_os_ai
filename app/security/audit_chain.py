import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

GENESIS_HASH = "GENESIS_00000000000000000000000000000000000000000000000000000000"

_DEFAULT_MEMORY_AUDIT: Dict[str, List[Dict[str, Any]]] = {}


def compute_audit_hash(
    hash_anterior: str,
    familia_id: str,
    escopo: str,
    evento: str,
    ator: str,
    resumo: str,
) -> str:
    payload = f"{hash_anterior}|{familia_id}|{escopo}|{evento}|{ator}|{resumo}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _resolve_memory_bucket(conn: Any, familia_id: str) -> Optional[List[Dict[str, Any]]]:
    if conn is None:
        return _DEFAULT_MEMORY_AUDIT.setdefault(str(familia_id), [])
    if isinstance(conn, list):
        return conn
    if isinstance(conn, dict):
        if "auditoria" in conn and isinstance(conn["auditoria"], dict):
            return conn["auditoria"].setdefault(str(familia_id), [])
        return conn.setdefault(str(familia_id), [])
    return None


def registrar_evento_auditoria(
    conn: Any,
    familia_id: str,
    evento: str,
    resumo: str,
    ator: str = "muse_agent",
    escopo: str = "familia",
    usuario_id: Optional[str] = None,
) -> str:
    fid = str(familia_id)
    escopo_val = escopo or "familia"
    ator_val = ator or "muse_agent"
    evento_val = evento or "EVENTO_SEGURANCA"
    resumo_val = resumo or ""

    bucket = _resolve_memory_bucket(conn, fid)
    if bucket is not None:
        registros_familia = [r for r in bucket if str(r.get("familia_id")) == fid]
        hash_anterior = registros_familia[-1]["hash_atual"] if registros_familia else GENESIS_HASH
        hash_atual = compute_audit_hash(
            hash_anterior=hash_anterior,
            familia_id=fid,
            escopo=escopo_val,
            evento=evento_val,
            ator=ator_val,
            resumo=resumo_val,
        )
        sequencia = (registros_familia[-1]["sequencia"] + 1) if registros_familia else 1
        bucket.append(
            {
                "id": str(uuid.uuid4()),
                "sequencia": sequencia,
                "familia_id": fid,
                "usuario_id": usuario_id,
                "escopo": escopo_val,
                "evento": evento_val,
                "ator": ator_val,
                "resumo": resumo_val,
                "hash_anterior": hash_anterior,
                "hash_atual": hash_atual,
                "criado_em": datetime.now(timezone.utc).isoformat(),
            }
        )
        return hash_atual

    row = conn.execute(
        text(
            """
            SELECT hash_atual
            FROM familialm.muse_auditoria_seguranca
            WHERE familia_id = :fid
            ORDER BY sequencia DESC
            LIMIT 1
            """
        ),
        {"fid": fid},
    ).mappings().first()

    hash_anterior = row["hash_atual"] if row and row.get("hash_atual") else GENESIS_HASH
    hash_atual = compute_audit_hash(
        hash_anterior=hash_anterior,
        familia_id=fid,
        escopo=escopo_val,
        evento=evento_val,
        ator=ator_val,
        resumo=resumo_val,
    )

    conn.execute(
        text(
            """
            INSERT INTO familialm.muse_auditoria_seguranca (
                familia_id, usuario_id, escopo, evento, ator, resumo, hash_anterior, hash_atual
            )
            VALUES (
                :fid, :uid, :escopo, :evento, :ator, :resumo, :hash_anterior, :hash_atual
            )
            """
        ),
        {
            "fid": fid,
            "uid": usuario_id if usuario_id else None,
            "escopo": escopo_val,
            "evento": evento_val,
            "ator": ator_val,
            "resumo": resumo_val,
            "hash_anterior": hash_anterior,
            "hash_atual": hash_atual,
        },
    )
    return hash_atual


def verificar_integridade_auditoria(conn: Any, familia_id: str) -> Dict[str, Any]:
    fid = str(familia_id)
    bucket = _resolve_memory_bucket(conn, fid)

    if bucket is not None:
        registros = sorted(
            [r for r in bucket if str(r.get("familia_id")) == fid],
            key=lambda x: x.get("sequencia", 0),
        )
    else:
        rows = conn.execute(
            text(
                """
                SELECT id, sequencia, familia_id, usuario_id, escopo, evento, ator,
                       resumo, hash_anterior, hash_atual, criado_em
                FROM familialm.muse_auditoria_seguranca
                WHERE familia_id = :fid
                ORDER BY sequencia ASC
                """
            ),
            {"fid": fid},
        ).mappings().all()
        registros = [
            {
                "id": str(r["id"]),
                "sequencia": r["sequencia"],
                "familia_id": str(r["familia_id"]),
                "usuario_id": str(r["usuario_id"]) if r.get("usuario_id") else None,
                "escopo": r["escopo"],
                "evento": r["evento"],
                "ator": r["ator"],
                "resumo": r["resumo"],
                "hash_anterior": r["hash_anterior"],
                "hash_atual": r["hash_atual"],
                "criado_em": r["criado_em"].isoformat() if hasattr(r["criado_em"], "isoformat") else str(r["criado_em"]),
            }
            for r in rows
        ]

    if not registros:
        return {
            "integra": True,
            "total_eventos": 0,
            "ultimo_hash": GENESIS_HASH,
            "eventos_recentes": [],
        }

    integra = True
    esperado_anterior = GENESIS_HASH

    for reg in registros:
        if reg["hash_anterior"] != esperado_anterior:
            integra = False
            break
        recalculado = compute_audit_hash(
            hash_anterior=reg["hash_anterior"],
            familia_id=str(reg["familia_id"]),
            escopo=reg["escopo"],
            evento=reg["evento"],
            ator=reg["ator"],
            resumo=reg["resumo"],
        )
        if reg["hash_atual"] != recalculado:
            integra = False
            break
        esperado_anterior = reg["hash_atual"]

    eventos_recentes = list(reversed(registros[-20:]))
    return {
        "integra": integra,
        "total_eventos": len(registros),
        "ultimo_hash": registros[-1]["hash_atual"],
        "eventos_recentes": eventos_recentes,
    }
