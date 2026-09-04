"""Private SQLite state and immutable JSON evidence artifacts."""

from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Iterator

from .config import validate_state_root

try:  # Unix is the supported control-plane deployment target.
    import fcntl
except ImportError:  # pragma: no cover - Windows has no fcntl
    fcntl = None  # type: ignore[assignment]


class StateError(RuntimeError):
    pass


class AlreadyRunning(StateError):
    pass


_SCHEMA_VERSION = 1
_ARTIFACT_KINDS = frozenset({"snapshots", "evidence", "evals", "proposals"})
_SECRET_KEY = re.compile(r"(?:api[_-]?key|authorization|credential|password|secret|token)", re.I)
_CONTENT_KEY = re.compile(r"(?:content|conversation|input|log|message|output|prompt|reasoning|transcript)", re.I)
_BEARER = re.compile(r"\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+", re.I)
# Analyzer labels are identifiers, not free-form text. In particular, allowing
# whitespace here would make an arbitrary error/status string persistable.
_SAFE_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,79}")
_ISO_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})")
_ANALYZER_AGENT_FIELDS = {
    "name": ("name", "display_name", "displayName"),
    "provider": ("provider", "runtime_provider", "runtimeProvider"),
    "runtime": ("runtime", "runtime_type", "runtimeType"),
    "model": ("model", "model_id", "modelId"),
    "agent_type": ("agent_type", "agentType", "type"),
}
_ANALYZER_TASK_LABEL_FIELDS = {
    "status": ("status",),
    "failure_reason": ("failure_reason", "failureReason"),
    "kind": ("kind", "task_type", "taskType", "type"),
    "priority": ("priority",),
}
_ANALYZER_TIMESTAMP_FIELDS = {
    "created_at": ("created_at", "createdAt"),
    "dispatched_at": ("dispatched_at", "dispatchedAt"),
    "started_at": ("started_at", "startedAt"),
    "completed_at": ("completed_at", "completedAt"),
    "updated_at": ("updated_at", "updatedAt"),
}


