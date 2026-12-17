import re
from typing import Tuple

_RE_EXPLICIT_SECRET = re.compile(
    r"(?i)\b(senha|password|passwd|api[_-]?key|access[_-]?token|secret[_-]?key|token|bearer)\b"
    r"(\s*(?:[:=]|é|eh)\s*|\s+(?=(?:sk-|ghp_|AIza|eyJ|[A-Za-z0-9_\-\.]{16,})))"
    r"([^\s,;\"'\n]{4,})"
)

_RE_STANDALONE_TOKENS = re.compile(
    r"\b(?:"
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|AIza[0-9A-Za-z_\-]{25,}"
    r")\b"
)

_RE_CARD = re.compile(
    r"(?<!\d)(?:\d{4}[\s\-]){3}\d{1,4}(?!\d)|(?<!\d)\d{13,16}(?!\d)"
)

_RE_CPF = re.compile(
    r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{3}\.?\d{3}\.?\d{3}-?\d{2})(?!\d)"
)

_RE_PIX_EXPLICIT = re.compile(
    r"(?i)\b(chave\s+pix|pix)\s*(?:[:=]|é|eh)?\s*"
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"
    r"|\+?\d{10,14})"
)


def sanitize_pii(texto: str) -> Tuple[str, int]:
    if not texto:
        return ("", 0)

    total_mascarados = 0
    limpo = texto

    def _mask_explicit_secret(match: re.Match) -> str:
        nonlocal total_mascarados
        rotulo = match.group(1)
        separador = match.group(2)
        valor = match.group(3)
        if valor.startswith("[") and valor.endswith("]"):
            return match.group(0)
        total_mascarados += 1
        tag = "[SENHA_PROTEGIDA]" if rotulo.lower() in ("senha", "password", "passwd") else "[TOKEN_PROTEGIDO]"
        return f"{rotulo}{separador}{tag}"

    def _mask_standalone(tag: str):
        def _repl(match: re.Match) -> str:
            nonlocal total_mascarados
            total_mascarados += 1
            return tag
        return _repl

    def _mask_pix(match: re.Match) -> str:
        nonlocal total_mascarados
        rotulo = match.group(1)
        total_mascarados += 1
        return f"{rotulo}: [PIX_PROTEGIDO]"

    limpo = _RE_EXPLICIT_SECRET.sub(_mask_explicit_secret, limpo)
    limpo = _RE_STANDALONE_TOKENS.sub(_mask_standalone("[TOKEN_PROTEGIDO]"), limpo)
    limpo = _RE_CARD.sub(_mask_standalone("[CARTAO_PROTEGIDO]"), limpo)
    limpo = _RE_CPF.sub(_mask_standalone("[CPF_PROTEGIDO]"), limpo)
    limpo = _RE_PIX_EXPLICIT.sub(_mask_pix, limpo)

    return (limpo, total_mascarados)
