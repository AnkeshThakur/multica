-- Durable, workspace-scoped evidence for agent feedback. Relationships are
-- enforced by application code; this project intentionally uses no FKs.
CREATE TABLE agent_config_revision (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    revision BIGINT NOT NULL CHECK (revision > 0),
    configuration JSONB NOT NULL CHECK (jsonb_typeof(configuration) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_execution_manifest (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    runtime_id UUID NOT NULL,
    agent_config_revision_id UUID NOT NULL,
    config_revision BIGINT NOT NULL CHECK (config_revision > 0),
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version = 1),
    task_input JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(task_input) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_runtime_outcome (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    task_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    execution_manifest_id UUID NOT NULL,
    terminal_status TEXT NOT NULL CHECK (terminal_status IN ('completed', 'failed', 'cancelled')),
    failure_reason TEXT,
    result JSONB,
    error TEXT,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_eval_suite (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL,
    name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 256),
    description TEXT NOT NULL DEFAULT '',
    evaluator_config JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(evaluator_config) = 'object'),
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_eval_case (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    suite_id UUID NOT NULL,
    name TEXT NOT NULL CHECK (char_length(name) BETWEEN 1 AND 256),
    ordinal INTEGER NOT NULL DEFAULT 0 CHECK (ordinal >= 0),
    input JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(input) = 'object'),
    fixture JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(fixture) = 'object'),
    expected JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(expected) = 'object'),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    archived_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE agent_eval_experiment (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    workspace_id UUID NOT NULL,
    suite_id UUID NOT NULL,
    agent_id UUID NOT NULL,
    baseline_config_revision_id UUID NOT NULL,
    candidate_config_revision_id UUID NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'running', 'completed', 'failed', 'cancelled')),
    settings JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(settings) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ
);

CREATE TABLE agent_eval_run (
    id UUID NOT NULL DEFAULT gen_random_uuid(),
    experiment_id UUID NOT NULL,
    eval_case_id UUID NOT NULL,
    task_id UUID,
    execution_manifest_id UUID,
    variant TEXT NOT NULL CHECK (variant IN ('baseline', 'candidate')),
    repetition INTEGER NOT NULL DEFAULT 1 CHECK (repetition > 0),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'completed', 'failed', 'cancelled')),
    score JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(score) = 'object'),
    error TEXT,
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
