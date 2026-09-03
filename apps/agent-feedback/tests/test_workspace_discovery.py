from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_feedback import pipeline
from agent_feedback.multica import CommandResult, MulticaClient, WorkspaceResolutionError
from agent_feedback.scheduler import PipelineError


class WorkspaceDiscoveryTests(unittest.TestCase):
    def test_resolves_one_workspace_without_workspace_flag_then_scopes_reads(self) -> None:
        commands = []

        def runner(command, environment, timeout):
            commands.append(command)
            if command[1:3] == ["workspace", "list"]:
                return CommandResult(0, '[{"id":"workspace-1", "name":"Smoke"}]')
            if command[1:3] == ["agent", "get"]:
                return CommandResult(0, '{"id":"agent-1"}')
            return CommandResult(0, '[]')

        client = MulticaClient(runner=runner, server_url="https://example.invalid", profile="feedback")
        self.assertEqual(client.resolve_workspace_id(), "workspace-1")
        self.assertEqual(client.list_agents(), [])
        self.assertEqual(client.get_agent("agent-1"), {"id": "agent-1"})
        self.assertEqual(client.list_tasks("agent-1"), [])
        self.assertNotIn("--workspace-id", commands[0])
        for command in commands[1:]:
            with self.subTest(command=command[1:3]):
                self.assertIn("--workspace-id", command)
                self.assertEqual(command[command.index("--workspace-id") + 1], "workspace-1")

    def test_refuses_zero_or_multiple_workspaces(self) -> None:
        for payload, count in (("[]", 0), ('[{"id":"one"}, {"id":"two"}]', 2)):
            with self.subTest(count=count):
                client = MulticaClient(runner=lambda *_: CommandResult(0, payload))
                with self.assertRaisesRegex(WorkspaceResolutionError, f"found {count}"):
                    client.resolve_workspace_id()

    def test_resolves_matching_runner_slug_when_token_has_multiple_workspaces(self) -> None:
        payload = '[{"id":"workspace-1", "slug":"other"}, {"id":"workspace-2", "slug":"dev-smoke-test"}]'
        with patch.dict("os.environ", {"WORKSPACE_SLUG": "dev-smoke-test"}):
            client = MulticaClient(runner=lambda *_: CommandResult(0, payload))
            self.assertEqual(client.resolve_workspace_id(), "workspace-2")

    def test_refuses_missing_runner_slug_match(self) -> None:
        with patch.dict("os.environ", {"WORKSPACE_SLUG": "dev-smoke-test"}):
            client = MulticaClient(runner=lambda *_: CommandResult(0, '[{"id":"workspace-1", "slug":"other"}]'))
            with self.assertRaisesRegex(WorkspaceResolutionError, "matching runner slug"):
                client.resolve_workspace_id()

    def test_pipeline_fails_before_state_creation_when_workspace_is_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            config = {"state_root": str(Path(temporary) / "state")}
            with patch.object(pipeline, "MulticaClient") as client_class, patch.object(pipeline, "StateStore") as state_store:
                client_class.return_value.resolve_workspace_id.side_effect = WorkspaceResolutionError("workspace discovery requires exactly one accessible workspace for the feedback token; found 2")
                with self.assertRaisesRegex(PipelineError, "found 2"):
                    pipeline.collect(config)
                state_store.assert_not_called()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
