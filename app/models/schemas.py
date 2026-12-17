from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

class ItemExtraido(BaseModel):
    codigo_produto: Optional[str] = Field(
        default=None,
        description="Código numérico, código interno da loja ou código EAN/GTIN do produto impresso no cupom fiscal ao lado ou antes da descrição do item (ex: '7891000100103', '10452', '00234'). Se não houver código visível para o item, retorne null."
    )
    nome_produto: str = Field(description="Nome ou descrição do item comprado")
    quantidade: float = Field(default=1.0, description="Quantidade comprada do produto")
    valor_unitario: float = Field(description="Valor unitário ou total do item")
    categoria_sugerida: Optional[str] = Field(default="Geral", description="Categoria do item (ex: Alimentação, Limpeza, Farmácia)")

class ReciboExtraido(BaseModel):
    fornecedor: Optional[str] = Field(default=None, description="Nome do estabelecimento comercial ou supermercado")
    data_compra: Optional[str] = Field(default=None, description="Data da compra no formato AAAA-MM-DD se identificável")
    valor_total: float = Field(description="Valor total da compra / nota fiscal")
    itens: List[ItemExtraido] = Field(default_factory=list, description="Lista de todos os itens identificados no cupom")

class ItemContracheque(BaseModel):
    descricao: str = Field(description="Descrição da verba ou rubrica (ex: Salário Base, INSS, IRRF, Vale Refeição)")
    tipo: str = Field(description="'vencimento' se for provento/crédito, 'desconto' se for dedução")
    valor: float = Field(description="Valor numérico da rubrica")

class ContrachequeExtraido(BaseModel):
    fonte_pagadora: Optional[str] = Field(default=None, description="Nome do empregador, empresa ou órgão pagador")
    mes_ano_referencia: Optional[str] = Field(default=None, description="Mês e ano de competência (ex: 10/2026 ou Outubro/2026)")
    data_pagamento: Optional[str] = Field(default=None, description="Data de crédito ou pagamento no formato AAAA-MM-DD se legível")
    total_vencimentos: float = Field(description="Total bruto dos proventos/vencimentos")
    total_descontos: float = Field(description="Total geral de deduções e descontos")
    valor_liquido: float = Field(description="Valor líquido creditado ao trabalhador (vencimentos - descontos)")
    itens: List[ItemContracheque] = Field(default_factory=list, description="Lista discriminada das rubricas de vencimentos e descontos")

class TransacaoDocumento(BaseModel):
    data: Optional[str] = Field(default=None, description="Data da transação ou compra no formato AAAA-MM-DD se legível")
    descricao: str = Field(description="Nome do estabelecimento, favorecido ou descrição do lançamento")
    categoria_sugerida: Optional[str] = Field(default="Geral", description="Categoria provável (ex: Alimentação, Transporte, Lazer, Saúde, Serviços)")
    tipo: str = Field(default="despesa", description="'despesa' para compras/débitos/saídas ou 'receita' para créditos/entradas")
    valor: float = Field(description="Valor monetário positivo da transação")

class DocumentoFinanceiroExtraido(BaseModel):
    tipo_documento: str = Field(description="'fatura_cartao' para fatura de cartão de crédito ou 'extrato_bancario' para extrato de conta corrente/poupança")
    instituicao: Optional[str] = Field(default=None, description="Nome do banco ou emissor do cartão (ex: Nubank, Itaú, Inter, Bradesco)")
    periodo_referencia: Optional[str] = Field(default=None, description="Mês de referência ou período do extrato/fatura")
    data_vencimento_fatura: Optional[str] = Field(default=None, description="Data de vencimento da fatura do cartão no formato AAAA-MM-DD")
    valor_total: Optional[float] = Field(default=0.0, description="Valor total da fatura ou saldo final do extrato")
    transacoes: List[TransacaoDocumento] = Field(default_factory=list, description="Lista de todas as compras ou movimentações extraídas do documento")

class ChatRequest(BaseModel):
    pergunta: str = Field(description="Pergunta em linguagem natural sobre o inventário, manutenções ou contatos")
    familia_id: Optional[str] = Field(
        default="00000000-0000-0000-0000-000000000001",
        description="ID da família (tenant) para isolamento multi-tenant nas consultas SQL",
    )

