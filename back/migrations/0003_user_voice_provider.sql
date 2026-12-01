-- Per-user voice + provider preferences (idempotent).
-- voice    : default kokoro voice for TTS synthesis (sarah = af_sarah).
-- provider : the provider name the user prefers (e.g. "kokoro", "" = not set).

ALTER TABLE users ADD COLUMN IF NOT EXISTS voice VARCHAR(100) NOT NULL DEFAULT 'af_sarah';
ALTER TABLE users ADD COLUMN IF NOT EXISTS provider VARCHAR(100) NOT NULL DEFAULT '';