# Aurora memory service

Greenfield gRPC shell for `aurora.memory.v1.MemoryService (Store, Search)`.

There is no logic to port (`back/Aurora/utile/qdrant.go` is an empty stub).
This phase stands up the contract and topology so Phase 7 can wire the
gateway; the Qdrant-backed pipeline lands in a later iteration.

## Run

```sh
python -m venv .venv
.venv/bin/pip install -e "../../shared/gen/python"
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m memory_service
```

Server listens on `:50057` (override with `MEMORY_PORT`). Health + reflection
are enabled.

## Smoke client

```sh
.venv/bin/python memory_client.py
```

Verifies health is `SERVING`, then asserts `Store`/`Search` fail cleanly with
`UNIMPLEMENTED` (not a panic).

## gRPC surface

```
aurora.memory.v1.MemoryService:
  Store(StoreRequest{content, metadata}) -> StoreResponse{id}      # UNIMPLEMENTED today
  Search(SearchRequest{query, limit}) -> SearchResponse{results:{id, content, score, metadata}}
grpc.health.v1
```

Store/Search respond `grpc.StatusCode.UNIMPLEMENTED` until implemented.

## Intended schema (future)

- Qdrant collection: `memory_chunks`.
- One point per chunk: vector from the future embedding service, payload
  `{content, metadata, owner_id, created_at}`.
- Chunking + relevance/compression filtering are post-orchestration
  increments; they extend this proto additively without touching other
  phases.

`QDRANT_URL` (default `http://qdrant:6333`) is reserved and unused while the
service is a shell.

## Explicitly out of scope

No embedding model choice, no chunking policy, no Qdrant client calls, no
entity graph, no edits to `back/Aurora`.
