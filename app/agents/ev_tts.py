from collections import OrderedDict
import hashlib
import re
from typing import Dict, List

import edge_tts

VOZ_PADRAO_ID = "fofinha_doce"

CATALOGO_VOZES_EV: List[Dict[str, str]] = [
    {
        "id": "fofinha_doce",
        "nome": "Mel",
        "emoji": "🌸",
        "subtitulo": "Fofinha & Doce (Padrão)",
        "voice": "pt-BR-FranciscaNeural",
        "rate": "+8%",
        "pitch": "+18Hz",
        "frase_previa": "Oii família! Eu sou a Ev, com a minha voz nova bem fofinha e carinhosa!",
    },
    {
        "id": "mascote_kawaii",
        "nome": "Pipoca",
        "emoji": "🎀",
        "subtitulo": "Mascotinha Kawaii",
        "voice": "en-US-AvaMultilingualNeural",
        "rate": "+9%",
        "pitch": "+24Hz",
        "frase_previa": "Oii! Eu sou a Ev mascotinha! Prontinha pra cuidar da nossa casa!",
    },
    {
        "id": "jovem_animada",
        "nome": "Bia",
        "emoji": "✨",
        "subtitulo": "Jovem & Animada",
        "voice": "pt-BR-ThalitaMultilingualNeural",
        "rate": "+8%",
        "pitch": "+14Hz",
        "frase_previa": "Oi pessoal! Aqui é a Ev! O que vamos organizar juntos hoje?",
    },
    {
        "id": "meiga_suave",
        "nome": "Luna",
        "emoji": "💖",
        "subtitulo": "Meiga & Calminha",
        "voice": "en-US-EmmaMultilingualNeural",
        "rate": "+4%",
        "pitch": "+12Hz",
        "frase_previa": "Olá! Eu sou a Ev. Estou aqui pertinho sempre que você precisar.",
    },
    {
        "id": "natural_clara",
        "nome": "Clara",
        "emoji": "🌿",
        "subtitulo": "Natural & Simpática",
        "voice": "pt-BR-FranciscaNeural",
        "rate": "+5%",
        "pitch": "+6Hz",
        "frase_previa": "Olá família! Tudo certinho por aqui, pode contar comigo!",
    },
]

_MAPA_VOZES: Dict[str, Dict[str, str]] = {v["id"]: v for v in CATALOGO_VOZES_EV}
_CACHE_AUDIO_LRU: "OrderedDict[str, bytes]" = OrderedDict()
_LIMITE_CACHE_LRU = 96

_REGEX_EMOJI = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0001F1E6-\U0001F1FF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)


def listar_vozes_ev() -> List[Dict[str, str]]:
    return [
        {
            "id": v["id"],
            "nome": v["nome"],
            "emoji": v["emoji"],
            "subtitulo": v["subtitulo"],
            "frase_previa": v["frase_previa"],
        }
        for v in CATALOGO_VOZES_EV
    ]


def obter_perfil_voz(voz_id: str | None) -> Dict[str, str]:
    if not voz_id:
        return _MAPA_VOZES[VOZ_PADRAO_ID]
    return _MAPA_VOZES.get(voz_id.strip().lower(), _MAPA_VOZES[VOZ_PADRAO_ID])


def sanitizar_texto_para_fala(texto: str, max_chars: int = 620) -> str:
    if not texto:
        return ""
    limpo = _REGEX_EMOJI.sub(" ", texto)
    limpo = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", limpo)
    limpo = re.sub(r"[*_`#~>|]+", " ", limpo)
    limpo = re.sub(r"^\s*[-•]\s*", "", limpo, flags=re.MULTILINE)
    limpo = re.sub(r"\bAES-256-GCM\b", "", limpo, flags=re.IGNORECASE)
    limpo = re.sub(r"\s+", " ", limpo).strip()
    if len(limpo) > max_chars:
        corte = limpo[:max_chars]
        ultimo_ponto = max(corte.rfind("."), corte.rfind("!"), corte.rfind("?"))
        if ultimo_ponto > 120:
            limpo = corte[: ultimo_ponto + 1]
        else:
            limpo = corte.rsplit(" ", 1)[0] + "."
    return limpo


def dividir_primeira_frase_para_streaming(texto: str) -> tuple[str, str]:
    limpo = sanitizar_texto_para_fala(texto)
    if not limpo:
        return "", ""
    if len(limpo) <= 130:
        return limpo, ""
    m = re.search(r"^(.{20,175}?[.!?])(?:\s+|$)(.*)$", limpo)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    corte = limpo[:140].rsplit(" ", 1)[0].strip()
    resto = limpo[len(corte) :].strip()
    return corte, resto


async def sintetizar_voz_ev_mp3(texto: str, voz_id: str | None = None) -> bytes:
    perfil = obter_perfil_voz(voz_id)
    texto_limpo = sanitizar_texto_para_fala(texto)
    if not texto_limpo:
        return b""

    chave = hashlib.sha256(f"{perfil['id']}|{texto_limpo}".encode("utf-8")).hexdigest()
    if chave in _CACHE_AUDIO_LRU:
        _CACHE_AUDIO_LRU.move_to_end(chave)
        return _CACHE_AUDIO_LRU[chave]

    tentativas = [
        (perfil["voice"], perfil["rate"], perfil["pitch"]),
        ("pt-BR-FranciscaNeural", "+8%", "+18Hz"),
    ]

    ultimo_erro: Exception | None = None
    for voice_name, rate, pitch in tentativas:
        try:
            comm = edge_tts.Communicate(
                texto_limpo,
                voice=voice_name,
                rate=rate,
                pitch=pitch,
            )
            partes: List[bytes] = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    partes.append(chunk["data"])
            audio_bytes = b"".join(partes)
            if audio_bytes:
                _CACHE_AUDIO_LRU[chave] = audio_bytes
                if len(_CACHE_AUDIO_LRU) > _LIMITE_CACHE_LRU:
                    _CACHE_AUDIO_LRU.popitem(last=False)
                return audio_bytes
        except Exception as exc:
            ultimo_erro = exc

    if ultimo_erro:
        raise ultimo_erro
    return b""
