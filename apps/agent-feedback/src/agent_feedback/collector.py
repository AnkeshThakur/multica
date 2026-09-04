"""Bounded, read-only collection of AgentFarm task metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .multica import MulticaClient
from .state import StateStore, analyzer_agent_context


@dataclass(frozen=True)
class CollectionStats:
    agents_seen: int = 0
    snapshots_added: int = 0
    tasks_sampled: int = 0
    tasks_recorded: int = 0


class Collector:
    """Collect recent, bounded task metadata without mutating AgentFarm."""

    def __init__(self, client: MulticaClient, state: StateStore, *, max_tasks_per_agent: int = 20) -> None:
        if max_tasks_per_agent < 1:
            raise ValueError("max_tasks_per_agent must be at least 1")
        self.client = client
        self.state = state
        self.max_tasks_per_agent = max_tasks_per_agent

    def collect(self) -> CollectionStats:
        agents_seen = snapshots_added = tasks_sampled = tasks_recorded = 0
        # One writer protects the cursor/artifact/SQLite cycle even when a timer
        # fires again before a slow CLI request has returned.
        with self.state.writer_lock():
            for agent in self.client.list_agents():
                if _is_archived(agent):
                    continue
                agent_id = _identifier(agent, "agent")
                configuration = self.client.get_agent(agent_id)
                snapshot_hash, added = self.state.record_snapshot(agent_id, configuration)
                agent_context = analyzer_agent_context(configuration)
                agents_seen += 1
                snapshots_added += int(added)

                tasks = sorted(self.client.list_tasks(agent_id), key=_task_sort_key, reverse=True)
                sample = tasks[: self.max_tasks_per_agent]
                tasks_sampled += len(sample)
                newest_marker: str | None = None
                for task in sample:
                    task_id = _identifier(task, "task")
                    recorded, _ = self.state.record_task(
                        agent_id,
                        task_id,
                        task,
                        snapshot_hash,
                        agent_context=agent_context,
                        workspace_id=self.client.workspace_id,
                    )
                    tasks_recorded += int(recorded)
                    marker = _task_marker(task)
                    if marker and (newest_marker is None or marker > newest_marker):
                        newest_marker = marker
                if newest_marker:
                    # Cursor is an auditable high-water mark. Dedupe is based on
                    # task id + content hash because task listings need not offer
                    # pagination or a stable server cursor.
                    scope = f"agent-tasks:{self.client.workspace_id}:{agent_id}"
                    previous = self.state.get_cursor(scope)
                    if previous is None or newest_marker > previous:
                        self.state.set_cursor(scope, newest_marker)
        return CollectionStats(agents_seen, snapshots_added, tasks_sampled, tasks_recorded)


def _identifier(record: dict[str, Any], kind: str) -> str:
    for key in ("id", "uuid", f"{kind}_id", f"{kind}Id"):
        value = record.get(key)
        if value is not None and str(value):
            return str(value)
    raise ValueError(f"{kind} record has no id")


def _is_archived(agent: dict[str, Any]) -> bool:
    return bool(agent.get("archived") or agent.get("isArchived") or agent.get("archived_at") or agent.get("archivedAt"))


def _task_marker(task: dict[str, Any]) -> str | None:
    for key in ("updated_at", "updatedAt", "completed_at", "completedAt", "created_at", "createdAt"):
        value = task.get(key)
        if value is not None:
            return str(value)
    return None


def _task_sort_key(task: dict[str, Any]) -> tuple[str, str]:
    return (_task_marker(task) or "", _identifier(task, "task"))
