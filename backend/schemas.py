"""Pydantic models for strict request validation and response serialization."""

import math
from typing import Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    ValidationInfo,
    field_validator,
)

from presets import (
    ALLOWED_CHARACTER_ANIMATIONS,
    ALLOWED_LIGHTING,
    ALLOWED_MOODS,
    ALLOWED_NARRATIONS,
    ALLOWED_SOUNDSCAPES,
    ALLOWED_WEATHER,
)

MoodLiteral = Literal["happy", "sad", "romantic", "calm"]
WeatherLiteral = Literal["clear", "rain", "mist"]
LightingLiteral = Literal["warm", "moonlight", "warm_dim", "soft_moon"]
CharacterAnimationLiteral = Literal["sway", "look_up", "lean_in", "sit_still"]
SoundscapeLiteral = Literal["sfx_happy", "sfx_sad", "sfx_romantic", "sfx_calm"]
NarrationLiteral = Literal["narr_happy", "narr_sad", "narr_romantic", "narr_calm"]


def _verify_enum_alignment(literal_type: object, allowed: frozenset[str], name: str) -> None:
    if frozenset(get_args(literal_type)) != allowed:
        raise RuntimeError(f"Schema literal {name} does not match presets.py")


# Runs even when Python is invoked with -O (unlike assert).
_verify_enum_alignment(MoodLiteral, ALLOWED_MOODS, "MoodLiteral")
_verify_enum_alignment(WeatherLiteral, ALLOWED_WEATHER, "WeatherLiteral")
_verify_enum_alignment(LightingLiteral, ALLOWED_LIGHTING, "LightingLiteral")
_verify_enum_alignment(
    CharacterAnimationLiteral, ALLOWED_CHARACTER_ANIMATIONS, "CharacterAnimationLiteral"
)
_verify_enum_alignment(SoundscapeLiteral, ALLOWED_SOUNDSCAPES, "SoundscapeLiteral")
_verify_enum_alignment(NarrationLiteral, ALLOWED_NARRATIONS, "NarrationLiteral")


def has_control_chars(text: str) -> bool:
    """Return True if text contains C0 control characters or DEL."""
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in text)


def _reject_bool_and_non_finite(value: object, field_name: str) -> float:
    # In Python bool is a subclass of int, so explicitly exclude booleans.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a number between 0.0 and 1.0")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be a finite number between 0.0 and 1.0")
    return numeric


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"


class OkResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: Literal[True] = True


class SelectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    song_title: str = Field(..., min_length=1, max_length=200)
    artist: str = Field(default="", max_length=200)
    album: str = Field(default="", max_length=200)
    mood_hint: str | None = Field(default=None, max_length=50)

    @field_validator("song_title", mode="before")
    @classmethod
    def _clean_song_title(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if has_control_chars(stripped):
            raise ValueError("song_title must not contain control characters")
        return stripped

    @field_validator("artist", "album", mode="before")
    @classmethod
    def _clean_optional_metadata(cls, value: object, info: ValidationInfo) -> object:
        if value is None:
            return ""
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if has_control_chars(stripped):
            raise ValueError(f"{info.field_name} must not contain control characters")
        return stripped

    @field_validator("mood_hint", mode="before")
    @classmethod
    def _clean_mood_hint(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if has_control_chars(stripped):
            raise ValueError("mood_hint must not contain control characters")
        return stripped if stripped else None


class SelectMoodRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mood: MoodLiteral

    @field_validator("mood", mode="before")
    @classmethod
    def _normalize_mood(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value


class AudioLevelRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    rms: float = Field(..., ge=0.0, le=1.0, allow_inf_nan=False)
    beat: StrictBool

    @field_validator("rms", mode="before")
    @classmethod
    def _validate_rms(cls, value: object) -> float:
        return _reject_bool_and_non_finite(value, "rms")


class AtmosphereOutput(BaseModel):
    """Strict validator applied to any output returned by atmosphere.get_atmosphere()."""

    model_config = ConfigDict(extra="ignore")

    mood: MoodLiteral
    weather: WeatherLiteral
    lighting: LightingLiteral
    fog_density: float = Field(..., ge=0.0, le=1.0, allow_inf_nan=False)
    fire_intensity: float = Field(..., ge=0.0, le=1.0, allow_inf_nan=False)
    firefly_activity: float = Field(..., ge=0.0, le=1.0, allow_inf_nan=False)
    character_animation: CharacterAnimationLiteral
    soundscape: SoundscapeLiteral
    narration: NarrationLiteral
    narration_text: str = Field(..., min_length=1, max_length=200)

    @field_validator("fog_density", "fire_intensity", "firefly_activity", mode="before")
    @classmethod
    def _validate_unit_float(cls, value: object, info: ValidationInfo) -> float:
        field_name = info.field_name or "value"
        return _reject_bool_and_non_finite(value, field_name)

    @field_validator("narration_text", mode="before")
    @classmethod
    def _validate_narration_text(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("narration_text must be a string")
        stripped = value.strip()
        if has_control_chars(stripped):
            raise ValueError("narration_text must not contain control characters")
        return stripped


class StateResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(..., ge=0)
    mood: MoodLiteral
    weather: WeatherLiteral
    lighting: LightingLiteral
    fog_density: float = Field(..., ge=0.0, le=1.0)
    fire_intensity: float = Field(..., ge=0.0, le=1.0)
    firefly_activity: float = Field(..., ge=0.0, le=1.0)
    character_animation: CharacterAnimationLiteral
    soundscape: SoundscapeLiteral
    narration: NarrationLiteral
    narration_text: str = Field(..., min_length=1, max_length=200)
    song_title: str = Field(default="", max_length=200)
    audio_url: str = Field(default="", max_length=500)
    audio_rms: float = Field(..., ge=0.0, le=1.0)
    audio_beat: bool
    updated_at: str