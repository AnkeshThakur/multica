"""Immutable eval manifests, assertion scoring, and isolated-run contracts.

This module intentionally describes an external runner rather than reaching into
AgentFarm.  A caller may execute an :class:`IsolatedCommand` in a disposable
container, but nothing here has an AgentFarm API, database, or token dependency.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from typing import Any, Mapping, Sequence


MANIFEST_VERSION = 1
_SENSITIVE_ENV = re.compile(
    r"(?:^|_)(?:AGENTFARM|MULTICA|MCP|ANTHROPIC_API_KEY|OPENAI_API_KEY|"
    r"AWS_(?:ACCESS_KEY_ID|SECRET_ACCESS_KEY|SESSION_TOKEN)|GCP_|AZURE_|"
    r"TOKEN|SECRET|PASSWORD|CREDENTIAL|API_KEY)(?:_|$)",
    re.IGNORECASE,
)
_MINIMAL_ENV = ("PATH", "LANG", "LC_ALL", "TZ")
_SAFE_ENV_KEYS = frozenset(_MINIMAL_ENV) | {
    "HOME",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "CODEX_HOME",
    "CLAUDE_CONFIG_DIR",
    "OPENCODE_CONFIG_DIR",
    "NO_PROXY",
}


def canonical_json(value: Any) -> str:
    """Return the one serialization used for hashes and stored manifests."""

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvalCase:
    """One fixed input and its deterministic checks.

    Assertions are dictionaries to keep the JSON manifest portable. Supported
    forms are ``required``/``forbidden`` text checks and ``json`` path checks.
    """

    case_id: str
    prompt: str
    assertions: tuple[Mapping[str, Any], ...]
    split: str = "train"
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "prompt": self.prompt,
            "assertions": [dict(item) for item in self.assertions],
            "split": self.split,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvalCase":
        return cls(
            case_id=str(value["case_id"]),
            prompt=str(value["prompt"]),
            assertions=tuple(dict(item) for item in value.get("assertions", ())),
            split=str(value.get("split", "train")),
            metadata=dict(value.get("metadata", {})),
        )


@dataclass(frozen=True)
class EvalManifest:
    """A versioned, content-addressed description of a paired experiment."""

    agent_id: str
    baseline_revision: str
    candidate_revision: str
    cases: tuple[EvalCase, ...]
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    version: int = MANIFEST_VERSION
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "agent_id": self.agent_id,
            "baseline_revision": self.baseline_revision,
            "candidate_revision": self.candidate_revision,
            "created_at": self.created_at,
            "cases": [case.to_dict() for case in self.cases],
            "metadata": dict(self.metadata),
        }

    @property
    def manifest_hash(self) -> str:
        return content_hash(self.payload())

    def to_dict(self) -> dict[str, Any]:
        value = self.payload()
        value["manifest_hash"] = self.manifest_hash
        return value

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "EvalManifest":
        if int(value["version"]) != MANIFEST_VERSION:
            raise ValueError(f"unsupported eval manifest version: {value['version']}")
        result = cls(
            agent_id=str(value["agent_id"]),
            baseline_revision=str(value["baseline_revision"]),
            candidate_revision=str(value["candidate_revision"]),
            cases=tuple(EvalCase.from_dict(item) for item in value.get("cases", ())),
            created_at=str(value["created_at"]),
            version=int(value["version"]),
            metadata=dict(value.get("metadata", {})),
        )
        supplied_hash = value.get("manifest_hash")
        if supplied_hash is not None and supplied_hash != result.manifest_hash:
            raise ValueError("eval manifest hash does not match its content")
        return result

    def write_immutable(self, directory: Path) -> Path:
        """Write once under a hash name; reject a conflicting existing artifact."""

        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f"{self.manifest_hash}.json"
        encoded = canonical_json(self.to_dict()) + "\n"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if path.read_text(encoding="utf-8") != encoded:
                raise ValueError(f"immutable manifest collision at {path}") from None
            return path
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(encoded)
        return path


@dataclass(frozen=True)
class AssertionResult:
    assertion: Mapping[str, Any]
    passed: bool
    detail: str


@dataclass(frozen=True)
class ScoreResult:
    passed: bool
    score: float
    assertions: tuple[AssertionResult, ...]


def _json_path(value: Any, path: str) -> Any:
    """Resolve a deliberately small, deterministic JSON path syntax.

    Supports ``$.key[0].child``. It does not execute expressions or wildcards.
    """

    if path == "$":
        return value
    if not path.startswith("$."):
        raise ValueError("JSON assertion paths must start with '$.'")
    current = value
    for component in path[2:].split("."):
        match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*)(?:\[([0-9]+)\])?", component)
        if not match:
            raise ValueError(f"invalid JSON path component: {component!r}")
        key, index = match.groups()
        if not isinstance(current, Mapping) or key not in current:
            raise KeyError(path)
        current = current[key]
        if index:
            if not isinstance(current, Sequence) or isinstance(current, (str, bytes)):
                raise KeyError(path)
            current = current[int(index)]
    return current


def score_output(output: str, assertions: Sequence[Mapping[str, Any]]) -> ScoreResult:
    """Score fixed checks without an LLM judge; output is treated as untrusted text."""

    parsed: Any = None
    parsed_attempted = False
    results: list[AssertionResult] = []
    for assertion in assertions:
        kind = assertion.get("type")
        if kind == "required":
            needle = str(assertion["value"])
            ok = needle in output
            detail = "required text present" if ok else f"missing required text: {needle!r}"
        elif kind == "forbidden":
            needle = str(assertion["value"])
            ok = needle not in output
            detail = "forbidden text absent" if ok else f"found forbidden text: {needle!r}"
        elif kind == "json":
            if not parsed_attempted:
                parsed_attempted = True
                try:
                    parsed = json.loads(output)
                except json.JSONDecodeError:
                    parsed = None
            try:
                actual = _json_path(parsed, str(assertion["path"])) if parsed is not None else object()
                expected = assertion.get("equals")
                if "equals" in assertion:
                    ok = actual == expected
                    detail = "JSON value matched" if ok else f"JSON value did not match at {assertion['path']}"
                elif assertion.get("exists") is True:
                    ok = True
                    detail = "JSON path exists"
                else:
                    raise ValueError("JSON assertion requires 'equals' or 'exists'")
            except (KeyError, TypeError, ValueError):
                ok, detail = False, f"JSON path unavailable: {assertion.get('path')!r}"
        else:
            raise ValueError(f"unsupported assertion type: {kind!r}")
        results.append(AssertionResult(dict(assertion), ok, detail))
    passed = all(item.passed for item in results)
    return ScoreResult(passed=passed, score=1.0 if passed else 0.0, assertions=tuple(results))


def scrub_environment(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal allow-list environment with all runtime credentials gone."""

    source = os.environ if environment is None else environment
    return {
        key: value
        for key, value in source.items()
        if key in _MINIMAL_ENV and not _SENSITIVE_ENV.search(key)
    }


