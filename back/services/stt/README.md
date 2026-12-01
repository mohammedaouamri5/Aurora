# Aurora STT service

Port of the monolith's `ai.Wisper` (`back/Aurora/AI/wisper.go`) to a
standalone Python gRPC microservice implementing
`aurora.stt.v1.STTService.Transcribe`.

## Run

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"
WHISPER_URL=http://localhost:8888 .venv/bin/python -m stt_service
```

Server listens on `:50054` (override with `STT_PORT`). Health + reflection
services are enabled.

## Smoke client

```sh
.venv/bin/python stt_client.py tests/samples/sample.wav
.venv/bin/python stt_client.py path/to/any.wav --language en
```

Requires the whisper-server container (`aurora-whisper`, published on host
`:8888`, from `back/docker-compose.yml`) to be running, or any
`WHISPER_URL` that exposes the go-whisper `/api/whisper/transcribe` endpoint.

The go-whisper container needs at least one model downloaded into its
`/data` volume. `ggml-tiny` (~75MB) is the dev default:

```sh
curl -X POST localhost:8888/api/whisper/model \
  -H 'Content-Type: application/json' -d '{"model":"ggml-tiny"}'
```

## gRPC surface

```
aurora.stt.v1.STTService:
  Transcribe(TranscribeRequest{audio, filename, language}) -> TranscribeResponse{text, language, task, segments}
grpc.health.v1
```

Errors: `INVALID_ARGUMENT` on empty audio; `UNAVAILABLE` when whisper is
down/unreachable.

## Provider coupling (documented)

The whisper endpoint is configured via `WHISPER_URL` (default
`http://localhost:8888`; compose sets `http://whisper-server:8081`). This is
the only provider-coupling; it will be replaced by service discovery in a
later phase.

## Behavior

- multipart POST to `${WHISPER_URL}/api/whisper/transcribe`
- form fields: `audio` (audio bytes), `model=ggml-tiny` (`WHISPER_MODEL`),
  `filename`, `language=en` (`WHISPER_LANGUAGE`)
- sends `Accept: application/json`; parses
  `{object, language, segments:[{start, end, text}]}` and assembles the
  top-level `text` from the segments when absent.