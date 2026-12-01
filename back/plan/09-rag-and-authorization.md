# [x] Phase 9 — RAG pipeline & authorization hardening

**SERIAL** — after Phase 8. Additive feature work layered on the frozen
Phase 0 contracts. Implements the goal.md gaps that Phases 4–6 deliberately
left as shells:

- §12 File retrieval (`/files/retrieve`),
- §13 Memory extraction + retrieval,
- §17/§19 Conversation context builder (concurrent memory + file retrieval
  injected before the answer),
- §7/§24 Service-level ownership enforcement,
- §5 WebSocket authentication + per-user event scoping.

## Contract additions (additive, per README rule)

- `llm.proto`: `Embed(EmbedRequest{texts, model_config})` →
  `EmbedResponse{vectors:[Vector{values}]}`.
- `memory.proto`: `user_id` on `Store`/`Search`; new
  `Extract(ExtractRequest){user_id, conversation_id, messages}`.
- `file.proto`: new `Retrieve(RetrieveRequest){user_id, conversation_id,
  file_ids, query, limit}` → `{chunks:[Chunk{file_id, chunk_id, text,
  score}]}`.
- `conversation.proto`: `user_id` on `GetMessages`/`SendMessage`/`Watch`;
  `user_id` on `WatchResponse` so the gateway can route events per owner.

Regenerate with `make -C shared gen-go gen-py`.

## Implementation

### LLM service (Go)

- `Embed` on the provider (`internal/llm/ollama.go`,
  `POST /api/embed`), `Service.Embed` in `internal/server/service.go`,
  `EMBED_MODEL` env (default `nomic-embed-text`) in `cmd/server/main.go`.

### Memory service (Python)

- `llm_client.py` (gRPC Embed + Chat), `qdrant_store.py` (collection
  `memories`, owner-filtered `query_points`), `extract.py` (LLM fact
  extraction, tolerant parser), `server.py` (Store/Search/Extract),
  `__main__.py` wiring `QDRANT_URL` + `LLM_ADDR`.

### File service (Python)

- `llm_client.py`, `vectors.py` (collection `files`, deterministic point
  id `uuid5(file_id:index)`, owner + optional `file_ids` filter),
  `ingest.py` (`extract_text` / pypdf / python-docx / optional OCR,
  `chunk_text`, `Ingestor`), `server.py` (`Upload` triggers best-effort
  ingestion; new `Retrieve`).

### Conversation service (Go)

- `internal/ragclient/ragclient.go` — Memory + File gRPC client satisfying
  `service.Memory` / `service.Files`.
- `service.go` — `buildContext` queries Memory + File **concurrently** and
  inserts one transient system message before the latest user turn;
  `extractMemories` fired async after each user message; `reply` passes the
  owner id.
- `authorizeConversation` resolves the conversation owner and returns
  `PermissionDenied` for anyone else; `GetMessages`/`SendMessage`/`Watch`
  use it. `Pg.GetConversation` now maps `sql.ErrNoRows` → `ErrNotFound`.
- `hub.go` — `SubscribeUser` + owner-aware `Publish`; `Watch` with an
  empty conversation id and non-empty user id subscribes to that user only.
- `cmd/server/main.go` wires `MEMORY_ADDR` / `FILE_ADDR`.

### Gateway (`Aurora`, thin)

- `API/Messages.go` forwards the authenticated `UserID`.
- `API/Authentication.go` — shared `AuthenticateToken`; `AuthenticateSocket`
  accepts `?token=` (browsers cannot set WS headers).
- `route/route.go` — WS upgrades require a valid token and register sockets
  as `/ws/{kind}/{user_id}/{conn}`.
- `watch/watch.go` — routes each event to `/ws/{kind}/{user_id}/` only;
  owner-less events are dropped, never broadcast globally.
- `front/Aurora/src/redux/wsActions.js` appends `?token=`.

### Orchestration

- `docker-compose.yml`: conversation gains `FILE_ADDR`/`MEMORY_ADDR` +
  depends_on; file gains `LLM_ADDR`/`QDRANT_URL`; memory gains `LLM_ADDR`;
  llm gains `EMBED_MODEL`; `.env.example` documents `EMBED_MODEL`.

## Verification

```
(cd services/conversation && go test ./...)
(cd services/llm && go test ./...)
(cd services/memory && .venv/bin/python -m pytest tests/ -q)
(cd services/file && .venv/bin/python -m pytest tests/ -q)
(cd Aurora && go build ./API/... ./route/... ./watch/... .)
(cd shared && buf lint)          # only pre-existing file.proto warnings
docker compose config --quiet
```

All unit tests run against fakes; live RAG retrieval additionally requires
`ollama` (with the embedding model pulled) and Qdrant. OCR is optional and
enabled by installing the `[ocr]` extra (needs the `tesseract` binary).

## Local dev notes

- Smallest models (`.env`): `EMBED_MODEL=all-minilm` (~46 MB, 384 dims),
  `CHAT_MODEL=gemma3:270m`, `TITLE_MODEL=gemma3:270m`.
  `ollama pull all-minilm`.
- `migrations/0002_reconcile_monolith.sql` upgrades a database created by
  the old monolith's AutoMigrate (`titel`/`meta_data`, no timestamps) to
  the schema-of-record. `make migrate-up` now applies `migrations/*.sql` in
  order.
- Host Ollama binds `127.0.0.1:11434`, so containers cannot reach it via
  `host.docker.internal`. Run `./ollama-bridge.sh start` to bridge
  `172.17.0.1:11434` to the loopback port until Ollama is configured with
  `OLLAMA_HOST=0.0.0.0:11434`.

Live verification performed: uploaded a document and asked about it
(`DELTA-9917` returned), confirmed chunks + `files` points in Qdrant,
confirmed memory extraction (`memories` points) and owner-scoped retrieval
(`Search` returns the Kepler fact), and confirmed WS auth (`?token=`
required: no token -> 401, valid token -> 101).
