-- All persisted agent configuration is snapshotted. Secret-bearing custom_env
-- is deliberately excluded: execution evidence must be useful without making
-- secrets available to evaluators or feedback agents.
CREATE FUNCTION snapshot_agent_config_revision()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    next_revision BIGINT;
BEGIN
    SELECT COALESCE(MAX(revision), 0) + 1 INTO next_revision
    FROM agent_config_revision
    WHERE agent_id = NEW.id;

    INSERT INTO agent_config_revision (workspace_id, agent_id, revision, configuration)
    VALUES (
        NEW.workspace_id,
        NEW.id,
        next_revision,
        jsonb_build_object(
            'instructions', NEW.instructions,
            'runtime_id', NEW.runtime_id,
            'runtime_mode', NEW.runtime_mode,
            'runtime_config', NEW.runtime_config,
            'mcp_config', NEW.mcp_config,
            'custom_args', NEW.custom_args,
            'custom_env_keys', COALESCE((
                SELECT jsonb_agg(key ORDER BY key)
                FROM jsonb_object_keys(NEW.custom_env) AS key
            ), '[]'::jsonb),
            'model', NEW.model,
            'thinking_level', NEW.thinking_level,
            'service_tier', NEW.service_tier,
            'conversation_starters', NEW.conversation_starters,
            'disabled_runtime_skills', NEW.disabled_runtime_skills,
            'permission_mode', NEW.permission_mode
        )
    );
    RETURN NEW;
END;
$$;

-- Existing agents need a revision before new task rows can be pinned.
INSERT INTO agent_config_revision (workspace_id, agent_id, revision, configuration)
SELECT
    agent.workspace_id,
    agent.id,
    1,
    jsonb_build_object(
        'instructions', agent.instructions,
        'runtime_id', agent.runtime_id,
        'runtime_mode', agent.runtime_mode,
        'runtime_config', agent.runtime_config,
        'mcp_config', agent.mcp_config,
        'custom_args', agent.custom_args,
        'custom_env_keys', COALESCE((
            SELECT jsonb_agg(key ORDER BY key)
            FROM jsonb_object_keys(agent.custom_env) AS key
        ), '[]'::jsonb),
        'model', agent.model,
        'thinking_level', agent.thinking_level,
        'service_tier', agent.service_tier,
        'conversation_starters', agent.conversation_starters,
        'disabled_runtime_skills', agent.disabled_runtime_skills,
        'permission_mode', agent.permission_mode
    )
FROM agent;

CREATE TRIGGER trg_agent_config_revision_insert
AFTER INSERT ON agent
FOR EACH ROW EXECUTE FUNCTION snapshot_agent_config_revision();

CREATE TRIGGER trg_agent_config_revision_update
AFTER UPDATE OF instructions, runtime_id, runtime_mode, runtime_config, mcp_config,
    custom_args, custom_env, model, thinking_level, service_tier, conversation_starters, disabled_runtime_skills,
    permission_mode ON agent
FOR EACH ROW
WHEN (
    OLD.instructions IS DISTINCT FROM NEW.instructions OR
    OLD.runtime_id IS DISTINCT FROM NEW.runtime_id OR
    OLD.runtime_mode IS DISTINCT FROM NEW.runtime_mode OR
    OLD.runtime_config IS DISTINCT FROM NEW.runtime_config OR
    OLD.mcp_config IS DISTINCT FROM NEW.mcp_config OR
    OLD.custom_args IS DISTINCT FROM NEW.custom_args OR
    OLD.custom_env IS DISTINCT FROM NEW.custom_env OR
    OLD.model IS DISTINCT FROM NEW.model OR
    OLD.thinking_level IS DISTINCT FROM NEW.thinking_level OR
    OLD.service_tier IS DISTINCT FROM NEW.service_tier OR
    OLD.conversation_starters IS DISTINCT FROM NEW.conversation_starters OR
    OLD.disabled_runtime_skills IS DISTINCT FROM NEW.disabled_runtime_skills OR
    OLD.permission_mode IS DISTINCT FROM NEW.permission_mode
)
EXECUTE FUNCTION snapshot_agent_config_revision();

ALTER TABLE agent_task_queue ADD COLUMN execution_manifest_id UUID;

