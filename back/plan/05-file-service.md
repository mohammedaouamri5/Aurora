# Phase 5 — File service (`./services/file`) [x]

**PARALLEL** — run concurrently with Phases 1–4, 6. Python. Takes the
RAG/file-upload domain out of `back/Aurora` (`API/RAG.go`) and re-exposes
it over gRPC. S3-compatible object storage (Garage) + Postgres stay the
storage; the service becomes the only owner of file metadata and object storage
writes. Qdrant files collection is **not** built here (empty stub today).

## Objective

A standalone Python microservice implementing
`aurora.file.v1.FileService (Upload, List)` — the file ownership boundary
from goal.md §12. Faithful port of upload semantics (dedupe by MD5-derived
UUID, S3 PutObject, `files` row insert, `List` select).

## Consumes

- `./shared/gen/python/pb` — `file_pb2`, `file_pb2_grpc`.
- Port source: `./Aurora/API/RAG.go` — `UpdateFiles`, `GetUsersFilesHeader`;
  `utile/helpers.go:11` `FileMD5UUID`; `utile/Searchdb.go` `IsExist`;
  `constant.DefaultBucket()` (`"data"`).
- Storage: S3 (Garage, `localhost:3900`, bucket `data`), Postgres (`files`).

## Produces

```
services/file/
├── pyproject.toml          # deps: grpcio, minio, sqlalchemy, asyncpg/psycopg, aurora-shared
├── file_service/
│   ├── __init__.py
│   ├── server.py           # gRPC upload/list
│   ├── storage.py          # S3 PutObject / BucketExists (port of UpdateFiles)
│   ├── repo.py             # sqlacodegen models + Postgres insert/select
│   └── __main__.py
├── Dockerfile
└── README.md
```

## gRPC surface (via shared proto)

- `Upload(UploadRequest{user_id, files:{name, content, content_type}})` →
  `{file_ids}`. Semantics per file (faithful to `UpdateFiles`):
  - compute MD5 → UUIDv4-versioned id (`FileMD5UUID`),
  - skip if row exists (`IsExist("files", file_id=...)`),
  - `S3.PutObject(bucket=data, obj=<uuid>)` with the file's content-type,
  - insert `files(file_id, owner_id, file_name)`; tolerate the
    duplicate-key race (skip) exactly as the monolith does.
- `List(ListRequest{user_id})` → `{files:{file_id, owner_id, file_name,
  meta_data}}` (port of `GetUsersFilesHeader` sqlx select).
- Health: `grpc.health.v1`.

## Provider coupling (hardcoded for now)

- S3 endpoint `localhost:3900`, bucket `data`, creds from env
  (`S3_ACCESS_KEY/S3_SECRET_KEY`; see `.env`) — Garage creates this key on first
  boot (see `infra/garage/garage.toml`).
- Postgres env from `./Aurora/app.env`.

## Steps

1. Port `FileMD5UUID` (byte-exact — it fabricates the version nibbles at
   fixed offsets `helpers.go:33-35`).
2. Implement `Upload` with dedupe + S3 + insert as above.
3. Implement `List` against the sqlacodegen model.
4. Serve gRPC on `:50056`; health; smoke test against live Garage + Postgres.
5. Dockerfile + README documenting the hardcoded endpoints.

## Acceptance

- A smoke client uploads a sample file twice → second call is a no-op
  (dedupe), first returns the deterministic UUID; list returns the row with
  the same column names the frontend expects (`file_id, owner_id,
  file_name, meta_data` — `rag.jsx`/`my-docs.jsx` contract).
- Zero imports from `./Aurora`; bucket name `data` moved to a const/env,
  still `"data"` by default.

## Explicitly out of scope

- No parsing/OCR/chunking/embedding pipeline (that is the goal's future
  ingestion chain, `API/RAG.go` doesn't have it today).
- No Qdrant files collection (qdrant.go is an empty stub — do not create
  it here; that belongs to the File ingestion phase, not this extraction).
- No `back/Aurora` edits.