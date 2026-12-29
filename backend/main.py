"""FastAPI backend for Cozy Jungle Radio."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import logging
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from atmosphere import AtmosphereError, get_atmosphere, get_fallback_atmosphere
from config import AUDIO_DIR, INDEX_FILE, settings
from presets import DEFAULT_MOOD, get_preset
from schemas import (
    AtmosphereOutput,
    AudioLevelRequest,
    HealthResponse,
    OkResponse,
    SelectMoodRequest,
    SelectRequest,
    StateResponse,
)
from state import state_manager


def _configure_logging() -> logging.Logger:
    formatter = logging.Formatter(
        fmt="%(asctime)sZ | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )
    formatter.converter = time.gmtime

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.setLevel(settings.log_level)
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    return logging.getLogger("cozy_jungle_radio")


logger = _configure_logging()

_SAFE_AUDIO_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_ALLOWED_AUDIO_MEDIA_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
}
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
_MAX_AI_WORKERS = 4


def _sanitize_log_value(value: object, max_len: int = 200) -> str:
    text = str(value)
    cleaned = "".join(
        ch if 32 <= ord(ch) < 127 else "?" for ch in text[:max_len]
    )
    return cleaned


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"Unsupported JSON constant: {token}")


def _clean_validation_errors(exc: ValidationError | RequestValidationError) -> list[dict[str, str]]:
    return [
        {
            "field": ".".join(str(part) for part in err.get("loc", ())),
            "message": str(err.get("msg", "Invalid value")),
            "type": str(err.get("type", "validation_error")),
        }
        for err in exc.errors()
    ]


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-IP sliding window rate limiter with bounded memory."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float = 1.0,
        max_tracked_ips: int = 2000,
    ) -> None:
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._max_tracked_ips = max_tracked_ips
        self._buckets: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._check_count = 0

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self._window_seconds
        with self._lock:
            self._check_count += 1
            if self._check_count >= 500 or len(self._buckets) >= self._max_tracked_ips:
                self._prune_locked(cutoff)
                self._check_count = 0

            bucket = self._buckets.get(key)
            if bucket is None:
                # Fail closed rather than growing memory unboundedly under active IP churn.
                if len(self._buckets) >= self._max_tracked_ips:
                    return False
                bucket = deque()
                self._buckets[key] = bucket

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_requests:
                return False

            bucket.append(now)
            return True

    def _prune_locked(self, cutoff: float) -> None:
        stale_keys = [
            ip
            for ip, timestamps in self._buckets.items()
            if not timestamps or timestamps[-1] <= cutoff
        ]
        for ip in stale_keys:
            del self._buckets[ip]


audio_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.audio_rate_limit_per_sec,
    window_seconds=1.0,
)


def _client_ip_from_headers_and_client(
    headers: Headers, client: tuple[str, int] | None
) -> str:
    if settings.trust_proxy_headers:
        forwarded_for = headers.get("x-forwarded-for", "")
        if forwarded_for:
            # Rightmost entry is the address appended by the closest trusted proxy.
            parts = [part.strip() for part in forwarded_for.split(",") if part.strip()]
            if parts:
                return _sanitize_log_value(parts[-1], max_len=64)
    if client and client[0]:
        return _sanitize_log_value(client[0], max_len=64)
    return "unknown"


def _get_client_ip(request: Request) -> str:
    return _client_ip_from_headers_and_client(request.headers, request.client)


def _apply_security_headers(headers: MutableHeaders) -> None:
    headers.setdefault("x-content-type-options", "nosniff")
    headers.setdefault("x-frame-options", "DENY")
    headers.setdefault("referrer-policy", "strict-origin-when-cross-origin")


class RequestGuardMiddleware:
    """Pure ASGI middleware for body caps (incl. chunked), security headers, and logging."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        method = scope.get("method", "GET")
        path = _sanitize_log_value(scope.get("path", "/"))
        headers = Headers(scope=scope)
        client_ip = _client_ip_from_headers_and_client(headers, scope.get("client"))
        status_code = 500
        response_started = False

        async def send_error(code: int, detail: str) -> None:
            nonlocal status_code, response_started
            status_code = code
            response = JSONResponse(status_code=code, content={"detail": detail})
            _apply_security_headers(MutableHeaders(raw=response.raw_headers))
            response_started = True
            await response(scope, receive, send)

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                _apply_security_headers(MutableHeaders(scope=message))
            await send(message)

        inner_receive = receive
        try:
            if method in _BODY_METHODS:
                content_length_values = headers.getlist("content-length")
                if content_length_values:
                    unique_lengths = {v.strip() for v in content_length_values}
                    if len(unique_lengths) > 1:
                        await send_error(400, "Conflicting Content-Length headers")
                        return
                    raw_len = next(iter(unique_lengths))
                    try:
                        declared_length = int(raw_len)
                    except ValueError:
                        await send_error(400, "Invalid Content-Length header")
                        return
                    if declared_length < 0:
                        await send_error(400, "Invalid Content-Length header")
                        return
                    if declared_length > self.max_body_bytes:
                        await send_error(413, "Request body too large")
                        return

                # Buffer up to max_body_bytes + 1 so chunked bodies cannot bypass the cap.
                chunks: list[bytes] = []
                total_bytes = 0
                while True:
                    message = await receive()
                    if message["type"] == "http.disconnect":
                        return
                    chunk = message.get("body", b"")
                    total_bytes += len(chunk)
                    if total_bytes > self.max_body_bytes:
                        await send_error(413, "Request body too large")
                        return
                    chunks.append(chunk)
                    if not message.get("more_body", False):
                        break

                buffered_body = b"".join(chunks)
                body_replayed = False

                async def replay_receive() -> Message:
                    nonlocal body_replayed
                    if not body_replayed:
                        body_replayed = True
                        return {
                            "type": "http.request",
                            "body": buffered_body,
                            "more_body": False,
                        }
                    return await receive()

                inner_receive = replay_receive

            await self.app(scope, inner_receive, send_wrapper)
        except Exception:
            logger.exception("Unhandled error method=%s path=%s", method, path)
            if response_started:
                raise
            await send_error(500, "Internal server error")
        finally:
            duration_ms = (time.perf_counter() - start) * 1000.0
            # Log sanitized path only (no query strings, headers, or bodies) to avoid secret leaks.
            logger.info(
                "method=%s path=%s status=%d duration_ms=%.2f client=%s",
                method,
                path,
                status_code,
                duration_ms,
                client_ip,
            )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.warning("Could not ensure static/audio directory exists")

    executor = ThreadPoolExecutor(
        max_workers=_MAX_AI_WORKERS, thread_name_prefix="atmosphere"
    )
    app.state.ai_executor = executor
    app.state.ai_slot_semaphore = threading.BoundedSemaphore(_MAX_AI_WORKERS)
    logger.info(
        "Cozy Jungle Radio backend started (env=%s, ai_timeout=%.1fs, audio_rate_limit=%d/s)",
        settings.app_env,
        settings.ai_timeout_seconds,
        settings.audio_rate_limit_per_sec,
    )
    try:
        yield
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        logger.info("Cozy Jungle Radio backend stopped")


