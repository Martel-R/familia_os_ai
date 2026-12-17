from app.agents.ev_tts import (
    VOZ_PADRAO_ID,
    listar_vozes_ev,
    obter_perfil_voz,
    sanitizar_texto_para_fala,
)


def test_catalogo_vozes_fofinhas_ev():
    vozes = listar_vozes_ev()
    assert len(vozes) >= 5
    ids = {v["id"] for v in vozes}
    assert VOZ_PADRAO_ID in ids
    assert "mascote_kawaii" in ids
    assert obter_perfil_voz("inexistente")["id"] == VOZ_PADRAO_ID


def test_sanitizar_texto_para_fala_remove_markdown_e_emojis():
    bruto = "✨ **Olá, Enrique!** 💡 Desliguei a `luz da sala` • Tudo protegido com AES-256-GCM!"
    limpo = sanitizar_texto_para_fala(bruto)
    assert "**" not in limpo
    assert "`" not in limpo
    assert "✨" not in limpo
    assert "AES-256-GCM" not in limpo
    assert "Olá, Enrique!" in limpo
    assert "Desliguei a luz da sala" in limpo
