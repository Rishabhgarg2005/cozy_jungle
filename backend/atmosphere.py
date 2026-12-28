
import os
import json
from openai import OpenAI
from dotenv import load_dotenv

load_dotenv()

client = OpenAI(
    api_key=os.getenv("OPENAI_API_KEY")
)

def generate_atmosphere(song_title, artist, album):

    prompt = f"""
    You are the AI brain of Cozy Jungle Radio.

    Understand the emotional mood of this song
    using its metadata:

    Song: {song_title}
    Artist: {artist}
    Album: {album}

    Choose one mood:
    happy, sad, romantic, calm.

    Generate a jungle environment based on
    the selected mood.
    Don't generate the content that mentioned couples 
    in any type of mood.
    Return JSON with:
    mood,
    weather,
    lighting,
    fog_density,
    fire_intensity,
    firefly_activity,
    character_animation,
    narration_text.
    """

    response = client.chat.completions.create(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        messages=[
            {
                "role": "system",
                "content": "You generate structured jungle environment settings."
            },
            {
                "role": "user",
                "content": prompt
            }
        ],
        response_format={"type": "json_object"}
    )

    result = response.choices[0].message.content

    return json.loads(result)


# Example
if __name__ == "__main__":

    atmosphere = generate_atmosphere(
        "Perfect",
        "Ed Sheeran",
        "Divide"
    )

    print(json.dumps(atmosphere, indent=4))
