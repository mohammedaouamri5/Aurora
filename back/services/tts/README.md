# Aurora TTS service

Standalone Python gRPC microservice implementing
`aurora.tts.v1.TTSService.Synthesize`. It forwards synthesis to the **kokoro
HTTP backend** (the `kokoro` container in compose) rather than talking to a
gradio UI.

## Architecture

```
frontend ──► gateway (/api/v1/tts/*) ──► tts gRPC (:50055) ──► kokoro HTTP (:8006)
              ├─ POST /tts/synthesize  (whole file via gRPC)      POST /tts
              ├─ POST /tts/stream      (SSE proxy, direct)  ──►   POST /tts/stream
              ├─ GET  /tts/voices      (proxy, direct)     ──►   GET  /voices
              └─ POST /tts/voices      (proxy, direct)     ──►   POST /voices
```

The kokoro backend exposes exactly 4 endpoints:

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/tts` | POST | synthesize the whole text -> `{audio (base64 wav), sample_rate, format, voice}` |
| `/tts/stream` | POST | SSE stream of per-chunk base64 wav (`audio`/`done`/`error` events) |
| `/voices` | GET | list available voices (`{voices: [{id, language, default, added}]}`) |
| `/voices` | POST | add a voice from an uploaded `voices-*.npz` (multipart `file`, optional `voice_id`) |

`GET /health` is the container healthcheck (not part of the app contract).

The default voice is `af_sarah` (override with `DEFAULT_VOICE`). Users can pick
a different default per account (see `users.voice` in the gateway) and each
request may override `voice`.

## Audio storage (S3/Garage only)

Synthesized audio is stored **only in object storage** — nothing is written to
the local filesystem. Every clip lands in the `tts-cache` bucket (created
automatically) under a stable key derived from the input:

```
tts/<sha256(voice + "\n" + speed + "\n" + text)>.wav
```

Requesting the same text+voice again returns the stored object without re-running
kokoro. `audio_path` in the gRPC response is always the object location,
`tts-cache/tts/<hash>.wav`. If object storage is unreachable the request falls
back to a fresh synthesis served from the response bytes (never breaks TTS), but
the clip is not persisted anywhere until storage is back.

Configuration (all optional):

| Variable | Default | Purpose |
| --- | --- | --- |
| `S3_ENDPOINT` | `localhost:3900` | S3 host:port (Garage) |
| `S3_ACCESS_KEY` | `GKauroradevaccesskey00001` | access key |
| `S3_SECRET_KEY` | `auroradevsecretkey0000…0001` | secret key |
| `S3_API_USE_SSL` | `0` | `1` when TLS terminates in front of the S3 port |
| `TTS_CACHE_BUCKET` | `tts-cache` | bucket holding the audio |
| `TTS_CACHE_ENABLED` | `1` | set `0` to disable caching |

The bucket is created automatically on first use.

## Run (native gRPC service)

```sh
python -m venv .venv
.venv/bin/pip install -e "../../shared/gen/python"
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m tts_service
```

Server listens on `:50055` (override with `TTS_PORT`). It reaches the kokoro
backend at `KOKORO_TTS_URL` (default `http://localhost:8006`).

The kokoro container is built from `kokoro_server/`:

```sh
docker compose build kokoro
docker compose up -d kokoro
```

## Smoke client

```sh
.venv/bin/python tts_client.py "Hello from Aurora"
.venv/bin/python tts_client.py "Bonjour le monde" --out bonjour.wav
```

Requires the kokoro container to be running (port 8006).

## gRPC surface

```
aurora.tts.v1.TTSService:
  Synthesize(SynthesizeRequest{text, voice}) -> SynthesizeResponse{audio, phonetics, audio_path}
grpc.health.v1
```

Errors: `INVALID_ARGUMENT` on empty text; `UNAVAILABLE` when kokoro is
down/unreachable or returns an error.

## Ported behavior

The old gradio SSE flow (`get_event` / `get_voice` / `parce` on
`/gradio_api/call/create`) was replaced by the HTTP backend above. The
synthesized wav is stored in object storage (see "Audio storage") and returned as
bytes. `phonetics` is not exposed by the backend, so it returns `""` (kept
for the gRPC contract).