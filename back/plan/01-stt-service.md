# Phase 1 — STT service (`./services/stt`) [x]

**PARALLEL** — run concurrently with Phases 2–6. Python. Takes the
monolith's `ai.Wisper` code out of `back/Aurora` and re-exposes it over
gRPC. Provider stays hardcoded (whisper-server `:8888`) until the split is
finished.

## Objective

A standalone Python speech-to-text microservice implementing
`aurora.stt.v1.STTService.Transcribe`. Faithful behavior port, so the
gateway swaps its HTTP call for a gRPC call with no behavior change.

## Consumes

- `./shared/gen/python/pb` (generated in Phase 0) — `stt_pb2`,
  `stt_pb2_grpc`.
- `./Aurora/AI/wisper.go:16` — the logic to port:
  - multipart POST to `http://localhost:8888/v1/audio/transcriptions`
  - fields: model `ggml-large-v3-turbo-q5_0`, language `en`,
    response_format `text`
  - parses `{task, language, text}` and returns text.

## Produces

```
services/stt/
├── pyproject.toml          # deps: grpcio, grpcio-tools, aurora-shared
├── stt_service/
│   ├── __init__.py
│   ├── server.py           # grpc server entrypoint
│   ├── transcribe.py       # ported Wisper logic (aiohttp/httpx multipart)
│   └── __main__.py
├── Dockerfile
└── README.md
```

## gRPC surface (via shared proto)

- `Transcribe(TranscribeRequest)` →
  - request: `audio: bytes`, `language: optional string`
  - response: `text: string`, `language: string`
  - error: `INVALID_ARGUMENT` on bad audio, `UNAVAILABLE` when whisper server
    is down.
- Health: `grpc.health.v1`.

## Provider handling (hardcoded for now)

- Whisper endpoint stays `http://localhost:8888` (the `whisper-server`
  container already runs in compose). Move the URL to an env var
  `WHISPER_URL`, default the current value — behavior identical.

## Steps

1. Copy `generated pb` import path config so the service resolves
   `aurora_shared.pb.stt_pb2`.
2. Implement `Transcribe`: receive bytes → build multipart body exactly as
   `wisper.go` → POST to `WHISPER_URL` → parse → return text/language.
3. Serve gRPC on `:50054` (agreed port map in README); add health service.
4. Write a local smoke client that sends a `.wav` sample from
   `./Aurora/Audio/` and asserts non-empty text.
5. Add Dockerfile (python slim, grpcio wheels).

## Acceptance

- `python -m stt_service` starts; grpcurl/`stt_client.py` transcribes a real
  wav with the same text `ai.Wisper` returns today.
- No imports from `./Aurora`, `./services/*` other than `aurora_shared`.
- hardcoded whisper URL is the only monolith-coupling, documented in README.

## Explicitly out of scope

- Do not change the audio pipeline, WS, or touch `back/Aurora` code.
- No auth (transcription audio is bounded by the service; gateway authz
  comes in Phase 7).
- No model switching UI — provider config stays a constant/env.