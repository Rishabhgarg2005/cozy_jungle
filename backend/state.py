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


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_atmosphere_updates(atmosphere: dict[str, Any]) -> dict[str, Any]:
   
    return {key: atmosphere[key] for key in _ATMOSPHERE_KEYS}


class StateManager:
   

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._selection_seq = 0
        self._last_applied_seq = 0
        initial = get_preset(DEFAULT_MOOD)
        self._state: dict[str, Any] = {
            "version": 1,
            **initial,
            "audio_rms": 0.0,
            "audio_beat": False,
            "updated_at": _utc_now_iso(),
        }

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def next_selection_seq(self) -> int:
       
        with self._lock:
            self._selection_seq += 1
            return self._selection_seq

    def apply_atmosphere(self, atmosphere: dict[str, Any]) -> dict[str, Any]:
       
        updates = _build_atmosphere_updates(atmosphere)
        with self._lock:
            self._selection_seq += 1
            self._last_applied_seq = self._selection_seq
            self._state.update(updates)
            self._state["version"] += 1
            self._state["updated_at"] = _utc_now_iso()
            return dict(self._state)

    def apply_atmosphere_if_latest(
        self, atmosphere: dict[str, Any], seq: int
    ) -> tuple[dict[str, Any], bool]:
       
        updates = _build_atmosphere_updates(atmosphere)
        with self._lock:
            if seq < self._last_applied_seq:
                return dict(self._state), False
            self._last_applied_seq = seq
            self._state.update(updates)
            self._state["version"] += 1
            self._state["updated_at"] = _utc_now_iso()
            return dict(self._state), True

    def update_audio_level(self, rms: float, beat: bool) -> None:
       
        with self._lock:
            self._state["audio_rms"] = float(rms)
            self._state["audio_beat"] = bool(beat)


state_manager = StateManager()
