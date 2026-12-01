-- Process-skill permissions: the declaration on a skill, and the user's
-- decisions about it.
--
-- Two things are added to the schema the executor already has:
--
--   1. the columns a process runtime needs on ``skills`` -- the entrypoint it
--      launches, an optional timeout, and the permissions block it *declares*
--      (a request, never a grant);
--   2. ``skill_permission_grants``, which stores what a user actually decided,
--      separately from the declaration and keyed by the hash of the exact
--      permission block it was made against. Re-registering a skill with a
--      different block changes that hash, so old decisions stop applying
--      without being deleted -- the audit trail stays.
--
-- The ``skills`` table is created by the service's SQLAlchemy metadata
-- (``init_db``) rather than by a migration, so this migration guards on the
-- table existing: on a fresh database the service's ``create_all`` will create
-- both the columns and the grants table from the current models, and this
-- migration simply has nothing to do.

DO $$
BEGIN
    IF to_regclass('skills') IS NULL THEN
        RETURN;
    END IF;

    EXECUTE 'ALTER TABLE skills ADD COLUMN IF NOT EXISTS entrypoint TEXT';
    EXECUTE 'ALTER TABLE skills ADD COLUMN IF NOT EXISTS timeout_seconds INTEGER';
    EXECUTE $sql$
        ALTER TABLE skills
        ADD COLUMN IF NOT EXISTS permissions JSONB NOT NULL
        DEFAULT '{"required": [], "optional": []}'::jsonb
    $sql$;

    EXECUTE $sql$
        CREATE TABLE IF NOT EXISTS skill_permission_grants (
            grant_id      VARCHAR(64) PRIMARY KEY,
            owner_id      VARCHAR(64) NOT NULL,
            skill_id      VARCHAR(128) NOT NULL
                          REFERENCES skills(skill_id) ON DELETE CASCADE,
            permission    VARCHAR(32) NOT NULL,
            scope         JSONB NOT NULL DEFAULT '{}'::jsonb,
            -- granted | denied
            decision      VARCHAR(16) NOT NULL,
            -- once | session | persistent
            duration      VARCHAR(16) NOT NULL,
            -- sha256 of the skill's permissions block when this was decided
            manifest_hash VARCHAR(64) NOT NULL,
            created_at    TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
            used_at       TIMESTAMP WITH TIME ZONE,
            revoked_at    TIMESTAMP WITH TIME ZONE,
            CONSTRAINT uq_skill_permission_grant
                UNIQUE (owner_id, skill_id, permission)
        )
    $sql$;

    EXECUTE $sql$
        CREATE INDEX IF NOT EXISTS idx_skill_permission_grants_owner
        ON skill_permission_grants(owner_id, skill_id)
    $sql$;
END $$;
