\# Cozy Jungle Radio — Demo Day Checklist



\## Live URLs

\- Backend: https://cozy-jungle-radio.onrender.com

\- State: https://cozy-jungle-radio.onrender.com/state

\- Phone page: https://cozy-jungle-radio.onrender.com/



\## Pre-demo (15 min before)

\- \[ ] Open /health and confirm {"status":"ok"}

\- \[ ] Open /state and confirm valid JSON

\- \[ ] Test all 4 mood buttons on phone

\- \[ ] Test upload .mp3

\- \[ ] Confirm 8 cached audio files return 200

\- \[ ] Confirm Unreal polls /state and changes

\- \[ ] Confirm audio\_rms/audio\_beat reactivity

\- \[ ] Confirm local fallback keys 1-4

\- \[ ] Backup video ready

\- \[ ] UptimeRobot active



\## Contract (do not change)

\- Moods: happy, sad, romantic, calm

\- Endpoints: /health, /state, /select-mood, /select, /upload-song, /audio-level

\- Audio paths: /static/audio/<file>, /static/uploads/<file>

\- State fields: version, mood, weather, lighting, fog\_density, fire\_intensity, firefly\_activity, character\_animation, soundscape, narration, narration\_text, song\_title, audio\_url, audio\_rms, audio\_beat, updated\_at



\## Fallback order

1\. Render live

2\. Local laptop server on hotspot (uvicorn main:app --host 0.0.0.0 --port 8000)

3\. Backup video

