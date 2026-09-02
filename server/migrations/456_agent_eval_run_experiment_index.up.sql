CREATE INDEX CONCURRENTLY agent_eval_run_experiment_variant_idx ON agent_eval_run (experiment_id, variant, eval_case_id, repetition);
