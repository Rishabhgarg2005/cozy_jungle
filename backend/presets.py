"""Allowed atmosphere values and hardcoded fallback preset table."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

DEFAULT_MOOD = "calm"

ALLOWED_MOODS: frozenset[str] = frozenset({"happy", "sad", "romantic", "calm"})
ALLOWED_WEATHER: frozenset[str] = frozenset({"clear", "rain", "mist"})
ALLOWED_LIGHTING: frozenset[str] = frozenset({"warm", "moonlight", "warm_dim", "soft_moon"})
ALLOWED_CHARACTER_ANIMATIONS: frozenset[str] = frozenset(
    {"sway", "look_up", "lean_in", "sit_still"}
)
ALLOWED_SOUNDSCAPES: frozenset[str] = frozenset(
    {"sfx_happy", "sfx_sad", "sfx_romantic", "sfx_calm"}
)
ALLOWED_NARRATIONS: frozenset[str] = frozenset(
    {"narr_happy", "narr_sad", "narr_romantic", "narr_calm"}
)

_RAW_PRESETS: dict[str, dict[str, Any]] = {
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

FALLBACK_PRESETS = MappingProxyType(
    {mood: MappingProxyType(values) for mood, values in _RAW_PRESETS.items()}
)


def get_preset(mood: str) -> dict[str, Any]:
    """Return a mutable copy of the fallback preset for a valid mood."""
    if mood not in FALLBACK_PRESETS:
        raise ValueError(f"Unsupported mood: {mood!r}")
    return dict(FALLBACK_PRESETS[mood])