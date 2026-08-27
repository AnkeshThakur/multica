#!/bin/bash
# Tests git-credential-platform-bot.sh's GITHUB_APP_PRIVATE_KEY file fallback.
#
# Codex CLI's shell tool drops any inherited env var whose name contains
# KEY/SECRET/TOKEN before spawning a subprocess, which strips
# GITHUB_APP_PRIVATE_KEY before git — and therefore this helper — ever sees
# it. entrypoint.sh's generic PEM-materialization step writes the same value
# to ${HOME}/.secrets/GITHUB_APP_PRIVATE_KEY at pod boot, so the helper must
# fall back to that fixed path when the env var is absent. Exercises the real
# script end to end (real openssl signing, a fake `curl` standing in for the
# GitHub API) rather than re-implementing its logic. Run:
#   ./git-credential-platform-bot.test.sh
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="${SCRIPT_DIR}/git-credential-platform-bot.sh"

failures=0
pass() { echo "  ok   — $1"; }
fail() { echo "  FAIL — $1" >&2; failures=$((failures + 1)); }

WORK="$(mktemp -d)"
trap 'rm -rf "${WORK}"' EXIT

# A throwaway RSA key so the script's real JWT-signing step has something
# valid to sign with — never used for anything but this test.
TEST_KEY="$(openssl genrsa 2048 2>/dev/null)"

FAKE_BIN="${WORK}/bin"
mkdir -p "${FAKE_BIN}"

# Fake GitHub API: installation lookup returns a fixed id, token exchange
# returns a fixed token. Distinguishes the two calls by presence of `-X POST`.
cat > "${FAKE_BIN}/curl" <<'EOF'
#!/bin/bash
is_post=0
for arg in "$@"; do
  [ "$arg" = "POST" ] && is_post=1
done
if [ "$is_post" = "1" ]; then
  printf '{"token":"minted-token","expires_at":"2099-01-01T00:00:00Z"}'
else
  printf '{"id":42}'
fi
EOF
chmod +x "${FAKE_BIN}/curl"

# run VAR=val... -- <stdin-path-line>
# Runs the real helper against a clean env plus the given assignments, with
# real openssl/jq/date from PATH but the fake curl above shadowing the network.
run() {
  local env_assigns=()
  while [ "$1" != "--" ]; do
    env_assigns+=("$1")
    shift
  done
  shift
  printf 'protocol=https\nhost=github.com\npath=%s\n\n' "$1" | \
    env -i \
      HOME="${TEST_HOME}" \
      PATH="${FAKE_BIN}:/usr/bin:/bin:/opt/homebrew/bin" \
      TMPDIR="${WORK}/tmp" \
      "${env_assigns[@]}" \
      bash "${HELPER}" get
}

new_home() {
  TEST_HOME="$(mktemp -d)"
  mkdir -p "${WORK}/tmp"
}

# ── Tests ─────────────────────────────────────────────────────────────────────

echo "GITHUB_APP_PRIVATE_KEY present only in env (no file) mints a token"
new_home
out="$(run GITHUB_APP_ID=1 GITHUB_APP_PRIVATE_KEY="${TEST_KEY}" -- owner/repo.git)"
grep -q "^password=minted-token$" <<<"${out}" && pass "token minted from env-provided key" \
  || fail "expected minted token, got: ${out}"

echo "GITHUB_APP_PRIVATE_KEY absent from env falls back to the runtime-written file"
new_home
mkdir -p "${TEST_HOME}/.secrets"
printf '%s' "${TEST_KEY}" > "${TEST_HOME}/.secrets/GITHUB_APP_PRIVATE_KEY"
out="$(run GITHUB_APP_ID=1 -- owner/repo.git)"
grep -q "^password=minted-token$" <<<"${out}" && pass "token minted from file-sourced key" \
  || fail "expected minted token from file fallback, got: ${out}"

echo "env GITHUB_APP_PRIVATE_KEY takes precedence over the file when both are present"
new_home
mkdir -p "${TEST_HOME}/.secrets"
printf '%s' "not a valid pem" > "${TEST_HOME}/.secrets/GITHUB_APP_PRIVATE_KEY"
out="$(run GITHUB_APP_ID=1 GITHUB_APP_PRIVATE_KEY="${TEST_KEY}" -- owner/repo.git)"
grep -q "^password=minted-token$" <<<"${out}" && pass "env key used (bad file content would have failed signing)" \
  || fail "expected env key to win, got: ${out}"

echo "GITHUB_APP_PRIVATE_KEY absent from both env and file exits 0 with no output"
new_home
out="$(run GITHUB_APP_ID=1 -- owner/repo.git)"
rc=$?
[ "${rc}" -eq 0 ] && [ -z "${out}" ] && pass "silent no-op with neither env nor file" \
  || fail "expected silent exit 0, got rc=${rc} out=${out}"

echo
if (( failures > 0 )); then
  echo "${failures} failure(s)" >&2
  exit 1
fi
echo "all git-credential-platform-bot tests passed"
