-- name: CreateUser :one
INSERT INTO users (name, email, password)
VALUES ($1, $2, $3)
RETURNING user_id, name, email, password, created_at, updated_at;

-- name: GetUserByEmail :one
SELECT user_id, name, email, password, created_at, updated_at
FROM users
WHERE email = $1;

-- name: GetUserByID :one
SELECT user_id, name, email, password, created_at, updated_at
FROM users
WHERE user_id = $1;

-- name: ListUsers :many
SELECT user_id, name, email, password, created_at, updated_at
FROM users
ORDER BY created_at DESC;

-- name: UpdateUserName :one
UPDATE users
SET name = $2, updated_at = NOW()
WHERE user_id = $1
RETURNING user_id, name, email, password, created_at, updated_at;