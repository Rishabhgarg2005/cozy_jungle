"""FastAPI backend for Cozy Jungle Radio."""

import asyncio
from collections import deque
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any
from urllib.parse import unquote
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError
from starlette.datastructures import (
    Headers,
    MutableHeaders,
    UploadFile as StarletteUploadFile,
)
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from atmosphere import AtmosphereError, get_atmosphere, get_fallback_atmosphere
from config import AUDIO_DIR, INDEX_FILE, UPLOADS_DIR, settings
from presets import DEFAULT_MOOD, get_preset
from schemas import (
    AtmosphereOutput,
    AudioLevelRequest,
    HealthResponse,
    OkResponse,
    SelectMoodRequest,
    SelectRequest,
    StateResponse,
    has_control_chars,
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
_ALLOWED_UPLOAD_MEDIA_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
}
_BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})
_MAX_AI_WORKERS = 4
_UPLOAD_CHUNK_BYTES = 64 * 1024
_STALE_TMP_AGE_SECONDS = 300.0
_upload_prune_lock = threading.Lock()


class _RequestBodyTooLargeError(Exception):
    """Internal signal raised when a streamed request body exceeds its limit."""


def _sanitize_log_value(value: object, max_len: int = 200) -> str:
    text = str(value)
    return "".join(ch if 32 <= ord(ch) < 127 else "?" for ch in text[:max_len])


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


def _safe_unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove file %s", _sanitize_log_value(path.name))


def _is_valid_audio_magic(header: bytes, ext: str) -> bool:
    """Verify basic container/frame signatures for uploaded .mp3 and .wav files."""
    if ext == ".wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if ext == ".mp3":
        if len(header) >= 10 and header[:3] == b"ID3":
            return True
        if len(header) >= 4:
            b0, b1, b2 = header[0], header[1], header[2]
            valid_sync = b0 == 0xFF and (b1 & 0xE0) == 0xE0
            valid_version = (b1 & 0x18) != 0x08
            valid_layer = (b1 & 0x06) != 0x00
            valid_bitrate = (b2 & 0xF0) != 0xF0
            valid_samplerate = (b2 & 0x0C) != 0x0C
            return (
                valid_sync
                and valid_version
                and valid_layer
                and valid_bitrate
                and valid_samplerate
            )
    return False


def _upload_too_large_detail() -> str:
    mb = settings.max_upload_bytes / (1024 * 1024)
    return f"File too large (max {mb:.0f} MB)" if mb.is_integer() else f"File too large (max {settings.max_upload_bytes} bytes)"


def _prune_uploads(keep_filename: str | None = None) -> None:
    """Keep ephemeral uploads bounded by file count and total disk usage."""
    protected = {name for name in (keep_filename, state_manager.get_active_upload_filename()) if name}
    max_bytes = settings.max_upload_storage_mb * 1024 * 1024
    now = time.time()

    with _upload_prune_lock:
        if not UPLOADS_DIR.is_dir():
            return
        candidates: list[tuple[float, int, str, Path]] = []
        total_bytes = 0
        try:
            entries = list(UPLOADS_DIR.iterdir())
        except OSError:
            logger.warning("Could not list uploads directory for cleanup")
            return

        for entry in entries:
            if entry.is_symlink() or not entry.is_file():
                continue
            name = entry.name
            if name == ".gitkeep":
                continue
            if name.startswith(".tmp_") and name.endswith(".part"):
                try:
                    if now - entry.stat().st_mtime > _STALE_TMP_AGE_SECONDS:
                        _safe_unlink(entry)
                except OSError:
                    pass
                continue
            if not _SAFE_AUDIO_FILENAME_RE.fullmatch(name):
                continue
            if entry.suffix.lower() not in _ALLOWED_UPLOAD_MEDIA_TYPES:
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            total_bytes += st.st_size
            candidates.append((st.st_mtime, st.st_size, name, entry))

        if len(candidates) <= settings.max_uploaded_files and total_bytes <= max_bytes:
            return

        candidates.sort(key=lambda item: item[0])
        remaining_count = len(candidates)
        for _mtime, size, name, path in candidates:
            if remaining_count <= settings.max_uploaded_files and total_bytes <= max_bytes:
                break
            if name in protected:
                continue
            _safe_unlink(path)
            remaining_count -= 1
            total_bytes -= size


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
upload_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.upload_rate_limit_per_min,
    window_seconds=60.0,
)