app = FastAPI(
    title="Cozy Jungle Radio API",
    version="1.0.0",
    lifespan=lifespan,
)

# Register CORSMiddleware last so it executes outermost and attaches CORS headers
# even on 400/413/500 responses returned by RequestGuardMiddleware.
app.add_middleware(RequestGuardMiddleware, max_body_bytes=settings.max_request_body_bytes)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=False,
    allow_methods=["GET", "HEAD", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Accept"],
)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    clean_errors = _clean_validation_errors(exc)
    logger.warning(
        "Validation error path=%s count=%d",
        _sanitize_log_value(request.url.path),
        len(clean_errors),
    )
    return JSONResponse(
        status_code=422,
        content={"detail": "Validation failed", "errors": clean_errors},
    )


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": str(exc.detail)},
        headers=exc.headers,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception(
        "Unhandled route exception method=%s path=%s",
        request.method,
        _sanitize_log_value(request.url.path),
    )
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )


def _fallback_atmosphere_safe(
    song_title: str, artist: str, album: str, mood_hint: str | None
) -> dict[str, Any]:
    try:
        fallback_raw = get_fallback_atmosphere(song_title, artist, album, mood_hint)
        return AtmosphereOutput.model_validate(fallback_raw).model_dump()
    except Exception:
        logger.exception("Fallback helper failed; forcing default '%s' preset", DEFAULT_MOOD)
        return get_preset(DEFAULT_MOOD)


def _run_atmosphere_with_release(
    semaphore: threading.BoundedSemaphore,
    song_title: str,
    artist: str,
    album: str,
    mood_hint: str | None,
) -> dict[str, Any]:
    # Release only after the worker thread actually finishes, so hung calls do not
    # pile up additional work in the executor queue.
    try:
        return get_atmosphere(song_title, artist, album, mood_hint)
    finally:
        semaphore.release()


