import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text

from app.config import settings
from app.security.audit_chain import (
    registrar_evento_auditoria,
    verificar_integridade_auditoria,
)
from app.security.crypto_engine import (
    decrypt_enclave,
    encrypt_enclave,
    generate_shred_salt,
)

DEFAULT_AVATAR_FAMILIA: Dict[str, Any] = {
    "especie": "corujinha",
    "corPrincipal": "#10b981",
    "corSecundaria": "#3b82f6",
    "olhos": "fofos_brilhantes",
    "acessorio": "oculos_nerd",
    "expressaoPadrao": "sorridente",
}

DEFAULT_AVATAR_PESSOAL: Dict[str, Any] = {
    "especie": "raposinha",
    "corPrincipal": "#6366f1",
    "corSecundaria": "#ec4899",
    "olhos": "fofos_brilhantes",
    "acessorio": "fones_ouvido",
    "expressaoPadrao": "sorridente",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MuseStore:
    """Persistência híbrida (PostgreSQL schema familialm com fallback em memória para testes)."""

    def __init__(self) -> None:
        self._engine = None
        self.mem: Dict[str, Any] = {
            "configs": {},
            "usuarios": {},
            "memorias": [],
            "missoes": [],
            "aprovacoes": [],
            "espacos": [],
            "conversas": [],
            "auditoria": {},
            "transacoes": [],
            "eventos": [],
            "tarefas": [],
            "inventario": [],
        }

    def get_engine(self):
        if not settings.SUPABASE_DB_URL:
            return None
        if self._engine is None:
            self._engine = create_engine(settings.SUPABASE_DB_URL, pool_pre_ping=True)
        return self._engine

    def _default_config(self, familia_id: str) -> Dict[str, Any]:
        return {
            "familia_id": familia_id,
            "salt_b64": "",
            "iteracoes": 310000,
            "verificador_zk": "",
            "shred_salt_familia": "default_familia_salt",
            "modo_ia_soberana": "hibrido_blindado",
            "ollama_base_url": settings.OLLAMA_BASE_URL,
            "ollama_modelo": settings.OLLAMA_DEFAULT_MODEL,
            "mascarar_pii": True,
            "exigir_aprovacao_acoes": True,
            "limite_aprovacao_financeira": 100.0,
            "nome_agente": "Ev",
            "personalidade_agente": "estrategista_acolhedor",
            "voz_preferida": "pt-BR-Francisca",
            "avatar_estilo": "corujinha",
            "avatar_config": dict(DEFAULT_AVATAR_FAMILIA),
            "ha_base_url": settings.HA_BASE_URL,
            "ha_token_enc": "",
        }

    def _default_perfil_pessoal(self, usuario_id: str) -> Dict[str, Any]:
        return {
            "usuario_id": usuario_id,
            "shred_salt_pessoal": f"default_user_salt_{usuario_id}",
            "nome_muse_pessoal": "Ev",
            "voz_muse_pessoal": "pt-BR-Francisca",
            "avatar_muse_pessoal": dict(DEFAULT_AVATAR_PESSOAL),
        }

    def get_config_and_salts(
        self, familia_id: str, usuario_id: Optional[str] = None
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        eng = self.get_engine()
        if eng is None:
            cfg = self.mem["configs"].setdefault(fid, self._default_config(fid))
            pessoal = (
                self.mem["usuarios"].setdefault(
                    usuario_id, self._default_perfil_pessoal(usuario_id)
                )
                if usuario_id
                else None
            )
            return {"config": cfg, "pessoal": pessoal}

        with eng.begin() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT * FROM familialm.seguranca_criptografia WHERE familia_id = :fid"
                    ),
                    {"fid": fid},
                )
                .mappings()
                .first()
            )
            if not row:
                new_salt = generate_shred_salt()
                conn.execute(
                    text(
                        """
                        INSERT INTO familialm.seguranca_criptografia (
                            familia_id, shred_salt_familia, ollama_base_url, ollama_modelo, avatar_config
                        )
                        VALUES (:fid, :shred, :ourl, :omod, CAST(:av AS jsonb))
                        ON CONFLICT (familia_id) DO NOTHING
                        """
                    ),
                    {
                        "fid": fid,
                        "shred": new_salt,
                        "ourl": settings.OLLAMA_BASE_URL,
                        "omod": settings.OLLAMA_DEFAULT_MODEL,
                        "av": json.dumps(DEFAULT_AVATAR_FAMILIA),
                    },
                )
                row = (
                    conn.execute(
                        text(
                            "SELECT * FROM familialm.seguranca_criptografia WHERE familia_id = :fid"
                        ),
                        {"fid": fid},
                    )
                    .mappings()
                    .first()
                )

            cfg = self._default_config(fid)
            if row:
                for k in cfg.keys():
                    if k in row and row[k] is not None:
                        val = row[k]
                        if k == "limite_aprovacao_financeira":
                            val = float(val)
                        elif k == "avatar_config" and isinstance(val, str):
                            val = json.loads(val)
                        cfg[k] = val

            pessoal = None
            if usuario_id:
                urow = (
                    conn.execute(
                        text(
                            """
                            SELECT id, shred_salt_pessoal, nome_muse_pessoal,
                                   voz_muse_pessoal, avatar_muse_pessoal
                            FROM familialm.usuarios
                            WHERE id = :uid
                            """
                        ),
                        {"uid": usuario_id},
                    )
                    .mappings()
                    .first()
                )
                pessoal = self._default_perfil_pessoal(usuario_id)
                if urow:
                    if urow.get("shred_salt_pessoal"):
                        pessoal["shred_salt_pessoal"] = urow["shred_salt_pessoal"]
                    if urow.get("nome_muse_pessoal"):
                        pessoal["nome_muse_pessoal"] = urow["nome_muse_pessoal"]
                    if urow.get("voz_muse_pessoal"):
                        pessoal["voz_muse_pessoal"] = urow["voz_muse_pessoal"]
                    avp = urow.get("avatar_muse_pessoal")
                    if avp:
                        pessoal["avatar_muse_pessoal"] = (
                            json.loads(avp) if isinstance(avp, str) else avp
                        )

            return {"config": cfg, "pessoal": pessoal}

    def resolve_shred_salt(
        self, familia_id: str, escopo: str, usuario_id: Optional[str]
    ) -> str:
        bundle = self.get_config_and_salts(familia_id, usuario_id)
        if escopo == "pessoal" and bundle["pessoal"]:
            return bundle["pessoal"]["shred_salt_pessoal"]
        return bundle["config"]["shred_salt_familia"]

    def save_config(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        fid = payload.get("familia_id") or settings.DEFAULT_FAMILIA_ID
        uid = payload.get("usuario_id")
        ator = payload.get("ator") or "usuario_familia"
        bundle = self.get_config_and_salts(fid, uid)
        cfg = bundle["config"]

        campos_cfg = [
            "salt_b64",
            "iteracoes",
            "verificador_zk",
            "modo_ia_soberana",
            "ollama_base_url",
            "ollama_modelo",
            "mascarar_pii",
            "exigir_aprovacao_acoes",
            "limite_aprovacao_financeira",
            "nome_agente",
            "personalidade_agente",
            "voz_preferida",
            "avatar_estilo",
            "avatar_config",
            "ha_base_url",
        ]
        alterados = []
        for c in campos_cfg:
            if payload.get(c) is not None:
                cfg[c] = payload[c]
                alterados.append(c)

        if payload.get("ha_token") is not None:
            raw_tok = str(payload.get("ha_token") or "").strip()
            cfg["ha_token_enc"] = (
                encrypt_enclave(
                    raw_tok,
                    familia_id=fid,
                    escopo="familia",
                    shred_salt=cfg.get("shred_salt_familia") or "default",
                )
                if raw_tok
                else ""
            )
            alterados.append("ha_token_enc")

        pessoal_in = payload.get("perfil_pessoal") or {}
        nome_p = payload.get("nome_muse_pessoal") or pessoal_in.get("nome_muse_pessoal")
        voz_p = payload.get("voz_muse_pessoal") or pessoal_in.get("voz_muse_pessoal")
        av_p = payload.get("avatar_muse_pessoal") or pessoal_in.get("avatar_muse_pessoal")

        eng = self.get_engine()
        evento_audit = (
            "CHAVE_ZK_CONFIGURADA"
            if "verificador_zk" in alterados and cfg.get("verificador_zk")
            else "CONFIG_MUSE_ATUALIZADA"
        )

        if eng is None:
            self.mem["configs"][fid] = cfg
            if uid and bundle["pessoal"]:
                if nome_p is not None:
                    bundle["pessoal"]["nome_muse_pessoal"] = nome_p
                if voz_p is not None:
                    bundle["pessoal"]["voz_muse_pessoal"] = voz_p
                if av_p is not None:
                    bundle["pessoal"]["avatar_muse_pessoal"] = av_p
            registrar_evento_auditoria(
                self.mem,
                fid,
                evento_audit,
                f"Configurações atualizadas ({', '.join(alterados) or 'perfil_pessoal'})",
                ator=ator,
                escopo="pessoal" if (nome_p or av_p) and not alterados else "familia",
                usuario_id=uid,
            )
            return self.get_config_and_salts(fid, uid)

        with eng.begin() as conn:
            conn.execute(
                text(
                    """
                    UPDATE familialm.seguranca_criptografia
                    SET salt_b64 = :salt_b64,
                        iteracoes = :iteracoes,
                        verificador_zk = :verificador_zk,
                        modo_ia_soberana = :modo_ia_soberana,
                        ollama_base_url = :ollama_base_url,
                        ollama_modelo = :ollama_modelo,
                        mascarar_pii = :mascarar_pii,
                        exigir_aprovacao_acoes = :exigir_aprovacao_acoes,
                        limite_aprovacao_financeira = :limite_aprovacao_financeira,
                        nome_agente = :nome_agente,
                        personalidade_agente = :personalidade_agente,
                        voz_preferida = :voz_preferida,
                        avatar_estilo = :avatar_estilo,
                        avatar_config = CAST(:avatar_config AS jsonb),
                        ha_base_url = :ha_base_url,
                        ha_token_enc = :ha_token_enc,
                        atualizado_em = timezone('utc'::text, now())
                    WHERE familia_id = :fid
                    """
                ),
                {
                    **cfg,
                    "fid": fid,
                    "avatar_config": json.dumps(cfg.get("avatar_config") or DEFAULT_AVATAR_FAMILIA),
                },
            )
            if uid and (nome_p is not None or voz_p is not None or av_p is not None):
                p_atual = bundle["pessoal"] or self._default_perfil_pessoal(uid)
                conn.execute(
                    text(
                        """
                        UPDATE familialm.usuarios
                        SET nome_muse_pessoal = :np,
                            voz_muse_pessoal = :vp,
                            avatar_muse_pessoal = CAST(:ap AS jsonb)
                        WHERE id = :uid
                        """
                    ),
                    {
                        "uid": uid,
                        "np": nome_p if nome_p is not None else p_atual["nome_muse_pessoal"],
                        "vp": voz_p if voz_p is not None else p_atual["voz_muse_pessoal"],
                        "ap": json.dumps(av_p if av_p is not None else p_atual["avatar_muse_pessoal"]),
                    },
                )
            registrar_evento_auditoria(
                conn,
                fid,
                evento_audit,
                f"Configurações atualizadas ({', '.join(alterados) or 'perfil_pessoal'})",
                ator=ator,
                escopo="pessoal" if (nome_p or av_p) and not alterados else "familia",
                usuario_id=uid,
            )
        return self.get_config_and_salts(fid, uid)

    def add_memory(
        self,
        familia_id: str,
        conteudo: str,
        escopo: str = "familia",
        usuario_id: Optional[str] = None,
        categoria: str = "preferencia",
        criptografado_e2ee: bool = False,
        origem: str = "chat",
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        escopo_norm = "pessoal" if (escopo == "pessoal" and usuario_id) else "familia"
        uid_eff = usuario_id if escopo_norm == "pessoal" else usuario_id
        shred_salt = self.resolve_shred_salt(fid, escopo_norm, uid_eff)

        if criptografado_e2ee or conteudo.startswith("enc:v1:"):
            stored = conteudo
            is_e2ee = True
        else:
            stored = encrypt_enclave(
                conteudo,
                familia_id=fid,
                escopo=escopo_norm,
                usuario_id=uid_eff if escopo_norm == "pessoal" else None,
                shred_salt=shred_salt,
            )
            is_e2ee = False

        mem_id = str(uuid.uuid4())
        now_iso = _utc_now_iso()
        eng = self.get_engine()

        if eng is None:
            item = {
                "id": mem_id,
                "familia_id": fid,
                "usuario_id": uid_eff,
                "escopo": escopo_norm,
                "categoria": categoria,
                "conteudo": stored,
                "criptografado_e2ee": is_e2ee,
                "origem": origem,
                "criado_em": now_iso,
            }
            self.mem["memorias"].append(item)
        else:
            with eng.begin() as conn:
                conn.execute(
                    text(
                        """
                        INSERT INTO familialm.muse_memorias (
                            id, familia_id, usuario_id, escopo, categoria, conteudo, criptografado_e2ee, origem
                        )
                        VALUES (:id, :fid, :uid, :esc, :cat, :cont, :e2ee, :orig)
                        """
                    ),
                    {
                        "id": mem_id,
                        "fid": fid,
                        "uid": uid_eff,
                        "esc": escopo_norm,
                        "cat": categoria,
                        "cont": stored,
                        "e2ee": is_e2ee,
                        "orig": origem,
                    },
                )

        return {
            "id": mem_id,
            "familia_id": fid,
            "usuario_id": uid_eff,
            "escopo": escopo_norm,
            "categoria": categoria,
            "conteudo": conteudo,
            "criptografado_e2ee": is_e2ee,
            "origem": origem,
            "criado_em": now_iso,
        }

    def list_memories(
        self, familia_id: str, escopo: str = "familia", usuario_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        escopo_norm = "pessoal" if escopo == "pessoal" else "familia"
        if escopo_norm == "pessoal" and not usuario_id:
            return []
        shred_salt = self.resolve_shred_salt(fid, escopo_norm, usuario_id)
        eng = self.get_engine()

        if eng is None:
            raw = [
                m
                for m in reversed(self.mem["memorias"])
                if m["familia_id"] == fid
                and m["escopo"] == escopo_norm
                and (escopo_norm == "familia" or m.get("usuario_id") == usuario_id)
            ]
        else:
            with eng.begin() as conn:
                if escopo_norm == "pessoal":
                    rows = (
                        conn.execute(
                            text(
                                """
                                SELECT * FROM familialm.muse_memorias
                                WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid
                                ORDER BY criado_em DESC LIMIT 50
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
                                SELECT * FROM familialm.muse_memorias
                                WHERE familia_id = :fid AND escopo = 'familia'
                                ORDER BY criado_em DESC LIMIT 50
                                """
                            ),
                            {"fid": fid},
                        )
                        .mappings()
                        .all()
                    )
                raw = [dict(r) for r in rows]

        out = []
        for r in raw:
            texto = decrypt_enclave(
                r["conteudo"],
                familia_id=fid,
                escopo=escopo_norm,
                usuario_id=usuario_id if escopo_norm == "pessoal" else None,
                shred_salt=shred_salt,
            )
            out.append(
                {
                    "id": str(r["id"]),
                    "familia_id": str(r["familia_id"]),
                    "usuario_id": str(r["usuario_id"]) if r.get("usuario_id") else None,
                    "escopo": r["escopo"],
                    "categoria": r["categoria"],
                    "conteudo": texto,
                    "criptografado_e2ee": bool(r.get("criptografado_e2ee")),
                    "origem": r.get("origem", "chat"),
                    "criado_em": (
                        r["criado_em"].isoformat()
                        if hasattr(r["criado_em"], "isoformat")
                        else str(r["criado_em"])
                    ),
                }
            )
        return out

    def delete_memory(
        self, memoria_id: str, familia_id: str, usuario_id: Optional[str] = None
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        eng = self.get_engine()
        if eng is None:
            antes = len(self.mem["memorias"])
            self.mem["memorias"] = [
                m
                for m in self.mem["memorias"]
                if not (m["id"] == memoria_id and m["familia_id"] == fid)
            ]
            removido = len(self.mem["memorias"]) < antes
            h = registrar_evento_auditoria(
                self.mem,
                fid,
                "MEMORIA_ESQUECIDA_HARD_DELETE",
                f"Memória {memoria_id[:8]} destruída permanentemente.",
                ator="usuario_soberano",
                usuario_id=usuario_id,
            )
            return {"removido": removido, "comprovante_sha256": h}

        with eng.begin() as conn:
            res = conn.execute(
                text(
                    "DELETE FROM familialm.muse_memorias WHERE id = :mid AND familia_id = :fid"
                ),
                {"mid": memoria_id, "fid": fid},
            )
            h = registrar_evento_auditoria(
                conn,
                fid,
                "MEMORIA_ESQUECIDA_HARD_DELETE",
                f"Memória {memoria_id[:8]} destruída permanentemente.",
                ator="usuario_soberano",
                usuario_id=usuario_id,
            )
            return {"removido": res.rowcount > 0, "comprovante_sha256": h}

    def crypto_shred(
        self,
        familia_id: str,
        alvo: str = "pessoal",
        usuario_id: Optional[str] = None,
        ator: str = "usuario_soberano",
    ) -> Dict[str, Any]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        alvo_norm = "pessoal" if (alvo == "pessoal" and usuario_id) else "familia"
        novo_salt = generate_shred_salt()
        eng = self.get_engine()

        if eng is None:
            bundle = self.get_config_and_salts(fid, usuario_id)
            if alvo_norm == "pessoal" and bundle["pessoal"]:
                bundle["pessoal"]["shred_salt_pessoal"] = novo_salt
                self.mem["memorias"] = [
                    m
                    for m in self.mem["memorias"]
                    if not (
                        m["familia_id"] == fid
                        and m["escopo"] == "pessoal"
                        and m.get("usuario_id") == usuario_id
                    )
                ]
                self.mem["conversas"] = [
                    c
                    for c in self.mem["conversas"]
                    if not (
                        c["familia_id"] == fid
                        and c["escopo"] == "pessoal"
                        and c.get("usuario_id") == usuario_id
                    )
                ]
            else:
                bundle["config"]["shred_salt_familia"] = novo_salt
                self.mem["memorias"] = [
                    m
                    for m in self.mem["memorias"]
                    if not (m["familia_id"] == fid and m["escopo"] == "familia")
                ]
                self.mem["conversas"] = [
                    c
                    for c in self.mem["conversas"]
                    if not (c["familia_id"] == fid and c["escopo"] == "familia")
                ]
            h = registrar_evento_auditoria(
                self.mem,
                fid,
                "CRYPTO_SHREDDING_EXECUTADO",
                f"Rotação criptográfica de chave e purge físico concluídos para escopo '{alvo_norm}'.",
                ator=ator,
                escopo=alvo_norm,
                usuario_id=usuario_id,
            )
            return {"destruido": True, "escopo": alvo_norm, "comprovante_sha256": h}

        with eng.begin() as conn:
            if alvo_norm == "pessoal" and usuario_id:
                conn.execute(
                    text(
                        "UPDATE familialm.usuarios SET shred_salt_pessoal = :s WHERE id = :uid"
                    ),
                    {"s": novo_salt, "uid": usuario_id},
                )
                conn.execute(
                    text(
                        "DELETE FROM familialm.muse_memorias WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid"
                    ),
                    {"fid": fid, "uid": usuario_id},
                )
                conn.execute(
                    text(
                        "DELETE FROM familialm.muse_conversas WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid"
                    ),
                    {"fid": fid, "uid": usuario_id},
                )
            else:
                conn.execute(
                    text(
                        "UPDATE familialm.seguranca_criptografia SET shred_salt_familia = :s WHERE familia_id = :fid"
                    ),
                    {"s": novo_salt, "fid": fid},
                )
                conn.execute(
                    text(
                        "DELETE FROM familialm.muse_memorias WHERE familia_id = :fid AND escopo = 'familia'"
                    ),
                    {"fid": fid},
                )
                conn.execute(
                    text(
                        "DELETE FROM familialm.muse_conversas WHERE familia_id = :fid AND escopo = 'familia'"
                    ),
                    {"fid": fid},
                )
            h = registrar_evento_auditoria(
                conn,
                fid,
                "CRYPTO_SHREDDING_EXECUTADO",
                f"Rotação criptográfica de chave e purge físico concluídos para escopo '{alvo_norm}'.",
                ator=ator,
                escopo=alvo_norm,
                usuario_id=usuario_id,
            )
            return {"destruido": True, "escopo": alvo_norm, "comprovante_sha256": h}

    def add_conversation_turn(
        self,
        familia_id: str,
        papel: str,
        conteudo: str,
        escopo: str = "familia",
        usuario_id: Optional[str] = None,
        superficie: str = "web",
        metadados: Optional[Dict[str, Any]] = None,
    ) -> None:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        escopo_norm = "pessoal" if (escopo == "pessoal" and usuario_id) else "familia"
        shred_salt = self.resolve_shred_salt(fid, escopo_norm, usuario_id)
        is_e2ee = conteudo.startswith("enc:v1:")
        stored = (
            conteudo
            if is_e2ee
            else encrypt_enclave(
                conteudo,
                familia_id=fid,
                escopo=escopo_norm,
                usuario_id=usuario_id if escopo_norm == "pessoal" else None,
                shred_salt=shred_salt,
            )
        )
        cid = str(uuid.uuid4())
        meta = metadados or {}
        eng = self.get_engine()

        if eng is None:
            self.mem["conversas"].append(
                {
                    "id": cid,
                    "familia_id": fid,
                    "usuario_id": usuario_id,
                    "escopo": escopo_norm,
                    "superficie": superficie,
                    "papel": papel,
                    "conteudo": stored,
                    "criptografado_e2ee": is_e2ee,
                    "metadados": meta,
                    "criado_em": _utc_now_iso(),
                }
            )
            return

        with eng.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO familialm.muse_conversas (
                        id, familia_id, usuario_id, escopo, superficie, papel, conteudo, criptografado_e2ee, metadados
                    )
                    VALUES (:id, :fid, :uid, :esc, :sup, :papel, :cont, :e2ee, CAST(:meta AS jsonb))
                    """
                ),
                {
                    "id": cid,
                    "fid": fid,
                    "uid": usuario_id,
                    "esc": escopo_norm,
                    "sup": superficie,
                    "papel": papel,
                    "cont": stored,
                    "e2ee": is_e2ee,
                    "meta": json.dumps(meta),
                },
            )

    def list_conversations(
        self, familia_id: str, escopo: str = "familia", usuario_id: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        fid = familia_id or settings.DEFAULT_FAMILIA_ID
        escopo_norm = "pessoal" if escopo == "pessoal" else "familia"
        if escopo_norm == "pessoal" and not usuario_id:
            return []
        shred_salt = self.resolve_shred_salt(fid, escopo_norm, usuario_id)
        eng = self.get_engine()

        if eng is None:
            raw = [
                c
                for c in self.mem["conversas"]
                if c["familia_id"] == fid
                and c["escopo"] == escopo_norm
                and (escopo_norm == "familia" or c.get("usuario_id") == usuario_id)
            ][-80:]
        else:
            with eng.begin() as conn:
                if escopo_norm == "pessoal":
                    rows = (
                        conn.execute(
                            text(
                                """
                                SELECT * FROM familialm.muse_conversas
                                WHERE familia_id = :fid AND escopo = 'pessoal' AND usuario_id = :uid
                                ORDER BY criado_em DESC LIMIT 80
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
                                SELECT * FROM familialm.muse_conversas
                                WHERE familia_id = :fid AND escopo = 'familia'
                                ORDER BY criado_em DESC LIMIT 80
                                """
                            ),
                            {"fid": fid},
                        )
                        .mappings()
                        .all()
                    )
                raw = list(reversed([dict(r) for r in rows]))

        out = []
        for r in raw:
            meta = r.get("metadados") or {}
            if isinstance(meta, str):
                meta = json.loads(meta)
            out.append(
                {
                    "id": str(r["id"]),
                    "papel": r["papel"],
                    "escopo": r["escopo"],
                    "superficie": r["superficie"],
                    "conteudo": decrypt_enclave(
                        r["conteudo"],
                        familia_id=fid,
                        escopo=escopo_norm,
                        usuario_id=usuario_id if escopo_norm == "pessoal" else None,
                        shred_salt=shred_salt,
                    ),
                    "criptografado_e2ee": bool(r.get("criptografado_e2ee")),
                    "metadados": meta,
                    "criado_em": (
                        r["criado_em"].isoformat()
                        if hasattr(r["criado_em"], "isoformat")
                        else str(r["criado_em"])
                    ),
                }
            )
        return out


muse_store = MuseStore()
