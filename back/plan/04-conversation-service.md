# [x] Phase 4 — Conversation service (`./services/conversation`)

**PARALLEL** — run concurrently with Phases 1–3, 5–6. Go. Takes the
conversation domain out of `back/Aurora`: `logic/conversations.go`,
`API/Conversation.go` (NewChat/List) and `API/Messages.go`
(GetMessage/Send), plus the Mongo message storage (`utile/mongodb.go`).
This is the service the gateway talks to for everything chat-related.

## Objective

Own the conversation domain: conversations (Postgres), messages (Mongo),
current-chat cache, title generation. Calls LLM via gRPC (Phase 3) instead
of importing `AI/`. Exposes a gRPC API which is the single door for
conversation traffic.

## Consumes

- `./shared/gen/go/pb` — `conversation`, `common`, `llm` stubs.
- Port source: `./Aurora/logic/conversations.go`, `API/Conversation.go`,
  `API/Messages.go`, `utile/mongodb.go`, `constant/constants.go`
  (WS managers + default configs), `utile/Searchdb.go`, `utile/Errors.go`.
- DB: Postgres (`conversations` table), Mongo (`conversations` collection).

## Produces

```
services/conversation/
├── go.mod                  # module github.com/mohammedaouamri5/aurora-conversation
├── cmd/server/main.go
├── internal/
│   ├── db/postgres.go      # conversations CRUD (sqlc from shared schema)
│   ├── db/mongo.go         # messages push/load (port of utile/mongodb.go)
│   ├── service/service.go  # gRPC impl
│   └── ws/                 # (Phase 7 owns the gateway WS; this service
│                           #  exposes a Watch stream for it to re-publish)
├── Dockerfile
└── README.md
```

## gRPC surface (via shared proto)

- `Create(CreateRequest{assistant_id?})` → `Conversation`
  (port `NewChat`: UUID checks via `Searchdb`, insert row, seed system msg
  in Mongo, store `CurrentChats`).
- `List(ListRequest{user_id})` → `{conversation_id, created_at,
  assistant_id, titel}` (port `SELECTALLConversation`, incl. the current
  lowercase-column aliasing).
- `GetMessages(conversation_id)` → `{messages}`
  (port `GetMessage` + `LoadChatFromMongo` + `CurrentChats.Store`).
- `SendMessage(conversation_id, text)` → `Message`; **starts async reply
  generation** exactly as today's `SendTextMessage` + `logic.TextResponce`
  do (see below).
- `Watch(conversation_id)` → server-stream of `MessageStream`/`TitleStream`
  so Phase 7 can push to `/ws/messages` and `/ws/titles` without the service
  owning sockets.
- Health: `grpc.health.v1`.

## Data ownership

- Postgres `conversations` (metadata + titel) — owned here.
- Mongo `conversations` (message list) — owned here.
- `constant.CurrentChats` (in-memory per-conversation cache) becomes
  service-local state.

## Reply flow (faithful port)

- `SendMessage` stores the user message, triggers `TextResponce` in a
  goroutine: call LLM gateway `Chat` (was `ai.OLLAMA`), assemble assistant
  `Message`, push to the `Watch` stream, update `CurrentChats`, kick off
  `GenerateTitle` (LLM gateway) at ≥5 user messages, honor the
  "only title once" rule.

## Provider coupling (hardcoded for now)

- LLM calls go to the LLM service gRPC endpoint (`LLM_ADDR`,
  default `:50053`) — no direct Ollama/LM Studio import.
- LLM model config stays `constant.DefaultUserConfig` (moved here), i.e.
  today's hardcoded `gemma4:12b` / `gemma3:270m` defaults.

## Steps

1. [x] Port Mongo push/load + conversation CRUD + cache to service internals.
2. [x] Implement `Create/List/GetMessages` exactly (message keys/casing match
   the current JSON so the frontend sees no change).
3. [x] Implement `SendMessage` reply flow against the LLM gRPC client.
4. [x] Implement `Watch` stream (wrap the in-process broadcast that used
   `constant.Broadcast`).
5. [x] Serve gRPC on `:50052`; health; smoke test with a live Mongo + LLM stub.
6. [x] Dockerfile.

## Acceptance

- gRPC client performs Create → Send → GetMessages and reproduces today's
  semantics including the `[system, user, assistant...]` message list and
  title fallback (`cleanTitle`).
- The service imports **no `./Aurora` package**; LLM is reached only via
  `aurora_shared` gRPC stubs.
- `Watch` stream yields the same messages the old `Broadcast` pushed.

## Explicitly out of scope

- No auth/JWT (gateway owns it; the service trusts `user_id` on the wire
  only inside the trusted gRPC mesh).
- No memory/file RAG retrieval yet — goal has it, but nothing to extract.
- No WS listeners here (gateway keeps them in Phase 7).
- No `back/Aurora` edits.