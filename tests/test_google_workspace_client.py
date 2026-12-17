from app.agents.google_workspace_client import (
    _extract_plain_body_from_gmail_payload,
    is_calendar_query,
    is_email_query,
)
import base64


def test_deteccao_consultas_email_e_agenda():
    assert is_email_query("Ev, vê como estão meus e-mails não lidos hoje")
    assert is_email_query("Manda um email para maria@exemplo.com")
    assert is_email_query("Tem algo novo no meu Gmail?")
    assert not is_email_query("Apaga a luz da sala")

    assert is_calendar_query("O que tenho na minha agenda amanhã?")
    assert is_calendar_query("Quais os compromissos da semana?")
    assert not is_calendar_query("Quanto gastei no mercado?")


def test_extracao_corpo_texto_gmail():
    texto_original = "Olá Enrique, segue o comprovante da reunião de amanhã às 14h."
    b64 = base64.urlsafe_b64encode(texto_original.encode("utf-8")).decode("ascii").rstrip("=")
    payload = {
        "mimeType": "multipart/alternative",
        "parts": [
            {"mimeType": "text/plain", "body": {"data": b64}},
        ],
    }
    extraido = _extract_plain_body_from_gmail_payload(payload)
    assert "comprovante da reunião" in extraido
