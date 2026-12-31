"""Thread-safe in-memory state store for Cozy Jungle Radio."""

from datetime import datetime, timezone
import threading
from typing import Any

from presets import DEFAULT_MOOD, get_preset

_ATMOSPHERE_KEYS = (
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
)
_UPLOAD_MARKER = "/static/uploads/"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_atmosphere_updates(
    atmosphere: dict[str, Any],
    *,
    song_title: str,
    audio_url: str,
) -> dict[str, Any]:
    """Build and verify the full update map before mutating state."""
    updates = {key: atmosphere[key] for key in _ATMOSPHERE_KEYS}
    updates["song_title"] = song_title
    updates["audio_url"] = audio_url
    return updates


class StateManager:
    """In-memory state protected by a lock for safe concurrent FastAPI access.

    Note: State resets whenever the server restarts (including Render free-tier
    sleeps/redeploys). Unreal maintains a local fallback.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._selection_seq = 0
        self._last_applied_seq = 0
        initial = get_preset(DEFAULT_MOOD)
        self._state: dict[str, Any] = {
            "version": 1,
            **initial,
            "song_title": "",
            "audio_url": "",
            "audio_rms": 0.0,
            "audio_beat": False,
            "updated_at": _utc_now_iso(),
        }

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def get_active_upload_filename(self) -> str | None:
        """Return the filename of the currently active uploaded track, if any."""
        with self._lock:
            url = self._state.get("audio_url", "")
        if not isinstance(url, str) or _UPLOAD_MARKER not in url:
            return None
        name = url.rsplit(_UPLOAD_MARKER, 1)[-1].split("?", 1)[0]
        return name or None

    def next_selection_seq(self) -> int:
        """Reserve a monotonic sequence number before starting an async AI lookup."""
        with self._lock:
            self._selection_seq += 1
            return self._selection_seq

    def apply_atmosphere(
        self,
        atmosphere: dict[str, Any],
        *,
        song_title: str = "",
        audio_url: str = "",
    ) -> dict[str, Any]:
        """Immediately apply an atmosphere (e.g., /select-mood), superseding older lookups."""
        updates = _build_atmosphere_updates(
            atmosphere, song_title=song_title, audio_url=audio_url
        )
        with self._lock:
            self._selection_seq += 1
            self._last_applied_seq = self._selection_seq
            self._state.update(updates)
            self._state["version"] += 1
            self._state["updated_at"] = _utc_now_iso()
            return dict(self._state)

    def apply_atmosphere_if_latest(
        self,
        atmosphere: dict[str, Any],
        seq: int,
        *,
        song_title: str = "",
        audio_url: str = "",
    ) -> tuple[dict[str, Any], bool]:
        """Apply an atmosphere only if no newer selection has already been committed."""
        updates = _build_atmosphere_updates(
            atmosphere, song_title=song_title, audio_url=audio_url
        )
        with self._lock:
            if seq < self._last_applied_seq:
                return dict(self._state), False
            self._last_applied_seq = seq
            self._state.update(updates)
            self._state["version"] += 1
            self._state["updated_at"] = _utc_now_iso()
            return dict(self._state), True

    def update_audio_level(self, rms: float, beat: bool) -> None:
        """Update live audio reactivity values without bumping atmosphere version."""
        with self._lock:
            self._state["audio_rms"] = float(rms)
            self._state["audio_beat"] = bool(beat)


state_manager = StateManager()