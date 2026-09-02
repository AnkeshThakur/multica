from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from agent_feedback.evals import EvalCase, EvalManifest, IsolatedCommand, score_output


class EvalManifestTests(unittest.TestCase):
    def manifest(self) -> EvalManifest:
        return EvalManifest(
            agent_id="triage",
            baseline_revision="sha-old",
            candidate_revision="sha-new",
            created_at="2026-09-02T00:00:00+00:00",
            cases=(
                EvalCase("case-a", "Explain the issue", ({"type": "required", "value": "issue"},)),
            ),
        )

    def test_manifest_is_versioned_and_hash_verified(self) -> None:
        encoded = self.manifest().to_dict()
        rebuilt = EvalManifest.from_dict(encoded)
        self.assertEqual(rebuilt.manifest_hash, self.manifest().manifest_hash)
        encoded["agent_id"] = "other"
        with self.assertRaisesRegex(ValueError, "hash"):
            EvalManifest.from_dict(encoded)

    def test_manifest_writes_content_addressed_immutable_artifact(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self.manifest().write_immutable(Path(directory))
            self.assertEqual(path.name, f"{self.manifest().manifest_hash}.json")
            self.assertEqual(json.loads(path.read_text())["manifest_hash"], self.manifest().manifest_hash)
            self.assertEqual(self.manifest().write_immutable(Path(directory)), path)


class DeterministicScorerTests(unittest.TestCase):
    def test_required_forbidden_and_json_assertions(self) -> None:
        result = score_output(
            '{"result":{"state":"ok"}}. All checks passed.',
            (
                {"type": "required", "value": "checks passed"},
                {"type": "forbidden", "value": "password"},
                {"type": "json", "path": "$.result.state", "equals": "ok"},
            ),
        )
        # The output intentionally is not pure JSON, so deterministic JSON assertion fails.
        self.assertFalse(result.passed)
        result = score_output(
            '{"result":{"state":"ok"}}',
            ({"type": "json", "path": "$.result.state", "equals": "ok"}, {"type": "json", "path": "$.result", "exists": True}),
        )
        self.assertTrue(result.passed)
        self.assertEqual(result.score, 1.0)

    def test_invalid_or_missing_json_fails_without_execution(self) -> None:
        result = score_output("not json", ({"type": "json", "path": "$.missing", "equals": 1},))
        self.assertFalse(result.passed)
        with self.assertRaisesRegex(ValueError, "unsupported"):
            score_output("x", ({"type": "judge", "value": "looks good"},))


class IsolationContractTests(unittest.TestCase):
    def test_rejects_production_credentials_and_non_scratch_homes(self) -> None:
        scratch = Path("/tmp/agent-feedback-scratch")
        command = IsolatedCommand(
            argv=("provider", "prompt"),
            environment={
                "HOME": "/tmp/agent-feedback-scratch/home",
                "XDG_CONFIG_HOME": "/tmp/agent-feedback-scratch/home/.config",
                "XDG_CACHE_HOME": "/tmp/agent-feedback-scratch/home/.cache",
                "XDG_DATA_HOME": "/tmp/agent-feedback-scratch/home/.local/share",
                "AGENTFARM_TOKEN": "never",
            },
            scratch_dir=scratch,
            session_id="test",
        )
        with self.assertRaisesRegex(ValueError, "sensitive"):
            command.validate()

        outside = IsolatedCommand(
            argv=("provider",),
            environment={
                "HOME": "/tmp/not-scratch",
                "XDG_CONFIG_HOME": "/tmp/agent-feedback-scratch/home/.config",
                "XDG_CACHE_HOME": "/tmp/agent-feedback-scratch/home/.cache",
                "XDG_DATA_HOME": "/tmp/agent-feedback-scratch/home/.local/share",
            },
            scratch_dir=scratch,
            session_id="test",
        )
        with self.assertRaisesRegex(ValueError, "scratch"):
            outside.validate()
