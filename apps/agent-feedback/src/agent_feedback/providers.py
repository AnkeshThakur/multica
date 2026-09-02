"""Provider command adapters for disposable external eval environments."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from .evals import IsolatedCommand, fresh_isolated_environment


@dataclass(frozen=True)
class ProviderAdapter:
    """Build, but do not execute, a provider command in a fresh local home."""

    name: str
    executable: str
    aliases: tuple[str, ...]

    def argv(self, prompt: str, session_id: str) -> tuple[str, ...]:
        if self.name == "claude":
            return (self.executable, "--print", "--output-format", "json", "--no-session-persistence", prompt)
        if self.name == "codex":
            return (self.executable, "exec", "--json", "--ephemeral", "--skip-git-repo-check", prompt)
        if self.name == "pi":
            return (self.executable, "--no-session", "--output", "json", prompt)
        if self.name == "hermes":
            return (self.executable, "run", "--json", "--no-session", prompt)
        if self.name == "opencode":
            return (self.executable, "run", "--format", "json", "--session", session_id, prompt)
        raise ValueError(f"unsupported provider {self.name!r}")

    def build(
        self,
        prompt: str,
        scratch_dir: Path,
        environment: Mapping[str, str] | None = None,
        *,
        network: str = "restricted",
    ) -> IsolatedCommand:
        env, session_id = fresh_isolated_environment(scratch_dir, environment)
        # Provider-specific config homes must also be fresh and never inherit MCPs.
        home = Path(env["HOME"])
        if self.name == "codex":
            env["CODEX_HOME"] = str(home / ".codex")
        elif self.name == "claude":
            env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
        elif self.name == "opencode":
            env["OPENCODE_CONFIG_DIR"] = str(home / ".opencode")
        result = IsolatedCommand(
            argv=self.argv(prompt, session_id),
            environment=env,
            scratch_dir=scratch_dir.resolve(),
            session_id=session_id,
            network=network,
        )
        result.validate()
        return result


_ADAPTERS = (
    ProviderAdapter("claude", "claude", ("claude",)),
    ProviderAdapter("codex", "codex", ("codex",)),
    ProviderAdapter("pi", "pi", ("pi", "pii")),
    ProviderAdapter("hermes", "hermes", ("hermes",)),
    ProviderAdapter("opencode", "opencode", ("opencode", "open-code")),
)
_BY_NAME = {alias: adapter for adapter in _ADAPTERS for alias in adapter.aliases}


def get_provider(name: str) -> ProviderAdapter:
    try:
        return _BY_NAME[name.strip().lower()]
    except KeyError:
        raise ValueError(f"unknown external eval provider: {name!r}") from None


def build_provider_command(
    provider: str,
    prompt: str,
    scratch_dir: Path,
    environment: Mapping[str, str] | None = None,
    *,
    network: str = "restricted",
) -> IsolatedCommand:
    return get_provider(provider).build(prompt, scratch_dir, environment, network=network)
