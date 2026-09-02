from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from agent_feedback.config import StateRootError, default_state_root, validate_state_root
from agent_feedback.state import AlreadyRunning, StateStore, redact, sha256_json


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

    @unittest.skipIf(os.name == "nt", "flock is not available on Windows")
    def test_single_writer_lock_is_advisory_and_nonblocking(self) -> None:
        state = StateStore(self.root)
        with state.writer_lock():
            another = StateStore(self.root)
            with self.assertRaises(AlreadyRunning):
                with another.writer_lock():
                    pass
