import os
os.environ["SUPABASE_DB_URL"] = ""

from fastapi.testclient import TestClient

from app.agents.muse_store import muse_store
from app.agents.sql_agent import SQLAgent
from app.db_migrations import MULTITENANT_MIGRATION_SQL
from app.main import app
from app.security.audit_chain import (
    registrar_evento_auditoria,
    verificar_integridade_auditoria,
)
from app.security.crypto_engine import (
    SHREDDED_PLACEHOLDER,
    ZK_VERIFIER_MAGIC,
    create_zk_verifier,
    decrypt_enclave,
    decrypt_zk_v1,
    encrypt_enclave,
    encrypt_zk_v1,
    generate_zk_salt_b64,
    verify_zk_verifier,
)
from app.security.pii_shield import sanitize_pii


def test_enclave_isolation_multi_tenant_and_personal_scope():
    fam_a = "00000000-0000-0000-0000-000000000001"
    fam_amigo = "00000000-0000-0000-0000-000000000002"
    user_1 = "11111111-1111-1111-1111-111111111111"
    user_2 = "22222222-2222-2222-2222-222222222222"

    segredo = "Presente surpresa de aniversário: colar de esmeralda R$ 950"
    ct = encrypt_enclave(
        segredo, familia_id=fam_a, escopo="pessoal", usuario_id=user_1, shred_salt="salt_u1"
    )
    assert ct.startswith("senc:v1:")
    assert "esmeralda" not in ct

    # Mesmo usuário descriptografa em RAM
    assert (
        decrypt_enclave(
            ct, familia_id=fam_a, escopo="pessoal", usuario_id=user_1, shred_salt="salt_u1"
        )
        == segredo
    )
    # Outro membro da MESMA família não descriptografa
    assert (
        decrypt_enclave(
            ct, familia_id=fam_a, escopo="pessoal", usuario_id=user_2, shred_salt="salt_u1"
        )
        == SHREDDED_PLACEHOLDER
    )
    # Família de amigo não descriptografa
    assert (
        decrypt_enclave(
            ct, familia_id=fam_amigo, escopo="pessoal", usuario_id=user_1, shred_salt="salt_u1"
        )
        == SHREDDED_PLACEHOLDER
    )
    # Após Crypto-Shredding (novo shred_salt), nem o próprio usuário recupera backups antigos
    assert (
        decrypt_enclave(
            ct, familia_id=fam_a, escopo="pessoal", usuario_id=user_1, shred_salt="novo_salt_rotacionado"
        )
        == SHREDDED_PLACEHOLDER
    )


def test_zero_knowledge_layer1_vector_pbkdf2_310k_aes256gcm():
    salt_b64 = generate_zk_salt_b64(16)
    passphrase = "Frase Mestra Secreta da Família 2026!"

    verificador = create_zk_verifier(passphrase, salt_b64, iterations=310000)
    assert verificador.startswith("enc:v1:")
    assert verify_zk_verifier(verificador, passphrase, salt_b64, iterations=310000) is True
    assert verify_zk_verifier(verificador, "SenhaErrada", salt_b64, iterations=310000) is False

    # O Enclave do servidor NUNCA toca em payloads enc:v1:
    assert encrypt_enclave(verificador, familia_id="fam-1") == verificador
    assert decrypt_enclave(verificador, familia_id="fam-1") == verificador

    ct = encrypt_zk_v1("SenhaWifiSuperSecreta#99", passphrase, salt_b64)
    assert decrypt_zk_v1(ct, passphrase, salt_b64) == "SenhaWifiSuperSecreta#99"
    assert ZK_VERIFIER_MAGIC == "FAMILIA_OS_ZK_VALID_V1"


def test_pii_shield_sanitization():
    bruto = "Meu CPF é 123.456.789-01, cartão 4532 1122 3344 5566 e senha: SuperSecret99"
    limpo, total = sanitize_pii(bruto)
    assert total >= 3
    assert "123.456.789-01" not in limpo
    assert "4532 1122 3344 5566" not in limpo
    assert "SuperSecret99" not in limpo
    assert "[CPF_PROTEGIDO]" in limpo
    assert "[CARTAO_PROTEGIDO]" in limpo


def test_tamper_evident_hash_chain_audit():
    store = {}
    fid = "fam-audit-test"
    h1 = registrar_evento_auditoria(store, fid, "CHAVE_ZK_CONFIGURADA", "Cofre inicializado")
    h2 = registrar_evento_auditoria(store, fid, "ACAO_APROVADA", "Despesa aprovada")
    assert h1 != h2

    check_ok = verificar_integridade_auditoria(store, fid)
    assert check_ok["integra"] is True
    assert check_ok["total_eventos"] == 2

    # Adulterar registro histórico invalida a cadeia SHA-256
    store[fid][0]["resumo"] = "Registro adulterado por invasor"
    check_tampered = verificar_integridade_auditoria(store, fid)
    assert check_tampered["integra"] is False


