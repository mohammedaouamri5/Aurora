-- name: GetAssistantByID :one
SELECT assistant_id, assistant_name, system_prompt, created_at, updated_at
FROM assistants
WHERE assistant_id = $1;

-- name: ListAssistants :many
SELECT assistant_id, assistant_name, system_prompt, created_at, updated_at
FROM assistants
ORDER BY assistant_name;