-- Per-user LLM preferences: which provider and which chat/title models each
-- user uses. Defaults mirror conversation.service's MainChatter/TitelGenerator
-- so existing users keep behaving exactly as before.

ALTER TABLE users ADD COLUMN IF NOT EXISTS llm_provider VARCHAR(100) NOT NULL DEFAULT 'ollama';
ALTER TABLE users ADD COLUMN IF NOT EXISTS chat_model    VARCHAR(200) NOT NULL DEFAULT 'qwen3:0.6b';
ALTER TABLE users ADD COLUMN IF NOT EXISTS title_model   VARCHAR(200) NOT NULL DEFAULT 'qwen3:0.6b';