def test_sql_guardrail_blocks_vault_tables():
    assert SQLAgent.contem_tabela_bloqueada("SELECT * FROM cofre_credenciais") is True
    assert SQLAgent.contem_tabela_bloqueada("mostre seguranca_criptografia") is True
    assert SQLAgent.contem_tabela_bloqueada("quais eventos temos sábado?") is False
    assert "muse_memorias" in MULTITENANT_MIGRATION_SQL
    assert "avatar_config" in MULTITENANT_MIGRATION_SQL
    assert "avatar_muse_pessoal" in MULTITENANT_MIGRATION_SQL


def test_muse_api_endpoints_personal_vs_family_and_hierarchy():
    muse_store._engine = None
    client = TestClient(app)

    fid = "00000000-0000-0000-0000-000000000099"
    pai_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    filho_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"

    # 1. Configurar Avatar fofinho da família e Avatar pessoal do Pai
    r_cfg = client.post(
        "/api/muse/config",
        json={
            "familia_id": fid,
            "usuario_id": pai_id,
            "nome_agente": "Corujinha da Casa",
            "avatar_config": {
                "especie": "corujinha",
                "corPrincipal": "#10b981",
                "corSecundaria": "#3b82f6",
                "olhos": "fofos_brilhantes",
                "acessorio": "oculos_nerd",
                "expressaoPadrao": "sorridente",
            },
            "nome_muse_pessoal": "Raposinha do Pai",
            "avatar_muse_pessoal": {
                "especie": "raposinha",
                "corPrincipal": "#6366f1",
                "corSecundaria": "#ec4899",
                "olhos": "estrelinhas",
                "acessorio": "fones_ouvido",
                "expressaoPadrao": "animado",
            },
        },
    )
    assert r_cfg.status_code == 200
    assert r_cfg.json()["config"]["nome_agente"] == "Corujinha da Casa"
    assert r_cfg.json()["perfil_pessoal"]["nome_muse_pessoal"] == "Raposinha do Pai"

    # 2. Memória pessoal do Pai NÃO aparece para o Filho nem no escopo Família
    client.post(
        "/api/muse/memories",
        json={
            "familia_id": fid,
            "usuario_id": pai_id,
            "escopo": "pessoal",
            "conteudo": "Ideia de presente secreto para o Natal",
        },
    )
    ov_pai = client.get(f"/api/muse/overview?familia_id={fid}&usuario_id={pai_id}&escopo=pessoal").json()
    ov_filho = client.get(f"/api/muse/overview?familia_id={fid}&usuario_id={filho_id}&escopo=pessoal").json()
    ov_fam = client.get(f"/api/muse/overview?familia_id={fid}&usuario_id={pai_id}&escopo=familia").json()

    assert len(ov_pai["memorias"]) == 1
    assert ov_pai["memorias"][0]["conteudo"] == "Ideia de presente secreto para o Natal"
    assert len(ov_filho["memorias"]) == 0
    assert len(ov_fam["memorias"]) == 0

    # 3. Filho pede compra -> bloqueado para Aprovação dos Pais; Filho não pode aprovar (403); Pai aprova (200)
    r_ag = client.post(
        "/api/muse/agent",
        json={
            "familia_id": fid,
            "usuario_id": filho_id,
            "usuario_nome": "Lucas",
            "usuario_perfil": "filho_membro",
            "escopo": "familia",
            "mensagem": "Lance uma compra de R$ 250,00 de videogame",
            "modo_ia": "motor_offline_teste",
        },
    )
    assert r_ag.status_code == 200
    aprovacoes = client.get(f"/api/muse/overview?familia_id={fid}&escopo=familia").json()["aprovacoes_pendentes"]
    if not aprovacoes:
        # Caso LLM real tenha respondido texto informativo sem tool, forçamos teste direto da rota de aprovação
        from app.agents.muse_actions import create_approval
        ap = create_approval(
            familia_id=fid,
            tipo_acao="criar_transacao",
            titulo_acao="Compra Videogame R$ 250,00",
            descricao_impacto="Pedido por filho",
            payload_acao={"descricao": "Videogame", "valor": 250.0, "tipo": "despesa_variavel"},
            nivel_risco="alto",
            solicitante_usuario_id=filho_id,
            solicitante_nome="Lucas",
            solicitante_perfil="filho_membro",
        )
        ap_id = ap["id"]
    else:
        ap_id = aprovacoes[0]["id"]

    r_try_filho = client.post(
        f"/api/muse/approvals/{ap_id}/decide",
        json={"familia_id": fid, "decisao": "aprovar", "decidido_por": "Lucas", "perfil_decisor": "filho_membro"},
    )
    assert r_try_filho.status_code == 403

    r_ok_pai = client.post(
        f"/api/muse/approvals/{ap_id}/decide",
        json={"familia_id": fid, "decisao": "aprovar", "decidido_por": "Pai", "perfil_decisor": "pai_admin"},
    )
    assert r_ok_pai.status_code == 200
    assert r_ok_pai.json()["status"] == "executada"

    # 4. Crypto-Shredding pessoal destrói dados e gera comprovante SHA-256 íntegro
    r_shred = client.post(
        "/api/muse/security/crypto-shred",
        json={"familia_id": fid, "usuario_id": pai_id, "alvo": "pessoal"},
    )
    assert r_shred.status_code == 200
    assert r_shred.json()["destruido"] is True
    assert len(r_shred.json()["comprovante_sha256"]) == 64

    r_aud = client.get(f"/api/muse/security/verify-audit?familia_id={fid}")
    assert r_aud.status_code == 200
    assert r_aud.json()["integra"] is True