def canonical_json(value: Any) -> bytes:
    """Stable JSON used for content hashes and exact idempotence."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def redact(value: Any, *, drop_content: bool = False) -> Any:
    """Recursively remove secrets; optionally omit transcript-like fields.

    Collection never preserves full task transcripts by default. The retained
    data is deliberately limited to metadata suitable for aggregate signals.
    """
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _SECRET_KEY.search(key_text):
                result[key_text] = "[REDACTED]"
            elif drop_content and _CONTENT_KEY.search(key_text):
                result[key_text] = "[OMITTED]"
            else:
                result[key_text] = redact(item, drop_content=drop_content)
        return result
    if isinstance(value, list):
        return [redact(item, drop_content=drop_content) for item in value]
    if isinstance(value, str):
        return _BEARER.sub("[REDACTED]", value)
    return value


def analyzer_agent_context(configuration: Any) -> dict[str, str]:
    """Return the small, non-secret agent identity needed to group outcomes.

    The full redacted configuration remains in its immutable snapshot.  This
    projection intentionally avoids passing arbitrary configuration text (such
    as instructions, MCP settings, or provider options) to a future analyzer.
    """
    if not isinstance(configuration, dict):
        return {}
    result: dict[str, str] = {}
    for output_key, input_keys in _ANALYZER_AGENT_FIELDS.items():
        value = _first(configuration, input_keys)
        safe_value = _safe_label(value)
        if safe_value is not None:
            result[output_key] = safe_value
    updated_at = _safe_timestamp(_first(configuration, ("updated_at", "updatedAt")))
    if updated_at is not None:
        # This is the configuration revision time reported by AgentFarm, not
        # the later time at which the feedback collector happened to observe it.
        result["configuration_updated_at"] = updated_at
    return result


def analyzer_task_evidence(task: Any, *, agent_context: dict[str, str] | None = None) -> dict[str, Any]:
    """Project a task into the bounded, redacted contract used for analysis.

    Historical task text is deliberately not an analyzer input.  It is both
    privacy-sensitive and unsuitable as a self-authored eval suite.  The
    analyzer receives reproducible lifecycle signals; fixed, reviewed eval
    cases are supplied separately before a proposal can be qualified.
    """
    if not isinstance(task, dict):
        return {"schema_version": 1, "outcome": "unknown", "signals": {}}

    labels = {
        output_key: safe_value
        for output_key, input_keys in _ANALYZER_TASK_LABEL_FIELDS.items()
        if (safe_value := _safe_label(_first(task, input_keys))) is not None
    }
    timestamps = {
        output_key: timestamp
        for output_key, input_keys in _ANALYZER_TIMESTAMP_FIELDS.items()
        if (timestamp := _safe_timestamp(_first(task, input_keys))) is not None
    }
    attempts = _safe_integer(_first(task, ("attempt", "attempts", "retry_count", "retryCount")))
    max_attempts = _safe_integer(_first(task, ("max_attempts", "maxAttempts")))
    signals: dict[str, Any] = {
        "trigger_summary_present": _present(task, ("trigger_summary", "triggerSummary")),
        "result_present": _present(task, ("result",)),
        "error_present": _present(task, ("error", "error_message", "errorMessage")),
    }
    if attempts is not None:
        signals["attempt"] = attempts
    if max_attempts is not None:
        signals["max_attempts"] = max_attempts
    duration_seconds = _duration_seconds(timestamps.get("started_at"), timestamps.get("completed_at"))
    if duration_seconds is not None:
        signals["run_duration_seconds"] = duration_seconds

    status = labels.get("status", "")
    failure_reason = labels.get("failure_reason")
    if failure_reason or status.lower() in {"failed", "failure", "cancelled", "canceled", "timed_out", "timeout"}:
        outcome = "failure"
    elif status.lower() in {"completed", "complete", "done", "succeeded", "success"}:
        outcome = "success"
    elif status:
        outcome = "incomplete"
    else:
        outcome = "unknown"
    configuration_updated_at = (agent_context or {}).get("configuration_updated_at")
    started_at = timestamps.get("started_at")
    # A configuration fetched after a task is not evidence it governed that
    # task.  Only retain a causal eligibility marker when the API's current
    # configuration revision predates the task start; otherwise an analyzer
    # must treat this record as hypothesis-only evidence.
    attribution = (
        "verified_current_revision"
        if configuration_updated_at is not None and started_at is not None and configuration_updated_at <= started_at
        else "unknown_revision"
    )
    return {
        "schema_version": 1,
        "agent": dict(agent_context or {}),
        "instruction_attribution": attribution,
        "outcome": outcome,
        "labels": labels,
        "timestamps": timestamps,
        "signals": signals,
    }


def _first(record: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in record:
            return record[key]
    return None


def _safe_label(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if _SAFE_LABEL.fullmatch(text) else None


def _safe_timestamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if _ISO_TIMESTAMP.fullmatch(text) else None


def _safe_integer(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if 0 <= result <= 1_000_000 else None


def _present(record: dict[str, Any], keys: tuple[str, ...]) -> bool:
    value = _first(record, keys)
    return value is not None and value != "" and value != [] and value != {}


def _duration_seconds(started_at: str | None, completed_at: str | None) -> int | None:
    if not started_at or not completed_at:
        return None
    try:
        start = dt.datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        end = dt.datetime.fromisoformat(completed_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    seconds = int((end - start).total_seconds())
    return seconds if 0 <= seconds <= 31_536_000 else None


class StateStore:
    """Owns state for precisely one feedback workspace.

    Callers hold ``writer_lock`` around a collection/evaluation publication
    cycle. SQLite remains WAL-backed for short independent read connections.
    """

    def __init__(self, root: str | Path):
        self.root = validate_state_root(root)
        self.db_path = self.root / "state.sqlite"
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            row = connection.execute("SELECT MAX(version) AS version FROM schema_migrations").fetchone()
            current = row["version"] if row and row["version"] is not None else 0
            if current > _SCHEMA_VERSION:
                raise StateError("state database is newer than this application")
            if current < 1:
                connection.executescript(
                    """
                    CREATE TABLE collection_cursors (
                        scope TEXT PRIMARY KEY,
                        cursor TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE agent_snapshots (
                        agent_id TEXT NOT NULL,
                        snapshot_hash TEXT NOT NULL,
                        artifact_hash TEXT NOT NULL,
                        captured_at TEXT NOT NULL,
                        PRIMARY KEY (agent_id, snapshot_hash)
                    );
                    CREATE TABLE observed_tasks (
                        agent_id TEXT NOT NULL,
                        task_id TEXT NOT NULL,
                        task_hash TEXT NOT NULL,
                        snapshot_hash TEXT NOT NULL,
                        evidence_hash TEXT NOT NULL,
                        first_seen_at TEXT NOT NULL,
                        observed_at TEXT NOT NULL,
                        PRIMARY KEY (agent_id, task_id)
                    );
                    CREATE TABLE evidence_artifacts (
                        artifact_hash TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        relative_path TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL
                    );
                    """
                )
                connection.execute("INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)", (1, utc_now()))

    @contextlib.contextmanager
    def writer_lock(self) -> Iterator[None]:
        """Take a non-blocking advisory process lock for the full write cycle."""
        if fcntl is None:  # pragma: no cover
            raise StateError("advisory flock is unavailable on this platform")
        lock_path = self.root / ".writer.lock"
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise AlreadyRunning("another feedback cycle holds the state lock") from exc
            yield
        finally:
            try:
                if fcntl is not None:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
            finally:
                os.close(descriptor)

    def hold(self) -> contextlib.AbstractContextManager[None]:
        """Compatibility name for the scheduler's deliberately tiny lock protocol."""
        return self.writer_lock()

    def get_cursor(self, scope: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute("SELECT cursor FROM collection_cursors WHERE scope = ?", (scope,)).fetchone()
        return str(row["cursor"]) if row else None

    def set_cursor(self, scope: str, cursor: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO collection_cursors(scope, cursor, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(scope) DO UPDATE SET cursor=excluded.cursor, updated_at=excluded.updated_at""",
                (scope, cursor, utc_now()),
            )

    def write_artifact(self, kind: str, payload: Any) -> tuple[str, Path]:
        """Atomically publish a content-addressed, private JSON artifact."""
        if kind not in _ARTIFACT_KINDS:
            raise ValueError(f"unknown artifact kind: {kind}")
        encoded = canonical_json(payload) + b"\n"
        digest = hashlib.sha256(encoded).hexdigest()
        directory = self.root / kind
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        destination = directory / f"{digest}.json"
        if destination.exists():
            if destination.read_bytes() != encoded:
                raise StateError(f"artifact hash collision at {destination}")
        else:
            fd, temporary_name = tempfile.mkstemp(prefix=f".{digest}.", suffix=".tmp", dir=directory)
            temporary = Path(temporary_name)
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as file:
                    file.write(encoded)
                    file.flush()
                    os.fsync(file.fileno())
                # destination is digest-addressed, so a replacement can only be
                # the byte-identical value above. os.replace makes publication atomic.
                os.replace(temporary, destination)
            finally:
                if temporary.exists():
                    temporary.unlink()
        relative = str(destination.relative_to(self.root))
        with self._connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO evidence_artifacts(artifact_hash, kind, relative_path, created_at) VALUES (?, ?, ?, ?)",
                (digest, kind, relative, utc_now()),
            )
        return digest, destination

    def record_snapshot(self, agent_id: str, configuration: Any) -> tuple[str, bool]:
        snapshot_hash = sha256_json(configuration)
        with self._connect() as connection:
            prior = connection.execute(
                "SELECT snapshot_hash FROM agent_snapshots WHERE agent_id = ? AND snapshot_hash = ?",
                (agent_id, snapshot_hash),
            ).fetchone()
        if prior:
            return snapshot_hash, False
        artifact_hash, _ = self.write_artifact(
            "snapshots",
            {"agent_id": agent_id, "configuration": redact(configuration)},
        )
        with self._connect() as connection:
            before = connection.total_changes
            connection.execute(
                "INSERT OR IGNORE INTO agent_snapshots(agent_id, snapshot_hash, artifact_hash, captured_at) VALUES (?, ?, ?, ?)",
                (agent_id, snapshot_hash, artifact_hash, utc_now()),
            )
            inserted = connection.total_changes > before
        return snapshot_hash, inserted

    def record_task(
        self,
        agent_id: str,
        task_id: str,
        task: Any,
        snapshot_hash: str,
        *,
        agent_context: dict[str, str] | None = None,
        workspace_id: str | None = None,
    ) -> tuple[bool, str]:
        """Record a changed task once and return ``(new_or_changed, evidence_hash)``."""
        task_hash = sha256_json(task)
        with self._connect() as connection:
            prior = connection.execute(
                "SELECT task_hash, evidence_hash FROM observed_tasks WHERE agent_id = ? AND task_id = ?", (agent_id, task_id)
            ).fetchone()
            if prior and prior["task_hash"] == task_hash:
                return False, str(prior["evidence_hash"])
        workspace = _safe_label(workspace_id)
        evidence_hash, _ = self.write_artifact(
            "evidence",
            {
                "collected_at": utc_now(),
                "source": "multica.agent.tasks",
                "redaction_version": 2,
                "workspace_id": workspace,
                "agent_id": agent_id,
                "task_id": task_id,
                "task_hash": task_hash,
                "snapshot_hash": snapshot_hash,
                # Never persist the unbounded task payload here.  Its text can
                # contain issue/customer data and cannot legitimately become a
                # self-authored evaluation corpus.  The projection is enough to
                # detect recurring outcome regressions and select a reviewed
                # external eval suite later.
                "analysis": analyzer_task_evidence(task, agent_context=agent_context),
            },
        )
        now = utc_now()
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO observed_tasks(agent_id, task_id, task_hash, snapshot_hash, evidence_hash, first_seen_at, observed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(agent_id, task_id) DO UPDATE SET
                     task_hash=excluded.task_hash, snapshot_hash=excluded.snapshot_hash,
                     evidence_hash=excluded.evidence_hash, observed_at=excluded.observed_at""",
                (agent_id, task_id, task_hash, snapshot_hash, evidence_hash, now, now),
            )
        return True, evidence_hash
