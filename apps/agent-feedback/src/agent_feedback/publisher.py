"""Human-review-only publication of feedback proposals.

This module deliberately speaks to AgentFarm through the ``multica`` command
line interface.  It never writes an agent configuration; the only mutation it
can make is creating an issue after an explicit caller opt-in.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
import subprocess
from typing import Any, Mapping, Protocol, Sequence


FINGERPRINT_MARKER = "agent-feedback-fingerprint"


def _canonical_json(value: object) -> str:
    """Encode JSON deterministically, including nested mapping key order."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def evidence_fingerprint(proposal: Mapping[str, Any]) -> str:
    """Return a stable content identity for the evidence and proposed change.

    Timestamp-like operational metadata is purposefully not part of this
    identity.  Callers should put immutable evidence ids/hashes in ``evidence``
    and the instruction revision in ``baseline_revision``.
    """
    agent = proposal.get("agent", {})
    if not isinstance(agent, Mapping):
        agent = {"id": str(agent)}
    material = {
        "workspace": proposal.get("workspace", ""),
        "agent": {"id": agent.get("id", ""), "name": agent.get("name", "")},
        "baseline_revision": proposal.get("baseline_revision", ""),
        "evidence": proposal.get("evidence", []),
        "proposed_instruction_diff": proposal.get("proposed_instruction_diff", ""),
    }
    return sha256(_canonical_json(material).encode("utf-8")).hexdigest()


def _as_text(value: object, default: str = "Not supplied") -> str:
    if value is None or value == "":
        return default
    if isinstance(value, str):
        return value
    return _canonical_json(value)


def build_issue_title(proposal: Mapping[str, Any], fingerprint: str | None = None) -> str:
    fingerprint = fingerprint or evidence_fingerprint(proposal)
    agent = proposal.get("agent", {})
    name = agent.get("name") if isinstance(agent, Mapping) else agent
    return "[agent-feedback:%s] Review instruction improvement for %s" % (
        fingerprint[:12],
        name or "agent",
    )


def build_issue_body(proposal: Mapping[str, Any], fingerprint: str | None = None) -> str:
    """Format a review packet.  Its safety language is intentional and fixed."""
    fingerprint = fingerprint or evidence_fingerprint(proposal)
    agent = proposal.get("agent", {})
    agent_name = agent.get("name", "Unknown") if isinstance(agent, Mapping) else str(agent)
    agent_id = agent.get("id", "Not supplied") if isinstance(agent, Mapping) else "Not supplied"
    evidence = _as_text(proposal.get("evidence"), "No evidence supplied")
    confidence = _as_text(proposal.get("evaluation") or proposal.get("confidence"))
    proposed_diff = _as_text(proposal.get("proposed_instruction_diff"))
    rationale = _as_text(proposal.get("rationale"))
    return f"""# Agent instruction improvement review

<!-- {FINGERPRINT_MARKER}: {fingerprint} -->

This issue is a human-review request generated from external evaluation evidence.
It does **not** automatically update agent instructions or production settings.

## Target

- Agent: `{agent_name}` (`{agent_id}`)
- Workspace: `{proposal.get('workspace', 'Not supplied')}`
- Baseline instruction revision: `{proposal.get('baseline_revision', 'Not supplied')}`

## Evidence

```json
{evidence}
```

## Eval confidence

```json
{confidence}
```

## Proposed instruction diff

```diff
{proposed_diff}
```

## Rationale

{rationale}

## Required human decision

Review the evidence, rerun or inspect the eval as needed, and explicitly approve
any separate instruction change.  Closing this issue does not modify an agent.
"""


class IssueService(Protocol):
    def search(self, fingerprint: str) -> Sequence[Mapping[str, Any]]: ...

    def create(self, title: str, body: str) -> Mapping[str, Any]: ...


class IssuePublicationError(RuntimeError):
    """A create failed and a deduplicating reconciliation found no issue."""


class MulticaIssueService:
    """Minimal ``multica`` adapter, kept injectable for tests and other hosts."""

    def __init__(
        self,
        workspace_id: str,
        project_id: str | None = None,
        *,
        binary: str = "multica",
        runner: Any = subprocess.run,
    ) -> None:
        self.workspace_id = workspace_id
        self.project_id = project_id
        self.binary = binary
        self.runner = runner

    def _run(self, arguments: list[str]) -> Any:
        return self.runner(
            [self.binary, *arguments], text=True, capture_output=True, check=True
        )

    @staticmethod
    def _decode(output: str) -> list[Mapping[str, Any]]:
        if not output.strip():
            return []
        try:
            decoded = json.loads(output)
        except json.JSONDecodeError:
            return []
        if isinstance(decoded, list):
            return [item for item in decoded if isinstance(item, Mapping)]
        if isinstance(decoded, Mapping):
            for key in ("issues", "data", "results"):
                items = decoded.get(key)
                if isinstance(items, list):
                    return [item for item in items if isinstance(item, Mapping)]
            return [decoded]
        return []

    def search(self, fingerprint: str) -> Sequence[Mapping[str, Any]]:
        # Search the complete marker, rather than a human title, to eliminate
        # accidental collisions.  Deliberately do not use --allow-duplicate.
        result = self._run(
            [
                "--workspace-id",
                self.workspace_id,
                "issue",
                "search",
                f"{FINGERPRINT_MARKER}: {fingerprint}",
                "--output",
                "json",
                "--limit",
                "50",
            ]
        )
        return self._decode(result.stdout)

    def create(self, title: str, body: str) -> Mapping[str, Any]:
        arguments = [
            "--workspace-id", self.workspace_id, "issue", "create",
            "--title", title, "--description", body, "--output", "json",
        ]
        if self.project_id:
            arguments.extend(["--project", self.project_id])
        result = self._run(arguments)
        decoded = self._decode(result.stdout)
        return decoded[0] if decoded else {"title": title}


@dataclass(frozen=True)
class PublicationResult:
    status: str
    fingerprint: str
    issue: Mapping[str, Any] | None
    title: str


class FeedbackPublisher:
    """Deduplicates review issues and requires an explicit publication opt-in."""

    def __init__(self, service: IssueService) -> None:
        self.service = service

    def publish(self, proposal: Mapping[str, Any], *, publish: bool = False) -> PublicationResult:
        fingerprint = evidence_fingerprint(proposal)
        title = build_issue_title(proposal, fingerprint)
        if not publish:
            return PublicationResult("dry-run", fingerprint, None, title)

        existing = self.service.search(fingerprint)
        if existing:
            return PublicationResult("existing", fingerprint, existing[0], title)

        body = build_issue_body(proposal, fingerprint)
        try:
            created = self.service.create(title, body)
        except Exception as error:
            # A timeout or transport failure can happen after the server has
            # accepted the create.  Search again before reporting failure.
            existing = self.service.search(fingerprint)
            if existing:
                return PublicationResult("reconciled", fingerprint, existing[0], title)
            raise IssuePublicationError(
                "issue creation failed and reconciliation found no matching issue"
            ) from error
        return PublicationResult("created", fingerprint, created, title)
