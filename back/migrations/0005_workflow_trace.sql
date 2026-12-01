-- The trace of a workflow: what the agent actually did, in order.
--
-- A turn only records what the model said and which skills ran. That answers
-- "what did it reply" but not "what happened": every model call, every tool
-- call, every result that was written to the result store, with the arguments
-- and the size of what came back. This table is that record, so the run can be
-- taken apart afterwards instead of only being replayed as prose.
--
-- event_id is a surrogate key on purpose: the ordering of a run is insertion
-- order, which a timestamp cannot promise when several events land inside the
-- same millisecond.

CREATE TABLE IF NOT EXISTS workflow_trace_events (
    event_id    BIGSERIAL PRIMARY KEY,
    workflow_id UUID NOT NULL REFERENCES workflows(workflow_id) ON DELETE CASCADE,
    -- The user turn whose run produced this event, so a trace can be read per
    -- turn. Set null rather than cascading: deleting a turn should not silently
    -- delete the record of what it caused.
    turn_id     UUID REFERENCES workflow_turns(turn_id) ON DELETE SET NULL,
    -- run_start | llm_call | tool_call | discover | invoke | error | run_end
    kind        VARCHAR(32) NOT NULL,
    -- The model, the tool or the skill this event is about.
    name        VARCHAR(128) NOT NULL DEFAULT '',
    -- ok | error
    status      VARCHAR(16) NOT NULL DEFAULT 'ok',
    duration_ms INTEGER,
    -- Everything else about the event: arguments, result ids, sizes, usage.
    detail      JSONB,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_workflow_trace_events_workflow
    ON workflow_trace_events(workflow_id, event_id ASC);

CREATE INDEX IF NOT EXISTS idx_workflow_trace_events_turn
    ON workflow_trace_events(turn_id);