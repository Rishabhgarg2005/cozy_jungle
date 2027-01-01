"""Stdlib-only smoke/contract tests + optional --unit resilience tests."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
from typing import Any
import urllib.error
import urllib.parse
import urllib.request
import uuid

ALLOWED_MOODS = {"happy", "sad", "romantic", "calm"}
ALLOWED_WEATHER = {"clear", "rain", "mist"}
ALLOWED_LIGHTING = {"warm", "moonlight", "warm_dim", "soft_moon"}
ALLOWED_ANIMATIONS = {"sway", "look_up", "lean_in", "sit_still"}
ALLOWED_SOUNDSCAPES = {"sfx_happy", "sfx_sad", "sfx_romantic", "sfx_calm"}
ALLOWED_NARRATIONS = {"narr_happy", "narr_sad", "narr_romantic", "narr_calm"}

REQUIRED_STATE_FIELDS = {
    "version",
    "mood",
    "weather",
    "lighting",
    "fog_density",
    "fire_intensity",
    "firefly_activity",
    "character_animation",
    "soundscape",
    "narration",
    "narration_text",
    "song_title",
    "audio_url",
    "audio_rms",
    "audio_beat",
    "updated_at",
}

EXPECTED_PRESETS: dict[str, dict[str, Any]] = {
    "happy": {
        "mood": "happy",
        "weather": "clear",
        "lighting": "warm",
        "fog_density": 0.10,
        "fire_intensity": 0.80,
        "firefly_activity": 0.90,
        "character_animation": "sway",
        "soundscape": "sfx_happy",
        "narration": "narr_happy",
        "narration_text": "The night opens like a song.",
    },
    "sad": {
        "mood": "sad",
        "weather": "rain",
        "lighting": "moonlight",
        "fog_density": 0.60,
        "fire_intensity": 0.35,
        "firefly_activity": 0.15,
        "character_animation": "look_up",
        "soundscape": "sfx_sad",
        "narration": "narr_sad",
        "narration_text": "Some memories return with the rain.",
    },
    "romantic": {
        "mood": "romantic",
        "weather": "clear",
        "lighting": "warm_dim",
        "fog_density": 0.30,
        "fire_intensity": 0.60,
        "firefly_activity": 0.70,
        "character_animation": "lean_in",
        "soundscape": "sfx_romantic",
        "narration": "narr_romantic",
        "narration_text": "The forest remembers what the heart cannot forget.",
    },
    "calm": {
        "mood": "calm",
        "weather": "clear",
        "lighting": "soft_moon",
        "fog_density": 0.20,
        "fire_intensity": 0.45,
        "firefly_activity": 0.40,
        "character_animation": "sit_still",
        "soundscape": "sfx_calm",
        "narration": "narr_calm",
        "narration_text": "Stay a little. The world can wait.",
    },
}

# Valid minimal audio headers that pass magic-byte verification.
DUMMY_MP3_BYTES = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" + b"\x00" * 64


def _make_dummy_wav_bytes() -> bytes:
    pcm = b"\x00\x00" * 16
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(pcm))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16)
        + b"data"
        + struct.pack("<I", len(pcm))
        + pcm
    )


DUMMY_WAV_BYTES = _make_dummy_wav_bytes()


def _build_multipart(
    fields: dict[str, str],
    file_field: tuple[str, str, bytes, str] | None = None,
) -> tuple[bytes, str]:
    boundary = f"----CJRBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode("utf-8")
        )
    if file_field is not None:
        field_name, filename, content, content_type = file_field
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + content
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _http_bytes(
    base_url: str,
    method: str,
    path: str,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, bytes, dict[str, str]]:
    url = path if path.startswith(("http://", "https://")) else f"{base_url.rstrip('/')}{path}"
    headers = {"Accept": "*/*"}
    if raw_body is not None:
        headers["Content-Type"] = content_type

    req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read(), {k.lower(): v for k, v in resp.headers.items()}
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), {k.lower(): v for k, v in exc.headers.items()}


def _http_raw(
    base_url: str,
    method: str,
    path: str,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, str, Any]:
    status, data, _ = _http_bytes(base_url, method, path, raw_body, content_type)
    text = data.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text else None
    except json.JSONDecodeError:
        parsed = None
    return status, text, parsed


def _http_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
) -> tuple[int, Any]:
    raw_body = json.dumps(payload).encode("utf-8") if payload is not None else None
    status, text, parsed = _http_raw(base_url, method, path, raw_body=raw_body)
    return status, parsed if parsed is not None else {"raw": text}


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _assert_iso_utc(timestamp: str) -> None:
    assert isinstance(timestamp, str) and timestamp.endswith("Z"), f"Bad updated_at: {timestamp!r}"
    dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    assert dt.utcoffset() is not None and dt.utcoffset().total_seconds() == 0


def _assert_valid_state(state: dict[str, Any]) -> None:
    missing = REQUIRED_STATE_FIELDS - set(state.keys())
    assert not missing, f"Missing state fields: {sorted(missing)}"

    assert isinstance(state["version"], int) and not isinstance(state["version"], bool)
    assert state["version"] >= 0
    assert state["mood"] in ALLOWED_MOODS
    assert state["weather"] in ALLOWED_WEATHER
    assert state["lighting"] in ALLOWED_LIGHTING
    assert state["character_animation"] in ALLOWED_ANIMATIONS
    assert state["soundscape"] in ALLOWED_SOUNDSCAPES
    assert state["narration"] in ALLOWED_NARRATIONS
    assert isinstance(state["narration_text"], str) and state["narration_text"].strip()
    assert isinstance(state["song_title"], str) and len(state["song_title"]) <= 200
    assert isinstance(state["audio_url"], str) and len(state["audio_url"]) <= 500
    assert isinstance(state["audio_beat"], bool)
    _assert_iso_utc(state["updated_at"])

    for num_field in ("fog_density", "fire_intensity", "firefly_activity", "audio_rms"):
        val = state[num_field]
        assert _is_real_number(val), f"{num_field} must be a number, got {type(val).__name__}"
        assert 0.0 <= float(val) <= 1.0, f"{num_field}={val} out of range [0.0, 1.0]"


def run_http_tests(base_url: str) -> None:
    print(f"Testing Cozy Jungle Radio backend at {base_url}")

    # 1. GET / HEAD /health and GET /
    status, data = _http_json(base_url, "GET", "/health")
    assert status == 200 and data == {"status": "ok"}, f"/health failed: {status} {data}"

    status, _, _ = _http_raw(base_url, "HEAD", "/health")
    assert status == 200, f"HEAD /health failed: {status}"

    status, html, _ = _http_raw(base_url, "GET", "/")
    assert status == 200 and "Upload &amp; Play" in html, f"GET / failed: {status}"
    print("[PASS] GET/HEAD /health and GET / (with upload UI)")

    # 2. GET /state
    status, initial_state = _http_json(base_url, "GET", "/state")
    assert status == 200, f"/state failed: {status} {initial_state}"
    _assert_valid_state(initial_state)
    prev_version = initial_state["version"]
    print(f"[PASS] GET /state (initial version={prev_version}, mood={initial_state['mood']})")

    # 3. POST /select-mood for all four moods + invalid mood
    for mood in ("happy", "sad", "romantic", "calm"):
        status, state = _http_json(base_url, "POST", "/select-mood", {"mood": mood})
        assert status == 200, f"/select-mood {mood} failed: {status} {state}"
        _assert_valid_state(state)
        assert state["version"] == prev_version + 1
        assert state["song_title"] == "" and state["audio_url"] == ""
        expected = EXPECTED_PRESETS[mood]
        for key, expected_val in expected.items():
            assert state[key] == expected_val, (
                f"Preset mismatch for {mood}.{key}: expected {expected_val!r}, got {state[key]!r}"
            )
        prev_version = state["version"]

    status, err = _http_json(base_url, "POST", "/select-mood", {"mood": "angry"})
    assert status == 422 and "detail" in err
    print("[PASS] POST /select-mood (4 moods + clears song/audio + invalid 422)")

    # 4. POST /select
    status, song_state = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "track_rain_mix", "artist": None, "album": None, "mood_hint": None},
    )
    assert status == 200 and song_state["mood"] == "sad"
    assert song_state["song_title"] == "track_rain_mix" and song_state["audio_url"] == ""
    _assert_valid_state(song_state)
    assert song_state["version"] == prev_version + 1
    prev_version = song_state["version"]

    status, blue_sky = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "Quiet Forest Breeze", "artist": "Demo", "album": "Demo", "mood_hint": None},
    )
    assert status == 200 and blue_sky["mood"] == "calm"
    prev_version = blue_sky["version"]

    status, hint_state = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "Midnight Rain", "artist": "Demo", "album": "Demo", "mood_hint": "romantic"},
    )
    assert status == 200 and hint_state["mood"] == "romantic"
    prev_version = hint_state["version"]

    for bad_title in ("", "   ", "a" * 201, "line1\nline2"):
        status, err = _http_json(
            base_url,
            "POST",
            "/select",
            {"song_title": bad_title, "artist": "Demo", "album": "Demo", "mood_hint": None},
        )
        assert status == 422 and "detail" in err

    oversized_json = json.dumps({"song_title": "x" * 17000}).encode("utf-8")
    status, _, parsed = _http_raw(base_url, "POST", "/select", raw_body=oversized_json)
    assert status == 413 and isinstance(parsed, dict) and "detail" in parsed
    print("[PASS] POST /select (keywords, null fields, validation, 16KB body cap)")

    # 5. POST /upload-song valid .mp3 & .wav + reachability + state clearing
    mp3_body, mp3_ct = _build_multipart(
        {"song_title": "Midnight Rain"},
        ("file", "midnight_rain.mp3", DUMMY_MP3_BYTES, "audio/mpeg"),
    )
    status, _, up_mp3 = _http_raw(base_url, "POST", "/upload-song", mp3_body, mp3_ct)
    assert status == 200, f"MP3 upload failed: {status} {up_mp3}"
    _assert_valid_state(up_mp3)
    assert up_mp3["mood"] == "sad", f"Expected 'sad' from 'Midnight Rain', got {up_mp3}"
    assert up_mp3["song_title"] == "Midnight Rain"
    assert "/static/uploads/" in up_mp3["audio_url"] and up_mp3["audio_url"].endswith(".mp3")
    assert up_mp3["version"] == prev_version + 1
    prev_version = up_mp3["version"]

    mp3_path = urllib.parse.urlsplit(up_mp3["audio_url"]).path
    f_status, f_bytes, f_headers = _http_bytes(base_url, "GET", mp3_path)
    assert f_status == 200 and f_bytes == DUMMY_MP3_BYTES, f"Fetch MP3 failed: {f_status}"
    assert f_headers.get("content-type", "").startswith("audio/mpeg")
    assert f_headers.get("x-content-type-options") == "nosniff"

    wav_body, wav_ct = _build_multipart(
        {"song_title": ""},
        ("file", r"C:\fakepath\ambient.WAV", DUMMY_WAV_BYTES, "audio/wav"),
    )
    status, _, up_wav = _http_raw(base_url, "POST", "/upload-song", wav_body, wav_ct)
    assert status == 200, f"WAV upload failed: {status} {up_wav}"
    _assert_valid_state(up_wav)
    assert up_wav["mood"] == "calm" and up_wav["song_title"] == ""
    assert "/static/uploads/" in up_wav["audio_url"] and up_wav["audio_url"].endswith(".wav")
    assert up_wav["version"] == prev_version + 1
    prev_version = up_wav["version"]

    wav_path = urllib.parse.urlsplit(up_wav["audio_url"]).path
    f_status, f_bytes, f_headers = _http_bytes(base_url, "GET", wav_path)
    assert f_status == 200 and f_bytes == DUMMY_WAV_BYTES
    assert f_headers.get("content-type", "").startswith("audio/wav")

    # Switching mood clears song_title and audio_url
    status, cleared = _http_json(base_url, "POST", "/select-mood", {"mood": "happy"})
    assert status == 200 and cleared["song_title"] == "" and cleared["audio_url"] == ""
    prev_version = cleared["version"]
    print("[PASS] POST /upload-song (.mp3, .wav, URL reachability, state clearing)")

    # 6. POST /upload-song invalid extension, spoofed content, empty file, long title
    for label, fields, file_tuple, expected_status in (
        ("bad ext", {"song_title": "Test"}, ("file", "evil.txt", b"hello", "text/plain"), 400),
        ("spoofed mp3", {"song_title": "Test"}, ("file", "evil.mp3", b"<html>bad</html>", "audio/mpeg"), 400),
        ("empty mp3", {"song_title": "Test"}, ("file", "empty.mp3", b"", "audio/mpeg"), 400),
        ("long title", {"song_title": "a" * 201}, ("file", "ok.mp3", DUMMY_MP3_BYTES, "audio/mpeg"), 422),
    ):
        body, ct = _build_multipart(fields, file_tuple)
        status, _, parsed = _http_raw(base_url, "POST", "/upload-song", body, ct)
        assert status == expected_status and isinstance(parsed, dict) and "detail" in parsed, (
            f"Upload negative test '{label}' failed: expected {expected_status}, got {status} {parsed}"
        )
    print("[PASS] POST /upload-song invalid cases (ext, magic bytes, empty, long title)")

    # 7. POST /audio-level valid, preservation, invalid, NaN/Inf, burst
    status, data = _http_json(
        base_url, "POST", "/audio-level", {"rms": 0.42, "beat": True, "timestamp": 1767376800}
    )
    assert status == 200 and data == {"ok": True}

    status, after_audio = _http_json(base_url, "GET", "/state")
    assert status == 200
    assert after_audio["version"] == prev_version
    assert abs(after_audio["audio_rms"] - 0.42) < 1e-6 and after_audio["audio_beat"] is True

    for raw_bad, expected_status in (
        (b'{"rms": NaN, "beat": true}', 400),
        (b'{"rms": Infinity, "beat": true}', 400),
        (b'{"rms": 1e309, "beat": true}', 422),
        (b'{"rms": 1.5, "beat": true}', 422),
        (b'{"rms": true, "beat": false}', 422),
        (b'{"rms": 0.2, "beat": 1}', 422),
    ):
        status, _, parsed = _http_raw(base_url, "POST", "/audio-level", raw_body=raw_bad)
        assert status == expected_status and isinstance(parsed, dict) and "detail" in parsed

    time.sleep(1.1)
    statuses: list[int] = []
    for i in range(50):
        status, resp = _http_json(
            base_url, "POST", "/audio-level", {"rms": round((i % 10) / 10.0, 2), "beat": i % 2 == 0}
        )
        assert status in (200, 429)
        statuses.append(status)
    assert 200 in statuses
    print(
        f"[PASS] POST /audio-level valid/invalid/burst ({statuses.count(200)} x 200, "
        f"{statuses.count(429)} x 429)"
    )

    # 8. Traversal guards on both /static/audio and /static/uploads
    for bad_path in (
        "/static/audio/%2e%2e%2fmain.py",
        "/static/audio/%252e%252e%252fmain.py",
        "/static/audio/.env",
        "/static/uploads/%2e%2e%2fmain.py",
        "/static/uploads/%252e%252e%252fmain.py",
        "/static/uploads/.gitkeep",
        "/static/uploads/sub/track.mp3",
    ):
        status, _, _ = _http_raw(base_url, "GET", bad_path)
        assert status in (400, 404), f"Bad path not blocked ({bad_path}): {status}"

    status, _, _ = _http_raw(base_url, "GET", "/static/audio/missing_file.mp3")
    assert status == 404
    status, _, _ = _http_raw(base_url, "GET", "/static/uploads/missing_file.mp3")
    assert status == 404

    status, data = _http_json(base_url, "GET", "/health")
    assert status == 200 and data == {"status": "ok"}
    print("[PASS] Path traversal guards & health after burst")


def run_unit_tests() -> None:
    """In-process checks for fallback, audio writes, stale writes, URLs, and pruning."""
    import main
    import generate_assets
    from presets import get_preset
    from state import StateManager
    from tts import _save_audio
    from unittest.mock import patch

    print("Running in-process unit checks...")

    # 1. Generated audio is saved completely and failed generation preserves prior output.
    with tempfile.TemporaryDirectory() as tmp:
        audio_path = Path(tmp) / "narr_calm.mp3"
        assert _save_audio((b"ID3", b"\x03\x00"), audio_path) == audio_path
        assert audio_path.read_bytes() == b"ID3\x03\x00"
        try:
            _save_audio((), audio_path)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Empty audio generation should fail")
        assert audio_path.read_bytes() == b"ID3\x03\x00"
        assert list(Path(tmp).iterdir()) == [audio_path]
    print("[PASS] Audio generation atomic write & empty-output handling")

    # 2. Asset generator creates the expected filenames and uses preset narration.
    with tempfile.TemporaryDirectory() as tmp:
        generated: dict[str, str] = {}

        def save_stub(content: str, filename: Path) -> Path:
            filename.write_bytes(b"audio")
            generated[filename.name] = content
            return filename

        with (
            patch.object(generate_assets, "AUDIO_DIR", Path(tmp)),
            patch.object(generate_assets, "generate_voice", side_effect=save_stub),
            patch.object(generate_assets, "generate_sound", side_effect=save_stub),
        ):
            generate_assets.main()
        expected = {
            f"{kind}_{mood}.mp3"
            for kind in ("narr", "sfx")
            for mood in ("happy", "sad", "romantic", "calm")
        }
        assert set(generated) == expected
        for mood in ("happy", "sad", "romantic", "calm"):
            assert generated[f"narr_{mood}.mp3"] == get_preset(mood)["narration_text"]
    print("[PASS] Eight-asset generation mapping & preset narration")

    # 3. StateManager stale-write protection + song_title/audio_url clearing
    mgr = StateManager()
    seq1 = mgr.next_selection_seq()
    mgr.apply_atmosphere(get_preset("happy"), song_title="Happy Track", audio_url="")
    stale_state, applied = mgr.apply_atmosphere_if_latest(
        get_preset("sad"), seq1, song_title="Old Upload", audio_url="http://x/static/uploads/old.mp3"
    )
    assert applied is False and stale_state["mood"] == "happy" and stale_state["audio_url"] == ""
    seq3 = mgr.next_selection_seq()
    fresh_state, applied = mgr.apply_atmosphere_if_latest(
        get_preset("romantic"), seq3, song_title="New Upload", audio_url="http://x/static/uploads/new.mp3"
    )
    assert applied is True and fresh_state["audio_url"].endswith("new.mp3")
    assert mgr.get_active_upload_filename() == "new.mp3"
    print("[PASS] StateManager stale-write & active upload tracking")

    # 4. Magic byte validator
    assert main._is_valid_audio_magic(DUMMY_MP3_BYTES, ".mp3") is True
    assert main._is_valid_audio_magic(b"\xff\xfb\x90\x00", ".mp3") is True
    assert main._is_valid_audio_magic(DUMMY_WAV_BYTES, ".wav") is True
    assert main._is_valid_audio_magic(b"<html>bad</html>", ".mp3") is False
    assert main._is_valid_audio_magic(b"ID3", ".mp3") is False
    assert main._is_valid_audio_magic(b"RIFF1234AVI ", ".wav") is False
    print("[PASS] Audio magic-byte validation")

    # 5. _resolve_atmosphere force_calm_on_error vs keyword fallback
    orig_get_atm = main.get_atmosphere
    orig_settings = main.settings
    executor = ThreadPoolExecutor(max_workers=2)
    sem = threading.BoundedSemaphore(2)
    app_state = SimpleNamespace(ai_executor=executor, ai_slot_semaphore=sem)

    async def verify_fallbacks() -> None:
        main.get_atmosphere = lambda *a: (_ for _ in ()).throw(RuntimeError("llm boom"))
        res_select = await main._resolve_atmosphere("Midnight Rain", "A", "B", None, app_state)
        assert res_select["mood"] == "sad"
        res_upload = await main._resolve_atmosphere(
            "Midnight Rain", "", "", None, app_state, force_calm_on_error=True
        )
        assert res_upload["mood"] == "calm"

        main.settings = replace(orig_settings, ai_timeout_seconds=0.1)
        main.get_atmosphere = lambda *a: (time.sleep(0.3), get_preset("happy"))[1]
        res_timeout = await main._resolve_atmosphere(
            "Happy Song", "", "", None, app_state, force_calm_on_error=True
        )
        assert res_timeout["mood"] == "calm"
        time.sleep(0.35)

    try:
        asyncio.run(verify_fallbacks())
    finally:
        main.get_atmosphere = orig_get_atm
        main.settings = orig_settings
        executor.shutdown(wait=False, cancel_futures=True)
    print("[PASS] _resolve_atmosphere (error, timeout, force_calm_on_error)")

    # 6. _build_upload_url respects PUBLIC_BASE_URL and X-Forwarded-Proto
    fake_req = SimpleNamespace(
        url=SimpleNamespace(scheme="http"),
        headers={"x-forwarded-proto": "https"},
        base_url=SimpleNamespace(replace=lambda scheme: f"{scheme}://demo.onrender.com/"),
    )
    main.settings = replace(orig_settings, public_base_url="https://custom.example.com")
    assert main._build_upload_url(fake_req, "track_1.mp3") == "https://custom.example.com/static/uploads/track_1.mp3"
    main.settings = replace(orig_settings, public_base_url="", trust_proxy_headers=True)
    assert main._build_upload_url(fake_req, "track_1.mp3") == "https://demo.onrender.com/static/uploads/track_1.mp3"
    main.settings = orig_settings
    print("[PASS] _build_upload_url (PUBLIC_BASE_URL & proxy HTTPS)")

    # 7. _prune_uploads keeps active/kept files and .gitkeep while enforcing count cap
    orig_uploads_dir = main.UPLOADS_DIR
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        (tmp_dir / ".gitkeep").write_bytes(b"")
        (tmp_dir / ".tmp_fresh.part").write_bytes(b"123")
        f1 = tmp_dir / "track_1_aaaa1111.mp3"
        f2 = tmp_dir / "track_2_bbbb2222.mp3"
        f3 = tmp_dir / "track_3_cccc3333.mp3"
        for idx, fp in enumerate((f1, f2, f3), start=1):
            fp.write_bytes(b"x" * 10)
            os_mtime = time.time() - (100 - idx * 10)
            import os
            os.utime(fp, (os_mtime, os_mtime))
        main.UPLOADS_DIR = tmp_dir
        main.settings = replace(orig_settings, max_uploaded_files=2, max_upload_storage_mb=15)
        try:
            main._prune_uploads(keep_filename=f3.name)
            assert not f1.exists() and f2.exists() and f3.exists()
            assert (tmp_dir / ".gitkeep").exists() and (tmp_dir / ".tmp_fresh.part").exists()
        finally:
            main.UPLOADS_DIR = orig_uploads_dir
            main.settings = orig_settings
    print("[PASS] _prune_uploads retention cap & .gitkeep/temp safety")


def main() -> int:
    parser = argparse.ArgumentParser(description="Test Cozy Jungle Radio backend endpoints.")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="Running backend base URL (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--unit",
        action="store_true",
        help="Also run in-process unit checks.",
    )
    args = parser.parse_args()
    try:
        if args.unit:
            run_unit_tests()
        run_http_tests(args.base_url)
        print("\nAll tests passed.")
        return 0
    except AssertionError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    except urllib.error.URLError as exc:
        print(f"[ERROR] Could not reach backend at {args.base_url}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())