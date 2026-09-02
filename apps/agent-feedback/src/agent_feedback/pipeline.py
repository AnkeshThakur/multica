"""Built-in, read-only pipeline hooks for host-scheduled collection."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from typing import Any, Mapping

from .collector import Collector
from .config import FeedbackConfig, default_state_root
from .multica import MulticaClient
from .state import StateStore


def _state_root(config: Mapping[str, Any]) -> Path:
    configured = config.get("state_root")
    if configured:
        return Path(str(configured))
    workspace_id = str(config.get("workspace_id") or "")
    server_url = str(config.get("server_url") or "default-server")
    fingerprint = sha256(server_url.encode("utf-8")).hexdigest()[:16]
    return default_state_root(fingerprint, workspace_id)


def collect(config: Mapping[str, Any]) -> dict[str, int]:
    """Collect bounded, redacted task metadata using only read-only CLI commands."""
    workspace_id = str(config.get("workspace_id") or "")
    feedback = FeedbackConfig(
        workspace_id=workspace_id,
        state_root=_state_root(config),
        max_tasks_per_agent=int(config.get("max_tasks_per_agent", 20)),
        server_url=str(config["server_url"]) if config.get("server_url") else None,
        profile=str(config["profile"]) if config.get("profile") else None,
    )
    state = StateStore(feedback.validated_state_root())
    client = MulticaClient(
        feedback.workspace_id,
        server_url=feedback.server_url,
        profile=feedback.profile,
    )
    stats = Collector(client, state, max_tasks_per_agent=feedback.max_tasks_per_agent).collect()
    return {
        "agents_seen": stats.agents_seen,
        "snapshots_added": stats.snapshots_added,
        "tasks_sampled": stats.tasks_sampled,
        "tasks_recorded": stats.tasks_recorded,
    }
