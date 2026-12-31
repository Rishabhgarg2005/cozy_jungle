"""Environment-driven configuration for Cozy Jungle Radio backend."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
AUDIO_DIR = STATIC_DIR / "audio"
UPLOADS_DIR = STATIC_DIR / "uploads"
INDEX_FILE = STATIC_DIR / "index.html"

# Load local .env for development without overriding Render/OS environment variables.
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

_VALID_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
_MULTIPART_OVERHEAD_BYTES = 1024 * 1024


def _parse_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"Environment variable {name} must be between {minimum} and {maximum}")
    return value


def _parse_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number") from exc
    if not (minimum <= value <= maximum):
        raise ValueError(f"Environment variable {name} must be between {minimum} and {maximum}")
    return value


def _parse_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Environment variable {name} must be a boolean (true/false)")


def _parse_origins(raw: str | None) -> tuple[str, ...]:
    if raw is None or raw.strip() == "":
        return ("*",)
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw.split(","):
        origin = item.strip()
        if not origin:
            continue
        if origin == "*":
            return ("*",)
        origin = origin.rstrip("/")
        if origin and origin not in seen:
            seen.add(origin)
            cleaned.append(origin)
    return tuple(cleaned) if cleaned else ("*",)


def _parse_public_base_url(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return ""
    value = raw.strip().rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.query
        or parsed.fragment
        or len(value) > 400
    ):
        raise ValueError(
            "PUBLIC_BASE_URL must be empty or a valid http(s) base URL without query/fragment"
        )
    return value


def _parse_log_level(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return "INFO"
    level = raw.strip().upper()
    return level if level in _VALID_LOG_LEVELS else "INFO"


@dataclass(frozen=True)
class Settings:
    app_env: str
    log_level: str
    port: int
    cors_origins: tuple[str, ...]
    ai_timeout_seconds: float
    elevenlabs_timeout_seconds: float
    audio_rate_limit_per_sec: int
    upload_rate_limit_per_min: int
    max_request_body_bytes: int
    max_upload_bytes: int
    max_upload_request_bytes: int
    max_uploaded_files: int
    max_upload_storage_mb: int
    trust_proxy_headers: bool
    public_base_url: str
    llm_model: str
    # Secrets are excluded from repr so they cannot be printed accidentally.
    llm_api_key: str = field(default="", repr=False)
    elevenlabs_api_key: str = field(default="", repr=False)


def load_settings() -> Settings:
    max_upload_bytes = _parse_int(
        "MAX_UPLOAD_BYTES", 15 * 1024 * 1024, minimum=1024, maximum=50 * 1024 * 1024
    )
    return Settings(
        app_env=os.getenv("APP_ENV", "production").strip().lower() or "production",
        log_level=_parse_log_level(os.getenv("LOG_LEVEL")),
        port=_parse_int("PORT", 8000, minimum=1, maximum=65535),
        cors_origins=_parse_origins(os.getenv("CORS_ORIGINS", "*")),
        ai_timeout_seconds=_parse_float(
            "AI_TIMEOUT_SECONDS", 5.0, minimum=0.5, maximum=30.0
        ),
        elevenlabs_timeout_seconds=_parse_float(
            "ELEVENLABS_TIMEOUT_SECONDS", 5.0, minimum=0.5, maximum=30.0
        ),
        audio_rate_limit_per_sec=_parse_int(
            "AUDIO_RATE_LIMIT_PER_SEC", 20, minimum=1, maximum=200
        ),
        upload_rate_limit_per_min=_parse_int(
            "UPLOAD_RATE_LIMIT_PER_MIN", 10, minimum=1, maximum=60
        ),
        max_request_body_bytes=_parse_int(
            "MAX_REQUEST_BODY_BYTES", 16384, minimum=1024, maximum=1048576
        ),
        max_upload_bytes=max_upload_bytes,
        max_upload_request_bytes=max_upload_bytes + _MULTIPART_OVERHEAD_BYTES,
        max_uploaded_files=_parse_int("MAX_UPLOADED_FILES", 20, minimum=1, maximum=100),
        max_upload_storage_mb=_parse_int("MAX_UPLOAD_STORAGE_MB", 100, minimum=15, maximum=500),
        trust_proxy_headers=_parse_bool("TRUST_PROXY_HEADERS", False),
        public_base_url=_parse_public_base_url(os.getenv("PUBLIC_BASE_URL")),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", "").strip(),
    )


settings = load_settings()