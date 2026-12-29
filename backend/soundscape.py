def select_soundscape(emotion):

    soundscapes = {
        "happy": "sfx_happy.mp3",
        "sad": "sfx_sad.mp3",
        "romantic": "sfx_romantic.mp3",
        "calm": "sfx_calm.mp3"
    }

    return soundscapes.get(
        emotion,
        "sfx_calm.mp3"
    )