from atmosphere import generate_atmosphere
from emotion import detect_emotion
from environment import generate_environment
from animation import select_animation
from narration import generate_narration
from soundscape import select_soundscape


def run_ai(song, artist, album):

    # 1. Detect emotion
    emotion_data = detect_emotion(
        song, artist, album
    )

    emotion = emotion_data["emotion"]

    # 2. Generate environment
    environment = generate_environment(
        emotion
    )

    # 3. Select character animation
    animation = select_animation(
        emotion
    )

    # 4. Generate narration
    voice_text = generate_narration(
        song, artist, emotion
    )

    # 5. Select soundscape
    audio = select_soundscape(
        emotion
    )

    # 6. Combine all outputs
    result = {
        "song": song,
        "artist": artist,
        "emotion": emotion,
        "environment": environment,
        "animation": animation["animation"],
        "narration_text": voice_text,
        "soundscape": audio
    }

    return result


if __name__ == "__main__":

    import json

    output = run_ai(
        "Someone Like You",
        "Adele",
        "21"
    )

    print(json.dumps(output, indent=4))