class ChatResponse(BaseModel):
    resposta: str = Field(description="Resposta humanizada gerada pelo agente")
    consulta_realizada: Optional[str] = Field(default=None, description="Informações ou SQL de consulta utilizado")

class ItemResultadoLaboratorial(BaseModel):
    nome_parametro: str = Field(description="Nome do parâmetro medido (ex: Glicose em Jejum, Hemoglobina, Colesterol HDL, TSH, Plaquetas, Ureia, Creatinina, Leucócitos)")
    resultado: str = Field(description="Resultado medido em texto ou número (ex: '92', '14.2', 'Não reagente', 'Negativo', 'Normal', '120/80')")
    valor_numerico: Optional[float] = Field(default=None, description="Valor numérico float se mensurável (ex: 92.0, 14.2)")
    unidade: Optional[str] = Field(default="", description="Unidade de medida (ex: 'mg/dL', 'g/dL', '%', 'mcUI/mL', '/mm³', 'ng/mL')")
    valor_referencia: Optional[str] = Field(default=None, description="Valores de referência indicados no laudo (ex: '70 a 99 mg/dL', 'Não reagente')")
    status_resultado: Optional[str] = Field(default="normal", description="'normal', 'alterado_alto', 'alterado_baixo' ou 'observacao'")

class ExameIndividual(BaseModel):
    titulo_exame: str = Field(description="Nome do exame individual (ex: 'Hemograma Completo', 'Glicemia de Jejum', 'Perfil Lipídico', 'Função Renal', 'TSH e Hormônios', 'Vitamina D', 'Urina Tipo 1')")
    data_exame: Optional[str] = Field(default=None, description="Data da realização do exame no formato AAAA-MM-DD")
    conclusao_ou_interpretacao: Optional[str] = Field(default=None, description="Interpretação, impressão diagnóstica ou conclusão clínica deste exame")
    resultados: List[ItemResultadoLaboratorial] = Field(default_factory=list, description="Lista completa de parâmetros e analitos medidos neste exame")

class ExameMedicoExtraido(BaseModel):
    paciente_nome: Optional[str] = Field(default=None, description="Nome do paciente identificado no laudo")
    data_geral: Optional[str] = Field(default=None, description="Data geral do laudo ou liberação no formato AAAA-MM-DD")
    laboratorio_ou_clinica: Optional[str] = Field(default=None, description="Nome do laboratório, hospital ou clínica (ex: Fleury, Dasa, Sabin)")
    medico_solicitante: Optional[str] = Field(default=None, description="Nome do médico solicitante ou responsável técnico")
    resumo_geral: Optional[str] = Field(default=None, description="Resumo ou conclusão geral dos achados clínicos")
    exames: List[ExameIndividual] = Field(default_factory=list, description="Lista de TODOS os exames laboratoriais ou médicos identificados no arquivo")

class AvaliacaoClinicaRequest(BaseModel):
    usuario_id: str
    nome_usuario: str
    tipo_sanguineo: Optional[str] = None
    alergias: Optional[str] = None
    medicamentos_continuos: Optional[str] = None
    remedios_ativos: List[str] = Field(default_factory=list)
    historico_exames: List[dict] = Field(default_factory=list)
    metricas_recentes: List[dict] = Field(default_factory=list)

class AvaliacaoClinicaResponse(BaseModel):
    resumo_clinico: str = Field(description="Síntese clínica e preventiva dos achados laboratoriais, métricas e histórico de saúde, destacando tendências e possíveis problemas a investigar.")
    orientacoes_medico: str = Field(description="Guia prático com perguntas-chave, tópicos prioritários e condutas para a família conversar com o médico na próxima consulta.")
    nivel_alerta: str = Field(default="normal", description="'baixo', 'moderado' ou 'alto'")


# =====================================================================
# SCHEMAS DO MOTOR AGÊNTICO MUSE SOBERANO v2.0
# =====================================================================

class MuseConfigRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    ator: Optional[str] = Field(default="usuario_familia")
    salt_b64: Optional[str] = None
    iteracoes: Optional[int] = None
    verificador_zk: Optional[str] = None
    modo_ia_soberana: Optional[str] = None
    ollama_base_url: Optional[str] = None
    ollama_modelo: Optional[str] = None
    mascarar_pii: Optional[bool] = None
    exigir_aprovacao_acoes: Optional[bool] = None
    limite_aprovacao_financeira: Optional[float] = None
    nome_agente: Optional[str] = None
    personalidade_agente: Optional[str] = None
    voz_preferida: Optional[str] = None
    avatar_estilo: Optional[str] = None
    avatar_config: Optional[Dict[str, Any]] = None
    nome_muse_pessoal: Optional[str] = None
    voz_muse_pessoal: Optional[str] = None
    avatar_muse_pessoal: Optional[Dict[str, Any]] = None
    perfil_pessoal: Optional[Dict[str, Any]] = None
    ha_base_url: Optional[str] = None
    ha_token: Optional[str] = None


class MuseHomeControlRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    acao: str = Field(default="toggle", description="'turn_on', 'turn_off', 'toggle', 'open_cover', 'close_cover'")
    alvo: str = Field(description="entity_id ou nome do dispositivo (ex: 'switch.luz_da_sala_switch_1' ou 'luz da lateral')")
    temperatura: Optional[float] = None


class MuseAgentRequest(BaseModel):
    mensagem: str
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    usuario_nome: Optional[str] = Field(default="Membro da Família")
    usuario_perfil: Optional[str] = Field(default="pai_admin")
    escopo: str = Field(default="familia", description="'pessoal' ou 'familia'")
    superficie: str = Field(default="web", description="'web', 'android', 'voz' ou 'whatsapp'")
    modo_ia: Optional[str] = None
    incluir_audio_tts: bool = False
    voz_id: Optional[str] = None


class OpenFinanceSyncRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    mes: Optional[str] = Field(default=None, description="YYYY-MM (padrão: mês atual)")
    trigger_pluggy: bool = Field(
        default=False,
        description="Se true, aciona refresh nas conexões Pluggy antes de importar",
    )


class OpenFinanceConfigRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    base_url: str = Field(default="https://bank.raevan.com.br")
    workspace_id: str
    pat_token: Optional[str] = None


class MuseApprovalDecideRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    decisao: str = Field(description="'aprovar' ou 'recusar'")
    decidido_por: Optional[str] = Field(default="Administrador da Família")
    perfil_decisor: str = Field(default="pai_admin")


class MuseMissionCreateRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    escopo: str = Field(default="familia")
    criado_por_nome: Optional[str] = Field(default="Família")
    titulo: Optional[str] = None
    objetivo: str
    tipo_missao: str = Field(default="plano_acao")
    origem: str = Field(default="web")


class MuseSpaceCreateRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    escopo: str = Field(default="familia")
    prompt: Optional[str] = None
    prompt_origem: Optional[str] = None
    titulo: Optional[str] = None
    icone: Optional[str] = None
    cor_tema: Optional[str] = None
    descricao: Optional[str] = None
    criptografado_e2ee: bool = False
    dados_estruturados: Optional[Dict[str, Any]] = None
    conteudo_e2ee: Optional[str] = None
    checklist: Optional[List[Dict[str, Any]]] = None
    orcamento_meta: Optional[float] = None
    notas: Optional[str] = None


class MuseSpaceUpdateRequest(BaseModel):
    familia_id: Optional[str] = None
    usuario_id: Optional[str] = None
    titulo: Optional[str] = None
    icone: Optional[str] = None
    cor_tema: Optional[str] = None
    descricao: Optional[str] = None
    criptografado_e2ee: Optional[bool] = None
    dados_estruturados: Optional[Dict[str, Any]] = None
    conteudo_e2ee: Optional[str] = None


class MuseMemoryCreateRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    escopo: str = Field(default="familia")
    categoria: str = Field(default="preferencia")
    conteudo: str
    criptografado_e2ee: bool = False
    origem: str = Field(default="manual")


class MuseCryptoShredRequest(BaseModel):
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    alvo: str = Field(default="pessoal", description="'pessoal' ou 'familia'")
    ator: Optional[str] = Field(default="usuario_soberano")


class MuseTtsRequest(BaseModel):
    texto: str
    voz_id: Optional[str] = Field(default="fofinha_doce")
    familia_id: Optional[str] = Field(default="00000000-0000-0000-0000-000000000001")
    usuario_id: Optional[str] = None
    escopo: Optional[str] = Field(default="familia")
