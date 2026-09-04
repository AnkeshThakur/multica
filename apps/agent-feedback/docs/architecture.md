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

Collected evidence is a versioned, bounded lifecycle projection: safe agent
identity (name/provider/runtime/model), task outcome, approved categorical
signals, timestamps, retry counts, run duration, collection provenance, and an
instruction-attribution eligibility marker. It deliberately excludes task
prompts, summaries, descriptions, results, errors, transcripts, and other
free-form task text. This permits recurring-failure and degradation analysis
without turning production work into an unreviewed eval corpus. Historical work
whose active instruction revision cannot be established is hypothesis-only and
must not be used to claim an instruction caused an outcome. A later analyzer
must bind each candidate to an independently reviewed immutable eval manifest.

The first Kubernetes rollout runs `collect` only. A development runner registry
entry opts an individual runner namespace into the component through the flat
`agent_feedback_enabled: "true"` setting. The CronJob inherits the runner
namespace's secret references and maps `MULTICA_PAT` to `MULTICA_TOKEN` only for
the standalone CLI. Before it creates state or collects data, the collector
discovers the workspace list available to that credential and selects the exact
runner `WORKSPACE_SLUG`. If that prerequisite is missing or ambiguous, the
container writes an explicit error to its Job log and exits before collection.

A dedicated EBS/RWO PVC holds the ledger and is the only writable state shared by
collection runs. EFS is intentionally rejected. Future evaluation jobs must use
separate pods, service accounts, credentials, scratch volumes, and no mount of
this PVC.
