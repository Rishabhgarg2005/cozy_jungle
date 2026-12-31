"""LLM atmosphere generation and deterministic fallback selection."""

import json
import re
from typing import Any

from openai import OpenAI, OpenAIError
from pydantic import ValidationError

from config import settings
from presets import ALLOWED_MOODS, DEFAULT_MOOD, get_preset
from schemas import AtmosphereOutput


class AtmosphereError(Exception):
    """Controlled error raised when the atmosphere model fails or returns invalid data."""


AtmosphereGenerationError = AtmosphereError

_REQUIRED_KEYS = {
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
}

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
            r"(?<![a-z])(romantic|romance|love|lover|lovers|beloved|heart|"-m 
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
    """Select a known-good preset when the LLM is unavailable."""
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
    """Generate and validate the structured atmosphere response using the configured LLM."""
    if not settings.llm_api_key:
        raise AtmosphereError("LLM_API_KEY is not configured")

    normalized_hint = (
        mood_hint.strip().lower()
        if isinstance(mood_hint, str) and mood_hint.strip().lower() in ALLOWED_MOODS
        else None
    )
    prompt = f"""
    You are the AI environment director for Cozy Jungle Radio.
    Analyze the song metadata and treat the mood hint as a suggestion, not a certainty.
    Song: {song_title}
    Artist: {artist}
    Album: {album}
    Mood hint: {normalized_hint or "none"}

    Return one JSON object with exactly these keys and values:
    - mood: happy, sad, romantic, or calm
    - weather: clear, rain, or mist
    - lighting: warm, moonlight, warm_dim, or soft_moon
    - fog_density, fire_intensity, firefly_activity: numbers from 0.0 to 1.0
    - character_animation: sway, look_up, lean_in, or sit_still
    - soundscape: sfx_happy, sfx_sad, sfx_romantic, or sfx_calm; match it to mood
    - narration: narr_happy, narr_sad, narr_romantic, or narr_calm; match it to mood
    - narration_text: one short poetic sentence

    Do not add keys, mention couples, or quote song lyrics.
    """

    try:
        client = OpenAI(
            api_key=settings.llm_api_key,
            timeout=settings.ai_timeout_seconds,
        )
        response = client.chat.completions.create(
            model=settings.llm_model or "gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": "Return only valid JSON matching the requested fields.",
                },
                {"role": "user", "content": prompt},
            ],
            response_format={"type": "json_object"},
        )
    except OpenAIError as error:
        raise AtmosphereError("LLM request failed") from error

    try:
        content = response.choices[0].message.content
        result = json.loads(content)
    except (AttributeError, IndexError, json.JSONDecodeError, TypeError) as error:
        raise AtmosphereError("LLM returned invalid JSON") from error

    if not isinstance(result, dict) or set(result) != _REQUIRED_KEYS:
        raise AtmosphereError("LLM response did not contain exactly the required fields")

    try:
        validated = AtmosphereOutput.model_validate(result)
    except ValidationError as error:
        raise AtmosphereError("LLM response did not match the atmosphere schema") from error

    output = validated.model_dump()
    mood = output["mood"]
    if output["soundscape"] != f"sfx_{mood}" or output["narration"] != f"narr_{mood}":
        raise AtmosphereError("LLM soundscape and narration must match the selected mood")

    narration_text = output["narration_text"]
    if (
        narration_text[-1] not in ".!?"
        or any(mark in narration_text[:-1] for mark in ".!?")
    ):
        raise AtmosphereError("LLM narration_text must be one sentence")

    return output


def generate_atmosphere(song_title: str, artist: str, album: str) -> dict[str, Any]:
    """Compatibility wrapper for callers that do not provide a mood hint."""
    return get_atmosphere(song_title, artist, album, None)
