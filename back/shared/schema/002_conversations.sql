CREATE TABLE conversations (
    conversation_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    created_at      TIMESTAMP NOT NULL DEFAULT NOW(),
    user_id         UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    assistant_id    UUID NOT NULL REFERENCES assistants(assistant_id),
    title           VARCHAR(255) NOT NULL DEFAULT 'New Chat',
    updated_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX idx_conversations_user_id ON conversations(user_id);
CREATE INDEX idx_conversations_created_at ON conversations(created_at DESC);
CREATE INDEX idx_conversations_user_created ON conversations(user_id, created_at DESC);
