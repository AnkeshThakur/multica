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

The first Kubernetes rollout runs `collect` only. A dedicated EBS/RWO PVC holds
the ledger and a dedicated token is available solely to the collection pod. EFS is
intentionally rejected. Future evaluation jobs must use separate pods, service
accounts, credentials, scratch volumes, and no mount of this PVC.
