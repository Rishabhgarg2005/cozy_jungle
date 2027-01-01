"""ElevenLabs narrator audio generation."""

import os
import tempfile
from pathlib import Path
from typing import Iterable

from elevenlabs.client import ElevenLabs

from config import settings

DEFAULT_VOICE_ID = "21m00Tcm4TlvDq8ikWAM"


def generate_voice(text: str, filename: str | Path) -> Path:
    """Generate one MP3 narration using the configured or default Rachel voice."""
    if not settings.elevenlabs_api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not configured")

    voice_id = os.getenv("ELEVENLABS_VOICE_ID", "").strip() or DEFAULT_VOICE_ID
    audio = ElevenLabs(api_key=settings.elevenlabs_api_key).text_to_speech.convert(
        text=text,
        voice_id=voice_id,
        model_id="eleven_multilingual_v2",
        output_format="mp3_44100_128",
    )
    return _save_audio(audio, filename)


def _save_audio(audio: Iterable[bytes], filename: str | Path) -> Path:
    path = Path(filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    byte_count = 0
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".mp3", delete=False) as output:
            temporary_path = Path(output.name)
            for chunk in audio:
                output.write(chunk)
                byte_count += len(chunk)
        if byte_count == 0:
            raise RuntimeError(f"ElevenLabs returned empty audio for {path.name}")
        temporary_path.replace(path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    return path
