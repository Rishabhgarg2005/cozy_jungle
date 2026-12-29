"""Environment-driven configuration for Cozy Jungle Radio backend."""

from dataclasses import dataclass, field
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
AUDIO_DIR = STATIC_DIR / "audio"
INDEX_FILE = STATIC_DIR / "index.html"

# Load local .env for development without overriding Render/OS environment variables.
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

_VALID_LOG_LEVELS = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}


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
        # Browser Origin headers never include trailing slashes.
        origin = origin.rstrip("/")
        if origin and origin not in seen:
            seen.add(origin)
            cleaned.append(origin)
    return tuple(cleaned) if cleaned else ("*",)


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
    max_request_body_bytes: int
    trust_proxy_headers: bool
    public_base_url: str
    llm_model: str
    # Secrets are excluded from repr so they cannot be printed accidentally.
    llm_api_key: str = field(default="", repr=False)
    elevenlabs_api_key: str = field(default="", repr=False)


def load_settings() -> Settings:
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
        max_request_body_bytes=_parse_int(
            "MAX_REQUEST_BODY_BYTES", 16384, minimum=1024, maximum=1048576
        ),
        trust_proxy_headers=_parse_bool("TRUST_PROXY_HEADERS", False),
        public_base_url=os.getenv("PUBLIC_BASE_URL", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", "").strip(),
    )


settings = load_settings()