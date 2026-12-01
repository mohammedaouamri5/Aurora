-- Reconcile databases created by the pre-refactor monolith's AutoMigrate
-- with the schema-of-record. Those tables used `titel`/`meta_data` naming
-- and lacked the created_at/updated_at timestamps that the sqlc queries
-- select, so `CREATE TABLE IF NOT EXISTS` in 0001 left the old shape in
-- place. Idempotent: safe on both fresh and legacy databases.

-- Timestamps missing on users / assistants.
ALTER TABLE users      ADD COLUMN IF NOT EXISTS created_at TIMESTAMP NOT NULL DEFAULT NOW();
ALTER TABLE users      ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW();
ALTER TABLE assistants ADD COLUMN IF NOT EXISTS created_at TIMESTAMP NOT NULL DEFAULT NOW();
ALTER TABLE assistants ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW();

-- conversations: rename titel -> title, add updated_at.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'conversations' AND column_name = 'titel')
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'conversations' AND column_name = 'title') THEN
        ALTER TABLE conversations RENAME COLUMN titel TO title;
    END IF;
END $$;

UPDATE conversations SET title = 'New Chat' WHERE title IS NULL;
ALTER TABLE conversations ALTER COLUMN title SET DEFAULT 'New Chat';
ALTER TABLE conversations ALTER COLUMN title SET NOT NULL;
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW();

-- files: rename meta_data -> metadata, add timestamps.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'files' AND column_name = 'meta_data')
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_name = 'files' AND column_name = 'metadata') THEN
        ALTER TABLE files RENAME COLUMN meta_data TO metadata;
    END IF;
END $$;

ALTER TABLE files ADD COLUMN IF NOT EXISTS created_at TIMESTAMP NOT NULL DEFAULT NOW();
ALTER TABLE files ADD COLUMN IF NOT EXISTS updated_at TIMESTAMP NOT NULL DEFAULT NOW();
