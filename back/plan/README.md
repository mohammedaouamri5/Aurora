# Aurora backend refactor — phase plan

Monorepo-root contract for the full split of the Go monolith
(`back/Aurora`) into gRPC services with a `back/shared/` schema/proto
layer generating bindings for **both Go and Python**.

## Path convention

This folder lives at `back/plan/`. All paths in the phase docs are
relative to `back/` (the folder containing `Aurora/`, `shared/`,
`services/`). When a doc says `./shared/proto/...` it means
`back/shared/proto/...`.

## The one rule that keeps phases independent

> **A phase consumes only `./shared/` (the contract layer) and writes only
> to its own output folder. No phase edits the monolith `./Aurora` except
> Phase 7. Services never import each other's code — they communicate
> through the generated proto stubs in `./shared/gen/` (gRPC).**

This is what lets Phases 1–6 run fully in parallel: they share no writes and
no imports, and their only shared dependency (Phase 0) is a read-only
contract.

## Phase graph

```
Phase 0: Shared foundation (SERIAL — prerequisite for all)
   │        ./shared = SQL schema-of-record + proto schemas +
   │                    buf codegen → gen/go + gen/python
   │
   ├────► Phase 1: STT service  (PARALLEL — Python, ports AI/wisper.go)
   ├────► Phase 2: TTS service  (PARALLEL — Python, ports AI/kokoro.go)
   ├────► Phase 3: LLM service  (PARALLEL — Go,      ports AI/LLM.go)
   ├────► Phase 4: Conversation service (PARALLEL — Go, ports logic/ + Messages/Conversation handlers)
   ├────► Phase 5: File service (PARALLEL — Python, ports API/RAG.go)
   └────► Phase 6: Memory service (PARALLEL — Python, greenfield shell)
                    │
                    ▼
        Phase 7: Gateway integration (SERIAL — thin ./Aurora, delete monolith guts)
                    │
                    ▼
        Phase 8: Orchestration & cleanup (SERIAL — compose, migrations, teardown of dead code)
                    │
                    ▼
        Phase 9: RAG pipeline & authorization hardening (SERIAL — additive feature work)
```

## Parallelism summary

| Can run in parallel | Must wait for |
|---|---|
| Phases 1–6 (all) | Phase 0 done |
| Phase 0 | nothing (needs write access to `./shared/` only) |
| Phase 8 | Phase 7 (mostly) |
| Phase 7 | Phases 1–6 |

## The contract layer (`./shared`) is frozen at Phase 0

Phase 0 defines the proto message + service shapes that every service
implements. After Phase 0 ships, protos/schema are **additive only**.

- A service discovering it needs a field adds it to its OWN domain proto
  (the file named after that domain). It never edits another domain's proto.
- Cross-domain data flows as messages already defined in
  `aurora/common/v1` (`Message`, `Chat`, `Wave`, `UUID`, `Timestamp`).
- Breaking changes to `common` require a coordinated bump across services —
  avoid by design (Phases 1–6 must not need one).

## Status legend

Each phase doc carries: Objective · Consumes · Produces · gRPC surface ·
Data ownership · Provider handling (hardcoded for now) · Steps ·
Acceptance · Explicitly-out-of-scope. Mark your phase `[ ]` → `[x]` as
work completes; do not record progress in another phase's doc.