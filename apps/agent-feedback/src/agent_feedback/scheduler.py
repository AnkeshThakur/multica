"""One-shot, host-scheduler-friendly orchestration for the feedback loop."""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Any, Callable, ContextManager, Mapping, Protocol

from .publisher import FeedbackPublisher, MulticaIssueService, PublicationResult


class RunLock(Protocol):
    """The intentionally small interface supplied by a state implementation."""

    def hold(self) -> ContextManager[None]: ...


class PipelineError(RuntimeError):
    pass


@dataclass(frozen=True)
class RunResult:
    stages: tuple[str, ...]
    stage_results: Mapping[str, Any] = field(default_factory=dict)
    publication: PublicationResult | None = None


def _load_symbol(reference: str) -> Callable[..., Any]:
    module_name, separator, attribute = reference.partition(":")
    if not separator or not module_name or not attribute:
        raise PipelineError("configured callable must be in 'module:callable' form")
    try:
        symbol = getattr(import_module(module_name), attribute)
    except (ImportError, AttributeError) as error:
        raise PipelineError(f"cannot load configured callable {reference!r}") from error
    if not callable(symbol):
        raise PipelineError(f"configured symbol {reference!r} is not callable")
    return symbol


def resolve_run_lock(config: Mapping[str, Any], supplied: RunLock | None = None) -> ContextManager[None]:
    """Resolve an optional lock without coupling orchestration to a state module.

    A future SQLite state package can pass a ``RunLock`` directly or configure a
    factory in ``lock_factory``.  Until then the command remains functional for
    stateless dry runs.
    """
    if supplied is not None:
        return supplied.hold()
    reference = config.get("lock_factory")
    if reference:
        lock = _load_symbol(str(reference))(config)
        if not hasattr(lock, "hold"):
            raise PipelineError("configured lock factory did not return a RunLock")
        return lock.hold()
    return nullcontext()


def _invoke_stage(config: Mapping[str, Any], stage: str) -> Any:
    pipeline = config.get("pipeline", {})
    if not isinstance(pipeline, Mapping):
        raise PipelineError("'pipeline' configuration must be an object")
    reference = pipeline.get(stage)
    if not reference:
        return None
    return _load_symbol(str(reference))(config)


def _read_proposal(config: Mapping[str, Any], proposal_path: str | Path | None) -> Mapping[str, Any] | None:
    if proposal_path is None:
        proposal = config.get("proposal")
        if proposal is None:
            return None
        if not isinstance(proposal, Mapping):
            raise PipelineError("'proposal' configuration must be an object")
        return proposal
    import json

    try:
        proposal = json.loads(Path(proposal_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise PipelineError(f"cannot read proposal {proposal_path}") from error
    if not isinstance(proposal, Mapping):
        raise PipelineError("proposal JSON must be an object")
    return proposal


def _publisher_for(config: Mapping[str, Any]) -> FeedbackPublisher:
    publisher_config = config.get("publisher", {})
    if not isinstance(publisher_config, Mapping):
        raise PipelineError("'publisher' configuration must be an object")
    workspace_id = str(publisher_config.get("workspace_id") or config.get("workspace_id") or "")
    project_id = publisher_config.get("project_id") or config.get("project_id")
    if not workspace_id:
        raise PipelineError("publisher needs workspace_id")
    return FeedbackPublisher(
        MulticaIssueService(
            workspace_id,
            str(project_id) if project_id else None,
            binary=str(publisher_config.get("binary", "multica")),
        )
    )


def run_once(
    config: Mapping[str, Any],
    command: str = "run",
    *,
    publish: bool = False,
    proposal_path: str | Path | None = None,
    lock: RunLock | None = None,
    publisher: FeedbackPublisher | None = None,
) -> RunResult:
    """Run selected stages once; suitable for cron/systemd/Kubernetes jobs.

    ``collect`` and ``analyze`` are plug-in hooks configured by import path.
    Publication consumes a proposed review packet from a JSON file or config and
    remains dry-run unless the caller passes ``publish=True``.
    """
    valid = {"collect", "analyze", "publish", "run"}
    if command not in valid:
        raise PipelineError(f"unknown command {command!r}")
    stages = ("collect", "analyze", "publish") if command == "run" else (command,)
    completed: list[str] = []
    stage_results: dict[str, Any] = {}
    publication: PublicationResult | None = None
    with resolve_run_lock(config, lock):
        for stage in stages:
            if stage in {"collect", "analyze"}:
                stage_results[stage] = _invoke_stage(config, stage)
                completed.append(stage)
                continue
            proposal = _read_proposal(config, proposal_path)
            if proposal is None:
                # A configured publisher hook can persist/select a proposal once
                # collector/eval modules are connected.  It must return a mapping.
                proposal = _invoke_stage(config, "publish")
            if proposal is None:
                raise PipelineError("publish needs a proposal file, config proposal, or pipeline.publish hook")
            if not isinstance(proposal, Mapping):
                raise PipelineError("pipeline.publish must return a proposal object")
            publication = (publisher or _publisher_for(config)).publish(proposal, publish=publish)
            stage_results["publish"] = {"status": publication.status, "fingerprint": publication.fingerprint}
            completed.append("publish")
    return RunResult(tuple(completed), stage_results, publication)


def cron_entry(
    config_path: str | Path,
    *,
    python: str = "python3",
    minute: str = "17",
    publish: bool = False,
) -> str:
    """Return (but never install) a conservative daily crontab entry."""
    flag = " --publish" if publish else ""
    return f"{minute} 3 * * * {python} -m agent_feedback.cli run --config {config_path}{flag}"
