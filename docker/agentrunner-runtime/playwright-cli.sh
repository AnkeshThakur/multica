#!/usr/bin/env sh
# The CLI defaults to the proprietary Chrome channel. AgentRunner deliberately
# bakes Playwright's multi-arch Chromium instead, so configure it when a
# browser is opened. Later commands reconnect to that daemon and do not accept
# the open-only --config option.
if [ "${1:-}" = "open" ]; then
  shift
  exec /usr/bin/playwright-cli open --config /etc/playwright-cli/config.json "$@"
fi

exec /usr/bin/playwright-cli "$@"
