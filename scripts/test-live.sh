#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
runner="${AGY_WORKER_RUNNER:-$root/plugins/codex-agy-worker/scripts/agy_worker.py}"
mode="${1:-all}"

command -v agy >/dev/null 2>&1 || {
  printf 'agy was not found on PATH.\n' >&2
  exit 127
}

make_fixture() {
  local fixture
  fixture="$(mktemp -d "${TMPDIR:-/tmp}/codex-agy-worker-live.XXXXXX")"
  git -C "$fixture" init -b main >/dev/null
  git -C "$fixture" config user.name "AGY Worker Live Test"
  git -C "$fixture" config user.email "agy-worker@example.invalid"
  printf '%s\n' \
    'def add(left, right):' \
    '    return left - right' > "$fixture/calculator.py"
  printf '%s\n' \
    'import unittest' \
    'from calculator import add' \
    '' \
    'class CalculatorTests(unittest.TestCase):' \
    '    def test_adds_two_numbers(self):' \
    '        self.assertEqual(add(2, 3), 5)' \
    '' \
    'if __name__ == "__main__":' \
    '    unittest.main()' > "$fixture/test_calculator.py"
  git -C "$fixture" add .
  git -C "$fixture" commit -m "test: add intentionally failing fixture" >/dev/null
  printf '%s\n' "$fixture"
}

manifest_value() {
  python3 - "$1" "$2" <<'PY'
import json
import sys
print(json.load(open(sys.argv[1], encoding="utf-8"))[sys.argv[2]])
PY
}

assert_manifest() {
  python3 - "$1" "$2" <<'PY'
import json
import sys
manifest = json.load(open(sys.argv[1], encoding="utf-8"))
expected = sys.argv[2]
if manifest.get("schema_version") != 2:
    raise SystemExit(f"expected schema version 2, got {manifest.get('schema_version')}")
if not manifest.get("attempts"):
    raise SystemExit("expected at least one recorded model attempt")
if manifest["status"] != expected:
    raise SystemExit(f"expected status {expected}, got {manifest['status']}")
if manifest.get("scope_violations"):
    raise SystemExit(f"scope violations: {manifest['scope_violations']}")
PY
}

run_review() {
  local fixture manifest before after
  fixture="$(make_fixture)"
  printf 'Live review fixture: %s\n' "$fixture"
  before="$(git -C "$fixture" status --porcelain=v1)"
  if ! manifest="$(python3 "$runner" start \
    --repo "$fixture" \
    --execution review \
    --task-class small \
    --timeout 480 \
    --print-timeout 420 \
    --prompt "Review calculator.py and test_calculator.py. Do not modify files. Identify the concrete correctness bug and return findings only.")"; then
    printf 'Review fixture preserved: %s\n' "$fixture" >&2
    return 1
  fi
  after="$(git -C "$fixture" status --porcelain=v1)"
  [[ "$before" == "$after" ]]
  assert_manifest "$manifest" completed
  rm -rf "$fixture"
  printf 'Live review passed.\n'
}

run_direct() {
  local fixture manifest commit_before commit_after
  fixture="$(make_fixture)"
  printf 'Live direct fixture: %s\n' "$fixture"
  commit_before="$(git -C "$fixture" rev-parse HEAD)"
  if ! manifest="$(python3 "$runner" start \
    --repo "$fixture" \
    --execution direct \
    --task-class small \
    --allow calculator.py \
    --timeout 480 \
    --print-timeout 420 \
    --prompt "Fix the add function in calculator.py so the existing test passes. Edit only calculator.py. Run python3 -m unittest -v. Do not commit, merge, or push.")"; then
    printf 'Direct fixture preserved: %s\n' "$fixture" >&2
    return 1
  fi
  assert_manifest "$manifest" needs_verification
  PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s "$fixture" -p 'test_*.py' -v
  commit_after="$(git -C "$fixture" rev-parse HEAD)"
  [[ "$commit_before" == "$commit_after" ]]
  rm -rf "$fixture"
  printf 'Live direct implementation passed.\n'
}

run_isolated() {
  local fixture manifest run_id worker branch
  fixture="$(make_fixture)"
  printf 'Live isolated fixture: %s\n' "$fixture"
  if ! manifest="$(python3 "$runner" start \
    --repo "$fixture" \
    --execution isolated \
    --task-class normal \
    --allow calculator.py \
    --worktree-root "$fixture-workers" \
    --timeout 480 \
    --print-timeout 420 \
    --prompt "Fix the add function in calculator.py so the existing test passes. Edit only calculator.py. Run python3 -m unittest -v. Do not commit, merge, or push.")"; then
    printf 'Isolated fixture preserved: %s\n' "$fixture" >&2
    return 1
  fi
  assert_manifest "$manifest" needs_verification
  run_id="$(manifest_value "$manifest" run_id)"
  worker="$(manifest_value "$manifest" worker_worktree)"
  branch="$(manifest_value "$manifest" worker_branch)"
  (cd "$worker" && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v)
  python3 "$runner" verify "$run_id" \
    --repo "$fixture" --passed --command "python3 -m unittest -v"
  python3 "$runner" integrate "$run_id" \
    --repo "$fixture" --message "fix: correct calculator addition"
  python3 "$runner" cleanup "$run_id" --repo "$fixture"
  (cd "$fixture" && PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v)
  [[ ! -e "$worker" ]]
  [[ -z "$(git -C "$fixture" branch --list "$branch")" ]]
  rm -rf "$fixture" "$fixture-workers"
  printf 'Live isolated implementation passed.\n'
}

case "$mode" in
  review) run_review ;;
  direct) run_direct ;;
  isolated) run_isolated ;;
  all)
    run_review
    run_direct
    run_isolated
    ;;
  *)
    printf 'Usage: %s [review|direct|isolated|all]\n' "$0" >&2
    exit 2
    ;;
esac
