"""Small, testable read-only adapter around the installed ``multica`` CLI."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import Any, Callable, Sequence


class MulticaError(RuntimeError):
    pass


class WorkspaceResolutionError(MulticaError):
    """The feedback credential cannot be safely mapped to one workspace."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str = ""


Runner = Callable[[Sequence[str], dict[str, str], int], CommandResult]


def subprocess_runner(command: Sequence[str], environment: dict[str, str], timeout_seconds: int) -> CommandResult:
    completed = subprocess.run(
        list(command), capture_output=True, text=True, env=environment, check=False, timeout=timeout_seconds
    )
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


class MulticaClient:
    """Read-only command subset used by the collector.

    No mutating CLI verb is exposed here, making accidental production writes
    impossible through this adapter.
    """

    def __init__(
        self,
        workspace_id: str | None = None,
        *,
        executable: str = "multica",
        server_url: str | None = None,
        profile: str | None = None,
        workspace_slug: str | None = None,
        timeout_seconds: int = 30,
        runner: Runner = subprocess_runner,
    ) -> None:
        self.workspace_id = workspace_id.strip() if workspace_id else None
        self.executable = executable
        self.server_url = server_url
        self.profile = profile
        environment_slug = os.environ.get("WORKSPACE_SLUG", "").strip()
        self.workspace_slug = workspace_slug.strip() if workspace_slug else environment_slug or None
        self.timeout_seconds = timeout_seconds
        self.runner = runner

    def list_agents(self) -> list[dict[str, Any]]:
        payload = self._json("agent", "list")
        return _records(payload, "agents")

    def resolve_workspace_id(self) -> str:
        """Return an explicit workspace or discover the token's sole workspace.

        Discovery is intentionally strict: a feedback token granted no workspace
        or more than one workspace cannot establish an unambiguous state and
        collection scope, so the caller must stop before collecting any data.
        """
        if self.workspace_id:
            return self.workspace_id
        payload = self._json("workspace", "list", workspace_scoped=False)
        workspaces = _records(payload, "workspaces")
        if self.workspace_slug:
            matches = [
                record
                for record in workspaces
                if isinstance(record.get("slug"), str) and record["slug"].strip() == self.workspace_slug
            ]
            if len(matches) != 1 or not isinstance(matches[0].get("id"), str) or not matches[0]["id"].strip():
                raise WorkspaceResolutionError(
                    "workspace discovery requires exactly one workspace matching "
                    f"runner slug {self.workspace_slug!r}; found {len(matches)}"
                )
            self.workspace_id = matches[0]["id"].strip()
            return self.workspace_id

        workspace_ids = [record["id"].strip() for record in workspaces if isinstance(record.get("id"), str) and record["id"].strip()]
        if len(workspace_ids) != 1:
            raise WorkspaceResolutionError(
                "workspace discovery requires exactly one accessible workspace "
                f"for the feedback token; found {len(workspace_ids)}"
            )
        self.workspace_id = workspace_ids[0]
        return self.workspace_id

    def get_agent(self, agent_id: str) -> dict[str, Any]:
        payload = self._json("agent", "get", agent_id)
        if not isinstance(payload, dict):
            raise MulticaError("agent get returned a non-object JSON value")
        return payload.get("agent", payload) if isinstance(payload.get("agent", payload), dict) else payload

    def list_tasks(self, agent_id: str) -> list[dict[str, Any]]:
        payload = self._json("agent", "tasks", agent_id)
        return _records(payload, "tasks")

    def _json(self, *arguments: str, workspace_scoped: bool = True) -> Any:
        command = [self.executable, *arguments, "--output", "json"]
        if workspace_scoped:
            if not self.workspace_id:
                raise WorkspaceResolutionError("workspace must be resolved before issuing a workspace-scoped command")
            command.extend(["--workspace-id", self.workspace_id])
        if self.server_url:
            command.extend(["--server-url", self.server_url])
        if self.profile:
            command.extend(["--profile", self.profile])
        environment = dict(os.environ)
        result = self.runner(command, environment, self.timeout_seconds)
        if result.returncode != 0:
            raise MulticaError(f"multica {' '.join(arguments)} failed ({result.returncode}): {result.stderr.strip()}")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise MulticaError(f"multica {' '.join(arguments)} returned invalid JSON") from exc


def _records(payload: Any, named_key: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        records = payload
    elif isinstance(payload, dict):
        records = payload.get(named_key, payload.get("items", payload.get("data", [])))
    else:
        raise MulticaError("multica list returned a non-list JSON value")
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise MulticaError("multica list JSON has an unsupported shape")
    return records
