"""Configuration and safe local-state-root validation."""

from __future__ import annotations

import os
import platform
import subprocess
from dataclasses import dataclass
from pathlib import Path


class StateRootError(ValueError):
    """The supplied state directory is not safe for private writable state."""


_NETWORK_FILESYSTEMS = {
    "9p",
    "afs",
    "ceph",
    "cifs",
    "davfs",
    "fuse.sshfs",
    "glusterfs",
    "nfs",
    "nfs4",
    "smbfs",
    "sshfs",
    "webdav",
}


@dataclass(frozen=True)
class FeedbackConfig:
    """The small, explicit configuration surface for the collector."""

    workspace_id: str
    state_root: Path
    max_tasks_per_agent: int = 20
    server_url: str | None = None
    profile: str | None = None

    def __post_init__(self) -> None:
        if not self.workspace_id.strip():
            raise ValueError("workspace_id is required")
        if self.max_tasks_per_agent < 1:
            raise ValueError("max_tasks_per_agent must be at least 1")

    def validated_state_root(self) -> Path:
        return validate_state_root(self.state_root)


def default_state_root(server_fingerprint: str, workspace_id: str) -> Path:
    """Return the documented per-server, per-workspace default state location."""
    if not server_fingerprint or not workspace_id:
        raise ValueError("server_fingerprint and workspace_id are required")
    # These names become path components; do not allow a caller to escape the root.
    if any(part in {"", ".", ".."} for part in (server_fingerprint, workspace_id)):
        raise ValueError("state path components must not be dot paths")
    if any(sep in server_fingerprint or sep in workspace_id for sep in (os.sep, os.altsep) if sep):
        raise ValueError("state path components must not contain path separators")
    return Path.home() / ".agentfarm-feedback" / "v1" / server_fingerprint / workspace_id


def validate_state_root(path: str | Path) -> Path:
    """Create and validate a private state directory on a local filesystem.

    Linux exposes filesystem types through ``/proc/self/mountinfo``.  macOS does
    not, so it is queried through the system ``stat`` utility.  The checks are
    deliberately conservative for known network filesystems because SQLite WAL
    and advisory locks are not reliable there.
    """
    root = Path(path).expanduser()
    if not root.is_absolute():
        raise StateRootError("state_root must be an absolute path")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    resolved = root.resolve(strict=True)
    if not resolved.is_dir():
        raise StateRootError("state_root must be a directory")
    _assert_local_filesystem(resolved)
    _assert_private_directory(resolved)
    return resolved


def _assert_private_directory(path: Path) -> None:
    info = path.stat()
    if hasattr(os, "getuid") and info.st_uid != os.getuid():
        raise StateRootError("state_root must be owned by the current user")
    # Tighten a directory created under an existing permissive parent, then
    # verify. This does not alter permissions for parents outside our scope.
    mode = info.st_mode & 0o777
    if mode & 0o077:
        try:
            path.chmod(mode & 0o700)
        except OSError as exc:
            raise StateRootError("state_root must not be group/world accessible") from exc
        mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise StateRootError("state_root must not be group/world accessible")


def _assert_local_filesystem(path: Path) -> None:
    system = platform.system()
    filesystem = _linux_filesystem_type(path) if system == "Linux" else _darwin_filesystem_type(path) if system == "Darwin" else None
    if filesystem and filesystem.lower() in _NETWORK_FILESYSTEMS:
        raise StateRootError(f"state_root cannot be on network filesystem {filesystem!r}")
    # UNC paths are remote storage on Windows. (Other Windows drive types are
    # intentionally left to the deployment policy.)
    if system == "Windows" and str(path).startswith("\\\\"):
        raise StateRootError("state_root cannot be a UNC network path")


def _linux_filesystem_type(path: Path) -> str | None:
    """Find the longest matching mount point in Linux mountinfo, if available."""
    try:
        rows = Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    candidate = str(path)
    matches: list[tuple[int, str]] = []
    for row in rows:
        parts = row.split(" - ", 1)
        if len(parts) != 2:
            continue
        left, right = parts
        fields = left.split()
        post = right.split()
        if len(fields) < 5 or not post:
            continue
        mount_point = fields[4].replace("\\040", " ").replace("\\011", "\t")
        if candidate == mount_point or candidate.startswith(mount_point.rstrip("/") + "/"):
            matches.append((len(mount_point), post[0]))
    return max(matches)[1] if matches else None


def _darwin_filesystem_type(path: Path) -> str | None:
    try:
        completed = subprocess.run(
            ["stat", "-f", "%T", str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return completed.stdout.strip() if completed.returncode == 0 else None
