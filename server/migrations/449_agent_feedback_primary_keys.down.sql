ALTER TABLE agent_eval_run DROP CONSTRAINT IF EXISTS agent_eval_run_pkey;
ALTER TABLE agent_eval_experiment DROP CONSTRAINT IF EXISTS agent_eval_experiment_pkey;
ALTER TABLE agent_eval_case DROP CONSTRAINT IF EXISTS agent_eval_case_pkey;
ALTER TABLE agent_eval_suite DROP CONSTRAINT IF EXISTS agent_eval_suite_pkey;
ALTER TABLE agent_runtime_outcome DROP CONSTRAINT IF EXISTS agent_runtime_outcome_pkey;
ALTER TABLE agent_execution_manifest DROP CONSTRAINT IF EXISTS agent_execution_manifest_pkey;
ALTER TABLE agent_config_revision DROP CONSTRAINT IF EXISTS agent_config_revision_pkey;