def _client_ip_from_headers_and_client(
    headers: Headers, client: tuple[str, int] | None
) -> str:
    if settings.trust_proxy_headers:
        forwarded_for = headers.get("x-forwarded-for", "")
        if forwarded_for:
            parts = [part.strip() for part in forwarded_for.split(",") if part.strip()]
            if parts:
                return _sanitize_log_value(parts[-1], max_len=64)
    if client and client[0]:
        return _sanitize_log_value(client[0], max_len=64)
    return "unknown"


def _get_client_ip(request: Request) -> str:
    return _client_ip_from_headers_and_client(request.headers, request.client)


def _build_upload_url(request: Request, filename: str) -> str:
    if settings.public_base_url:
        return f"{settings.public_base_url}/static/uploads/{filename}"
    scheme = request.url.scheme
    if settings.trust_proxy_headers:
        forwarded_proto = request.headers.get("x-forwarded-proto", "")
        if forwarded_proto:
            candidate = forwarded_proto.split(",")[-1].strip().lower()
            if candidate in {"http", "https"}:
                scheme = candidate
    base_url = str(request.base_url.replace(scheme=scheme)).rstrip("/")
    return f"{base_url}/static/uploads/{filename}"


def _apply_security_headers(headers: MutableHeaders) -> None:
    headers.setdefault("x-content-type-options", "nosniff")
    headers.setdefault("x-frame-options", "DENY")
    headers.setdefault("referrer-policy", "strict-origin-when-cross-origin")


class RequestGuardMiddleware:
    """Pure ASGI middleware for path-aware body limits, security headers, and logging."""

    def __init__(
        self,
        app: ASGIApp,
        max_body_bytes: int,
        max_upload_request_bytes: int,
    ) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes
        self.max_upload_request_bytes = max_upload_request_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        method = scope.get("method", "GET")
        raw_path = scope.get("path", "/")
        path = _sanitize_log_value(raw_path)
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
                is_upload = raw_path.rstrip("/") == "/upload-song"
                limit = self.max_upload_request_bytes if is_upload else self.max_body_bytes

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
                    if declared_length > limit:
                        await send_error(413, "Request body too large")
                        return

                if is_upload:
                    # Stream-count multipart uploads without double-buffering in RAM.
                    total_bytes = 0

                    async def counting_receive() -> Message:
                        nonlocal total_bytes
                        message = await receive()
                        if message["type"] == "http.request":
                            total_bytes += len(message.get("body", b""))
                            if total_bytes > limit:
                                raise _RequestBodyTooLargeError()
                        return message

                    inner_receive = counting_receive
                else:
                    # Buffer small JSON bodies up to limit + 1 so chunked bodies cannot bypass.
                    chunks: list[bytes] = []
                    total_bytes = 0
                    while True:
                        message = await receive()
                        if message["type"] == "http.disconnect":
                            return
                        chunk = message.get("body", b"")
                        total_bytes += len(chunk)
                        if total_bytes > limit:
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
        except _RequestBodyTooLargeError:
            if response_started:
                raise
            await send_error(413, "Request body too large")
        except Exception:
            logger.exception("Unhandled error method=%s path=%s", method, path)
            if response_started:
                raise
            await send_error(500, "Internal server error")
        finally:
            duration_ms = (time.perf_counter() - start) * 1000.0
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
    for directory in (AUDIO_DIR, UPLOADS_DIR):
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("Could not ensure directory %s exists", directory.name)

    executor = ThreadPoolExecutor(
        max_workers=_MAX_AI_WORKERS, thread_name_prefix="atmosphere"
    )
    app.state.ai_executor = executor
    app.state.ai_slot_semaphore = threading.BoundedSemaphore(_MAX_AI_WORKERS)
    logger.info(
        "Cozy Jungle Radio backend started (env=%s, ai_timeout=%.1fs, max_upload_mb=%.1f)",
        settings.app_env,
        settings.ai_timeout_seconds,
        settings.max_upload_bytes / (1024 * 1024),
    )
    try:
        yield
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
        logger.info("Cozy Jungle Radio backend stopped")


app = FastAPI(
    title="Cozy Jungle Radio API",
    version="1.1.0",
    lifespan=lifespan,
)

