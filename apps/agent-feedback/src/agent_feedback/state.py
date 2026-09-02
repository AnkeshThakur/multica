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

    def record_task(self, agent_id: str, task_id: str, task: Any, snapshot_hash: str) -> tuple[bool, str]:
        """Record a changed task once and return ``(new_or_changed, evidence_hash)``."""
        task_hash = sha256_json(task)
        with self._connect() as connection:
            prior = connection.execute(
                "SELECT task_hash, evidence_hash FROM observed_tasks WHERE agent_id = ? AND task_id = ?", (agent_id, task_id)
            ).fetchone()
            if prior and prior["task_hash"] == task_hash:
                return False, str(prior["evidence_hash"])
        evidence_hash, _ = self.write_artifact(
            "evidence",
            {
                "agent_id": agent_id,
                "task_id": task_id,
                "task_hash": task_hash,
                "snapshot_hash": snapshot_hash,
                "task": redact(task, drop_content=True),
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
