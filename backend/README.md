\# Cozy Jungle Radio — Backend



FastAPI bridge connecting the QR phone controller, the AI Atmosphere Director plug-in, ElevenLabs cached audio assets, and the Unreal Engine 3D jungle scene.



\## Important Operational Notes



\- \*\*Fallback vs. Live AI:\*\* `atmosphere.py` currently runs a \*\*deterministic fallback\*\* (`mood\_hint` check -> keyword matching -> `calm` preset). No live LLM call is wired yet; `get\_atmosphere()` is the plug-in point for Rishabh. Even after an LLM is wired in, direction is based on song metadata (title, artist, album, optional mood hint), not audio analysis.

\- \*\*In-memory state resets on restart:\*\* Current mood, `version`, `updated\_at`, and audio reactivity fields live in process memory. Render free-tier instances may sleep or restart, resetting `version` back to `1` and mood back to `calm`. Unreal must maintain local fallback presets.

\- \*\*Concurrency \& version semantics:\*\* `POST /select` and `POST /select-mood` increment `version` and update `updated\_at` while preserving live `audio\_rms` / `audio\_beat`. A monotonic sequence number ensures a slow, older `/select` AI call cannot overwrite a newer mood choice. `POST /audio-level` updates `audio\_rms` and `audio\_beat` in place without incrementing `version` so Unreal does not re-trigger soundscapes or narration every 100ms.

\- \*\*Cached audio files:\*\* Place the eight ElevenLabs audio files (`sfx\_happy.mp3`, `sfx\_sad.mp3`, `sfx\_romantic.mp3`, `sfx\_calm.mp3`, `narr\_happy.mp3`, `narr\_sad.mp3`, `narr\_romantic.mp3`, `narr\_calm.mp3`) inside `static/audio/`\[cite: 7].



\## Endpoints



\### `GET /health` (and `HEAD /health`)

Minimal liveness check without leaking server internals.



Response (`200 OK`):

```json

{"status": "ok"}

```



\### `GET /state`

Returns the current atmosphere and audio reactivity snapshot (polled by Unreal every `0.5s`).



Response (`200 OK`):

```json

{

&#x20; "version": 1,

&#x20; "mood": "calm",

&#x20; "weather": "clear",

&#x20; "lighting": "soft\_moon",

&#x20; "fog\_density": 0.2,

&#x20; "fire\_intensity": 0.45,

&#x20; "firefly\_activity": 0.4,

&#x20; "character\_animation": "sit\_still",

&#x20; "soundscape": "sfx\_calm",

&#x20; "narration": "narr\_calm",

&#x20; "narration\_text": "Stay a little. The world can wait.",

&#x20; "audio\_rms": 0.0,

&#x20; "audio\_beat": false,

&#x20; "updated\_at": "2027-01-02T18:00:00Z"

}

```



\### `POST /select`

Validates song metadata, invokes `atmosphere.get\_atmosphere()` in a bounded worker pool with timeout (`AI\_TIMEOUT\_SECONDS`), strictly validates output against allowed enums and `\[0.0, 1.0]` ranges, falls back to the preset table on timeout/busy pool/invalid output/exception, guards against stale out-of-order writes, increments `version`, and returns the active state.



Request:

```json

{

&#x20; "song\_title": "Demo Song",

&#x20; "artist": "Demo Artist",

&#x20; "album": "Demo Album",

&#x20; "mood\_hint": null

}

```



Validation:

\- `song\_title`: required string, 1–200 chars after trim; embedded control characters rejected (`422`).

\- `artist`, `album`: optional strings (or `null`, coerced to `""`), max 200 chars.

\- `mood\_hint`: optional string or `null`, max 50 chars.



Response (`200 OK`): Same shape as `GET /state`.



\### `POST /select-mood`

Directly applies one of the four presets (`happy`, `sad`, `romantic`, `calm`), supersedes any in-flight `/select` lookup, increments `version`, and returns the new state.



Request:

```json

{"mood": "sad"}

```



Response (`200 OK`): Same shape as `GET /state`.



\### `POST /audio-level`

Updates `audio\_rms` and `audio\_beat` for real-time fire and firefly reactivity. Rate-limited per IP (default `20` requests/second; excess calls return `429` with `Retry-After: 1`). Rejects literal `NaN`/`Infinity` (`400`), float overflow (`422`), and invalid types (`422`). Extra fields (such as `timestamp`) are ignored safely.



Request:

```json

{"rms": 0.42, "beat": true}

```



Response (`200 OK`):

```json

{"ok": true}

```



\### `GET /` (and `HEAD /`)

Serves `static/index.html` (placeholder phone UI).



\### `GET /static/audio/{filename}` (and `HEAD`)

Serves `.mp3`, `.wav`, `.ogg`, `.m4a`, or `.flac` files strictly from `static/audio/` with `Cache-Control: no-cache` (ETag revalidation). Blocks path traversal, symlinks, subdirectories, hidden files, and double-encoded paths (`400`). Missing valid filenames return `404`.



\## Environment Variables



| Variable | Default | Purpose |

| --- | --- | --- |

| `APP\_ENV` | `production` | Environment label used in startup logs |

| `LOG\_LEVEL` | `INFO` | Python stdout logging level (`DEBUG`/`INFO`/`WARNING`/`ERROR`) |

| `PORT` | `8000` | Port bound by `uvicorn` (Render injects this automatically) |