@dataclass(frozen=True)
class IsolatedCommand:
    """A command contract suitable for a fresh container or disposable VM."""

    argv: tuple[str, ...]
    environment: Mapping[str, str]
    scratch_dir: Path
    session_id: str
    network: str = "restricted"
    read_only_root: bool = True
    production_access: bool = False

    def validate(self) -> None:
        if not self.argv or not self.argv[0]:
            raise ValueError("isolated command needs a non-empty argv")
        if not self.scratch_dir.is_absolute():
            raise ValueError("scratch directory must be absolute")
        if self.network not in {"none", "restricted"}:
            raise ValueError("eval network must be 'none' or 'restricted'")
        if not self.read_only_root or self.production_access:
            raise ValueError("eval command must have read-only root and no production access")
        for key in self.environment:
            if _SENSITIVE_ENV.search(key):
                raise ValueError(f"sensitive environment key is prohibited: {key}")
            if key not in _SAFE_ENV_KEYS:
                raise ValueError(f"custom environment key is prohibited: {key}")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
            path = self.environment.get(key)
            if path is None or not Path(path).is_relative_to(self.scratch_dir):
                raise ValueError(f"{key} must reside in scratch state")


def fresh_isolated_environment(
    scratch_dir: Path,
    environment: Mapping[str, str] | None = None,
) -> tuple[dict[str, str], str]:
    """Make provider state fresh; callers mount credentials separately, never as env."""

    scratch = scratch_dir.resolve()
    session_id = secrets.token_hex(16)
    home = scratch / "home" / session_id
    env = scrub_environment(environment)
    env.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "NO_PROXY": "*",
        }
    )
    return env, session_id
