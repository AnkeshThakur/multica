CREATE UNIQUE INDEX CONCURRENTLY agent_eval_run_identity_uidx ON agent_eval_run (experiment_id, eval_case_id, variant, repetition);
