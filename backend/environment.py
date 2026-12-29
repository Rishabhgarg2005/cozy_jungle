import json
from atmosphere import client, MODEL


def generate_environment(emotion):

    prompt = f"""
    You control the environment of a virtual jungle.

    Current emotional mood: {emotion}

    Generate environment parameters.

    Return JSON containing:

    weather
    lighting
    fog_density
    fire_intensity
    firefly_activity

    All intensity values must be between 0 and 1.

    Example:
    {{
        "weather": "rain",
        "lighting": "moonlight",
        "fog_density": 0.6,
        "fire_intensity": 0.35,
        "firefly_activity": 0.15
    }}
    """

    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {
                "role": "system",
                "content": "You are a virtual environment director."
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