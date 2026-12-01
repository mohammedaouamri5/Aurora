# [x] Phase 8 — Orchestration & cleanup

**SERIAL** — last; can overlap the tail of Phase 7 start (compose file) but
the final cleanup requires Phases 1–7 done. Owns deployment topology,
schema migration, and deleting the last monolith leftovers.

## Objective

One `docker-compose.yml` (replacing `./Aurora/docker-compose.yml`) that
runs: postgres, mongo, redis, mongo-express, qdrant, whisper-server,
**plus** the new services (conversation, llm, stt, tts, file, memory,
gateway). SQL migrations applied from `./shared/schema`; no more GORM
AutoMigrate; dead `*-data` decision documented; CI/dev scripts refreshed.

## Consumes

- All phases: `./shared`, `./services/*`, thin `./Aurora`.
- Existing infra compose services (postgres:6500, mongo:27017, redis:6370,
  mongo-express:8081, whisper-server:8888, qdrant:6333/6334) — keep them;
  ollama stays host-native / disabled in compose as today.

## Produces

```
back/
├── docker-compose.yml                      # root compose (moves from ./Aurora)
├── docker-compose.build.yml                # dev build overrides
├── run.sh / setup.sh / smoke.sh            # compose control + health smoke
├── Makefile                                # targets: up/down, migrate-up, gen-all, smoke, test
├── .env.example / .gitignore / .dockerignore
├── tools/healthprobe/                      # gRPC health probe baked into every image
└── migrations/
    └── 0001_initial.sql                    # from ./shared/schema/*.sql (single idempotent file)
```

## Steps

1. [x] Network: services talk over a **dedicated compose network**
   (`aurora-back`); the gateway publishes `:8443` to host; each service
   exposes only its internal gRPC port within the network; provider
   containers (whisper/qdrant/postgres/mongo/garage) stay reachable per env.
2. [x] Health checks per service (gRPC health) — compose `depends_on:
   condition: service_healthy` so startup waits for DB + whisper before the
   gateway registers them.
3. [x] Migrations: `migrations/0001_initial.sql` concatenates schema DDL
   (idempotent); `make migrate-up` pipes it into postgres. `./Aurora/migrate/`
   (AutoMigrate) was deleted in Phase 7.
4. [x] Leftover stubs: `utile/qdrant.go` and the rest of `utile/` were
   deleted in Phase 7. `graphify-out/` kept as dev tooling.
5. [x] Data folders: the `*-data/` host mounts (postgres-data, mongo-data,
   garage-data, whisper-data, qdrant-data, ollama-data) are kept in-repo and
   gitignored; `whisper-data` and ollama data remain local/host.
6. [x] Runtime smoke: `docker compose up -d --wait` → `make smoke` → all
   gRPC health checks + gateway `/ping` green (see notes).

## Implementation notes

- `docker-compose.yml` is the single root topology (network `aurora-back`);
  `docker-compose.build.yml` layers `pull_policy: build` for the dev flow.
  The old `./Aurora/docker-compose.yml` is deleted.
- All app Dockerfiles now build with **context `back/`** so the
  `replace ../../shared/gen/*` paths resolve. Python images `COPY
  shared/gen/python` and `pip install` it before the service;
  `tools/healthprobe` is compiled into every image and used by compose
  healthchecks (no external `grpc_health_probe` download).
- `migrations/0001_initial.sql` is the idempotent union of
  `shared/schema/001..003`; `make migrate-up` runs it via
  `docker compose exec -T postgres psql`.
- `minio/minio` was removed from Docker Hub (Sep 2026); object storage is now
  Garage, the S3-compatible self-hostable store used by the compose
  (`dxflrs/garage`, single node with `--default-bucket`).
- Gateway fixes required to run containerized:
  - `initializers/connection.go` reads `POSTGRES_HOST`/`POSTGRES_PORT`
    (fallback `localhost`/`6500`) so it reaches the compose `postgres`.
  - the runtime image installs `tzdata` (the DSN sets
    `TimeZone=Asia/Shanghai`) and ships an `/app/go.mod` because `go-log`'s
    formatter walks up from the CWD looking for one and nil-panics otherwise.
- Host-native providers stay on the host and are reached through
  `host.docker.internal`: ollama (`:11434`), LM Studio (`:1234`), kokoro
  gradio (`:7860`) / TTS (`:5000`). `tts` audio is a named volume
  (`tts-audio`). ollama remains out of compose as before.
- Verified in this environment: all 7 app images build; `docker compose up
  -d --wait` brings the full stack healthy; `make migrate-up` is idempotent;
  `make smoke` green; `curl -k https://localhost:8443/ping` responds; `make
  test` green.
- Caveat: building requires the buildx plugin (the legacy builder ignores
  the data-dir exclusions and chokes on root-owned `postgres-data`).

## Acceptance

- `docker compose up -d` in `back/` brings the full stack healthy (all gRPC
  health checks green) and the gateway serves `:8443`.
- A fresh clone runs: `setup.sh` → `make migrate-up` → `make smoke`.
- GORM AutoMigrate code and the old single-container `./Aurora` compose are
  gone; no import of `./Aurora`/`./shared`/`./services` across services
  other than the shared pb/python packages.

## Explicitly out of scope

- Any behavioral feature; this phase changes topology/migrations only.
- Moving the frontend, CI pipelines, or changing the TLS listener.
- Removing `*-data` mounts or switching storage backends.