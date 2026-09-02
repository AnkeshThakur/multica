package migrations

import (
	"bytes"
	"context"
	"errors"
	"os"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

const agentFeedbackFoundationMigrationTestSchema = "agent_feedback_foundation_migration_test"

func TestAgentFeedbackFoundationMigrationsCaptureImmutableEvidence(t *testing.T) {
	dbURL := os.Getenv("DATABASE_URL")
	if dbURL == "" {
		t.Skip("integration test requires Postgres at DATABASE_URL")
	}

	ctx := context.Background()
	pool, err := pgxpool.New(ctx, dbURL)
	if err != nil {
		t.Fatalf("connect to Postgres: %v", err)
	}
	defer pool.Close()

	conn, err := pool.Acquire(ctx)
	if err != nil {
		t.Fatalf("acquire Postgres connection: %v", err)
	}
	defer conn.Release()

	cleanup := func() {
		_, _ = pool.Exec(context.Background(), "DROP SCHEMA IF EXISTS "+agentFeedbackFoundationMigrationTestSchema+" CASCADE")
	}
	cleanup()
	t.Cleanup(cleanup)
	if _, err := conn.Exec(ctx, "CREATE SCHEMA "+agentFeedbackFoundationMigrationTestSchema); err != nil {
		t.Fatalf("create schema: %v", err)
	}
	if _, err := conn.Exec(ctx, `SELECT set_config('search_path', $1, false)`, agentFeedbackFoundationMigrationTestSchema+", public"); err != nil {
		t.Fatalf("set search path: %v", err)
	}

	if _, err := conn.Exec(ctx, `
		CREATE TABLE agent (
			id UUID PRIMARY KEY,
			workspace_id UUID NOT NULL,
			instructions TEXT NOT NULL DEFAULT '',
			runtime_id UUID NOT NULL,
			runtime_mode TEXT NOT NULL DEFAULT 'local',
			runtime_config JSONB NOT NULL DEFAULT '{}'::jsonb,
			mcp_config JSONB,
			custom_args JSONB NOT NULL DEFAULT '[]'::jsonb,
			model TEXT,
			thinking_level TEXT,
			service_tier TEXT,
			conversation_starters JSONB NOT NULL DEFAULT '[]'::jsonb,
			disabled_runtime_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
			permission_mode TEXT NOT NULL DEFAULT 'private',
			custom_env JSONB NOT NULL DEFAULT '{}'::jsonb
		);
		CREATE TABLE agent_task_queue (
			id UUID PRIMARY KEY,
			agent_id UUID NOT NULL,
			runtime_id UUID NOT NULL,
			status TEXT NOT NULL DEFAULT 'queued',
			context JSONB NOT NULL DEFAULT '{}'::jsonb,
			trigger_summary TEXT,
			trigger_evidence_kind TEXT,
			trigger_evidence_ref_id UUID,
			force_fresh_session BOOLEAN NOT NULL DEFAULT FALSE,
			attempt INTEGER NOT NULL DEFAULT 1,
			max_attempts INTEGER NOT NULL DEFAULT 1,
			retry_of_task_id UUID,
			failure_reason TEXT,
			result JSONB,
			error TEXT,
			started_at TIMESTAMPTZ,
			completed_at TIMESTAMPTZ
		);
	`); err != nil {
		t.Fatalf("create fixture tables: %v", err)
	}

	for version := 441; version <= 459; version++ {
		name := agentFeedbackMigrationName(version)
		applyMigrationFile(t, ctx, conn.Conn(), name+".up.sql")
	}

	const workspaceID = "a1111111-1111-4111-8111-111111111111"
	const agentID = "a2222222-2222-4222-8222-222222222222"
	const runtimeID = "a3333333-3333-4333-8333-333333333333"
	const taskID = "a4444444-4444-4444-8444-444444444444"
	if _, err := conn.Exec(ctx, `
		INSERT INTO agent (id, workspace_id, instructions, runtime_id, custom_env)
		VALUES ($1, $2, 'initial instructions', $3, '{"secret":"not in snapshot"}')
	`, agentID, workspaceID, runtimeID); err != nil {
		t.Fatalf("insert agent: %v", err)
	}

	var revision int64
	var configuration []byte
	if err := conn.QueryRow(ctx, `SELECT revision, configuration FROM agent_config_revision WHERE agent_id = $1`, agentID).Scan(&revision, &configuration); err != nil {
		t.Fatalf("read initial revision: %v", err)
	}
	if revision != 1 || len(configuration) == 0 || bytes.Contains(configuration, []byte(`"custom_env"`)) {
		t.Fatalf("initial config snapshot = revision %d, %s; want revision 1 without custom_env", revision, configuration)
	}

	if _, err := conn.Exec(ctx, `UPDATE agent SET instructions = 'candidate instructions' WHERE id = $1`, agentID); err != nil {
		t.Fatalf("update agent instructions: %v", err)
	}
	if err := conn.QueryRow(ctx, `SELECT MAX(revision) FROM agent_config_revision WHERE agent_id = $1`, agentID).Scan(&revision); err != nil {
		t.Fatalf("read updated revision: %v", err)
	}
	if revision != 2 {
		t.Fatalf("updated config revision = %d, want 2", revision)
	}
	if _, err := conn.Exec(ctx, `UPDATE agent_config_revision SET revision = 3 WHERE agent_id = $1`, agentID); !isAppendOnlyViolation(err) {
		t.Fatalf("update immutable config revision = %v, want append-only violation", err)
	}

	if _, err := conn.Exec(ctx, `
		INSERT INTO agent_task_queue (id, agent_id, runtime_id, context, started_at)
		VALUES ($1, $2, $3, '{"prompt":"test"}', now())
	`, taskID, agentID, runtimeID); err != nil {
		t.Fatalf("insert task: %v", err)
	}
	var manifestID string
	var manifestRevision int64
	if err := conn.QueryRow(ctx, `SELECT id::text, config_revision FROM agent_execution_manifest WHERE task_id = $1`, taskID).Scan(&manifestID, &manifestRevision); err != nil {
		t.Fatalf("read execution manifest: %v", err)
	}
	if manifestRevision != 2 {
		t.Fatalf("manifest config revision = %d, want 2", manifestRevision)
	}
	if _, err := conn.Exec(ctx, `UPDATE agent_execution_manifest SET config_revision = 1 WHERE id = $1`, manifestID); !isAppendOnlyViolation(err) {
		t.Fatalf("update immutable execution manifest = %v, want append-only violation", err)
	}

	if _, err := conn.Exec(ctx, `UPDATE agent_task_queue SET status = 'completed', completed_at = now(), result = '{"summary":"done"}' WHERE id = $1`, taskID); err != nil {
		t.Fatalf("complete task: %v", err)
	}
	var outcomeStatus string
	if err := conn.QueryRow(ctx, `SELECT terminal_status FROM agent_runtime_outcome WHERE task_id = $1`, taskID).Scan(&outcomeStatus); err != nil {
		t.Fatalf("read runtime outcome: %v", err)
	}
	if outcomeStatus != "completed" {
		t.Fatalf("runtime outcome status = %q, want completed", outcomeStatus)
	}
	if _, err := conn.Exec(ctx, `UPDATE agent_runtime_outcome SET terminal_status = 'failed' WHERE task_id = $1`, taskID); !isAppendOnlyViolation(err) {
		t.Fatalf("update immutable runtime outcome = %v, want append-only violation", err)
	}

	const suiteID = "a5555555-5555-4555-8555-555555555555"
	const caseID = "a6666666-6666-4666-8666-666666666666"
	const experimentID = "a7777777-7777-4777-8777-777777777777"
	if _, err := conn.Exec(ctx, `
		INSERT INTO agent_eval_suite (id, workspace_id, name) VALUES ($1, $2, 'feedback regression');
		INSERT INTO agent_eval_case (id, suite_id, name, input, fixture, expected)
		VALUES ($3, $1, 'representative task', '{"prompt":"test"}', '{}', '{}');
		INSERT INTO agent_eval_experiment (
			id, workspace_id, suite_id, agent_id, baseline_config_revision_id, candidate_config_revision_id
		)
		VALUES (
			$4, $2, $1, $5,
			(SELECT id FROM agent_config_revision WHERE agent_id = $5 AND revision = 1),
			(SELECT id FROM agent_config_revision WHERE agent_id = $5 AND revision = 2)
		);
		INSERT INTO agent_eval_run (experiment_id, eval_case_id, variant, repetition)
		VALUES ($4, $3, 'baseline', 1);
	`, suiteID, workspaceID, caseID, experimentID, agentID); err != nil {
		t.Fatalf("create eval suite, case, experiment, and run: %v", err)
	}
	if _, err := conn.Exec(ctx, `
		INSERT INTO agent_eval_run (experiment_id, eval_case_id, variant, repetition)
		VALUES ($1, $2, 'baseline', 1)
	`, experimentID, caseID); !isUniqueViolationMigration(err) {
		t.Fatalf("duplicate eval run = %v, want unique violation", err)
	}
}

func agentFeedbackMigrationName(version int) string {
	return map[int]string{
		441: "441_agent_feedback_foundation_tables",
		442: "442_agent_config_revision_pkey_index",
		443: "443_agent_execution_manifest_pkey_index",
		444: "444_agent_runtime_outcome_pkey_index",
		445: "445_agent_eval_suite_pkey_index",
		446: "446_agent_eval_case_pkey_index",
		447: "447_agent_eval_experiment_pkey_index",
		448: "448_agent_eval_run_pkey_index",
		449: "449_agent_feedback_primary_keys",
		450: "450_agent_config_revision_identity_index",
		451: "451_agent_execution_manifest_task_index",
		452: "452_agent_runtime_outcome_task_index",
		453: "453_agent_eval_suite_workspace_name_index",
		454: "454_agent_eval_case_suite_index",
		455: "455_agent_eval_experiment_suite_index",
		456: "456_agent_eval_run_experiment_index",
		457: "457_agent_eval_run_identity_index",
		458: "458_agent_feedback_capture_triggers",
		459: "459_agent_runtime_outcome_feedback_index",
	}[version]
}

func isAppendOnlyViolation(err error) bool {
	var pgErr *pgconn.PgError
	return errors.As(err, &pgErr) && pgErr.Code == "P0001"
}
