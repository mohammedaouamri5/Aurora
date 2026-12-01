# [x] Phase 2 — TTS service (`./services/tts`)

**PARALLEL** — run concurrently with Phases 1, 3–6. Python. Takes the
monolith's `ai.Kokoro*` code out of `back/Aurora` and re-exposes it over
gRPC. Provider stays hardcoded (kokoro Gradio `:7860` + CLI `:5000`)
until the split is finished.

## Objective

A standalone Python text-to-speech microservice implementing
`aurora.tts.v1.TTSService.Synthesize`. Faithful behavior port; the gateway
swaps its direct calls for gRPC with no behavior change.

## Consumes

- `./shared/gen/python/pb` — `tts_pb2`, `tts_pb2_grpc`, `common` `Wave`.
- `./Aurora/AI/kokoro.go` — the logic to port faithfully:
  - `get_event` → POST `http://127.0.0.1:7860/gradio_api/call/create` with
    `{text, "af_alloy", "en-us", "af_alloy"}` → `event_id`.
  - `get_voice` → GET .../create/{id}, pick longest SSE block, `parce()`
    regex-mangles `event: ...`/`data: ...` into JSON → `{path, phonitics}`.
  - `KokoroCLI` → POST `http://localhost:5000/tts` `{text, dst}` → writes
    `.res.wav` (panics on non-200 today — becomes a proper error).
  - `KokoroAPI` → event_id → voice → move generated wav to `utile.NewPath()`
    (`Audio/<ts>.wav`), return path + phonitics.
  - `./Aurora/utile/Files.go:11` `MoveFile` (copy then remove source).
  - `./Aurora/utile/time.go:13` `NewPath`.
  - Note the `/tmp/gradio/...` path is ephemeral — the service must copy the
    file to its own `Audio/` and return it in the response.

## Produces

```
services/tts/
├── pyproject.toml          # deps: grpcio, httpx, aurora-shared
├── tts_service/
│   ├── __init__.py
│   ├── server.py
│   ├── kokoro.py           # ported get_event/get_voice/parce/Synthesize
│   └── __main__.py
├── Dockerfile
└── README.md
```

## gRPC surface (via shared proto)

- `Synthesize(SynthesizeRequest)` →
  - request: `text: string`, `voice: optional string`, `language: optional`
  - response: `audio: bytes` (wav), `phonitics: string`, `path: string`
  - errors: `UNAVAILABLE` when kokoro gradio/CLI down, `INVALID_ARGUMENT`
    on empty text.
- Health: `grpc.health.v1`.

## Provider handling (hardcoded for now)

- `KOKORO_GRADIO_URL=http://127.0.0.1:7860`, `KOKORO_TTS_URL=localhost:5000`;
  defaults are today's values. Behavior identical.

## Steps

1. Port `get_event`, `get_voice`, `parce` (keep the regex exactly — it is
   the existing contract for parsing kokoro's SSE), `MoveFile`, `NewPath`
   into the service; add typing cleanup but no behavior change.
2. Implement `Synthesize`: text → event_id → poll voice → download/move wav →
   return bytes + phonitics. The `dst` path for `KokoroCLI` gets scoped to
   the service's own `Audio/` dir (`kokoro.go:150-153` used a hardcoded
   `/home/mohammedaouamri/DEV/Aurora/back/` prefix — replace with service
   cwd; the returned path is only meaningful inside this service now).
3. Serve gRPC on `:50055`; add health.
4. Smoke client: synthesize a known string, assert a wav is returned.
5. Add Dockerfile.

## Acceptance

- `python -m tts_service` starts; smoke client returns bytes for a short
  sentence identical to today's `KokoroAPI` output path.
- No imports from `./Aurora` or other service dirs.
- hardcoded gradio/CLI URLs documented in README, behind env defaults.

## Explicitly out of scope

- No voice selection UI / provider registry (Phase 8 may parameterize).
- No change to `constant.Wave` semantics; the `Wave` fields that the
  gateway currently sets (audioInput/audioOutput) live in `common.proto`,
  and this phase only adds the fields the service needs (text, output path,
  phonitics).
- No WS involvement, no `back/Aurora` edits.