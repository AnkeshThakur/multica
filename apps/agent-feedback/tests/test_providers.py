from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from agent_feedback.providers import build_provider_command, get_provider


class ProviderAdapterTests(unittest.TestCase):
    def test_all_supported_runtimes_get_fresh_safe_commands(self) -> None:
        source = {
            "PATH": "/usr/bin",
            "LANG": "C",
            "AGENTFARM_TOKEN": "must-not-pass",
            "MCP_CONFIG": "/real/mcp.json",
            "CUSTOM_FLAG": "must-not-pass",
        }
        expected = {"claude", "codex", "pi", "hermes", "opencode"}
        seen = set()
        for provider in expected:
            command = build_provider_command(provider, "fixed fixture", Path("/tmp/eval-scratch"), source)
            command.validate()
            seen.add(get_provider(provider).name)
            self.assertNotIn("AGENTFARM_TOKEN", command.environment)
            self.assertNotIn("MCP_CONFIG", command.environment)
            self.assertNotIn("CUSTOM_FLAG", command.environment)
            self.assertTrue(Path(command.environment["HOME"]).is_relative_to(Path("/tmp/eval-scratch").resolve()))
            self.assertEqual(command.network, "restricted")
            self.assertFalse(command.production_access)
        self.assertEqual(seen, expected)

    def test_alias_and_provider_specific_fresh_homes(self) -> None:
        pii = build_provider_command("Pii", "x", Path("/tmp/eval-scratch"), {"PATH": "/bin"})
        self.assertEqual(pii.argv[0], "pi")
        codex = build_provider_command("codex", "x", Path("/tmp/eval-scratch"))
        self.assertIn("--ephemeral", codex.argv)
        self.assertTrue(codex.environment["CODEX_HOME"].startswith(codex.environment["HOME"]))
        claude = build_provider_command("claude", "x", Path("/tmp/eval-scratch"))
        self.assertIn("--no-session-persistence", claude.argv)
        opencode = build_provider_command("opencode", "x", Path("/tmp/eval-scratch"))
        self.assertIn(opencode.session_id, opencode.argv)

    def test_unknown_provider_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown"):
            get_provider("production-agentfarm")
