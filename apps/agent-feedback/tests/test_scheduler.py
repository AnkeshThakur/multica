import sys
import types
import unittest

from agent_feedback.publisher import PublicationResult
from agent_feedback.scheduler import PipelineError, cron_entry, run_once


class FakeLock:
    def __init__(self):
        self.events = []

    def hold(self):
        lock = self

        class Held:
            def __enter__(self):
                lock.events.append("enter")

            def __exit__(self, *args):
                lock.events.append("exit")

        return Held()


class FakePublisher:
    def __init__(self):
        self.calls = []

    def publish(self, proposal, *, publish=False):
        self.calls.append((proposal, publish))
        return PublicationResult("dry-run", "f" * 64, None, "title")


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        module = types.ModuleType("feedback_test_hooks")
        def collect(config):
            self.events.append("collect")
            return "collected"

        def analyze(config):
            self.events.append("analyze")
            return "analyzed"

        module.collect = collect
        module.analyze = analyze
        sys.modules[module.__name__] = module

    def tearDown(self):
        sys.modules.pop("feedback_test_hooks", None)

    def test_run_orders_hooks_and_publishes_inside_lock(self):
        config = {
            "pipeline": {
                "collect": "feedback_test_hooks:collect",
                "analyze": "feedback_test_hooks:analyze",
            },
            "proposal": {"agent": {"id": "a"}, "evidence": []},
        }
        lock = FakeLock()
        publisher = FakePublisher()
        result = run_once(config, "run", lock=lock, publisher=publisher)
        self.assertEqual(("collect", "analyze", "publish"), result.stages)
        self.assertEqual("collected", result.stage_results["collect"])
        self.assertEqual(["collect", "analyze"], self.events)
        self.assertEqual(["enter", "exit"], lock.events)
        self.assertFalse(publisher.calls[0][1])

    def test_publish_requires_a_proposal(self):
        with self.assertRaisesRegex(PipelineError, "publish needs a proposal"):
            run_once({"workspace": "w", "project": "p"}, "publish")

    def test_cron_text_is_dry_run_unless_explicitly_enabled(self):
        dry = cron_entry("/srv/feedback.json")
        live = cron_entry("/srv/feedback.json", publish=True)
        self.assertNotIn("--publish", dry)
        self.assertIn("--publish", live)


if __name__ == "__main__":
    unittest.main()
