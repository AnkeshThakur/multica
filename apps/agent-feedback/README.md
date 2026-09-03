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

The first Kubernetes rollout is collection-only. Its CronJob calls `collect`,
which has no publisher code path; issue creation remains a later, explicitly
reviewed rollout. See `docs/architecture.md` for the filesystem layout and
operating model.

## Run

Copy `config.example.toml`, set a private absolute `state_root`, and run a
read-only collection pass. The collector resolves the sole workspace visible to
its feedback token; it refuses to collect when the token sees zero or multiple
workspaces.

```sh
PYTHONPATH=src python3 -m agent_feedback.cli collect --config config.toml
```

The `run` and `publish` commands remain dry-run unless `--publish` is supplied.
Use `schedule` to print, but never install, a daily crontab entry.

## AgentFarm deployment

This app is deployed independently at `gitops/base/agent-feedback/`. A runner
workspace opts in through the development runner registry JSON, which lets the
ApplicationSet add the component only to that workspace's runner namespace. It
builds its own image and uses the public `multica` CLI rather than AgentFarm's
database or Go packages at runtime.

The registry configuration is non-secret. For example, the `dev-smoke-test`
entry can contain:

```json
{
  "onepassword_vault": "AI Platform Engineering",
  "agent_feedback_enabled": "true"
}
```

The first deployment also requires a dedicated feedback token at
`/agentfarm/development/agent-feedback/<slug>/MULTICA_TOKEN`. Its
`agent-feedback-reader` ExternalSecret imports only that token. If it is absent
or empty, the collection container logs the failed prerequisite and exits before
calling the collector. It never falls back to the runner's broad secret tree.
The token is not stored in the runner registry; its single accessible workspace
is discovered and validated by the collector. The base CronJob schedule is
`17 2 * * *` and the collection bound defaults to 20 tasks per agent.

Persistent state uses an EBS-backed `auto-ebs-sc` PVC; EFS/RWX must not be
substituted because SQLite WAL and advisory locks are unsafe there. Evaluation
workers remain separate disposable jobs and do not share this credential or
volume.
