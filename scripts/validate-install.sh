#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp_home="$(mktemp -d "${TMPDIR:-/tmp}/codex-agy-worker-install.XXXXXX")"
trap 'rm -rf "$tmp_home"' EXIT

command -v codex >/dev/null 2>&1 || {
  printf 'codex CLI was not found on PATH.\n' >&2
  exit 127
}

CODEX_HOME="$tmp_home" codex plugin marketplace add "$root" >/dev/null
CODEX_HOME="$tmp_home" codex plugin add codex-agy-worker@codex-agy-worker >/dev/null
installed="$(find "$tmp_home/plugins/cache/codex-agy-worker/codex-agy-worker" -mindepth 1 -maxdepth 1 -type d | LC_ALL=C sort | tail -n 1)"
test -n "$installed"
test -x "$installed/scripts/agy_worker.py"
"$installed/scripts/agy_worker.py" \
  --agy-bin "$root/tests/fake_agy.py" \
  doctor --repo "$root" --json >/dev/null
CODEX_HOME="$tmp_home" codex plugin list | grep -q 'codex-agy-worker@codex-agy-worker'
printf 'Install validation passed: %s\n' "$installed"
