from atmosphere import client, MODEL


def generate_narration(song, artist, emotion):

    prompt = f"""
    You are the narrator of Cozy Jungle Radio.

    Song: {song}
    Artist: {artist}
    Emotion: {emotion}

    Write a short, immersive, poetic sentence
    that connects the song's emotion with nature.

    Rules:
    - Maximum 12 words.
    - Atmospheric and emotional.
    - No song lyrics.
    - No explanations.
    - Return only the narration sentence.
    """

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": "You are an immersive jungle storyteller."
            },
            {
                "role": "user",
                "content": prompt
            }
        ]
    )

    return response.choices[0].message.content.strip()