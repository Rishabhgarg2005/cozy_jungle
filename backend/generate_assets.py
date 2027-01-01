"""Generate the four cached soundscapes and four narrator clips."""

import argparse
from pathlib import Path
from typing import Callable

from presets import ALLOWED_MOODS, get_preset
from sound_effects import generate_sound
from tts import generate_voice

AUDIO_DIR = Path(__file__).resolve().parent / "static" / "audio"

SOUNDSCAPES = {
    "happy": (
        "A cheerful, magical tropical jungle at night: gentle birds, warm wind "
        "through lush leaves, soft crickets, and a quiet campfire. No speech or music."
    ),
    "sad": (
        "A melancholic jungle night with gentle rain falling on broad leaves, "
        "distant muted thunder, and quiet nighttime insects. No speech or music."
    ),
    "romantic": (
        "A dreamy, intimate tropical night with a warm breeze through leaves, "
        "soft crickets, and distant birds. No speech or music."
    ),
    "calm": (
        "A peaceful, quiet forest at night with a slow soft breeze, leaves "
        "rustling gently, and sparse distant insects. No speech or music."
    ),
}


def _generate_asset(
    path: Path,
    generator: Callable[[str, Path], Path],
    content: str,
    overwrite: bool,
) -> None:
    if path.exists() and not overwrite:
        print(f"Keeping existing {path.name}")
        return
    print(f"Generating {path.name}")
    generator(content, path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Regenerate assets even when files already exist",
    )
    args = parser.parse_args()

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    for mood in sorted(ALLOWED_MOODS):
        preset = get_preset(mood)
        _generate_asset(
            AUDIO_DIR / f"narr_{mood}.mp3",
            generate_voice,
            preset["narration_text"],
            args.overwrite,
        )
        _generate_asset(
            AUDIO_DIR / f"sfx_{mood}.mp3",
            generate_sound,
            SOUNDSCAPES[mood],
            args.overwrite,
        )
    print("All eight audio assets are ready.")


if __name__ == "__main__":
    main()
