import hashlib
import os
from dotenv import load_dotenv

load_dotenv()


def _derive_default_server_encryption_key() -> str:
    explicit = os.getenv("SERVER_ENCRYPTION_KEY", "").strip()
    if explicit:
        return explicit
    seed = "|".join(
        [
            "familia-os-muse-soberano-enclave-v2",
            os.getenv("SUPABASE_URL", "https://api-supabase.martel.page"),
            os.getenv("SUPABASE_SERVICE_ROLE_KEY", "familia-os-default-service-seed"),
            os.getenv("DEFAULT_FAMILIA_ID", "00000000-0000-0000-0000-000000000001"),
        ]
    )
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


class Settings:
    GOOGLE_API_KEY: str = os.getenv("GOOGLE_API_KEY", "")
    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    WEB_PORTAL_URL: str = os.getenv("WEB_PORTAL_URL", "https://familia.martel.page")
    SUPABASE_DB_URL: str = os.getenv("SUPABASE_DB_URL", "")
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "https://api-supabase.martel.page")
    SUPABASE_ANON_KEY: str = os.getenv(
        "SUPABASE_ANON_KEY",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6ImFub24iLCJleHAiOjE5ODM4MTI5OTZ9.CRXP1A7WOeoJeXxjNni43kdQwgnWNReilDMblYTn_I0",
    )
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv(
        "SUPABASE_SERVICE_ROLE_KEY",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZS1kZW1vIiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImV4cCI6MTk4MzgxMjk5Nn0.EGIM96RAZx35lJzdJsyH-qQwv8Hdp7fsn3W0YpN81IU",
    )
    SERVER_ENCRYPTION_KEY: str = _derive_default_server_encryption_key()
    OLLAMA_BASE_URL: str = os.getenv("OLLAMA_BASE_URL", "https://ollama.raevan.com.br/v1")
    OLLAMA_FALLBACK_URL: str = os.getenv("OLLAMA_FALLBACK_URL", "http://192.168.1.116:11434/v1")
    OLLAMA_DEFAULT_MODEL: str = os.getenv("OLLAMA_DEFAULT_MODEL", "qwen3:8b")
    WHISPER_PRIMARY_URL: str = os.getenv(
        "WHISPER_PRIMARY_URL",
        "https://ollama.raevan.com.br/v1/audio/transcriptions",
    )
    WHISPER_FALLBACK_URL: str = os.getenv(
        "WHISPER_FALLBACK_URL",
        "http://192.168.1.116:8092/v1/audio/transcriptions",
    )
    HA_BASE_URL: str = os.getenv("HA_BASE_URL", "https://ha.raevan.com.br")
    HA_FALLBACK_URL: str = os.getenv("HA_FALLBACK_URL", "http://192.168.1.116:8123")
    HA_TOKEN: str = os.getenv("HA_TOKEN", "")
    DEFAULT_FAMILIA_ID: str = "00000000-0000-0000-0000-000000000001"
    PORT: int = int(os.getenv("PORT", "8000"))

settings = Settings()
