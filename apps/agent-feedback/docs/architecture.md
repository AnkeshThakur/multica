# Architecture

`agent-feedback` is a shared control-plane app deployed independently from
AgentFarm. It reads AgentFarm only through `multica`, persists its own state
locally, invokes providers in disposable isolated environments, and emits review
issues only. It owns no server, daemon, migration, or database code.

State root defaults to `~/.agentfarm-feedback/v1/<server-fingerprint>/<workspace-id>`.
SQLite in WAL mode owns cursors, content hashes, issue mappings, and locks. JSON
artifacts are immutable and content-addressed. The application refuses network
filesystems for writable state, uses a process lock, and defaults to `umask 077`.

The loop is: collect -> normalize bounded signals -> create fixed eval snapshot ->
run paired evaluations -> score -> confidence gate -> create/reconcile review issue.
No stage updates a production agent configuration.

The first Kubernetes rollout runs `collect` only. A development runner registry
entry opts an individual runner namespace into the component through the flat
`agent_feedback_enabled: "true"` setting. A dedicated SSM parameter at
`/agentfarm/development/agent-feedback/<slug>/MULTICA_TOKEN` supplies the
collection token through a namespace-local ExternalSecret; the collector never
mounts the runner's general-purpose secret. Before it creates state or collects
data, the collector discovers the workspace list available to that token and
requires exactly one workspace. It fails closed for zero or multiple workspaces.
If the token prerequisite is missing, the container writes an explicit error to
its Job log and exits before collection.

A dedicated EBS/RWO PVC holds the ledger and is the only writable state shared by
collection runs. EFS is intentionally rejected. Future evaluation jobs must use
separate pods, service accounts, credentials, scratch volumes, and no mount of
this PVC.
