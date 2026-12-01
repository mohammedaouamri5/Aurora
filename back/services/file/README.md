# Aurora file service

Port of the monolith's RAG/file-upload domain (`back/Aurora/API/RAG.go`) to a
standalone Python gRPC microservice implementing
`aurora.file.v1.FileService (Upload, List)`.

S3-compatible object storage (Garage in dev) + Postgres remain the storage;
this service is the only writer of file metadata and objects.

## Run

```sh
python -m venv .venv
.venv/bin/pip install -e "../../shared/gen/python"
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m file_service
```

Server listens on `:50056` (override with `FILE_PORT`). Health + reflection
are enabled.

## Smoke client

```sh
.venv/bin/python file_client.py path/to/file.txt
.venv/bin/python file_client.py --user-id <uuid> --target localhost:50056
```

Uploads twice (proving dedupe returns the same id) and lists the owner's
files. With no path it uses a small in-memory sample.

## gRPC surface

```
aurora.file.v1.FileService:
  Upload(UploadRequest{file_name, content, user_id, content_type})
      -> UploadResponse{file_id, file_name, created_at}
  List(ListFilesRequest{user_id})
      -> ListFilesResponse{files:{file_id, owner_id, file_name, metadata, created_at}}
grpc.health.v1
```

Errors: `INVALID_ARGUMENT` on empty/invalid `user_id` or empty `file_name`.

## Upload semantics (from `UpdateFiles`)

1. `file_id = FileMD5UUID(content)` — MD5 of the bytes formatted as a UUID
   with version nibble forced to `4` and variant nibble to `a`
   (`utile/helpers.go`).
2. If a `files` row with that id exists, the call is a no-op and returns the
   stored `created_at`.
3. Otherwise `S3.PutObject(bucket=data, object=<uuid>)` with the supplied
   content type.
4. Insert `files(file_id, owner_id, file_name)`; a duplicate-key race is
   tolerated (skip) exactly like the monolith.

`List` selects `file_id, owner_id, file_name, metadata` for the owner. The
monolith column `meta_data` is named `metadata` in the shared schema; the
gateway maps proto back to the frontend contract.

## Provider coupling (hardcoded for now)

| Setting | Env | Default |
|---|---|---|
| S3 endpoint | `S3_ENDPOINT` | `localhost:3900` |
| S3 access key | `S3_ACCESS_KEY` | `GKauroradevaccesskey00001` |
| S3 secret key | `S3_SECRET_KEY` | `auroradevsecretkey0000…0001` |
| Bucket | `FILE_BUCKET` (falls back to `S3_DEFAULT_BUCKET`) | `data` |
| TLS | `S3_API_USE_SSL` | off |
| Postgres | `DATABASE_URL`, else `POSTGRES_HOST/PORT/USER/PASSWORD/DB` | `localhost:6500`, `postgres/password1234`, `Aurora` |

These mirror `./Aurora/app.env` / `initializers/connection.go` and will be
replaced by service discovery in a later phase.

## Explicitly out of scope

No parsing/OCR/chunking/embedding, no Qdrant files collection, no edits to
`back/Aurora`.
