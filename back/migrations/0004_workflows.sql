-- Workflows: agentic sessions owned by the agent service (aurora-agent).
-- A workflow holds ordered turns (user/assistant) including which skills ran.

CREATE TABLE IF NOT EXISTS workflows (
    workflow_id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    user_id     UUID NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
    title       VARCHAR(255) NOT NULL DEFAULT 'New Workflow',
    created_at  TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_workflows_user_id ON workflows(user_id);
CREATE INDEX IF NOT EXISTS idx_workflows_user_updated ON workflows(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS workflow_turns (
    turn_id     UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    workflow_id UUID NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    role        VARCHAR(16) NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    skills      JSONB,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_workflow_turns_workflow_id ON workflow_turns(workflow_id);
CREATE INDEX IF NOT EXISTS idx_workflow_turns_created
    ON workflow_turns(workflow_id, created_at ASC);