# Register CORSMiddleware last so it executes outermost and attaches CORS headers
# even on 400/413/500 responses returned by RequestGuardMiddleware.
app.add_middleware(
    RequestGuardMiddleware,
    max_body_bytes=settings.max_request_body_bytes,
    max_upload_request_bytes=settings.max_upload_request_bytes,
)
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
    song_title: str,
    artist: str,
    album: str,
    mood_hint: str | None,
    *,
    force_calm: bool = False,
) -> dict[str, Any]:
    if force_calm:
        return get_preset(DEFAULT_MOOD)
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
    *,
    force_calm_on_error: bool = False,
) -> dict[str, Any]:
    executor: ThreadPoolExecutor | None = getattr(app_state, "ai_executor", None)
    semaphore: threading.BoundedSemaphore | None = getattr(
        app_state, "ai_slot_semaphore", None
    )
    if executor is None or semaphore is None:
        logger.warning("Atmosphere executor not initialized; using fallback preset")
        return _fallback_atmosphere_safe(
            song_title, artist, album, mood_hint, force_calm=force_calm_on_error
        )

    if not semaphore.acquire(blocking=False):
        logger.warning("All atmosphere workers busy; using fallback preset immediately")
        return _fallback_atmosphere_safe(
            song_title, artist, album, mood_hint, force_calm=force_calm_on_error
        )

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
        return _fallback_atmosphere_safe(
            song_title, artist, album, mood_hint, force_calm=force_calm_on_error
        )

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

    return _fallback_atmosphere_safe(
        song_title, artist, album, mood_hint, force_calm=force_calm_on_error
    )


def _serve_media_file(
    base_dir_path: Path,
    filename: str,
    allowed_media_types: dict[str, str],
    *,
    cache_control: str,
    inline_disposition: bool = False,
):
    # Reject double-encoded names, path separators, traversal markers, null bytes, and dotfiles.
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

    base_dir = base_dir_path.resolve()
    raw_candidate = base_dir / filename

    if raw_candidate.is_symlink():
        return JSONResponse(status_code=400, content={"detail": "Invalid audio filename"})

    resolved = raw_candidate.resolve(strict=False)
    if not resolved.is_relative_to(base_dir) or resolved.parent != base_dir:
        return JSONResponse(status_code=400, content={"detail": "Invalid audio filename"})

    media_type = allowed_media_types.get(resolved.suffix.lower())
    if media_type is None:
        return JSONResponse(status_code=400, content={"detail": "Unsupported audio file type"})

    if not resolved.exists() or not resolved.is_file():
        return JSONResponse(status_code=404, content={"detail": "Audio file not found"})

    headers = {
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": cache_control,
    }
    if inline_disposition:
        headers["Content-Disposition"] = f'inline; filename="{resolved.name}"'

    return FileResponse(path=resolved, media_type=media_type, headers=headers)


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
    new_state, applied = state_manager.apply_atmosphere_if_latest(
        atmosphere, seq, song_title=payload.song_title, audio_url=""
    )
    if not applied:
        logger.info("Discarded stale /select atmosphere result (seq=%d)", seq)
    return StateResponse.model_validate(new_state)


@app.post("/select-mood", response_model=StateResponse)
async def select_mood(payload: SelectMoodRequest) -> StateResponse:
    preset = get_preset(payload.mood)
    new_state = state_manager.apply_atmosphere(preset, song_title="", audio_url="")
    return StateResponse.model_validate(new_state)


