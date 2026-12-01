# Phase 0 — Shared foundation (`./shared`) [x]

Schema-of-record, gRPC contracts, and codegen. **SERIAL prerequisite** for
all other phases. Writes only to `./shared/`. Reads the current DB shape
from `./Aurora/models` + `./Aurora/migrate` for information only.

## Objective

Create a single source of truth for every model + contract in the system,
and generate working bindings for **Go and Python**, so that every later
phase starts from generated code instead of hand-copied structs.

## Consumes

- Nothing from other phases. Read-only reference:
  - `./Aurora/models/tabels.go` (current structs — becomes obsolete)
  - `./Aurora/constant/struct.go` (`Wave`, `MessageStreem`, `TitleStreem`)
  - `./Aurora/migrate/migrate.go` (GORM AutoMigrate — replaced by SQL)
  - `./Aurora/docker-compose.yml` (infra endpoints: postgres/mongo/garage/qdrant)

## Produces (all under `./shared/`)

```
shared/
├── schema/                        # canonical PostgreSQL DDL (schema-of-record)
│   ├── 001_users.sql              # users, assistants
│   ├── 002_conversations.sql      # conversations (+ indexes)
│   └── 003_files.sql              # files
├── proto/
│   └── aurora/
│       ├── common/v1/common.proto       # UUID, Timestamps, Message, Chat, Wave, stream events
│       ├── auth/v1/auth.proto            # User, claims, Register/Login (auth stays in gateway)
│       ├── conversation/v1/conversation.proto
│       ├── llm/v1/llm.proto
│       ├── stt/v1/stt.proto
│       ├── tts/v1/tts.proto
│       ├── file/v1/file.proto
│       └── memory/v1/memory.proto
├── buf.yaml                        # buf module (or plain protoc if buf is rejected)
├── buf.gen.yaml                    # go + python plugin config
├── Makefile                        # generate targets (gen-go, gen-py, gen-orm)
└── gen/
    ├── go/                         # module github.com/mohammedaouamri5/aurora-shared
    │   ├── pb/                     #   *pb.go + *_grpc.pb.go (compiled in-tree)
    │   └── db/                     #   sqlc-generated ORM (users.go, conversations.go, files.go)
    └── python/                     # package aurora_shared
        ├── aurora_shared/
        │   ├── pb/                 #   *_pb2.py + *_pb2_grpc.py
        │   └── db/                 #   SQLAlchemy models (sqlacodegen)
        └── pyproject.toml
```

## Schema-of-record rule (user decision)

- **SQL DDL in `./shared/schema/*.sql` is canonical.** GORM `AutoMigrate`
  is retired (Phase 7 deletes it). The ORM bindings are *generated from the
  SQL files* — never hand-written.
- Go: `sqlc` (`./shared/buf` + `sqlc.yaml`) reads schema → `gen/go/db`.
- Python: `sqlacodegen` reads the same DDL (via a scratch postgres or a
  catalog dump) → `gen/python/db`.
- `Message`/`Chat` (Mongo/BSON in the monolith) have **no SQL table** today;
  they are proto-only. They land in `common.proto` and serialize via gRPC in
  both languages. Mongo persistence stays owned by the Conversation service
  (Phase 4).

## gRPC surface (locked here; additive-only after)

- `aurora.common.v1` — `Message` (role, content, audio_path, thinking,
  images, tool_calls, tool_name, created_at), `Chat`, `Wave`, `UUID`,
  `Timestamp`, `MessageStream`, `TitleStream`.
- `aurora.llm.v1.LLMService` — `Chat(messages, model_config)` → streamed
  content/thinking; `GenerateTitle(messages)` → title. `ModelConfig`
  (name, temperature, max_tokens, thinking, options).
- `aurora.stt.v1.STTService.Transcribe(audio, language?)` → text + language.
- `aurora.tts.v1.TTSService.Synthesize(text, voice?)` → audio bytes +
  phonitics.
- `aurora.conversation.v1.ConversationService` — `Create`, `List`,
  `GetMessages`, `SendMessage`.
- `aurora.file.v1.FileService` — `Upload`, `List`.
- `aurora.memory.v1.MemoryService` — `Store`, `Search` (shell for later).
- `aurora.auth.v1.AuthService` — `Register`, `Login`, `Validate` (used by
  gateway; no data store change yet).

## Steps

1. Draft `schema/*.sql` from today's GORM models (users, assistants,
   conversations, files; uuid pk, timestamps, FK user_id/assistant_id).
2. Draft protos (message shapes above). Keep the **field names the frontend
   already sends** (`ConversationID`, `Title`, `audioPath`, `createdAt`,
   `conversationID` — see `./Aurora/models/tabels.go:46-60`).
3. Set up codegen:
   - `buf generate` → `gen/go/pb` + `gen/python/pb` (fallback: `protoc`
     with `--go_out`/`--go-grpc_out` for Go and `grpcio-tools` for Python;
     both installed: protoc + protoc-gen-go present).
   - `sqlc generate` → `gen/go/db`.
   - `sqlacodegen` → `gen/python/db`.
4. Add `Makefile` targets: `gen-go`, `gen-py`, `gen-orm`, `gen-all`.
5. Add a compile check: `go build ./...` in `gen/go`, and
   `python -m compileall gen/python` — the two must pass with zero manual
   edits.
6. Smoke test: from Python, dial the Go-generated pb with a tiny stub, or
   (simpler) build both and import — phases 1–6 must be able to `import`
   these.

## Acceptance

- `make gen-all` regenerates cleanly; generated code compiles in both
  languages with no hand edits.
- A Go program and a Python script can both round-trip a `Message` and a
  `Wave` through the generated types.
- No `.sql`/`.proto` file was synthesized from another service's process —
  this layer is the only one that writes schemas.

## Explicitly out of scope

- No runtime gRPC servers/clients yet (Phases 1–6 do that per service).
- No migration runner — DDL files are static; Phase 8 applies them.
- No decision about Postgres vs. Mongo for messages (stays Mongo for now).
- Does NOT create `./services/` or touch `./Aurora` code.