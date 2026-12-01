CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS "fuzzystrmatch";

CREATE TABLE users (
    user_id    UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name       VARCHAR(255) NOT NULL,
    email      VARCHAR(255) NOT NULL UNIQUE,
    password   BYTEA NOT NULL,
    voice      VARCHAR(100) NOT NULL DEFAULT 'af_sarah',
    provider   VARCHAR(100) NOT NULL DEFAULT '',
    created_at TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE assistants (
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
