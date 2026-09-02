CREATE INDEX CONCURRENTLY agent_eval_case_suite_ordinal_idx ON agent_eval_case (suite_id, ordinal, id) WHERE archived_at IS NULL;
