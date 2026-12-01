-- name: CreateConversation :one
INSERT INTO conversations (user_id, assistant_id, title)
VALUES ($1, $2, $3)
RETURNING conversation_id, created_at, user_id, assistant_id, title, updated_at;

-- name: GetConversationByID :one
SELECT conversation_id, created_at, user_id, assistant_id, title, updated_at
FROM conversations
WHERE conversation_id = $1;

-- name: ListConversationsByUser :many
SELECT conversation_id, created_at, user_id, assistant_id, title, updated_at
FROM conversations
WHERE user_id = $1
ORDER BY created_at DESC;

-- name: UpdateConversationTitle :one
UPDATE conversations
SET title = $2, updated_at = NOW()
WHERE conversation_id = $1
RETURNING conversation_id, created_at, user_id, assistant_id, title, updated_at;

-- name: DeleteConversation :exec
DELETE FROM conversations
WHERE conversation_id = $1;