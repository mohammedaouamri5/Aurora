-- name: CreateFile :one
INSERT INTO files (owner_id, file_name, metadata)
VALUES ($1, $2, $3)
RETURNING file_id, owner_id, file_name, metadata, created_at, updated_at;

-- name: GetFileByID :one
SELECT file_id, owner_id, file_name, metadata, created_at, updated_at
FROM files
WHERE file_id = $1;

-- name: ListFilesByOwner :many
SELECT file_id, owner_id, file_name, metadata, created_at, updated_at
FROM files
WHERE owner_id = $1
ORDER BY created_at DESC;

-- name: DeleteFile :exec
DELETE FROM files
WHERE file_id = $1;