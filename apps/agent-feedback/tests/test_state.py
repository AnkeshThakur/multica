from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from agent_feedback.config import StateRootError, default_state_root, validate_state_root
from agent_feedback.state import AlreadyRunning, StateStore, analyzer_agent_context, analyzer_task_evidence, redact, sha256_json


class StateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "state"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_private_state_root_and_default_path_validation(self) -> None:
        root = validate_state_root(self.root)
        self.assertEqual(root, self.root.resolve())
        self.assertEqual(stat.S_IMODE(root.stat().st_mode) & 0o077, 0)
        self.assertEqual(default_state_root("abc", "workspace").name, "workspace")
        with self.assertRaises(ValueError):
            default_state_root("abc", "../workspace")

    def test_rejects_relative_state_root(self) -> None:
        with self.assertRaises(StateRootError):
            validate_state_root("relative-state")

    def test_state_uses_wal_migrations_and_atomic_artifacts(self) -> None:
        state = StateStore(self.root)
        with state._connect() as connection:  # exercise the externally observable DB contract
            self.assertEqual(connection.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(connection.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0], 1)
        digest, artifact = state.write_artifact("evidence", {"b": 2, "a": 1})
        self.assertTrue(artifact.exists())
        self.assertEqual(json.loads(artifact.read_text()), {"a": 1, "b": 2})
        self.assertEqual(state.write_artifact("evidence", {"a": 1, "b": 2})[0], digest)
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)

    def test_snapshots_tasks_and_cursors_are_idempotent(self) -> None:
        state = StateStore(self.root)
        snapshot, added = state.record_snapshot("a1", {"id": "a1", "instruction": "Be useful"})
        self.assertTrue(added)
        self.assertEqual(state.record_snapshot("a1", {"id": "a1", "instruction": "Be useful"}), (snapshot, False))
        first, _ = state.record_task("a1", "t1", {"id": "t1", "status": "done"}, snapshot)
        second, _ = state.record_task("a1", "t1", {"id": "t1", "status": "done"}, snapshot)
        changed, _ = state.record_task("a1", "t1", {"id": "t1", "status": "failed"}, snapshot)
        self.assertEqual((first, second, changed), (True, False, True))
        state.set_cursor("scope", "cursor-1")
        self.assertEqual(state.get_cursor("scope"), "cursor-1")

    def test_redaction_omits_content_and_secrets(self) -> None:
        value = redact({"token": "top-secret", "messages": [{"content": "private"}], "note": "Bearer abc.def"}, drop_content=True)
        self.assertEqual(value["token"], "[REDACTED]")
        self.assertEqual(value["messages"], "[OMITTED]")
        self.assertEqual(value["note"], "[REDACTED]")

    def test_analyzer_evidence_is_bounded_lifecycle_metadata(self) -> None:
        context = analyzer_agent_context(
            {
                "name": "Engineer",
                "provider": "claude",
                "modelId": "claude-sonnet-4",
                "instructions": "This must not enter analyzer context",
                "mcpConfig": {"token": "also-not-analyzer-context"},
            }
        )
        evidence = analyzer_task_evidence(
            {
                "status": "completed",
                "kind": "issue",
                "attempt": 2,
                "maxAttempts": 3,
                "startedAt": "2026-09-04T10:00:00Z",
                "completedAt": "2026-09-04T10:01:15Z",
                "triggerSummary": "private task prompt",
                "result": "private result",
                "error": "private error",
                "description": "private description",
            },
            agent_context=context,
        )
        self.assertEqual(context, {"name": "Engineer", "provider": "claude", "model": "claude-sonnet-4"})
        self.assertEqual(evidence["outcome"], "success")
        self.assertEqual(evidence["labels"], {"status": "completed", "kind": "issue"})
        self.assertEqual(evidence["signals"]["run_duration_seconds"], 75)
        self.assertTrue(evidence["signals"]["trigger_summary_present"])
        self.assertTrue(evidence["signals"]["result_present"])
        self.assertTrue(evidence["signals"]["error_present"])
        self.assertNotIn("private", json.dumps(evidence))

    def test_analyzer_evidence_requires_known_instruction_revision_for_causal_use(self) -> None:
        context = analyzer_agent_context({"updatedAt": "2026-09-04T09:00:00Z"})
        eligible = analyzer_task_evidence({"startedAt": "2026-09-04T10:00:00Z"}, agent_context=context)
        ineligible = analyzer_task_evidence({"startedAt": "2026-09-04T08:00:00Z"}, agent_context=context)
        self.assertEqual(eligible["instruction_attribution"], "verified_current_revision")
        self.assertEqual(ineligible["instruction_attribution"], "unknown_revision")

    def test_analyzer_evidence_rejects_free_form_labels_and_invalid_times(self) -> None:
        evidence = analyzer_task_evidence(
            {"status": "failed\nprivate", "failureReason": "provider_timeout", "startedAt": "not-a-time", "attempt": -1}
        )
        self.assertEqual(evidence["outcome"], "failure")
        self.assertEqual(evidence["labels"], {"failure_reason": "provider_timeout"})
        self.assertEqual(evidence["timestamps"], {})
        self.assertNotIn("attempt", evidence["signals"])

    @unittest.skipIf(os.name == "nt", "flock is not available on Windows")
    def test_single_writer_lock_is_advisory_and_nonblocking(self) -> None:
        state = StateStore(self.root)
        with state.writer_lock():
            another = StateStore(self.root)
            with self.assertRaises(AlreadyRunning):
                with another.writer_lock():
                    pass