| `CORS\_ORIGINS` | `\*` | Comma-separated allowed origins (trailing `/` stripped automatically) |

| `AI\_TIMEOUT\_SECONDS` | `5.0` | Timeout before `/select` falls back to presets |

| `ELEVENLABS\_TIMEOUT\_SECONDS` | `5.0` | Reserved timeout for future optional ElevenLabs API calls |

| `AUDIO\_RATE\_LIMIT\_PER\_SEC` | `20` | Max `POST /audio-level` requests per second per client IP |

| `MAX\_REQUEST\_BODY\_BYTES` | `16384` | Max request body size on `POST`/`PUT`/`PATCH` (enforced on streamed chunks too) |

| `TRUST\_PROXY\_HEADERS` | `false` | Set `true` behind Render to read the rightmost `X-Forwarded-For` IP |

| `PUBLIC\_BASE\_URL` | `""` | Deployed public URL (for QR code / docs) |

| `LLM\_API\_KEY` | `""` | API key for future AI plug-in (never logged) |

| `LLM\_MODEL` | `""` | Model identifier for future AI plug-in |

| `ELEVENLABS\_API\_KEY` | `""` | Reserved API key for optional ElevenLabs calls (never logged) |



\## Run Locally



Requires Python 3.10+ (3.11+ recommended). Run from inside `backend/`.



```bash

cd backend

python -m venv .venv

source .venv/bin/activate        # Windows PowerShell: .venv\\Scripts\\Activate.ps1

pip install -r requirements.txt

cp .env.example .env             # Windows PowerShell: copy .env.example .env

mkdir -p static/audio

uvicorn main:app --host 0.0.0.0 --port 8000

```



\## Deploy on Render (Step by Step)



1\. Push the repository with `backend/` containing these files.

2\. In Render: \*\*New +\*\* -> \*\*Web Service\*\* -> connect repository.

3\. Configure:

&#x20;  - \*\*Runtime:\*\* Python 3

&#x20;  - \*\*Root Directory:\*\* `backend`

&#x20;  - \*\*Build Command:\*\* `pip install -r requirements.txt`

&#x20;  - \*\*Start Command:\*\* `uvicorn main:app --host 0.0.0.0 --port $PORT`

&#x20;  - \*\*Instance Type:\*\* Free

&#x20;  - \*\*Health Check Path:\*\* `/health`

4\. Set Environment Variables (`APP\_ENV=production`, `LOG\_LEVEL=INFO`, `CORS\_ORIGINS=\*`, `AI\_TIMEOUT\_SECONDS=5.0`, `ELEVENLABS\_TIMEOUT\_SECONDS=5.0`, `AUDIO\_RATE\_LIMIT\_PER\_SEC=20`, `MAX\_REQUEST\_BODY\_BYTES=16384`, `TRUST\_PROXY\_HEADERS=true`, `PUBLIC\_BASE\_URL=https://<your-service>.onrender.com`, plus empty placeholders for `LLM\_API\_KEY`, `LLM\_MODEL`, `ELEVENLABS\_API\_KEY`).

5\. Deploy, verify `/health`, and inspect logs to confirm `client=` shows expected client IPs (adjust `AUDIO\_RATE\_LIMIT\_PER\_SEC` if multiple phones share auditorium Wi-Fi NAT).

6\. Ping `/health` right before judging so the free-tier instance is awake\[cite: 9].



\## How to Test



```bash

cd backend

python test\_backend.py --unit --base-url \[http://127.0.0.1:8000](http://127.0.0.1:8000)

```



Against Render (skip `--unit` when testing remotely):



```bash

python test\_backend.py --base-url https://<your-service>.onrender.com

```



\### curl Examples



```bash

curl -i \[http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)

curl -I \[http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)

curl -i \[http://127.0.0.1:8000/state](http://127.0.0.1:8000/state)



curl -i -X POST \[http://127.0.0.1:8000/select-mood](http://127.0.0.1:8000/select-mood) \\

&#x20; -H "Content-Type: application/json" \\

&#x20; -d '{"mood":"sad"}'



curl -i -X POST \[http://127.0.0.1:8000/select](http://127.0.0.1:8000/select) \\

&#x20; -H "Content-Type: application/json" \\

&#x20; -d '{"song\_title":"Demo Song","artist":null,"album":null,"mood\_hint":null}'



curl -i -X POST \[http://127.0.0.1:8000/select](http://127.0.0.1:8000/select) \\

&#x20; -H "Content-Type: application/json" \\

&#x20; -d '{"song\_title":"   "}'



curl -i -X POST \[http://127.0.0.1:8000/audio-level](http://127.0.0.1:8000/audio-level) \\

&#x20; -H "Content-Type: application/json" \\

&#x20; -d '{"rms":0.42,"beat":true}'



curl -i -X POST \[http://127.0.0.1:8000/audio-level](http://127.0.0.1:8000/audio-level) \\

&#x20; -H "Content-Type: application/json" \\

&#x20; -d '{"rms":NaN,"beat":true}'



curl -i --path-as-is \[http://127.0.0.1:8000/static/audio/%2e%2e%2fmain.py](http://127.0.0.1:8000/static/audio/%2e%2e%2fmain.py)

curl -i --path-as-is \[http://127.0.0.1:8000/static/audio/%252e%252e%252fmain.py](http://127.0.0.1:8000/static/audio/%252e%252e%252fmain.py)

```

