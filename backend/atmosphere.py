"""AI Atmosphere Director interface and deterministic fallback implementation."""

import re
from typing import Any

from presets import ALLOWED_MOODS, DEFAULT_MOOD, get_preset


class AtmosphereError(Exception):
    """Controlled exception raised when the AI Atmosphere Director fails."""


# Use ASCII letter lookarounds instead of \b so underscore-separated titles like
# "track_rain_mix" still match while substrings like "brain" or "crystal" do not.
# Bare "blue" is intentionally omitted to avoid misclassifying titles like "Mr. Blue Sky".
_KEYWORD_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "sad",
        re.compile(
            r"(?<![a-z])(sad|unhappy|rain|rainy|raining|cry|crying|tear|tears|"
            r"heartbreak|broken|lonely|alone|sorrow|grief|melancholy|"
            r"goodbye|mourning|blues|miss\s+you|hurt)(?![a-z])"
        ),
    ),
    (
        "romantic",
        re.compile(
            r"(?<![a-z])(romantic|romance|love|lover|lovers|beloved|heart|"
            r"kiss|darling|valentine|crush|tender|sweetheart|rose|"
            r"roses|moonlit|forever|slow\s+dance)(?![a-z])"
        ),
    ),
    (
        "happy",
        re.compile(
            r"(?<![a-z])(happy|joy|joyful|cheerful|dance|dancing|party|sun|"
            r"sunny|sunshine|smile|bright|celebrate|celebration|fun|"
            r"laugh|laughter|summer|upbeat|alive)(?![a-z])"
        ),
    ),
    (
        "calm",
        re.compile(
            r"(?<![a-z])(calm|peace|peaceful|quiet|sleep|sleepy|lullaby|soft|"
            r"gentle|breeze|night|still|rest|meditate|meditation|"
            r"serene|tranquil|slow|dream|drift|forest|chill|lofi|lo-fi)(?![a-z])"
        ),
    ),
)


def get_fallback_atmosphere(
    song_title: str,
    artist: str,
    album: str,
    mood_hint: str | None,
) -> dict[str, Any]:
    """Deterministic fallback: mood_hint -> keyword matching -> calm preset."""
    if isinstance(mood_hint, str):
        normalized_hint = mood_hint.strip().lower()
        if normalized_hint in ALLOWED_MOODS:
            return get_preset(normalized_hint)

    haystack = f"{song_title or ''} {artist or ''} {album or ''}".lower()
    for mood, pattern in _KEYWORD_PATTERNS:
        if pattern.search(haystack):
            return get_preset(mood)

    return get_preset(DEFAULT_MOOD)


def get_atmosphere(
    song_title: str,
    artist: str,
    album: str,
    mood_hint: str | None,
) -> dict[str, Any]:
    """Return a structured atmosphere dict for the given song metadata.

    AI plug-in point (Rishabh):
    Replace the body of this function with the LLM call using `settings.llm_api_key`
    and `settings.llm_model` from `config.py`.
    Rules when plugging in the LLM:
      - Keep this exact function signature and return a dict containing:
        mood, weather, lighting, fog_density, fire_intensity, firefly_activity,
        character_animation, soundscape, narration, narration_text.
      - Pass an explicit HTTP/SDK timeout (<= settings.ai_timeout_seconds) so worker
        threads do not stay blocked after FastAPI times out.
      - Raise `AtmosphereError("short reason without secrets")` on API/JSON failure;
        `main.py` catches it and falls back cleanly.
    """
    return get_fallback_atmosphere(song_title, artist, album, mood_hint)