"""Stdlib-only smoke/contract tests + optional --unit resilience tests."""

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
import json
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any
import urllib.error
import urllib.request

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


def _http_raw(
    base_url: str,
    method: str,
    path: str,
    raw_body: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, str, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"Accept": "*/*"}
    if raw_body is not None:
        headers["Content-Type"] = content_type

    req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(text) if text else None
            except json.JSONDecodeError:
                parsed = None
            return resp.status, text, parsed
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(text) if text else None
        except json.JSONDecodeError:
            parsed = None
        return exc.code, text, parsed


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
    assert status == 200 and "Cozy Jungle Radio" in html, f"GET / failed: {status}"
    print("[PASS] GET/HEAD /health and GET /")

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
        expected = EXPECTED_PRESETS[mood]
        for key, expected_val in expected.items():
            assert state[key] == expected_val, (
                f"Preset mismatch for {mood}.{key}: expected {expected_val!r}, got {state[key]!r}"
            )
        prev_version = state["version"]

    status, err = _http_json(base_url, "POST", "/select-mood", {"mood": "angry"})
    assert status == 422 and "detail" in err, f"Expected 422 for invalid mood, got {status} {err}"
    print("[PASS] POST /select-mood (4 moods + invalid rejected with 422)")

    # 4. POST /select (keywords, underscores, null metadata, mood_hint, fallback)
    status, song_state = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "track_rain_mix", "artist": None, "album": None, "mood_hint": None},
    )
    assert status == 200 and song_state["mood"] == "sad", f"underscore match failed: {song_state}"
    _assert_valid_state(song_state)
    assert song_state["version"] == prev_version + 1
    prev_version = song_state["version"]

    status, blue_sky = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "Mr. Blue Sky", "artist": "Demo", "album": "Demo", "mood_hint": None},
    )
    assert status == 200 and blue_sky["mood"] == "calm", f"Expected calm (not sad), got {blue_sky}"
    prev_version = blue_sky["version"]

    status, hint_state = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "Midnight Rain", "artist": "Demo", "album": "Demo", "mood_hint": "romantic"},
    )
    assert status == 200 and hint_state["mood"] == "romantic", f"mood_hint failed: {hint_state}"
    prev_version = hint_state["version"]

    status, default_state = _http_json(
        base_url,
        "POST",
        "/select",
        {"song_title": "Xyzzy Track", "artist": "Unknown", "album": "Untitled", "mood_hint": "bad"},
    )
    assert status == 200 and default_state["mood"] == "calm", f"fallback failed: {default_state}"
    prev_version = default_state["version"]
    print("[PASS] POST /select (keywords, underscore boundary, null fields, mood_hint, fallback)")

    # 5. POST /select invalid inputs (empty, >200 chars, embedded newline, malformed JSON, >16KB)
    for bad_title in ("", "   ", "a" * 201, "line1\nline2"):
        status, err = _http_json(
            base_url,
            "POST",
            "/select",
            {"song_title": bad_title, "artist": "Demo", "album": "Demo", "mood_hint": None},
        )
        assert status == 422 and "detail" in err, (
            f"Expected 422 for title={bad_title[:20]!r}, got {status} {err}"
        )

    status, _, parsed = _http_raw(base_url, "POST", "/select", raw_body=b"{not-json")
    assert status == 422 and isinstance(parsed, dict) and "detail" in parsed

    oversized = json.dumps({"song_title": "x" * 17000}).encode("utf-8")
    status, _, parsed = _http_raw(base_url, "POST", "/select", raw_body=oversized)
    assert status == 413 and isinstance(parsed, dict) and "detail" in parsed, (
        f"Expected 413 for oversized body, got {status} {parsed}"
    )
    print("[PASS] POST /select validation (empty, length, control char, bad JSON, 413 body cap)")

    # 6. POST /audio-level valid, preservation across mood change, and invalid cases
    status, data = _http_json(
        base_url, "POST", "/audio-level", {"rms": 0.42, "beat": True, "timestamp": 1767376800}
    )
    assert status == 200 and data == {"ok": True}, f"valid /audio-level failed: {status} {data}"

    status, after_audio = _http_json(base_url, "GET", "/state")
    assert status == 200
    assert after_audio["version"] == prev_version, "audio-level must not bump version"
    assert abs(after_audio["audio_rms"] - 0.42) < 1e-6
    assert after_audio["audio_beat"] is True

    status, after_mood = _http_json(base_url, "POST", "/select-mood", {"mood": "happy"})
    assert status == 200
    assert abs(after_mood["audio_rms"] - 0.42) < 1e-6 and after_mood["audio_beat"] is True

    invalid_audio_payloads = [
        {"rms": 1.5, "beat": True},
        {"rms": -0.1, "beat": False},
        {"rms": "0.5", "beat": True},
        {"rms": True, "beat": False},
        {"rms": 0.3, "beat": "yes"},
        {"rms": 0.3, "beat": 1},
    ]
    for bad in invalid_audio_payloads:
        status, err = _http_json(base_url, "POST", "/audio-level", bad)
        assert status == 422 and "detail" in err, f"Expected 422 for {bad}, got {status} {err}"

    for raw_bad, expected_status in (
        (b'{"rms": NaN, "beat": true}', 400),
        (b'{"rms": Infinity, "beat": true}', 400),
        (b"{broken", 400),
        (b'{"rms": 1e309, "beat": true}', 422),
    ):
        status, _, parsed = _http_raw(base_url, "POST", "/audio-level", raw_body=raw_bad)
        assert status == expected_status and isinstance(parsed, dict) and "detail" in parsed, (
            f"Expected {expected_status} for {raw_bad!r}, got {status} {parsed}"
        )
    print("[PASS] POST /audio-level valid, preservation, invalid, NaN/Inf, malformed JSON")

    # 7. Rapid burst test (50 calls)
    time.sleep(1.1)
    statuses: list[int] = []
    for i in range(50):
        rms_val = round((i % 10) / 10.0, 2)
        status, resp = _http_json(
            base_url, "POST", "/audio-level", {"rms": rms_val, "beat": i % 2 == 0}
        )
        assert status in (200, 429), f"Unexpected status in burst: {status} {resp}"
        if status == 200:
            assert resp == {"ok": True}
        else:
            assert isinstance(resp, dict) and "detail" in resp
        statuses.append(status)

    assert 200 in statuses, "Expected at least one 200 response in burst"
    print(
        f"[PASS] POST /audio-level burst (50 calls: {statuses.count(200)} x 200, "
        f"{statuses.count(429)} x 429)"
    )

    # 8. Static audio path traversal checks + health check after burst
    for bad_path in (
        "/static/audio/%2e%2e%2fmain.py",
        "/static/audio/%252e%252e%252fmain.py",
        "/static/audio/.env",
        "/static/audio/sub/sfx_sad.mp3",
    ):
        status, _, _ = _http_raw(base_url, "GET", bad_path)
        assert status in (400, 404), f"Traversal/bad path not blocked for {bad_path}: {status}"

    status, _, _ = _http_raw(base_url, "GET", "/static/audio/missing_file.mp3")
    assert status == 404, f"Expected 404 for missing audio file, got {status}"

    status, data = _http_json(base_url, "GET", "/health")
    assert status == 200 and data == {"status": "ok"}
    print("[PASS] Path traversal guards & health after burst")


