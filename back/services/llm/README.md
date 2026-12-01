# aurora-llm

The model gateway. Wraps Ollama (primary) and LM Studio behind
`aurora.llm.v1.LLMService`, adding the parts a plain adapter does not give you:
reasoning interpretation, vision input, streaming, tool calling, capability
discovery, VRAM management and real error classification.

## Surface

| RPC | purpose |
|-----|---------|
| `Chat` | one completion, returns content + reasoning + tool calls + usage |
| `ChatStream` | server-streaming completion, one `ChatStreamResponse` per delta |
| `GenerateTitle` | short conversation title (Ollama only) |
| `Embed` | dense vectors, always through Ollama |
| `ListModels` | every model on every reachable provider; capabilities opt-in |
| `ShowModel` | one model's capabilities in detail |
| `Unload` | evict models from provider memory, freeing VRAM |

A provider that is down is skipped rather than failing the whole call, so a
dead LM Studio cannot break the picker for Ollama models. `Chat` routes to the
provider named by `ModelConfig.options["provider"]`: `"studio"` -> LM Studio,
anything else -> Ollama. Embeddings always go through Ollama.

## Reasoning

`thinking` is a tri-state, not a bool:

| `thinking_mode` | wire | effect |
|-----------------|------|--------|
| `UNSPECIFIED` | *(absent)* | falls back to the legacy `thinking` bool |
| `AUTO` | *(absent)* | no `think` field sent; the model default applies |
| `ENABLED` | `think: true` or `"low"`/`"medium"`/`"high"` | forces reasoning on |
| `DISABLED` | `think: false` | suppresses reasoning on models that think by default |

Reasoning text is returned on its own field (`thinking`) rather than mixed into
`content`, both unary and per-delta in the stream, so a client can render it as
a collapsible panel. `thinking_level` only takes effect for models that grade
their reasoning; other models reject a non-boolean, so it is never sent to them.

## Vision

`common.v1.Message.images` carries raw bytes. The gateway accepts data URLs or
bare base64 at the HTTP layer and validates before any provider call:

- 20 MiB per image, 16 images per message
- PNG / JPEG / GIF / BMP / WebP / TIFF / AVIF, sniffed from magic bytes
- the target model is checked against its own `vision` capability

A rejection is a client error (`InvalidArgument`, HTTP 400) with a message
naming the cause, rather than an opaque decoder failure from deep inside
Ollama. A model whose capabilities cannot be read is let through, since refusing
on missing metadata would block models that work fine.

## Capabilities

`ListModels(include_capabilities)` and `ShowModel` report what each model can
actually do, read from Ollama's own `Show` metadata rather than guessed from the
name: `vision`, `tools`, `thinking`, `embedding`, trained context length, and
whether the model carries a vision projector. Results are cached for five
minutes, since capabilities only change when a model is pulled.

Capability detection is off by default in `ListModels` because it costs one
extra round trip per model. Pass `?capabilities=1` to the gateway route.

## Model options

`ModelConfig.options` is a `map<string,string>` that is coerced to real JSON
types before being sent, because Ollama silently drops an option that arrives as
a string. `num_ctx: "8192"` reaches the provider as the number `8192`.
`max_tokens` becomes `num_predict` and `temperature` fills in only when the
options map does not already pin it, so an explicit option always wins.

## Errors

Provider failures are classified instead of being flattened to `Unavailable`:

| condition | gRPC | HTTP |
|-----------|------|------|
| model not found (404) | `NotFound` | 404 |
| bad request (400) | `InvalidArgument` | 400 |
| image rejected | `InvalidArgument` | 400 |
| provider unreachable | `Unavailable` | 503 |
| 5xx, 429, 413 | `Unavailable` / `ResourceExhausted` | 503 |

The point is that a missing model must not look like a dead server, or clients
retry forever against something that will never succeed.

## Env

| var | default | use |
|-----|---------|-----|
| `LLM_PORT` | `50053` | gRPC listen port |
| `OLLAMA_HOST` | (ollama env default) | host-native Ollama, `127.0.0.1:11434` |
| `LMSTUDIO_URL` | `http://localhost:1234` | LM Studio `api/v0/chat/completions` |
| `EMBED_MODEL` | `nomic-embed-text` | embedding model |
| `LLM_REQUEST_TIMEOUT` | `10m` | per-request generation budget; `0` disables |

The timeout is generous by default on purpose: loading a large model off disk
plus inference on a CPU-only box comfortably exceeds a minute.

## Defaults

A nil `ModelConfig` falls back to the monolith's `constant.DefaultUserConfig`:
`Chat` -> `MainChatter` (gemma4:12b), `GenerateTitle` -> `TitelGenerator`
(gemma3:270m), `Embed` -> `nomic-embed-text`. A present `ModelConfig` is used
verbatim.

Two values from the original config are deliberately not carried over, because
they were never actually sent and honouring them literally would be a
regression now that they are: `num_ctx: 1024` is *below* Ollama's own 2048
default and would shrink the context window, and `num_predict: 25` looks copied
from the title generator and would cap every chat reply at 25 tokens while
silently defeating the 400-token budget beside it. `MaxTokens` is therefore the
single source of truth for the generation budget. `TestDefaultsDoNotFightThemselves`
locks both invariants in.

## Build / test / run

```
go build ./... && go test ./...
go run ./cmd/server           # or: go build -o aurora-llm ./cmd/server
```

## Docker

Build from the repo `back/` root so the local `aurora-shared` module resolves:

```
docker build -f services/llm/Dockerfile -t aurora-llm .
```

## Layout

```
cmd/server/main.go           # bootstrap: gRPC + health + reflection
internal/model/model.go      # ModelConfig -> Config, defaults, provider hint
internal/model/options.go    # string options -> typed Ollama options
internal/llm/provider.go     # Provider interface + dispatch
internal/llm/ollama.go       # Ollama adapter: chat, stream, embed, unload
internal/llm/capabilities.go # Show-based capability detection + cache
internal/llm/image.go        # vision payload validation
internal/llm/errors.go       # provider error -> gRPC code
internal/llm/result.go       # Result/Usage, provider-independent
internal/llm/studio.go       # LM Studio adapter (no streaming, no vision)
internal/server/service.go   # gRPC surface
```

## Known limits

- LM Studio has no streaming, no vision and no capability reporting. The
  adapter says so rather than silently degrading: `ChatStream` falls back to a
  single event, and `ShowModel` returns `Unimplemented` for that provider.
- Streaming is Ollama-only.
