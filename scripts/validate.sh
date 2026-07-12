#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
plugin="$root/plugins/codex-agy-worker"
skill="$plugin/skills/agy-worker"
python_bin="${PYTHON:-python3}"

test -f "$root/.agents/plugins/marketplace.json"
test -f "$plugin/.codex-plugin/plugin.json"
test -f "$skill/SKILL.md"
test -x "$plugin/scripts/agy_worker.py"
cmp -s "$root/LICENSE" "$plugin/LICENSE"

"$python_bin" -m json.tool "$root/.agents/plugins/marketplace.json" >/dev/null
"$python_bin" -m json.tool "$plugin/.codex-plugin/plugin.json" >/dev/null
"$python_bin" -m compileall -q "$plugin/scripts" "$root/tests"

expected=$'.codex-plugin/plugin.json\nLICENSE\nscripts/agy_worker.py\nscripts/agy_worker_lib/__init__.py\nscripts/agy_worker_lib/gitops.py\nscripts/agy_worker_lib/models.py\nscripts/agy_worker_lib/process.py\nscripts/agy_worker_lib/state.py\nscripts/agy_worker_lib/workflow.py\nskills/agy-worker/SKILL.md\nskills/agy-worker/agents/openai.yaml'
actual="$(
  cd "$plugin"
  find . -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print \
    | sed 's#^./##' \
    | LC_ALL=C sort
)"
if [[ "$actual" != "$expected" ]]; then
  printf 'Plugin file allowlist mismatch.\nExpected:\n%s\nActual:\n%s\n' "$expected" "$actual" >&2
  exit 1
fi

codex_home="${CODEX_HOME:-$HOME/.codex}"
skill_validator="$codex_home/skills/.system/skill-creator/scripts/quick_validate.py"
plugin_validator="$codex_home/skills/.system/plugin-creator/scripts/validate_plugin.py"
if [[ -f "$skill_validator" && -f "$plugin_validator" ]] && "$python_bin" -c 'import yaml' 2>/dev/null; then
  "$python_bin" "$skill_validator" "$skill"
  "$python_bin" "$plugin_validator" "$plugin"
else
  printf 'Official validators skipped: validator scripts or PyYAML unavailable.\n'
fi

"$python_bin" -m unittest discover -s "$root/tests" -p 'test_*.py' -v
printf 'Validation passed.\n'
