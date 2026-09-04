from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agent_feedback.collector import Collector
from agent_feedback.multica import CommandResult, MulticaClient, MulticaError
from agent_feedback.state import StateStore


class FakeMultica:
    workspace_id = "ankesh-thakur"

    def __init__(self) -> None:
        self.tasks = [
            {"id": "old", "updatedAt": "2026-01-01T00:00:00Z", "status": "done"},
            {
                "id": "recent",
                "updatedAt": "2026-01-03T00:00:00Z",
                "status": "failed",
                "failureReason": "runtime_recovery",
                "messages": [{"content": "secret transcript"}],
                "triggerSummary": "customer-specific task detail",
                "error": "private provider output",
            },
            {"id": "middle", "updatedAt": "2026-01-02T00:00:00Z", "status": "done"},
        ]

    def list_agents(self):
        return [{"id": "a1"}, {"id": "archived", "archived": True}]

    def get_agent(self, agent_id):
        return {"id": agent_id, "name": "Engineer", "provider": "claude", "model": "claude-sonnet", "instructions": "Do useful work", "apiToken": "not-stored"}

    def list_tasks(self, agent_id):
        return list(self.tasks)


class CollectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.state = StateStore(Path(self.temporary.name) / "state")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_collects_bounded_recent_tasks_and_deduplicates_repeat(self) -> None:
        client = FakeMultica()
        collector = Collector(client, self.state, max_tasks_per_agent=2)
        first = collector.collect()
        self.assertEqual((first.agents_seen, first.snapshots_added, first.tasks_sampled, first.tasks_recorded), (1, 1, 2, 2))
        self.assertEqual(collector.collect().tasks_recorded, 0)
        self.assertEqual(self.state.get_cursor("agent-tasks:ankesh-thakur:a1"), "2026-01-03T00:00:00Z")
        evidence_text = "\n".join(path.read_text() for path in (self.state.root / "evidence").glob("*.json"))
        self.assertNotIn("secret transcript", evidence_text)
        self.assertNotIn("customer-specific task detail", evidence_text)
        self.assertNotIn("private provider output", evidence_text)
        evidence = next(json.loads(path.read_text()) for path in (self.state.root / "evidence").glob("*.json") if "recent" in path.read_text())
        self.assertEqual(evidence["source"], "multica.agent.tasks")
        self.assertEqual(evidence["workspace_id"], "ankesh-thakur")
        self.assertEqual(evidence["redaction_version"], 2)
        self.assertEqual(evidence["analysis"]["agent"], {"name": "Engineer", "provider": "claude", "model": "claude-sonnet"})
        self.assertEqual(evidence["analysis"]["outcome"], "failure")
        self.assertEqual(evidence["analysis"]["labels"]["failure_reason"], "runtime_recovery")
        self.assertTrue(evidence["analysis"]["signals"]["trigger_summary_present"])

    def test_multica_wrapper_adds_read_only_json_and_workspace_flags(self) -> None:
        commands = []

        def runner(command, environment, timeout):
            commands.append(command)
            return CommandResult(0, json.dumps([{"id": "a1"}]))

        client = MulticaClient("workspace-1", runner=runner, server_url="https://example.invalid", profile="feedback")
        self.assertEqual(client.list_agents(), [{"id": "a1"}])
        self.assertEqual(commands[0], ["multica", "agent", "list", "--output", "json", "--workspace-id", "workspace-1", "--server-url", "https://example.invalid", "--profile", "feedback"])

    def test_multica_wrapper_rejects_invalid_json(self) -> None:
        client = MulticaClient("workspace-1", runner=lambda *_: CommandResult(0, "not-json"))
        with self.assertRaises(MulticaError):
            client.list_agents()
