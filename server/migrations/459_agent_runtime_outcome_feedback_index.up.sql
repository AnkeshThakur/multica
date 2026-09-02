CREATE INDEX CONCURRENTLY agent_runtime_outcome_feedback_idx ON agent_runtime_outcome (workspace_id, agent_id, completed_at DESC, id DESC);
