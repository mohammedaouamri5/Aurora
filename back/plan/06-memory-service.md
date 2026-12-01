# Phase 6 — Memory service (`./services/memory`) [x]

**PARALLEL** — run concurrently with Phases 1–5. Python. **Greenfield**:
there is nothing to port from the monolith (`utile/qdrant.go` is an empty
stub). This phase seeds the service shell and its contract so Phase 7 can
wire it later; the actual embedding/retrieval logic can be filled
incrementally after orchestration.

It must stay a *shell with a working contract*, not a half-finished
feature that blocks other phases.

## Objective

Stand up `aurora.memory.v1.MemoryService` (Store, Search) on the agreed
port, importing the shared Python bindings, with the Qdrant/db wiring
stubbed but returning clean `UNIMPLEMENTED` until a later iteration. This
guarantees the gRPC topology is complete and the gateway can already
compile its client against memory semantics.

## Consumes

- `./shared/gen/python/pb` — `memory_pb2`, `memory_pb2_grpc`.
- Reference only: `./Aurora/utile/qdrant.go` (empty — confirms no logic to
  move), goal.md memory notes (compression/relevance, entity-graph ideas).
- Optional aiming point (goal §11): long-term memory + entity graph in
  Qdrant; not required to implement now.

## Produces

```
services/memory/
├── pyproject.toml          # deps: grpcio, aurora-shared, (later qdrant-client, sentence-transformers)
├── memory_service/
│   ├── __init__.py
│   ├── server.py           # only Store/Search/health; bodies return UNIMPLEMENTED
│   └── __main__.py
├── Dockerfile
└── README.md               # states Qdrant collection naming + future schema
```

## gRPC surface (via shared proto)

- `Store(StoreRequest{content, metadata?})` → `{memory_id}`.
- `Search(SearchRequest{query, k?})` → `{matches:{content, metadata,
  score}}`.
- Health: `grpc.health.v1`.

## Steps

1. Generate/locate the memory pb Python package (`Phase 0` output).
2. Implement the server that returns `UNIMPLEMENTED` for Store/Search, but
   a healthy status — so composition succeeds immediately.
3. Serve gRPC on `:50057`; register with health.
4. Document in README the *intended* schema: Qdrant collection
   `memory_chunks`, vector from the future embedding service, chunking +
   relevance filtering later.
5. Smoke: a client calls Search and sees a clean `UNIMPLEMENTED`, not a
   panic.

## Acceptance

- `python -m memory_service` starts, health returns SERVING; Store/Search
  respond `UNIMPLEMENTED` gracefully.
- No `./Aurora` imports; nothing hardcoded beyond the port and a
  placeholder Qdrant URL doc'd in README.

## Explicitly out of scope

- No embedding model choice, no chunking policy, no Qdrant client calls
  yet, no entity graph. Those are **post-orchestration** increments that
  extend this same proto without touching other phases.
- No `back/Aurora` edits.