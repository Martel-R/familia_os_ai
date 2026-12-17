from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from app.models.schemas import (
    ReciboExtraido,
    ContrachequeExtraido,
    DocumentoFinanceiroExtraido,
    ExameMedicoExtraido,
    AvaliacaoClinicaRequest,
    AvaliacaoClinicaResponse,
    ChatRequest,
    ChatResponse,
)
from app.agents.ocr_agent import ocr_agent
from app.agents.sql_agent import sql_agent
from app.db_migrations import run_multitenant_migrations
from app.muse_router import muse_router

app = FastAPI(
    title="Familia OS - Muse Soberano & Agente IA",
    description="Motor Agêntico Soberano Multi-Tenant (Chave Pessoal/Família, Enclave AES-256-GCM, PII Shield, Hash-Chain Audit, Faster-Whisper GPU e OCR).",
    version="2.0.0"
)

app.include_router(muse_router)

@app.on_event("startup")
def on_startup():
    run_multitenant_migrations()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/")
def health_check():
    return {
        "servico": "Familia OS - Agente IA",
        "status": "online",
        "versao": "2.0.0",
        "endpoints": {
            "ocr_cupom": "/api/ocr/receipt",
            "ocr_contracheque": "/api/ocr/payslip",
            "ocr_documento_financeiro": "/api/ocr/financial-doc",
            "chat_sql": "/api/chat",
            "muse_overview": "/api/muse/overview",
            "muse_agent": "/api/muse/agent",
            "muse_transcribe": "/api/muse/transcribe",
            "muse_audit": "/api/muse/security/verify-audit",
            "docs": "/docs"
        }
    }

@app.post("/api/ocr/receipt", response_model=ReciboExtraido, summary="OCR de Cupom Fiscal com Visão Computacional")
async def extrair_cupom(file: UploadFile = File(...), familia_id: str = None):
    """
    Recebe o upload de foto de cupom fiscal (JPEG/PNG) e utiliza o Gemini 4 Argon
    para extrair fornecedor, data, valor total e itens discriminados (com código do produto
    e reconciliação prioritária pelo catálogo da família por código + fornecedor).
    """
    if not (file.content_type.startswith("image/") or file.content_type == "application/pdf"):
        raise HTTPException(status_code=400, detail="O arquivo deve ser uma imagem ou PDF.")

    try:
        conteudo_bytes = await file.read()
        return ocr_agent.processar_recibo(
            conteudo_bytes,
            mime_type=file.content_type or "image/jpeg",
            familia_id=familia_id,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao processar cupom: {str(e)}")

@app.post("/api/ocr/payslip", response_model=ContrachequeExtraido, summary="Extração Inteligente de Contracheque / Holerite")
async def extrair_contracheque(file: UploadFile = File(...)):
    """
    Recebe o upload de contracheque (PDF ou imagem) e extrai:
    - Empregador / Fonte pagadora
    - Mês e ano de competência
    - Salário bruto, total de descontos e valor líquido
    - Rubricas discriminadas
    """
    content_type = file.content_type or "application/pdf"
    if not (content_type == "application/pdf" or content_type.startswith("image/")):
        raise HTTPException(status_code=400, detail="Formato inválido. Envie um arquivo PDF ou imagem (PNG/JPEG).")

    try:
        conteudo_bytes = await file.read()
        return ocr_agent.processar_contracheque(conteudo_bytes, mime_type=content_type)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao processar contracheque: {str(e)}")

@app.post(
    "/api/ocr/financial-doc",
    response_model=DocumentoFinanceiroExtraido,
    summary="Extração de Extratos Bancários e Faturas de Cartão",
)
async def extrair_documento_financeiro(file: UploadFile = File(...)):
    """
    Recebe o upload de fatura de cartão de crédito ou extrato bancário (PDF ou imagem)
    e extrai todas as compras e movimentações individuais para conciliação no fluxo de caixa.
    """
    content_type = file.content_type or "application/pdf"
    if not (content_type == "application/pdf" or content_type.startswith("image/")):
        raise HTTPException(status_code=400, detail="Formato inválido. Envie um arquivo PDF ou imagem (PNG/JPEG).")

    try:
        conteudo_bytes = await file.read()
        return ocr_agent.processar_documento_financeiro(conteudo_bytes, mime_type=content_type)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao processar documento financeiro: {str(e)}")

@app.post(
    "/api/ocr/medical-exam",
    response_model=ExameMedicoExtraido,
    summary="Extração Inteligente de Exames e Laudos Médicos com IA",
)
async def extrair_exame_medico(file: UploadFile = File(...)):
    """
    Recebe laudo ou exame médico (PDF ou imagem) e extrai com IA:
    - Paciente
    - Data do exame
    - Laboratório / Clínica e Médico
    - Título do exame
    - Conclusão médica
    - Métricas laboratoriais (glicose, colesterol, hemograma, etc.)
    """
    content_type = file.content_type or "application/pdf"
    if not (content_type == "application/pdf" or content_type.startswith("image/")):
        raise HTTPException(status_code=400, detail="Formato inválido. Envie um arquivo PDF ou imagem (PNG/JPEG).")

    try:
        conteudo_bytes = await file.read()
        return ocr_agent.processar_exame_medico(conteudo_bytes, mime_type=content_type)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao processar exame médico: {str(e)}")

@app.post(
    "/api/health/clinical-assessment",
    response_model=AvaliacaoClinicaResponse,
    summary="Avaliação Clínica Integrativa e Guia para Próxima Consulta Médica",
)
async def gerar_avaliacao_clinica(requisicao: AvaliacaoClinicaRequest):
    """
    Analisa o histórico de exames, laudos, métricas vitais e medicamentos de um paciente
    e sintetiza um resumo clínico com possíveis problemas a investigar e orientações
    diretas para a família levar e conversar com o médico na consulta.
    """
    try:
        return ocr_agent.gerar_avaliacao_clinica(requisicao)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro ao gerar avaliação clínica com IA: {str(e)}")

@app.post("/api/chat", response_model=ChatResponse, summary="Consulta conversacional multi-tenant ao inventário e rotinas (Text-to-SQL)")
async def conversar_com_banco(requisicao: ChatRequest):
    """
    Recebe uma pergunta em linguagem natural e consulta o schema 'familialm' no PostgreSQL via Gemini,
    filtrando pelo tenant (familia_id).
    """
    if not requisicao.pergunta.strip():
        raise HTTPException(status_code=400, detail="A pergunta não pode estar vazia.")

    resultado = sql_agent.responder(requisicao.pergunta, familia_id=requisicao.familia_id)
    return ChatResponse(
        resposta=resultado["resposta"],
        consulta_realizada=resultado.get("consulta_realizada")
    )

@app.post("/api/admin/migrate-multitenant", summary="Executa migração multi-tenant idempotente no schema familialm")
async def aplicar_migracao_multitenant():
    return run_multitenant_migrations()
