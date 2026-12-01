-- Aurora initial schema (idempotent).
-- Concatenation of shared/schema/001_users.sql, 002_conversations.sql and
-- 003_files.sql. Apply with:  make migrate-up
-- (or: docker compose exec -T postgres psql -U postgres -d Aurora < migrations/0001_initial.sql)

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "fuzzystrmatch";

-- 001_users.sql -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS users (
    user_id    UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name       VARCHAR(255) NOT NULL,
    email      VARCHAR(255) NOT NULL UNIQUE,
    password   BYTEA NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS assistants (
    assistant_id   UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    assistant_name VARCHAR(20) NOT NULL,
    system_prompt  TEXT NOT NULL,
    created_at     TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at     TIMESTAMP NOT NULL DEFAULT NOW()
);

INSERT INTO assistants (assistant_id, assistant_name, system_prompt)
VALUES (
    '18d1b57a-d4cd-4d50-879d-b9a3a6754bdc',
    'Default',
    'You are a Speech-to-Speech assistant:
- Whisper for STT (speech-to-text)
- Mistral as the LLM
- Kokoro for TTS (text-to-speech)

Your job is to give direct, unfiltered, and brutally honest responses. Avoid politeness, sugarcoating, and unnecessary words. Be specific, straight to the point, and use the fewest words possible.'
)
ON CONFLICT (assistant_id) DO NOTHING;

-- 002_conversations.sql -----------------------------------------------------

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    created_at      TIMESTAMP NOT NULL DEFAULT NOW(),
    user_id         UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    assistant_id    UUID NOT NULL REFERENCES assistants(assistant_id),
    title           VARCHAR(255) NOT NULL DEFAULT 'New Chat',
    updated_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_conversations_user_id ON conversations(user_id);
CREATE INDEX IF NOT EXISTS idx_conversations_created_at ON conversations(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_conversations_user_created ON conversations(user_id, created_at DESC);

-- 003_files.sql -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS files (
    file_id    UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id   UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    file_name  VARCHAR(255) NOT NULL,
    metadata   TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_files_owner_id ON files(owner_id);
