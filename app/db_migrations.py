import logging
from typing import Dict, Any
from sqlalchemy import create_engine, text
from app.config import settings

logger = logging.getLogger(__name__)

MULTITENANT_MIGRATION_SQL = """
CREATE SCHEMA IF NOT EXISTS familialm;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

CREATE TABLE IF NOT EXISTS familialm.familias (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    nome VARCHAR(255) NOT NULL,
    slug VARCHAR(100),
    codigo_convite VARCHAR(30) UNIQUE DEFAULT UPPER(SUBSTRING(MD5(RANDOM()::TEXT) FROM 1 FOR 8)),
    plano VARCHAR(50) DEFAULT 'familiar',
    ativo BOOLEAN DEFAULT TRUE,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

INSERT INTO familialm.familias (id, nome, slug, codigo_convite, plano, ativo)
VALUES (
    '00000000-0000-0000-0000-000000000001',
    'Família Martel',
    'familia-martel',
    'MARTEL',
    'premium',
    TRUE
)
ON CONFLICT (id) DO NOTHING;

DO $$
DECLARE
    tbl TEXT;
    tabelas TEXT[] := ARRAY[
        'usuarios', 'contas_bancarias', 'categorias_financeiras', 'cofrinhos',
        'cofrinhos_aportes', 'despesas_recorrentes', 'transacoes_financeiras',
        'integracoes_google', 'eventos', 'convidados', 'eventos_tarefas',
        'cotacoes', 'cofre_credenciais', 'tarefas_rotinas', 'loja_privilegios',
        'resgates_privilegios', 'agenda_contatos', 'inventario_itens',
        'historico_manutencoes', 'saude_checkins', 'saude_fichas_medicas',
        'saude_medicamentos', 'saude_vacinacao', 'saude_consultas_exames',
        'saude_metricas_vitais', 'compras_recibos', 'compras_itens_extraidos',
        'mural_conquistas', 'mural_fotos', 'configuracoes_casa'
    ];
BEGIN
    FOREACH tbl IN ARRAY tabelas LOOP
        IF EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'familialm' AND table_name = tbl
        ) THEN
            EXECUTE format(
                'ALTER TABLE familialm.%I ADD COLUMN IF NOT EXISTS familia_id UUID REFERENCES familialm.familias(id) ON DELETE CASCADE;',
                tbl
            );
            EXECUTE format(
                'CREATE INDEX IF NOT EXISTS idx_%s_familia_id ON familialm.%I(familia_id);',
                tbl, tbl
            );
        END IF;
    END LOOP;
END $$;

ALTER TABLE familialm.categorias_financeiras DROP CONSTRAINT IF EXISTS categorias_financeiras_nome_key;
ALTER TABLE familialm.agenda_contatos DROP CONSTRAINT IF EXISTS agenda_contatos_telefone_key;
ALTER TABLE familialm.configuracoes_casa ALTER COLUMN id TYPE VARCHAR(150);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'categorias_financeiras_familia_nome_key'
    ) THEN
        ALTER TABLE familialm.categorias_financeiras
            ADD CONSTRAINT categorias_financeiras_familia_nome_key UNIQUE (familia_id, nome);
    END IF;
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

UPDATE familialm.usuarios
SET familia_id = '00000000-0000-0000-0000-000000000001'
WHERE familia_id IS NULL AND ativo = TRUE;

DO $$
DECLARE
    tbl TEXT;
    tabelas_dados TEXT[] := ARRAY[
        'contas_bancarias', 'cofrinhos', 'cofrinhos_aportes', 'despesas_recorrentes',
        'transacoes_financeiras', 'integracoes_google', 'eventos', 'convidados',
        'eventos_tarefas', 'cotacoes', 'cofre_credenciais', 'tarefas_rotinas',
        'loja_privilegios', 'resgates_privilegios', 'agenda_contatos',
        'inventario_itens', 'historico_manutencoes', 'saude_checkins',
        'saude_fichas_medicas', 'saude_medicamentos', 'saude_vacinacao',
        'saude_consultas_exames', 'saude_metricas_vitais', 'compras_recibos',
        'compras_itens_extraidos', 'mural_conquistas', 'mural_fotos',
        'configuracoes_casa'
    ];
BEGIN
    FOREACH tbl IN ARRAY tabelas_dados LOOP
        IF EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'familialm' AND table_name = tbl
        ) THEN
            EXECUTE format(
                'UPDATE familialm.%I SET familia_id = ''00000000-0000-0000-0000-000000000001'' WHERE familia_id IS NULL;',
                tbl
            );
        END IF;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION familialm.get_user_familia_id()
RETURNS UUID
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = familialm, public
AS $$
    SELECT familia_id
    FROM familialm.usuarios
    WHERE auth_user_id = auth.uid()
      AND ativo = TRUE
      AND familia_id IS NOT NULL
    ORDER BY criado_em ASC
    LIMIT 1;
$$;

GRANT EXECUTE ON FUNCTION familialm.get_user_familia_id() TO anon, authenticated, service_role;

CREATE OR REPLACE FUNCTION familialm.preencher_familia_id_trigger()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = familialm, public
AS $$
DECLARE
    v_familia_id UUID;
BEGIN
    IF NEW.familia_id IS NULL THEN
        v_familia_id := familialm.get_user_familia_id();
        IF v_familia_id IS NOT NULL THEN
            NEW.familia_id := v_familia_id;
        ELSE
            NEW.familia_id := '00000000-0000-0000-0000-000000000001'::UUID;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

DO $$
DECLARE
    tbl TEXT;
    tabelas_trigger TEXT[] := ARRAY[
        'contas_bancarias', 'cofrinhos', 'cofrinhos_aportes', 'despesas_recorrentes',
        'transacoes_financeiras', 'integracoes_google', 'eventos', 'convidados',
        'eventos_tarefas', 'cotacoes', 'cofre_credenciais', 'tarefas_rotinas',
        'loja_privilegios', 'resgates_privilegios', 'agenda_contatos',
        'inventario_itens', 'historico_manutencoes', 'saude_checkins',
        'saude_fichas_medicas', 'saude_medicamentos', 'saude_vacinacao',
        'saude_consultas_exames', 'saude_metricas_vitais', 'compras_recibos',
        'compras_itens_extraidos', 'mural_conquistas', 'mural_fotos',
        'configuracoes_casa'
    ];
BEGIN
    FOREACH tbl IN ARRAY tabelas_trigger LOOP
        IF EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'familialm' AND table_name = tbl
        ) THEN
            EXECUTE format(
                'ALTER TABLE familialm.%I ALTER COLUMN familia_id SET DEFAULT familialm.get_user_familia_id();',
                tbl
            );
            EXECUTE format(
                'DROP TRIGGER IF EXISTS trg_set_familia_id ON familialm.%I;',
                tbl
            );
            EXECUTE format(
                'CREATE TRIGGER trg_set_familia_id BEFORE INSERT ON familialm.%I FOR EACH ROW EXECUTE FUNCTION familialm.preencher_familia_id_trigger();',
                tbl
            );
        END IF;
    END LOOP;
END $$;

ALTER TABLE familialm.familias ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Acesso familias multi-tenant" ON familialm.familias;
CREATE POLICY "Acesso familias multi-tenant" ON familialm.familias
    FOR ALL
    TO anon, authenticated, service_role
    USING (
        auth.role() = 'service_role'
        OR auth.uid() IS NULL
        OR id = familialm.get_user_familia_id()
        OR familialm.get_user_familia_id() IS NULL
    )
    WITH CHECK (true);

DO $$
DECLARE
    tbl TEXT;
    tabelas_rls TEXT[] := ARRAY[
        'usuarios', 'contas_bancarias', 'categorias_financeiras', 'cofrinhos',
        'cofrinhos_aportes', 'despesas_recorrentes', 'transacoes_financeiras',
        'integracoes_google', 'eventos', 'convidados', 'eventos_tarefas',
        'cotacoes', 'cofre_credenciais', 'tarefas_rotinas', 'loja_privilegios',
        'resgates_privilegios', 'agenda_contatos', 'inventario_itens',
        'historico_manutencoes', 'saude_checkins', 'saude_fichas_medicas',
        'saude_medicamentos', 'saude_vacinacao', 'saude_consultas_exames',
        'saude_metricas_vitais', 'compras_recibos', 'compras_itens_extraidos',
        'mural_conquistas', 'mural_fotos', 'configuracoes_casa'
    ];
BEGIN
    FOREACH tbl IN ARRAY tabelas_rls LOOP
        IF EXISTS (
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'familialm' AND table_name = tbl
        ) THEN
            EXECUTE format('ALTER TABLE familialm.%I ENABLE ROW LEVEL SECURITY;', tbl);
            EXECUTE format('DROP POLICY IF EXISTS "Isolamento multi-tenant familia" ON familialm.%I;', tbl);
            EXECUTE format(
                'CREATE POLICY "Isolamento multi-tenant familia" ON familialm.%I
                 FOR ALL
                 TO anon, authenticated, service_role
                 USING (
                     auth.role() = ''service_role''
                     OR familia_id IS NULL
                     OR familia_id = COALESCE(familialm.get_user_familia_id(), ''00000000-0000-0000-0000-000000000001''::UUID)
                 )
                 WITH CHECK (
                     auth.role() = ''service_role''
                     OR familia_id IS NULL
                     OR familia_id = COALESCE(familialm.get_user_familia_id(), ''00000000-0000-0000-0000-000000000001''::UUID)
                 );',
                tbl
            );
        END IF;
    END LOOP;
END $$;

GRANT USAGE ON SCHEMA familialm TO anon, authenticated, service_role;
GRANT ALL ON ALL TABLES IN SCHEMA familialm TO anon, authenticated, service_role;
GRANT ALL ON ALL SEQUENCES IN SCHEMA familialm TO anon, authenticated, service_role;

ALTER TABLE familialm.compras_itens_extraidos
    ADD COLUMN IF NOT EXISTS codigo_produto VARCHAR(100);

CREATE INDEX IF NOT EXISTS idx_compras_itens_codigo_produto
    ON familialm.compras_itens_extraidos(familia_id, codigo_produto);

CREATE TABLE IF NOT EXISTS familialm.compras_catalogo_produtos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL DEFAULT familialm.get_user_familia_id() REFERENCES familialm.familias(id) ON DELETE CASCADE,
    fornecedor VARCHAR(255) NOT NULL,
    fornecedor_normalizado VARCHAR(255) NOT NULL,
    codigo_produto VARCHAR(100) NOT NULL,
    nome_produto VARCHAR(255) NOT NULL,
    categoria_sugerida VARCHAR(100) DEFAULT 'Alimentação',
    ultimo_valor_unitario NUMERIC(12,2) DEFAULT 0,
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    CONSTRAINT compras_catalogo_chave_composta_uk UNIQUE (familia_id, fornecedor_normalizado, codigo_produto)
);

CREATE INDEX IF NOT EXISTS idx_compras_catalogo_chave
    ON familialm.compras_catalogo_produtos(familia_id, fornecedor_normalizado, codigo_produto);

DROP TRIGGER IF EXISTS trg_set_familia_id ON familialm.compras_catalogo_produtos;
CREATE TRIGGER trg_set_familia_id
    BEFORE INSERT ON familialm.compras_catalogo_produtos
    FOR EACH ROW EXECUTE FUNCTION familialm.preencher_familia_id_trigger();

ALTER TABLE familialm.compras_catalogo_produtos ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "Isolamento multi-tenant familia" ON familialm.compras_catalogo_produtos;
CREATE POLICY "Isolamento multi-tenant familia" ON familialm.compras_catalogo_produtos
    FOR ALL
    TO anon, authenticated, service_role
    USING (
        auth.role() = 'service_role'
        OR familia_id IS NULL
        OR familia_id = COALESCE(familialm.get_user_familia_id(), '00000000-0000-0000-0000-000000000001'::UUID)
    )
    WITH CHECK (
        auth.role() = 'service_role'
        OR familia_id IS NULL
        OR familia_id = COALESCE(familialm.get_user_familia_id(), '00000000-0000-0000-0000-000000000001'::UUID)
    );

GRANT ALL ON TABLE familialm.compras_catalogo_produtos TO anon, authenticated, service_role;
NOTIFY pgrst, 'reload schema';

-- ====================================================================================
-- 10. MUSE SOBERANO MULTI-TENANT (CHAVE PESSOAL / FAMÍLIA) & CRIPTOGRAFIA EM 2 CAMADAS
-- Camada 1: Cofre Zero-Knowledge Client-Side (AES-256-GCM + PBKDF2-SHA256 310k, enc:v1:)
-- Camada 2: Enclave RAM do Agente por Família/Membro + Crypto-Shredding (senc:v1:)
-- ====================================================================================

-- 10.1 Evoluções retrocompatíveis em tabelas existentes
ALTER TABLE familialm.usuarios
    ADD COLUMN IF NOT EXISTS telefone VARCHAR(30);

ALTER TABLE familialm.usuarios
    ADD COLUMN IF NOT EXISTS shred_salt_pessoal TEXT DEFAULT md5(random()::text || clock_timestamp()::text);

ALTER TABLE familialm.usuarios
    ADD COLUMN IF NOT EXISTS nome_muse_pessoal VARCHAR(80) DEFAULT 'Ev';

ALTER TABLE familialm.usuarios
    ADD COLUMN IF NOT EXISTS voz_muse_pessoal VARCHAR(80) DEFAULT 'pt-BR-Francisca';

ALTER TABLE familialm.usuarios
    ADD COLUMN IF NOT EXISTS avatar_muse_pessoal JSONB DEFAULT '{"especie":"raposinha","corPrincipal":"#6366f1","corSecundaria":"#ec4899","olhos":"fofos_brilhantes","acessorio":"fones_ouvido","expressaoPadrao":"sorridente"}'::jsonb;

ALTER TABLE familialm.cofre_credenciais
    ADD COLUMN IF NOT EXISTS versao_criptografia VARCHAR(30) DEFAULT 'v1-aes256gcm';

-- 10.2 Metadados Zero-Knowledge & Políticas do Agente Muse por Família (Tenant)
CREATE TABLE IF NOT EXISTS familialm.seguranca_criptografia (
    familia_id UUID PRIMARY KEY REFERENCES familialm.familias(id) ON DELETE CASCADE,
    salt_b64 TEXT NOT NULL DEFAULT '',
    iteracoes INTEGER NOT NULL DEFAULT 310000,
    verificador_zk TEXT NOT NULL DEFAULT '',
    shred_salt_familia TEXT NOT NULL DEFAULT md5(random()::text || clock_timestamp()::text),
    modo_ia_soberana VARCHAR(40) NOT NULL DEFAULT 'hibrido_blindado', -- 'local_ollama', 'hibrido_blindado', 'nuvem_zero_treino'
    ollama_base_url TEXT DEFAULT 'https://ollama.raevan.com.br/v1',
    ollama_modelo VARCHAR(80) DEFAULT 'qwen3:8b',
    mascarar_pii BOOLEAN NOT NULL DEFAULT TRUE,
    exigir_aprovacao_acoes BOOLEAN NOT NULL DEFAULT TRUE,
    limite_aprovacao_financeira NUMERIC(12,2) NOT NULL DEFAULT 100.00,
    nome_agente VARCHAR(80) NOT NULL DEFAULT 'Ev',
    personalidade_agente VARCHAR(60) NOT NULL DEFAULT 'estrategista_acolhedor',
    voz_preferida VARCHAR(80) NOT NULL DEFAULT 'pt-BR-Francisca',
    avatar_estilo VARCHAR(40) NOT NULL DEFAULT 'corujinha',
    avatar_config JSONB NOT NULL DEFAULT '{"especie":"corujinha","corPrincipal":"#10b981","corSecundaria":"#3b82f6","olhos":"fofos_brilhantes","acessorio":"oculos_nerd","expressaoPadrao":"sorridente"}'::jsonb,
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

ALTER TABLE familialm.seguranca_criptografia
    ADD COLUMN IF NOT EXISTS avatar_config JSONB NOT NULL DEFAULT '{"especie":"corujinha","corPrincipal":"#10b981","corSecundaria":"#3b82f6","olhos":"fofos_brilhantes","acessorio":"oculos_nerd","expressaoPadrao":"sorridente"}'::jsonb;

ALTER TABLE familialm.seguranca_criptografia
    ADD COLUMN IF NOT EXISTS ha_base_url TEXT DEFAULT 'https://ha.raevan.com.br';

ALTER TABLE familialm.seguranca_criptografia
    ADD COLUMN IF NOT EXISTS ha_token_enc TEXT DEFAULT '';

ALTER TABLE familialm.usuarios
    ALTER COLUMN nome_muse_pessoal SET DEFAULT 'Ev';

ALTER TABLE familialm.seguranca_criptografia
    ALTER COLUMN nome_agente SET DEFAULT 'Ev';

UPDATE familialm.usuarios
SET nome_muse_pessoal = 'Ev'
WHERE nome_muse_pessoal IS NULL
   OR nome_muse_pessoal IN ('Meu Muse', 'Muse Pessoal', 'Muse', 'Eva');

UPDATE familialm.seguranca_criptografia
SET nome_agente = 'Ev'
WHERE nome_agente IN ('Muse Familiar', 'Muse da Casa', 'Muse', 'Eva');

-- 10.3 Memórias do Muse (Separadas por Escopo: 'pessoal' do Membro vs 'familia' da Casa)
CREATE TABLE IF NOT EXISTS familialm.muse_memorias (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE CASCADE,
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia', -- 'pessoal' ou 'familia'
    categoria VARCHAR(50) NOT NULL DEFAULT 'preferencia',
    conteudo TEXT NOT NULL,
    criptografado_e2ee BOOLEAN NOT NULL DEFAULT FALSE,
    origem VARCHAR(40) NOT NULL DEFAULT 'chat',
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_muse_memorias_escopo
    ON familialm.muse_memorias(familia_id, escopo, usuario_id, criado_em DESC);

-- 10.4 Missões & Planos de Ação em 2º Plano (Background Agent Missions)
CREATE TABLE IF NOT EXISTS familialm.muse_missoes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE SET NULL,
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia', -- 'pessoal' ou 'familia'
    criado_por_nome VARCHAR(120),
    titulo VARCHAR(255) NOT NULL,
    objetivo TEXT NOT NULL,
    status VARCHAR(40) NOT NULL DEFAULT 'em_andamento',
    tipo_missao VARCHAR(50) NOT NULL DEFAULT 'plano_acao',
    passos_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    resultado_final TEXT,
    origem VARCHAR(40) NOT NULL DEFAULT 'web',
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_muse_missoes_escopo
    ON familialm.muse_missoes(familia_id, escopo, usuario_id, criado_em DESC);

-- 10.5 Fila de Aprovação Humana (Human-in-the-Loop & Hierarquia Pais vs Filhos)
CREATE TABLE IF NOT EXISTS familialm.muse_aprovacoes (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    solicitante_usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE SET NULL,
    solicitante_nome VARCHAR(120),
    solicitante_perfil VARCHAR(40),
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia',
    missao_id UUID REFERENCES familialm.muse_missoes(id) ON DELETE SET NULL,
    tipo_acao VARCHAR(60) NOT NULL,
    titulo_acao VARCHAR(255) NOT NULL,
    descricao_impacto TEXT NOT NULL,
    nivel_risco VARCHAR(20) NOT NULL DEFAULT 'medio',
    payload_acao JSONB NOT NULL DEFAULT '{}'::jsonb,
    status VARCHAR(30) NOT NULL DEFAULT 'pendente',
    decidido_por VARCHAR(120),
    resultado_execucao TEXT,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    decidido_em TIMESTAMP WITH TIME ZONE
);

CREATE INDEX IF NOT EXISTS idx_muse_aprovacoes_familia_status
    ON familialm.muse_aprovacoes(familia_id, status, criado_em DESC);

-- 10.6 Muse Spaces (Espaços Sob Medida Pessoais ou da Família com Criptografia E2EE)
CREATE TABLE IF NOT EXISTS familialm.muse_espacos (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE CASCADE,
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia', -- 'pessoal' ou 'familia'
    titulo VARCHAR(200) NOT NULL,
    icone VARCHAR(20) NOT NULL DEFAULT '✨',
    cor_tema VARCHAR(30) NOT NULL DEFAULT '#10b981',
    descricao TEXT,
    prompt_origem TEXT,
    criptografado_e2ee BOOLEAN NOT NULL DEFAULT FALSE,
    dados_estruturados JSONB NOT NULL DEFAULT '{}'::jsonb,
    conteudo_e2ee TEXT,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL,
    atualizado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_muse_espacos_escopo
    ON familialm.muse_espacos(familia_id, escopo, usuario_id, atualizado_em DESC);

-- 10.7 Histórico de Conversas Criptografadas (Pessoal vs Família | Web, Android, Voz, WhatsApp)
CREATE TABLE IF NOT EXISTS familialm.muse_conversas (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE CASCADE,
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia', -- 'pessoal' ou 'familia'
    superficie VARCHAR(30) NOT NULL DEFAULT 'web',
    papel VARCHAR(20) NOT NULL,
    conteudo TEXT NOT NULL,
    criptografado_e2ee BOOLEAN NOT NULL DEFAULT FALSE,
    metadados JSONB NOT NULL DEFAULT '{}'::jsonb,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_muse_conversas_escopo
    ON familialm.muse_conversas(familia_id, escopo, usuario_id, superficie, criado_em DESC);

-- 10.8 Trilha de Auditoria Imutável Encadeada por Hash SHA-256 (Tamper-Evident Chain)
CREATE TABLE IF NOT EXISTS familialm.muse_auditoria_seguranca (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    sequencia BIGSERIAL,
    familia_id UUID NOT NULL REFERENCES familialm.familias(id) ON DELETE CASCADE,
    usuario_id UUID REFERENCES familialm.usuarios(id) ON DELETE SET NULL,
    escopo VARCHAR(20) NOT NULL DEFAULT 'familia',
    evento VARCHAR(80) NOT NULL,
    ator VARCHAR(120) NOT NULL DEFAULT 'muse_agent',
    resumo TEXT NOT NULL,
    hash_anterior VARCHAR(64) NOT NULL,
    hash_atual VARCHAR(64) NOT NULL,
    criado_em TIMESTAMP WITH TIME ZONE DEFAULT timezone('utc'::text, now()) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_muse_auditoria_familia_seq
    ON familialm.muse_auditoria_seguranca(familia_id, sequencia DESC);

-- 10.9 Triggers de Tenant e Políticas RLS Multi-Tenant
DO $$
DECLARE
    tbl TEXT;
    novas_tabelas TEXT[] := ARRAY[
        'seguranca_criptografia',
        'muse_memorias',
        'muse_missoes',
        'muse_aprovacoes',
        'muse_espacos',
        'muse_conversas',
        'muse_auditoria_seguranca'
    ];
BEGIN
    FOREACH tbl IN ARRAY novas_tabelas LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS trg_set_familia_id ON familialm.%I;', tbl);
        EXECUTE format(
            'CREATE TRIGGER trg_set_familia_id BEFORE INSERT ON familialm.%I FOR EACH ROW EXECUTE FUNCTION familialm.preencher_familia_id_trigger();',
            tbl
        );
        EXECUTE format('ALTER TABLE familialm.%I ENABLE ROW LEVEL SECURITY;', tbl);
        EXECUTE format('DROP POLICY IF EXISTS "Isolamento multi-tenant familia" ON familialm.%I;', tbl);
        EXECUTE format(
            'CREATE POLICY "Isolamento multi-tenant familia" ON familialm.%I
                FOR ALL
                TO anon, authenticated, service_role
                USING (
                    auth.role() = ''service_role''
                    OR familia_id IS NULL
                    OR familia_id = COALESCE(familialm.get_user_familia_id(), ''00000000-0000-0000-0000-000000000001''::UUID)
                )
                WITH CHECK (
                    auth.role() = ''service_role''
                    OR familia_id IS NULL
                    OR familia_id = COALESCE(familialm.get_user_familia_id(), ''00000000-0000-0000-0000-000000000001''::UUID)
                );',
            tbl
        );
    END LOOP;
END $$;

GRANT ALL ON ALL TABLES IN SCHEMA familialm TO anon, authenticated, service_role;
GRANT ALL ON ALL SEQUENCES IN SCHEMA familialm TO anon, authenticated, service_role;
NOTIFY pgrst, 'reload schema';
"""


def run_multitenant_migrations() -> Dict[str, Any]:
    if not settings.SUPABASE_DB_URL:
        return {
            "executado": False,
            "motivo": "SUPABASE_DB_URL não configurado no ambiente.",
        }

    try:
        engine = create_engine(settings.SUPABASE_DB_URL)
        with engine.begin() as conn:
            conn.execute(text(MULTITENANT_MIGRATION_SQL))
        logger.info("Migração multi-tenant aplicada com sucesso no schema familialm.")
        return {
            "executado": True,
            "mensagem": "Migração multi-tenant aplicada com sucesso no schema familialm.",
        }
    except Exception as e:
        logger.error(f"Erro ao executar migração multi-tenant: {e}")
        return {
            "executado": False,
            "erro": str(e),
        }
