# [x] Phase 3 — LLM gateway (`./services/llm`)

**PARALLEL** — run concurrently with Phases 1–2, 4–6. Go. Takes the
monolith's `AI/LLM.go` out of `back/Aurora` and re-exposes it over gRPC.
Providers stay hardcoded (Ollama + LM Studio) until the split is finished.

## Objective

A standalone Go microservice implementing
`aurora.llm.v1.LLMService (Chat, GenerateTitle)`. Faithful port of
`AI/LLM.go` (`OLLAMA`, `LLM`, `Llm`) minus the webhook/context coupling.

## Consumes

- `./shared/gen/go/pb` — `llm`, `common`, `conversation` stubs.
- `./Aurora/AI/LLM.go` — logic to port:
  - `OLLAMA(messages, model.ModelConfig)` → uses `initializers.Clients.Ollama`
    (`ollama.ClientFromEnvironment()` → `:11434`) with `Chat` +
    optional `ThinkValue`; collects content + thinking.
  - `LLM(messages, model)` → LM Studio HTTP `http://localhost:1234/
    api/v0/chat/completions` with a big response body type (Usage, Stats,
    ModelInfo, Runtime). Streaming today is fire-and-forget via the `result
    chan`; this phase keeps non-stream behavior exact, exposes streaming as
    a gRPC server-stream.
  - `Llm(...)` → the audio-focused duplicate of `LLM` used only by
    `API/Audio.go`. It will be folded into `LLMService.Chat` (same shape);
    `Audio` on the gateway switches to calling `Chat` and the duplicate dies.
  - `GetUserConfig` (`./Aurora/utile/Config.go`) returns
    `constant.DefaultUserConfig` today — the service reads the same defaults
    (env or a small default-config proto message).

## Produces

```
services/llm/
├── go.mod                  # module github.com/mohammedaouamri5/aurora-llm
├── cmd/server/main.go     # gRPC server bootstrap
├── internal/llm/provider.go   # Ollama + LM Studio adapters behind one interface
├── internal/llm/ollama.go     # ported OLLAMA
├── internal/llm/studio.go     # ported LLM/Llm
├── internal/model/model.go    # ModelConfig -> per-provider conversion
├── internal/server/service.go # gRPC Chat/GenerateTitle impl
├── Dockerfile
└── README.md
```

## gRPC surface (via shared proto)

- `Chat(ChatRequest)` → server-stream `ChatResponse` chunks `{content,
  thinking, done}`. Request: `messages: repeated Message`, `model:
  ModelConfig`, `stream: bool`.
- `GenerateTitle(messages)` → `{title}` (ports the `titlePrompt` behavior
  from `logic/conversations.go:55` + `cleanTitle` — but **lives here**, not
  in conversation service).
- Health: `grpc.health.v1`.

## Provider handling (hardcoded for now)

- Ollama host from env `OLLAMA_HOST`, default the current env-based client
  (host-native Ollama at `127.0.0.1:11434`).
- LM Studio base from env `LMSTUDIO_URL`, default `http://localhost:1234`.
- Model selection: `ModelConfig` passed by the caller (gateway/conversation
  still send the same defaults today).

## Steps

1. Port `OLLAMA` exactly (message mapping incl. `Thinking`/`Images`/
   `ToolCalls`/`ToolName` at `LLM.go:40-82`).
2. Port `LLM`/`Llm` responses (the nested JSON types) into the studio adapter.
3. Implement `Chat` (unary when `stream=false`, server-stream when true).
4. Implement `GenerateTitle` with the `titlePrompt` + `cleanTitle` behavior
   (`conversations.go:55-138`).
5. Serve gRPC on `:50053`; add health; smoke-test against a running Ollama.
6. Add Dockerfile.

## Acceptance

- `goto ...cmd/server` starts; a smoke client calling `Chat` with a one-line
  message returns a non-empty response from the currently configured model.
- `GenerateTitle` returns ≤5 words, no quotes/periods (same `cleanTitle`
  rules).
- Zero imports of `./Aurora`; hardcoded provider URLs documented behind env
  vars.

## Explicitly out of scope

- No conversation context building, no memory/file retrieval — those belong
  to Conversation (Phase 4).
- No WS push — streaming here is gRPC-only; the gateway re-streams to
  sockets in Phase 7.
- No vLLM/llama.cpp/LM-Studio-diversity yet (goal supports them later).
- No `back/Aurora` edits.