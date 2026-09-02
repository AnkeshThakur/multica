# AgentFarm Feedback Control Plane

An external, filesystem-backed observation and evaluation loop for AgentFarm.

It deliberately uses the public `multica` CLI/API boundary rather than AgentFarm's
Postgres schema, so it can validate feedback quality without adding fork-owned Go
code. It collects bounded historical evidence, runs isolated paired evaluations,
and creates human-review-only improvement issues when configured confidence gates
pass.

## Safety boundary

- AgentFarm instructions are never changed by this project.
- Production credentials, MCP configuration, and runtime homes never enter eval
  containers.
- The ledger stores redacted evidence and hashes; raw transcripts are optional and
  disabled by default.
- Results are external-eval evidence, not proof of exact production runtime parity.

## Status

The tools-cluster deployment is collection-only at first. Its CronJob calls
`collect`, which has no publisher code path; issue creation remains a later,
explicitly reviewed rollout. See `docs/architecture.md` for the filesystem layout
and operating model.

## Run

Copy `config.example.toml`, set a private absolute `state_root`, and run a
read-only collection pass:

```sh
PYTHONPATH=src python3 -m agent_feedback.cli collect --config config.toml
```

The `run` and `publish` commands remain dry-run unless `--publish` is supplied.
Use `schedule` to print, but never install, a daily crontab entry.

## AgentFarm deployment

This app is deployed independently at `gitops/base/agent-feedback/`, and is wired
only into the tools environment. It builds its own image and uses the public
`multica` CLI rather than AgentFarm's database or Go packages at runtime.

The first deployment requires a pre-provisioned `agent-feedback-reader` Secret
with a `token` key for a dedicated feedback identity. Its persistent state is the
tools cluster's EBS-backed `auto-ebs-sc` PVC; EFS/RWX must not be substituted,
because SQLite WAL and advisory locks are unsafe there. Evaluation workers remain
separate disposable jobs and do not share this credential or volume.
