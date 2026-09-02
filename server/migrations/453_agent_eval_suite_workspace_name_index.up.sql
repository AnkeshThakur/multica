CREATE UNIQUE INDEX CONCURRENTLY agent_eval_suite_workspace_name_uidx ON agent_eval_suite (workspace_id, name) WHERE archived_at IS NULL;