async def _resolve_atmosphere(
    song_title: str,
    artist: str,
    album: str,
    mood_hint: str | None,
    app_state: Any,
) -> dict[str, Any]:
    executor: ThreadPoolExecutor | None = getattr(app_state, "ai_executor", None)
    semaphore: threading.BoundedSemaphore | None = getattr(
        app_state, "ai_slot_semaphore", None
    )
    if executor is None or semaphore is None:
        logger.warning("Atmosphere executor not initialized; using fallback preset")
        return _fallback_atmosphere_safe(song_title, artist, album, mood_hint)

    if not semaphore.acquire(blocking=False):
        logger.warning("All atmosphere workers busy; using fallback preset immediately")
        return _fallback_atmosphere_safe(song_title, artist, album, mood_hint)

    loop = asyncio.get_running_loop()
    try:
        future = loop.run_in_executor(
            executor,
            _run_atmosphere_with_release,
            semaphore,
            song_title,
            artist,
            album,
            mood_hint,
        )
    except Exception:
        semaphore.release()
        logger.exception("Could not schedule atmosphere lookup; using fallback preset")
        return _fallback_atmosphere_safe(song_title, artist, album, mood_hint)

    try:
        raw_result = await asyncio.wait_for(future, timeout=settings.ai_timeout_seconds)
        if not isinstance(raw_result, dict):
            raise TypeError(
                f"Atmosphere director must return dict, got {type(raw_result).__name__}"
            )
        validated = AtmosphereOutput.model_validate(raw_result)
        return validated.model_dump()
    except (asyncio.TimeoutError, TimeoutError):
        logger.warning(
            "Atmosphere director timed out after %.1fs; using fallback preset",
            settings.ai_timeout_seconds,
        )
    except ValidationError as exc:
        logger.warning(
            "Atmosphere director returned invalid output (%d validation errors); using fallback preset",
            len(exc.errors()),
        )
    except AtmosphereError as exc:
        logger.warning(
            "Atmosphere director raised controlled error (%s); using fallback preset",
            _sanitize_log_value(exc),
        )
    except Exception:
        logger.exception("Atmosphere director failed unexpectedly; using fallback preset")

    return _fallback_atmosphere_safe(song_title, artist, album, mood_hint)


@app.api_route("/health", methods=["GET", "HEAD"], response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@app.get("/state", response_model=StateResponse)
async def get_state() -> StateResponse:
    return StateResponse.model_validate(state_manager.get_state())


@app.post("/select", response_model=StateResponse)
async def select_song(payload: SelectRequest, request: Request) -> StateResponse:
    seq = state_manager.next_selection_seq()
    atmosphere = await _resolve_atmosphere(
        song_title=payload.song_title,
        artist=payload.artist,
        album=payload.album,
        mood_hint=payload.mood_hint,
        app_state=request.app.state,
    )
    new_state, applied = state_manager.apply_atmosphere_if_latest(atmosphere, seq)
    if not applied:
        logger.info("Discarded stale /select atmosphere result (seq=%d)", seq)
    return StateResponse.model_validate(new_state)


@app.post("/select-mood", response_model=StateResponse)
async def select_mood(payload: SelectMoodRequest) -> StateResponse:
    preset = get_preset(payload.mood)
    new_state = state_manager.apply_atmosphere(preset)
    return StateResponse.model_validate(new_state)


@app.post("/audio-level", response_model=OkResponse)
async def update_audio_level(request: Request) -> JSONResponse | OkResponse:
    client_ip = _get_client_ip(request)
    if not audio_rate_limiter.allow(client_ip):
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded for /audio-level"},
            headers={"Retry-After": "1"},
        )

    raw_body = await request.body()
    try:
        body = json.loads(raw_body.decode("utf-8"), parse_constant=_reject_json_constant)
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={"detail": "Invalid JSON body"},
        )

    try:
        payload = AudioLevelRequest.model_validate(body)
    except ValidationError as exc:
        return JSONResponse(
            status_code=422,
            content={"detail": "Validation failed", "errors": _clean_validation_errors(exc)},
        )

    state_manager.update_audio_level(rms=payload.rms, beat=payload.beat)
    return OkResponse(ok=True)


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_phone_page():
    if not INDEX_FILE.is_file():
        return JSONResponse(status_code=404, content={"detail": "Phone UI not found"})
    return FileResponse(path=INDEX_FILE, media_type="text/html; charset=utf-8")


@app.api_route("/static/audio/{filename:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_audio(filename: str):
    # Reject double-encoded names, path separators, traversal markers, and null bytes.
    if (
        not filename
        or unquote(filename) != filename
        or "\x00" in filename
        or "/" in filename
        or "\\" in filename
        or ".." in filename
        or not _SAFE_AUDIO_FILENAME_RE.fullmatch(filename)
    ):
        return JSONResponse(status_code=400, content={"detail": "Invalid audio filename"})

    base_dir = AUDIO_DIR.resolve()
    raw_candidate = base_dir / filename

    if raw_candidate.is_symlink():
        return JSONResponse(status_code=400, content={"detail": "Invalid audio filename"})

    resolved = raw_candidate.resolve(strict=False)
    if not resolved.is_relative_to(base_dir) or resolved.parent != base_dir:
        return JSONResponse(status_code=400, content={"detail": "Invalid audio filename"})

    media_type = _ALLOWED_AUDIO_MEDIA_TYPES.get(resolved.suffix.lower())
    if media_type is None:
        return JSONResponse(status_code=400, content={"detail": "Unsupported audio file type"})

    if not resolved.exists() or not resolved.is_file():
        return JSONResponse(status_code=404, content={"detail": "Audio file not found"})

    return FileResponse(
        path=resolved,
        media_type=media_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            # Revalidate via ETag so regenerated audio assets show up immediately.
            "Cache-Control": "no-cache",
        },
    )