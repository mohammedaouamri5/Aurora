# [x] Phase 7 — Gateway integration (`./Aurora` becomes the thin API gateway)

**SERIAL** — after Phases 0–6 have shipped their gRPC services. The only
phase that edits `./Aurora`. Goal: `./Aurora` keeps serving the **frontend
contract**, but its handlers become gRPC clients over the new services,
and all monolith AI/logic/mongo code is deleted.

## Objective

Delete the monolith guts and re-point the outer API (routes, auth, WS,
upload, audio speech pipeline) at the services.

## Consumes

- `./shared/gen/go/pb` — all service clients.
- Services from Phases 1–6 (deployed or runnable locally on the agreed
  ports).
- `./Aurora` as it exists today (this is where the cut-over happens).
- The frontend contract (must stay intact): `/ws/messages`, `/ws/titles`,
  `/auth/login`, `/auth/register`, `/Messages` GET/POST, `/conversations`,
  `/RAG/my-docs`, `/RAG/upload-file`.

## What stays in `./Aurora`

- Gin router + CORS + TLS on `:8443` (`main.go`).
- `route/route.go` (endpoint shapes unchanged).
- JWT auth middleware, user register/login/logout (`API/Authentication.go`,
  `API/User.go`).
- Postgres `users`/`assistants` read access (auth domain) — or delegate to
  auth service if Phase 0's `auth.v1.AuthService` is implemented; otherwise
  keep the local GORM user repo behind the same handler signatures.
- WS hub implementation (`constant.Constants`/`Broadcast`, hub
  `UnregisteredMessages` etc.) — kept until the goals' WS migration; the
  gateway now broadcasts what it receives from Conversation's `Watch`
  stream instead of generating it.
- `.air.toml`, `app.env`, `build.sh`, `Makefile` (trimmed).
- `graphify-out/` stays as part of dev toolchain. qdrant/llm/lmstudio/
  object-storage (S3/Garage) constants stay as gateway config for proxies.

## What is deleted / replaced (the guts)

| Today | Becomes |
|---|---|
| `initializers.Clients` (global mongo/redis/qdrant/ollama/s3 pool) | per-service clients via `aurora_shared` pb |
| `logic/conversations.go` (TextResponce/MakeTitle/cleanTitle) | call Conversation.`SendMessage` + its Watch stream |
| `AI/` (LLM.go, wisper.go, kokoro.go) | gRPC clients: LLM, STT, TTS |
| `API/Conversation.go`, `API/Messages.go`, `API/Audio.go` | thin HTTP → gRPC forwards |
| `API/RAG.go` | forward to File service (Upload/List) |
| `utile/mongodb.go`, `utile/Searchdb.go` (mongo parts), `utile/Files.go` move | owned by services |
| `models/tabels.go`, `constant/struct.go`, `migrate/migrate.go` (AutoMigrate) | shared pb + Phase 8 SQL migration |
| `migrate/seed.go`, `migrate/fill.go`, `migrate/cleanDB.go` | replaced by SQL migration scripts (Phase 8) |

## Routing table (unchanged endpoints, new backends)

- `POST /auth/*` → auth (stays in gateway; later `auth.v1` if desired).
- `POST /conversations`, `GET /conversations` → Conversation gRPC.
- `GET/POST /Messages` → Conversation gRPC; reply streaming re-broadcast
  via WS hub from Conversation.Watch.
- `GET /ws/messages`, `/ws/titles` → hub listening to service streams.
- `POST /RAG/upload-file`, `GET /RAG/my-docs` → File gRPC.
- Audio speech pipeline (`API/Audio.go`) → STT gRPC (transcribe) + LLM gRPC
  (chat) + TTS gRPC (synthesize), preserving the Wave flow: sttAudio →
  conversation/LLM → audioOutput wave.

## Steps

1. [x] Add shared pb dependency to `./Aurora/go.mod` (`require` +
   `replace github.com/mohammedaouamri5/aurora-shared => ../shared/gen/go`).
2. [x] Replace every handler body with a gRPC forward; JSON names kept
   (`ConversationID`, `CreatedAt`, `Titel`, `createdAt`, `audioPath`, ...).
3. [x] Rewire WS hub: a single global `Conversation.Watch` stream re-broadcasts
   `MessageStreamEvent`/`TitleStreamEvent` onto `/ws/messages` and
   `/ws/titles` (`watch/watch.go`).
4. [x] Delete the dead folders (git rm): `AI/`, `logic/`, `migrate/`, and the
   whole `utile/` (its remaining helpers were only used by the deleted
   handlers). `models/` trimmed to `User`.
5. [x] Contract parity verified by build + unit tests; end-to-end frontend
   smoke is deferred to Phase 8 (needs the full stack + TLS).

## Implementation notes

- `initializers.Clients` is now `{Orm, Conversation, LLM, STT, TTS, File,
  Memory}`; addresses default to `localhost:5005{2..7}` and are overridable
  via `CONVERSATION_ADDR`/`LLM_ADDR`/`STT_ADDR`/`TTS_ADDR`/`FILE_ADDR`/
  `MEMORY_ADDR`.
- `Watch` gained an additive, non-proto semantic: an **empty
  `conversation_id` = firehose of all conversations** (`Hub.SubscribeAll`).
  The gateway opens one such stream. Covered by
  `TestWatchFirehoseStreamsAllConversations`.
- `constant.Message`/`MessageFromProto` reproduce the old `models.Message`
  JSON shape so the frontend WS/HTTP payloads are unchanged.
- `./Aurora/Dockerfile` still assumes a single-module build; it must be
  rebuilt with the `back/` context to see `./shared` — **owned by Phase 8**
  (root compose).

## Acceptance

- `cd ./Aurora && go build ./...` builds with no AI/logic/mongo imports.
- Frontend flows (login, chat text, chat with audio, file upload, doc list,
  title set) work against the thin gateway as they did pre-split.
- No service is imported as a Go/Python package — only via gRPC.

## Explicitly out of scope

- No new features (memory injection, embeddings, provider switching) in
  this phase — behavior parity is the goal.
- No WS rewrite to a dedicated service (goal defers); keep hub in gateway.
- No re-arch of auth; user/assistant auth stays in gateway.