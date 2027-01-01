"""ElevenLabs ambient soundscape generation."""

from pathlib import Path

from elevenlabs.client import ElevenLabs

from config import settings
from tts import _save_audio


def generate_sound(prompt: str, filename: str | Path) -> Path:
    """Generate a seamless looping jungle soundscape MP3."""
    if not settings.elevenlabs_api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not configured")

    audio = ElevenLabs(api_key=settings.elevenlabs_api_key).text_to_sound_effects.convert(
        text=prompt,
        duration_seconds=15,
        loop=True,
        model_id="eleven_text_to_sound_v2",
        output_format="mp3_44100_128",
    )
    return _save_audio(audio, filename)