def run_unit_tests() -> None:
    """In-process tests for AI exceptions, invalid outputs, timeouts, stale writes, and rate cap."""
    import main
    from presets import get_preset
    from state import StateManager

    print("Running in-process unit checks...")

    # 1. StateManager stale-write protection
    mgr = StateManager()
    seq1 = mgr.next_selection_seq()
    mgr.apply_atmosphere(get_preset("happy"))  # supersedes seq1
    state_after_stale, applied = mgr.apply_atmosphere_if_latest(get_preset("sad"), seq1)
    assert applied is False and state_after_stale["mood"] == "happy"
    seq3 = mgr.next_selection_seq()
    state_after_new, applied = mgr.apply_atmosphere_if_latest(get_preset("romantic"), seq3)
    assert applied is True and state_after_new["mood"] == "romantic"
    print("[PASS] StateManager stale-write protection")

    # 2. SlidingWindowRateLimiter bounded memory fail-closed
    limiter = main.SlidingWindowRateLimiter(max_requests=5, window_seconds=1.0, max_tracked_ips=2)
    assert limiter.allow("ip-1") is True
    assert limiter.allow("ip-2") is True
    assert limiter.allow("ip-3") is False  # table full of active keys -> fail closed
    assert limiter.allow("ip-1") is True  # existing key still allowed within quota
    print("[PASS] SlidingWindowRateLimiter bounded IP cap")

    # 3. _resolve_atmosphere fallback on error, invalid schema, bad type, bool float, timeout
    orig_get_atm = main.get_atmosphere
    orig_settings = main.settings
    executor = ThreadPoolExecutor(max_workers=2)
    sem = threading.BoundedSemaphore(2)
    app_state = SimpleNamespace(ai_executor=executor, ai_slot_semaphore=sem)

    async def verify_fallbacks() -> None:
        bad_impls = [
            lambda *a: (_ for _ in ()).throw(RuntimeError("llm boom")),
            lambda *a: (_ for _ in ()).throw(main.AtmosphereError("bad json")),
            lambda *a: "not-a-dict",
            lambda *a: {**get_preset("happy"), "weather": "snow"},
            lambda *a: {**get_preset("happy"), "fog_density": True},
        ]
        for fn in bad_impls:
            main.get_atmosphere = fn
            res = await main._resolve_atmosphere("Calm Rain", "A", "B", None, app_state)
            assert res["mood"] == "sad", f"Fallback did not match keyword: {res}"

        # Timeout check
        main.settings = replace(orig_settings, ai_timeout_seconds=0.1)
        main.get_atmosphere = lambda *a: (time.sleep(0.3), get_preset("happy"))[1]
        res = await main._resolve_atmosphere("Quiet Breeze", "A", "B", None, app_state)
        assert res["mood"] == "calm", f"Timeout fallback failed: {res}"

        # Wait briefly so the sleeping worker thread releases its slot cleanly
        time.sleep(0.35)

    try:
        asyncio.run(verify_fallbacks())
    finally:
        main.get_atmosphere = orig_get_atm
        main.settings = orig_settings
        executor.shutdown(wait=False, cancel_futures=True)
    print("[PASS] _resolve_atmosphere fallback (exceptions, invalid output, bool float, timeout)")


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
        help="Also run in-process unit checks for AI fallbacks, timeouts, and concurrency.",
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