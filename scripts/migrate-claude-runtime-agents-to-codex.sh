#!/usr/bin/env bash
# Reassign every Claude-runtime agent to an online Codex runtime.
#
# This command is deliberately dry-run by default. It makes the runtime and
# model update together, so an agent can never be left bound to Codex with a
# Claude model. Haiku is mapped to Luna; every other Claude model is mapped to
# Terra. Claude stays installed and registered; this only changes agents.
# MULTICA_TOKEN is mandatory: every API request is made as that bot, so
# `workspace list` scopes this migration to the workspaces it owns or can manage.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: migrate-claude-runtime-agents-to-codex.sh [options]

Options:
  --workspace-id ID     Limit the migration to one workspace (default: all)
  --apply               Perform updates (default: show the migration plan)
  --include-working     Allow agents whose reported status is working
  --require-complete    Exit non-zero if any eligible Claude agent is skipped
  -h, --help            Show this help

Target selection is limited to managed AgentRunner Codex runtimes (their names
contain `agentrunner-`). It chooses a unique same-daemon managed runtime first,
then a unique managed runtime in the workspace. Ambiguous or missing targets
are reported and never updated; a local Codex runtime is never selected.

Model policy:
  Claude Haiku model  -> gpt-5.6-luna
  Any other model     -> gpt-5.6-terra

Use --require-complete in deployment automation so a missing/ambiguous Codex
runtime, or a working agent without --include-working, fails the rollout job.

MULTICA_TOKEN is required. The CLI gives it priority over any persisted local
login, so this command operates only on workspaces accessible to that token's
bot identity.
EOF
}

workspace_filter=""
apply=false
include_working=false
require_complete=false
while [ "$#" -gt 0 ]; do
  case "$1" in
    --workspace-id) workspace_filter="${2:?missing value for --workspace-id}"; shift 2 ;;
    --apply) apply=true; shift ;;
    --include-working) include_working=true; shift ;;
    --require-complete) require_complete=true; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

: "${MULTICA_TOKEN:?MULTICA_TOKEN is required; use the production migration bot token}"
command -v multica >/dev/null || { echo "multica CLI is required" >&2; exit 1; }
command -v jq >/dev/null || { echo "jq is required" >&2; exit 1; }

if [ -n "$workspace_filter" ]; then
  workspaces="$(multica workspace list --output json | jq -c --arg filter "$workspace_filter" '[.[] | select(.id == $filter or .slug == $filter)]')"
  [ "$(jq length <<<"$workspaces")" = "1" ] || {
    echo "Workspace $workspace_filter was not found or is ambiguous." >&2
    exit 1
  }
else
  workspaces="$(multica workspace list --output json)"
fi

planned=0
updated=0
skipped=0
failures=0

printf '%-28s %-28s %-18s %-18s %s\n' "WORKSPACE" "AGENT" "SOURCE MODEL" "TARGET MODEL" "RESULT"
while IFS=$'\t' read -r workspace_id workspace_slug; do
  runtimes="$(multica --workspace-id "$workspace_id" runtime list --output json)" || {
    echo "$workspace_slug: could not list runtimes" >&2; failures=$((failures + 1)); continue
  }
  claude_ids="$(jq -c '[.[] | select(.provider == "claude") | .id]' <<<"$runtimes")"
  [ "$claude_ids" != "[]" ] || continue

  agents="$(multica --workspace-id "$workspace_id" agent list --output json)" || {
    echo "$workspace_slug: could not list agents" >&2; failures=$((failures + 1)); continue
  }

  # jq @tsv represents an unset model as an empty tab-delimited field. Bash's
  # IFS treats tabs as whitespace and collapses adjacent delimiters, which used
  # to shift runtime_id into current_model and lose the source daemon. A unit
  # separator is not whitespace, so empty model fields remain intact.
  while IFS=$'\x1f' read -r agent_id agent_name current_model source_runtime_id agent_status; do
    lower_model="${current_model,,}"
    if [[ "$lower_model" == *haiku* ]]; then
      target_model="gpt-5.6-luna"
    else
      target_model="gpt-5.6-terra"
    fi

    source_daemon_id="$(jq -r --arg id "$source_runtime_id" '.[] | select(.id == $id) | .daemon_id // ""' <<<"$runtimes")"
    managed_same_daemon="$(jq -r --arg daemon "$source_daemon_id" '[.[] | select(.provider == "codex" and .status == "online" and .daemon_id == $daemon and ((.name // "") | contains("agentrunner-"))) | .id] | if length == 1 then .[0] else empty end' <<<"$runtimes")"
    managed_candidate="$(jq -r '[.[] | select(.provider == "codex" and .status == "online" and ((.name // "") | contains("agentrunner-"))) | .id] | if length == 1 then .[0] else empty end' <<<"$runtimes")"
    target_runtime_id="${managed_same_daemon:-$managed_candidate}"

    if [ -z "$target_runtime_id" ]; then
      printf '%-28s %-28s %-18s %-18s %s\n' "$workspace_slug" "$agent_name" "${current_model:-<default>}" "$target_model" "SKIP: no unambiguous Codex runtime"
      skipped=$((skipped + 1))
      if [ "$require_complete" = true ]; then failures=$((failures + 1)); fi
      continue
    fi
    if [ "$agent_status" = "working" ] && [ "$include_working" != true ]; then
      printf '%-28s %-28s %-18s %-18s %s\n' "$workspace_slug" "$agent_name" "${current_model:-<default>}" "$target_model" "SKIP: working"
      skipped=$((skipped + 1))
      if [ "$require_complete" = true ]; then failures=$((failures + 1)); fi
      continue
    fi

    planned=$((planned + 1))
    if [ "$apply" != true ]; then
      printf '%-28s %-28s %-18s %-18s %s\n' "$workspace_slug" "$agent_name" "${current_model:-<default>}" "$target_model" "PLAN -> $target_runtime_id"
      continue
    fi

    if multica --workspace-id "$workspace_id" agent update "$agent_id" \
      --runtime-id "$target_runtime_id" \
      --model "$target_model" \
      --thinking-level "" \
      --service-tier "" \
      --output json >/dev/null; then
      printf '%-28s %-28s %-18s %-18s %s\n' "$workspace_slug" "$agent_name" "${current_model:-<default>}" "$target_model" "UPDATED -> $target_runtime_id"
      updated=$((updated + 1))
    else
      printf '%-28s %-28s %-18s %-18s %s\n' "$workspace_slug" "$agent_name" "${current_model:-<default>}" "$target_model" "FAILED"
      failures=$((failures + 1))
    fi
  done < <(jq -r --argjson claude_ids "$claude_ids" '
    .[] | select(.archived_at == null)
        | select(.runtime_id as $id | $claude_ids | index($id))
        | [.id, .name, (.model // ""), .runtime_id, (.status // "")]
        | map(tostring) | join("\u001f")
  ' <<<"$agents")

done < <(jq -r '.[] | [.id, .slug] | @tsv' <<<"$workspaces")

echo "Planned: $planned; updated: $updated; skipped: $skipped; failures: $failures"
[ "$failures" = 0 ] || exit 1
