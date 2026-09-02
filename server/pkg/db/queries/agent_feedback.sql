-- name: GetAgentConfigRevision :one
SELECT * FROM agent_config_revision
WHERE id = $1;

-- name: GetLatestAgentConfigRevision :one
SELECT * FROM agent_config_revision
WHERE agent_id = $1
ORDER BY revision DESC
LIMIT 1;

-- name: GetAgentExecutionManifest :one
SELECT * FROM agent_execution_manifest
WHERE task_id = $1;

-- name: ListAgentRuntimeOutcomesForFeedback :many
-- Bounded historical evidence feed for the feedback loop. Consumers must use
-- the supplied limit rather than loading a workspace's complete task history.
SELECT * FROM agent_runtime_outcome
WHERE workspace_id = @workspace_id
  AND agent_id = @agent_id
  AND completed_at >= @since
ORDER BY completed_at DESC, id DESC
LIMIT @limit_count;

-- name: CreateAgentEvalSuite :one
INSERT INTO agent_eval_suite (workspace_id, name, description, evaluator_config)
VALUES ($1, $2, $3, $4)
RETURNING *;

-- name: CreateAgentEvalCase :one
INSERT INTO agent_eval_case (suite_id, name, ordinal, input, fixture, expected, metadata)
VALUES ($1, $2, $3, $4, $5, $6, $7)
RETURNING *;

-- name: CreateAgentEvalExperiment :one
INSERT INTO agent_eval_experiment (
    workspace_id, suite_id, agent_id, baseline_config_revision_id,
    candidate_config_revision_id, settings
) VALUES ($1, $2, $3, $4, $5, $6)
RETURNING *;

-- name: CreateAgentEvalRun :one
INSERT INTO agent_eval_run (experiment_id, eval_case_id, variant, repetition)
VALUES ($1, $2, $3, $4)
RETURNING *;

-- name: ListAgentEvalRuns :many
SELECT * FROM agent_eval_run
WHERE experiment_id = $1
ORDER BY eval_case_id, variant, repetition;
