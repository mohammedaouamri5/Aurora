# aurora-conversation

Port of the monolith's conversation domain — `logic/conversations.go`,
`API/Conversation.go` (NewChat/List) and `API/Messages.go`
(GetMessage/Send) — as a Go gRPC microservice. Implements
`aurora.conversation.v1.ConversationService` (protos live in
`shared/proto/aurora/conversation/v1`).

## Surface

- `CreateConversation(user_id, assistant_id?)` -> conversation. Ports `NewChat`:
  UUID checks, default assistant, insert row (title `"New Chat"`), seed the
  `[system]` message in Mongo, store in the service-local chat cache.
- `ListConversations(user_id)` -> summaries. Ports `SELECTALLConversation`.
- `GetMessages(conversation_id)` -> `{messages}`. Ports `GetMessage` +
  `LoadChatFromMongo` + cache store.
- `SendMessage(conversation_id, text)` -> stored user message; starts async
  reply generation (ports `SendTextMessage` + `logic.TextResponce`).
- `Watch(conversation_id)` -> server-stream of `MessageStreamEvent` /
  `TitleStreamEvent`, the same messages old `constant.Broadcast` pushed to
  `/ws/messages` and `/ws/titles`. The gateway (Phase 7) re-publishes these
  over sockets.
- Health: `grpc.health.v1`; reflection enabled.

## Data ownership

- Postgres `conversations` (metadata + title) — sqlc from the shared schema.
- Mongo DB `Aurora`, collection `conversations`, doc
  `{conversationID, messages}` — port of `utile/mongodb.go`.
- `constant.CurrentChats` becomes the service-local chat cache.

## Reply flow (faithful port)

1. `SendMessage` stores the user message (async Mongo `$push` + cache).
2. Reply goroutine calls the LLM service `Chat` (was `ai.OLLAMA`), assembles
   the assistant message, pushes it to the `Watch` stream, updates the cache,
   and asynchronously persists to Mongo.
3. At >=5 user messages a title goroutine calls LLM `GenerateTitle` and, only
   if the current title is empty or `"New Chat"`, stores it + emits a
   `TitleStreamEvent`.

## Env

| var                  | default                    | use                                   |
|----------------------|----------------------------|---------------------------------------|
| `CONVERSATION_PORT`  | `50052`                    | gRPC listen port                       |
| `DATABASE_URL`       | `postgres://…@localhost:6500/Aurora?sslmode=disable` | Postgres (conversations table) |
| `MONGO_URI`          | `mongodb://localhost:27017`| Mongo (DB `Aurora`, conversations)    |
| `LLM_ADDR`           | `localhost:50053`          | Phase 3 LLM gateway endpoint          |
| `CHAT_MODEL`         | `gemma4:12b`               | override the chat model               |
| `CHAT_THINKING`      | `true`                     | `"false"` disables chat thinking      |
| `TITLE_MODEL`        | `gemma3:270m`              | override the title model              |

Defaults mirror `constant.DefaultUserConfig`.

## Build / test / run

```
go build ./... && go test ./...    # also: go test -race ./...
DATABASE_URL='postgres://postgres:password1234@localhost:6501/Aurora?sslmode=disable' \
  go run ./cmd/server
```

Requires a running Mongo (scratch: `docker run -d -p 27017:27017 mongo:latest`)
and the LLM service (Phase 3).

## Docker

Build from the repo `back/` root so the local `aurora-shared` module resolves,
then run alongside llm/postgres/mongo:

```
docker build -f services/conversation/Dockerfile -t aurora-conversation .
```

## Layout

```
cmd/server/main.go          # bootstrap: postgres + mongo + LLM dial, gRPC/health/reflection
internal/db/postgres.go     # conversations CRUD via sqlc (shared schema)
internal/db/mongo.go        # messages push/load/create (port of utile/mongodb.go)
internal/llmclient/         # thin gRPC client for aurora.llm.v1.LLMService
internal/service/service.go # RPC impl + reply/title flows
internal/service/hub.go     # per-conversation Watch fan-out (port of constant.Broadcast)
internal/service/convert.go # db.Message <-> proto conversions
internal/service/defaults.go# constants + MainChatter/TitelGenerator defaults
internal/service/service_test.go
```