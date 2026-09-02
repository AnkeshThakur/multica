"""Command-line entry point intended to be invoked once by a host scheduler."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tomllib
from typing import Any, Mapping, Sequence

from .scheduler import PipelineError, cron_entry, run_once


def load_config(path: str | Path) -> Mapping[str, Any]:
    path = Path(path)
    try:
        raw = path.read_bytes()
        data = tomllib.loads(raw.decode("utf-8")) if path.suffix == ".toml" else json.loads(raw)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as error:
        raise PipelineError(f"cannot load configuration {path}") from error
    if not isinstance(data, Mapping):
        raise PipelineError("configuration root must be an object/table")
    return data


def make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-feedback",
        description="Run the external AgentFarm feedback control plane once.",
    )
    parser.add_argument("command", choices=("collect", "analyze", "publish", "run", "schedule"))
    parser.add_argument("--config", required=True, help="JSON or TOML configuration path")
    parser.add_argument("--proposal", help="JSON review proposal used by publish/run")
    parser.add_argument(
        "--publish",
        action="store_true",
        help="allow issue creation; omitted means dry-run (the default)",
    )
    parser.add_argument("--cron-minute", default="17", help="minute field for schedule output")
    parser.add_argument("--python", default="python3", help="Python command for schedule output")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = make_parser().parse_args(argv)
    try:
        config = load_config(arguments.config)
        if arguments.command == "schedule":
            # This prints an installable line only; external schedules are never
            # created or modified by this command.
            entry = cron_entry(
                arguments.config,
                python=arguments.python,
                minute=arguments.cron_minute,
                publish=arguments.publish,
            )
            print(entry)
            return 0
        result = run_once(
            config,
            arguments.command,
            publish=arguments.publish,
            proposal_path=arguments.proposal,
        )
    except PipelineError as error:
        print(f"agent-feedback: {error}", file=sys.stderr)
        return 2
    payload: dict[str, Any] = {"stages": list(result.stages), "results": dict(result.stage_results or {})}
    if result.publication is not None:
        payload["publication"] = {
            "status": result.publication.status,
            "fingerprint": result.publication.fingerprint,
            "title": result.publication.title,
            "issue": result.publication.issue,
        }
    print(json.dumps(payload, sort_keys=True, default=str))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