@app.post("/upload-song", response_model=StateResponse)
async def upload_song(request: Request):
    # Rate-limit before parsing multipart form data so floods cannot waste RAM/disk.
    client_ip = _get_client_ip(request)
    if not upload_rate_limiter.allow(client_ip):
        return JSONResponse(
            status_code=429,
            content={"detail": "Rate limit exceeded for /upload-song"},
            headers={"Retry-After": "60"},
        )

    content_type = request.headers.get("content-type", "").lower()
    if not content_type.startswith("multipart/form-data"):
        return JSONResponse(
            status_code=400,
            content={"detail": "Expected multipart/form-data request"},
        )

    form = None
    tmp_path: Path | None = None
    save_path: Path | None = None
    saved_committed = False
    try:
        form = await request.form(max_files=1, max_fields=5)

        raw_title = form.get("song_title", "")
        if not isinstance(raw_title, str):
            return JSONResponse(status_code=422, content={"detail": "song_title must be text"})
        title = raw_title.strip()
        if has_control_chars(title):
            return JSONResponse(
                status_code=422,
                content={"detail": "song_title must not contain control characters"},
            )
        if len(title) > 200:
            return JSONResponse(
                status_code=422,
                content={"detail": "song_title must be 200 characters or fewer"},
            )

        file_obj = form.get("file")
        if file_obj is None:
            return JSONResponse(status_code=422, content={"detail": "Missing file field"})
        if not isinstance(file_obj, StarletteUploadFile):
            return JSONResponse(status_code=422, content={"detail": "file must be an uploaded file"})

        raw_filename = file_obj.filename or ""
        if "\x00" in raw_filename:
            return JSONResponse(status_code=400, content={"detail": "Invalid filename"})
        # Strip both POSIX and Windows directory prefixes (e.g., C:\fakepath\track.mp3).
        base_name = raw_filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
        ext = os.path.splitext(base_name)[1].lower()
        if ext not in _ALLOWED_UPLOAD_MEDIA_TYPES:
            return JSONResponse(
                status_code=400,
                content={"detail": "Only .mp3 and .wav files are allowed"},
            )

        first_chunk = await file_obj.read(_UPLOAD_CHUNK_BYTES)
        if not first_chunk:
            return JSONResponse(status_code=400, content={"detail": "Uploaded file is empty"})
        if not _is_valid_audio_magic(first_chunk, ext):
            return JSONResponse(
                status_code=400,
                content={"detail": f"File contents do not match a valid {ext} audio file"},
            )
        if len(first_chunk) > settings.max_upload_bytes:
            return JSONResponse(status_code=413, content={"detail": _upload_too_large_detail()})

        await asyncio.to_thread(UPLOADS_DIR.mkdir, parents=True, exist_ok=True)
        unique_id = uuid.uuid4().hex[:8]
        safe_name = f"track_{int(time.time())}_{unique_id}{ext}"
        tmp_path = UPLOADS_DIR / f".tmp_{unique_id}.part"
        save_path = UPLOADS_DIR / safe_name

        # Stream chunks to a hidden temp file and atomically rename on completion.
        fh = await asyncio.to_thread(open, tmp_path, "wb")
        total_written = 0
        try:
            await asyncio.to_thread(fh.write, first_chunk)
            total_written += len(first_chunk)

            while True:
                chunk = await file_obj.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total_written += len(chunk)
                if total_written > settings.max_upload_bytes:
                    await asyncio.to_thread(fh.close)
                    fh = None
                    await asyncio.to_thread(_safe_unlink, tmp_path)
                    tmp_path = None
                    return JSONResponse(
                        status_code=413,
                        content={"detail": _upload_too_large_detail()},
                    )
                await asyncio.to_thread(fh.write, chunk)
        finally:
            if fh is not None:
                await asyncio.to_thread(fh.close)

        await asyncio.to_thread(os.replace, tmp_path, save_path)
        tmp_path = None

        audio_url = _build_upload_url(request, safe_name)

        seq = state_manager.next_selection_seq()
        atmosphere = await _resolve_atmosphere(
            song_title=title,
            artist="",
            album="",
            mood_hint=None,
            app_state=request.app.state,
            force_calm_on_error=True,
        )
        new_state, applied = state_manager.apply_atmosphere_if_latest(
            atmosphere, seq, song_title=title, audio_url=audio_url
        )
        if applied:
            saved_committed = True
            await asyncio.to_thread(_prune_uploads, safe_name)
        else:
            logger.info("Discarded stale /upload-song atmosphere result (seq=%d)", seq)
            await asyncio.to_thread(_safe_unlink, save_path)

        return StateResponse.model_validate(new_state)
    finally:
        if tmp_path is not None:
            await asyncio.to_thread(_safe_unlink, tmp_path)
        if save_path is not None and not saved_committed:
            await asyncio.to_thread(_safe_unlink, save_path)
        if form is not None:
            await form.close()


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
    return _serve_media_file(
        AUDIO_DIR,
        filename,
        _ALLOWED_AUDIO_MEDIA_TYPES,
        cache_control="no-cache",
    )


@app.api_route("/static/uploads/{filename:path}", methods=["GET", "HEAD"], include_in_schema=False)
async def serve_upload(filename: str):
    return _serve_media_file(
        UPLOADS_DIR,
        filename,
        _ALLOWED_UPLOAD_MEDIA_TYPES,
        cache_control="public, max-age=3600",
        inline_disposition=True,
    )