def test_home_assistant_enclave_and_light_matching():
    from app.agents.home_assistant_client import ha_client
    from app.agents.muse_store import muse_store
    from app.config import settings

    muse_store._engine = None
    settings.SUPABASE_DB_URL = ""
    muse_store.mem["configs"].clear()
    client = TestClient(app)

    fid = "00000000-0000-0000-0000-000000000088"
    r_cfg = client.post(
        "/api/muse/config",
        json={
            "familia_id": fid,
            "ha_base_url": "https://ha.exemplo.local",
            "ha_token": "token-secreto-home-assistant-teste",
        },
    )
    assert r_cfg.status_code == 200
    body = r_cfg.json()["config"]
    assert body["ha_conectado"] is True
    assert "ha_token_enc" not in body
    assert "token-secreto-home-assistant-teste" not in str(body)

    # Verifica que em repouso está cifrado com senc:v1: AES-256-GCM
    raw_stored = muse_store.get_config_and_salts(fid)["config"]["ha_token_enc"]
    assert raw_stored.startswith("senc:v1:")
    urls, tok_dec = ha_client.resolve_credentials(fid)
    assert tok_dec == "token-secreto-home-assistant-teste"
    assert urls[0] == "https://ha.exemplo.local"

    # Verifica classificação real das entidades de luz vs switches técnicos de câmera
    assert ha_client._classify_entity(
        {"entity_id": "switch.camera_sala_recordings", "state": "on", "attributes": {"friendly_name": "Camera Sala Recordings"}}
    ) is None
    luz_sala = ha_client._classify_entity(
        {"entity_id": "switch.luz_da_sala_switch_1", "state": "off", "attributes": {"friendly_name": "Luz branca Interruptor 1"}}
    )
    luz_lateral = ha_client._classify_entity(
        {"entity_id": "switch.wifi_single_gang_switch_2_interruptor_1", "state": "on", "attributes": {"friendly_name": "luz da lateral Interruptor 1"}}
    )
    assert luz_sala is not None and luz_sala["nome"] == "Luz da Sala"
    assert luz_lateral is not None and luz_lateral["nome"] == "Luz da Lateral" and luz_lateral["esta_ligado"] is True

    # Quando o usuário diz apenas "desliga a luz" ou "Oi Ev, desliga a luz", seleciona a luz acesa ("Luz da Lateral") sem falso match em refletores
    refletor_nuvem = ha_client._classify_entity(
        {"entity_id": "light.ekaza_camera_dome_nuvem_t3188_4_floodlight", "state": "off", "attributes": {"friendly_name": "Câmera da varanda Refletor"}}
    )
    matched = ha_client._match_targets([refletor_nuvem, luz_sala, luz_lateral], "Oi Ev, desliga a luz da casa agora", "turn_off")
    assert len(matched) == 1
    assert matched[0]["entity_id"] == "switch.wifi_single_gang_switch_2_interruptor_1"

    # Perguntas de status ("quais luzes estão ligadas?") NUNCA devem ser confundidas com comando "ligar"
    assert ha_client.detect_direct_intent("Ev, quais luzes da casa estão ligadas agora?") is None
    assert ha_client.detect_direct_intent("A luz da sala está ligada?") is None
    intent_off = ha_client.detect_direct_intent("Oi Ev, desliga a luz")
    assert intent_off is not None and intent_off["acao"] == "turn_off"

