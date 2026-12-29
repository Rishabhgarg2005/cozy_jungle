import json
from atmosphere import client, MODEL


def detect_emotion(song, artist, album):

    prompt = f"""
    Analyze the emotional meaning of this song
    using its metadata.

    Song: {song}
    Artist: {artist}
    Album: {album}

    Choose exactly one emotion:
    happy, sad, romantic, calm.

    Return JSON:
    {{
        "emotion": "sad",
        "confidence": 0.85,
        "reason": "Short explanation"
    }}

    Confidence must be between 0 and 1.
    Do not claim audio analysis.
    """

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": "You are a music emotion interpretation AI."
            },
            {
                "role": "user",
                "content": prompt
            }
        ],
        response_format={
            "type": "json_object"
        }
    )

    return json.loads(
        response.choices[0].message.content
    )