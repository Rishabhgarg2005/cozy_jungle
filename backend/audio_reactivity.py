def calculate_audio_reactivity(rms, beat):

    rms = max(0.0, min(1.0, rms))

    fire_boost = rms * 0.4
    firefly_boost = rms * 0.3

    return {
        "fire_boost": fire_boost,
        "firefly_boost": firefly_boost,
        "beat_flash": bool(beat)
    }