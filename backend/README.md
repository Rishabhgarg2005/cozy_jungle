# Cozy Jungle Radio — Backend

FastAPI bridge connecting the QR phone controller, the AI Atmosphere Director plug-in, ElevenLabs cached audio assets, uploaded tracks, and the Unreal Engine 3D jungle scene.

## Important Operational Notes

- **Fallback vs. Live AI:** `atmosphere.py` calls the configured LLM and validates its response; if unavailable or invalid, the caller uses a deterministic fallback (`mood_hint` check -> keyword matching -> `calm` preset). Direction is metadata-based (song title, artist, album, optional mood hint), not raw audio analysis.
- **In-memory state & ephemeral uploads:** Current mood, `version`, `song_title`, `audio_url`, `updated_at`, and audio reactivity live in memory. Uploaded files live in `static/uploads/` on local disk. On Render's free tier, instances sleep or restart, resetting state and clearing uploaded files[cite: 9]. Unreal should keep local fallback presets[cite: 9].
- **Concurrency & version semantics:** `POST /select`, `POST /select-mood`, and `POST /upload-song` increment `version` and update `updated_at` while preserving live `audio_rms` / `audio_beat`. A monotonic sequence number prevents slower older lookups from overwriting newer selections. `POST /audio-level` updates `audio_rms` and `audio_beat` in place without incrementing `version`.
- **Cached ElevenLabs files:** Generate the eight files in `static/audio/` by running `python generate_assets.py` from `backend/`. The generator uses the exact preset narration text, creates 15-second looping soundscapes, and keeps existing files unless `--overwrite` is supplied. Set `ELEVENLABS_VOICE_ID` to override the default Rachel voice.

## Endpoints

### `GET /health` (and `HEAD /health`)
Response (`200 OK`): `{"status": "ok"}`

### `GET /state`
Returns the current atmosphere, uploaded track reference, and audio reactivity snapshot (polled by Unreal every `0.5s`).

```json
{
  "version": 1,
  "mood": "calm",
  "weather": "clear",
  "lighting": "soft_moon",
  "fog_density": 0.2,
  "fire_intensity": 0.45,
  "firefly_activity": 0.4,
  "character_animation": "sit_still",
  "soundscape": "sfx_calm",
  "narration": "narr_calm",
  "narration_text": "Stay a little. The world can wait.",
  "song_title": "",
  "audio_url": "",
  "audio_rms": 0.0,
  "audio_beat": false,
  "updated_at": "2027-01-02T18:00:00Z"
}
```

### `POST /select`
Validates song metadata, calls `atmosphere.get_atmosphere()` with timeout and strict validation, sets `song_title`, clears `audio_url`, increments `version`, and returns the new state.

### `POST /select-mood`
Applies one of `happy`, `sad`, `romantic`, `calm`, clears `song_title` and `audio_url`, supersedes in-flight lookups, increments `version`, and returns the new state.

### `POST /upload-song`
Accepts `multipart/form-data`:
- `file`: required `.mp3` or `.wav` file (max `MAX_UPLOAD_BYTES`, default `15 MB`). Validates extension, non-empty payload, and file magic bytes (`ID3`/MPEG frame or `RIFF....WAVE`).
- `song_title`: optional string (max `200` chars; control characters rejected with `422`).

Saves atomically to `static/uploads/track_<timestamp>_<uuid>.<ext>`, builds `audio_url` using `PUBLIC_BASE_URL` or the request base URL (honoring `X-Forwarded-Proto` when `TRUST_PROXY_HEADERS=true`), calls `get_atmosphere(song_title, "", "", None)` (falling back to `calm` on error/timeout/invalid output), updates state, prunes older uploads beyond `MAX_UPLOADED_FILES` / `MAX_UPLOAD_STORAGE_MB`, and returns the new state JSON. Rate-limited per IP (`UPLOAD_RATE_LIMIT_PER_MIN`, default `10/min`).

### `POST /audio-level`
Updates `audio_rms` (`0.0–1.0`) and `audio_beat` (strict boolean) without incrementing `version`. Returns `{"ok": true}`. Rate-limited per IP (`AUDIO_RATE_LIMIT_PER_SEC`, default `20/sec`).

### `GET /` (and `HEAD /`)
Serves `static/index.html` (placeholder phone UI with mood buttons, metadata form, track uploader, and `<audio>` preview).

### `GET /static/audio/{filename}` & `GET /static/uploads/{filename}` (and `HEAD`)
Serves allowed audio files strictly from their respective directories with `X-Content-Type-Options: nosniff`. Blocks path traversal, double encoding, symlinks, subdirectories, `.gitkeep`/dotfiles, and unsupported extensions (`400`).

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `production` | Environment label in startup logs |
| `LOG_LEVEL` | `INFO` | Stdout log level |
| `PORT` | `8000` | Port bound by `uvicorn` (Render injects this) |
| `CORS_ORIGINS` | `*` | Comma-separated allowed origins |
| `AI_TIMEOUT_SECONDS` | `5.0` | Timeout before `/select` or `/upload-song` falls back |
| `ELEVENLABS_TIMEOUT_SECONDS` | `5.0` | Reserved timeout for future ElevenLabs calls |
| `AUDIO_RATE_LIMIT_PER_SEC` | `20` | Max `/audio-level` requests/sec per IP |
| `UPLOAD_RATE_LIMIT_PER_MIN` | `10` | Max `/upload-song` requests/min per IP |
| `MAX_REQUEST_BODY_BYTES` | `16384` | Max JSON body size on non-upload routes |
| `MAX_UPLOAD_BYTES` | `15728640` | Max uploaded audio file size (15 MB) |
| `MAX_UPLOADED_FILES` | `20` | Rolling cap on stored uploaded tracks |
| `MAX_UPLOAD_STORAGE_MB` | `100` | Rolling total size cap for `static/uploads/` |
| `TRUST_PROXY_HEADERS` | `false` | Set `true` behind Render for `X-Forwarded-For` / `X-Forwarded-Proto` |
| `PUBLIC_BASE_URL` | `""` | Leave blank locally; set to `https://<service>.onrender.com` on Render |
| `LLM_API_KEY` / `LLM_MODEL` | `""` | LLM configuration for atmosphere generation (never logged) |
| `ELEVENLABS_API_KEY` | `""` | ElevenLabs key for generating narrator and soundscape assets (never logged) |
| `ELEVENLABS_VOICE_ID` | Rachel voice | Optional ElevenLabs narrator voice override |

## Run Locally (Windows CMD)

```cmd
cd backend
mkdir static\uploads
type nul > static\uploads\.gitkeep
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn main:app --host 0.0.0.0 --port 8000
```

## Deploy on Render

- **Root Directory:** `backend`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
- **Health Check Path:** `/health`
- Set `TRUST_PROXY_HEADERS=true` and `PUBLIC_BASE_URL=https://<your-service>.onrender.com`.

## How to Test

```cmd
python test_backend.py --unit --base-url [http://127.0.0.1:8000](http://127.0.0.1:8000)
```

Note: `test_backend.py` sends 6 requests to `POST /upload-song`; running it twice within 60 seconds can trigger `429` from the upload rate limiter (expected).