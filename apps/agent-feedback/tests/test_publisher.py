import subprocess
import unittest

from agent_feedback.publisher import (
    FINGERPRINT_MARKER,
    FeedbackPublisher,
    IssuePublicationError,
    MulticaIssueService,
    build_issue_body,
    evidence_fingerprint,
)


PROPOSAL = {
    "workspace": "ankesh-thakur",
    "agent": {"id": "agent-7", "name": "Codex"},
    "baseline_revision": "instructions-sha",
    "evidence": [{"run": "abc", "score": 0.4}],
    "evaluation": {"paired_ci": [0.11, 0.31], "n": 20},
    "proposed_instruction_diff": "- vague\n+ use acceptance criteria",
}


class FakeService:
    def __init__(self, existing=(), create_error=None):
        self.existing = list(existing)
        self.create_error = create_error
        self.searches = 0
        self.created = []

    def search(self, fingerprint):
        self.searches += 1
        return self.existing

    def create(self, title, body):
        self.created.append((title, body))
        if self.create_error:
            if self.searches == 1:
                self.existing = [{"key": "AIPLAT-88"}]
            raise self.create_error
        return {"key": "AIPLAT-77"}


class PublisherTests(unittest.TestCase):
    def test_fingerprint_is_canonical_and_body_is_review_only(self):
        swapped = dict(PROPOSAL, evidence=[{"score": 0.4, "run": "abc"}])
        self.assertEqual(evidence_fingerprint(PROPOSAL), evidence_fingerprint(swapped))
        body = build_issue_body(PROPOSAL)
        self.assertIn(FINGERPRINT_MARKER, body)
        self.assertIn("does **not** automatically update agent instructions", body)
        self.assertIn("Required human decision", body)

    def test_default_is_dry_run_without_search_or_create(self):
        service = FakeService()
        result = FeedbackPublisher(service).publish(PROPOSAL)
        self.assertEqual("dry-run", result.status)
        self.assertEqual([], service.created)
        self.assertEqual(0, service.searches)

    def test_existing_issue_prevents_create(self):
        service = FakeService(existing=[{"key": "AIPLAT-1"}])
        result = FeedbackPublisher(service).publish(PROPOSAL, publish=True)
        self.assertEqual("existing", result.status)
        self.assertEqual("AIPLAT-1", result.issue["key"])
        self.assertEqual([], service.created)

    def test_create_error_reconciles_possible_ambiguous_success(self):
        service = FakeService(create_error=TimeoutError("network timeout"))
        result = FeedbackPublisher(service).publish(PROPOSAL, publish=True)
        self.assertEqual("reconciled", result.status)
        self.assertEqual("AIPLAT-88", result.issue["key"])
        self.assertEqual(2, service.searches)

    def test_unreconciled_create_error_is_reported(self):
        service = FakeService(create_error=RuntimeError("denied"))
        service.search = lambda fingerprint: []
        with self.assertRaises(IssuePublicationError):
            FeedbackPublisher(service).publish(PROPOSAL, publish=True)

    def test_multica_adapter_never_requests_duplicate_bypass(self):
        calls = []

        def runner(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, stdout="[]", stderr="")

        service = MulticaIssueService("workspace-id", "project-id", runner=runner)
        service.search("abc")
        service.create("title", "body")
        flattened = " ".join(" ".join(command) for command in calls)
        self.assertNotIn("--allow-duplicate", flattened)
        self.assertIn("--workspace-id workspace-id", flattened)
        self.assertIn("issue search agent-feedback-fingerprint: abc", flattened)


if __name__ == "__main__":
    unittest.main()
