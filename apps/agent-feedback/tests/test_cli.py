import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from agent_feedback import cli
from agent_feedback.publisher import PublicationResult
from agent_feedback.scheduler import RunResult


class CliTests(unittest.TestCase):
    def config_file(self, content="{}"):
        directory = tempfile.TemporaryDirectory()
        path = Path(directory.name) / "config.json"
        path.write_text(content, encoding="utf-8")
        self.addCleanup(directory.cleanup)
        return path

    def test_run_defaults_to_dry_run(self):
        config = self.config_file('{"workspace_id":"w","project_id":"p"}')
        observed = {}

        def fake_run(config, command, **kwargs):
            observed.update(kwargs)
            return RunResult((command,), {}, PublicationResult("dry-run", "f", None, "t"))

        output = io.StringIO()
        with patch.object(cli, "run_once", fake_run), contextlib.redirect_stdout(output):
            code = cli.main(["publish", "--config", str(config)])
        self.assertEqual(0, code)
        self.assertFalse(observed["publish"])
        self.assertEqual("dry-run", json.loads(output.getvalue())["publication"]["status"])

    def test_schedule_prints_but_does_not_install(self):
        config = self.config_file()
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(["schedule", "--config", str(config)])
        self.assertEqual(0, code)
        self.assertIn("agent_feedback.cli run", output.getvalue())
        self.assertNotIn("--publish", output.getvalue())

    def test_invalid_config_has_nonzero_exit(self):
        config = self.config_file("[]")
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            code = cli.main(["collect", "--config", str(config)])
        self.assertEqual(2, code)
        self.assertIn("configuration root", error.getvalue())


if __name__ == "__main__":
    unittest.main()