CREATE FUNCTION pin_agent_execution_manifest()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    config agent_config_revision%ROWTYPE;
    manifest_id UUID;
    task_workspace UUID;
BEGIN
    SELECT workspace_id INTO task_workspace FROM agent WHERE id = NEW.agent_id;
    IF task_workspace IS NULL THEN
        RAISE EXCEPTION 'cannot create execution manifest for missing agent';
    END IF;

    IF NEW.retry_of_task_id IS NOT NULL THEN
        SELECT revision.* INTO config
        FROM agent_task_queue parent
        JOIN agent_execution_manifest manifest ON manifest.id = parent.execution_manifest_id
        JOIN agent_config_revision revision ON revision.id = manifest.agent_config_revision_id
        WHERE parent.id = NEW.retry_of_task_id;
    END IF;

    IF config.id IS NULL THEN
        SELECT * INTO config
        FROM agent_config_revision
        WHERE agent_id = NEW.agent_id
        ORDER BY revision DESC
        LIMIT 1;
    END IF;
    IF config.id IS NULL THEN
        RAISE EXCEPTION 'cannot create execution manifest without agent config revision';
    END IF;

    INSERT INTO agent_execution_manifest (
        task_id, workspace_id, agent_id, runtime_id, agent_config_revision_id,
        config_revision, task_input
    ) VALUES (
        NEW.id, task_workspace, NEW.agent_id, NEW.runtime_id, config.id,
        config.revision,
        jsonb_build_object(
            'context', NEW.context,
            'trigger_summary', NEW.trigger_summary,
            'trigger_evidence_kind', NEW.trigger_evidence_kind,
            'trigger_evidence_ref_id', NEW.trigger_evidence_ref_id,
            'force_fresh_session', NEW.force_fresh_session,
            'attempt', NEW.attempt,
            'max_attempts', NEW.max_attempts
        )
    ) RETURNING id INTO manifest_id;

    NEW.execution_manifest_id = manifest_id;
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_agent_task_execution_manifest
BEFORE INSERT ON agent_task_queue
FOR EACH ROW EXECUTE FUNCTION pin_agent_execution_manifest();

CREATE FUNCTION capture_agent_runtime_outcome()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
    task_workspace UUID;
BEGIN
    IF NEW.status NOT IN ('completed', 'failed', 'cancelled')
        OR OLD.status = NEW.status THEN
        RETURN NEW;
    END IF;

    SELECT workspace_id INTO task_workspace FROM agent WHERE id = NEW.agent_id;
    IF task_workspace IS NULL OR NEW.execution_manifest_id IS NULL THEN
        RAISE EXCEPTION 'cannot capture runtime outcome without task manifest';
    END IF;

    INSERT INTO agent_runtime_outcome (
        task_id, workspace_id, agent_id, execution_manifest_id, terminal_status,
        failure_reason, result, error, started_at, completed_at
    ) VALUES (
        NEW.id, task_workspace, NEW.agent_id, NEW.execution_manifest_id, NEW.status,
        NEW.failure_reason, NEW.result, NEW.error, NEW.started_at,
        COALESCE(NEW.completed_at, now())
    );
    RETURN NEW;
END;
$$;

CREATE TRIGGER trg_agent_task_runtime_outcome
AFTER UPDATE OF status ON agent_task_queue
FOR EACH ROW EXECUTE FUNCTION capture_agent_runtime_outcome();

CREATE FUNCTION reject_agent_feedback_append_only_mutation()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END;
$$;

CREATE TRIGGER trg_agent_config_revision_append_only
BEFORE UPDATE OR DELETE ON agent_config_revision
FOR EACH ROW EXECUTE FUNCTION reject_agent_feedback_append_only_mutation();

CREATE TRIGGER trg_agent_execution_manifest_append_only
BEFORE UPDATE OR DELETE ON agent_execution_manifest
FOR EACH ROW EXECUTE FUNCTION reject_agent_feedback_append_only_mutation();

CREATE TRIGGER trg_agent_runtime_outcome_append_only
BEFORE UPDATE OR DELETE ON agent_runtime_outcome
FOR EACH ROW EXECUTE FUNCTION reject_agent_feedback_append_only_mutation();
