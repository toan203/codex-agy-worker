# codex-agy-worker

Use the local Antigravity CLI (`agy`) as a supervised OpenAI Codex worker for code review and implementation.

Codex remains in control: it chooses a live High/Thinking model, bounds the task, reviews AGY's output and diff, independently runs tests, and integrates isolated work only after verification.

## Features

- Read-only review mode with repository mutation detection.
- Direct mode for small, localized edits in the current worktree.
- Isolated mode with a dedicated worker branch and git worktree.
- Runtime model discovery through `agy models`; no static model inventory.
- Separate stdout/stderr artifacts and an external process timeout.
- File-backed JSON manifests for inspection and recovery.
- Verification-gated, fast-forward-only integration and safe cleanup.
- Read-only Git command guards that block AGY from committing, merging, pushing, or using GitHub/GitLab CLIs.
- Sanitized worker environments that omit unrelated parent-process tokens and secrets.

## Requirements

- Codex with plugin support.
- Python 3.10 or later.
- Git.
- An installed and authenticated AGY CLI with `--print`, `--print-timeout`, `--model`, and `--mode` support.
- A trusted local repository. AGY and its model provider may receive repository contents.

Check the local runtime:

```bash
agy --version
agy models
```

## Install from GitHub

```bash
codex plugin marketplace add toan203/codex-agy-worker --ref main
codex plugin add codex-agy-worker@codex-agy-worker
```

Start a new Codex task after installation so the skill is loaded.

## Use

Ask Codex naturally:

```text
Use AGY to review the current diff.
```

```text
Delegate this small implementation to AGY and verify the result.
```

```text
Use an isolated AGY worker for this refactor, run the tests, then integrate it.
```

Codex invokes the shipped runner. To inspect it manually:

```bash
python3 plugins/codex-agy-worker/scripts/agy_worker.py doctor --repo . --json
python3 plugins/codex-agy-worker/scripts/agy_worker.py --help
```

## Execution modes

`review` uses AGY planning controls and fails if the repository changes.

`direct` is limited to clean, explicit target paths. It never commits automatically. Codex reviews the resulting diff and runs tests independently.

`isolated` creates `codex/agy/...` in a linked worktree. After Codex records passing verification, the runner commits the worker change and fast-forwards the unchanged target branch. Cleanup removes the integrated worktree and branch. Failed or unsafe workers are preserved for inspection.

## Model policy

The runner calls `agy models` for each run. Codex automatically chooses only a currently listed High or Thinking model, based on whether the task is small, normal, or complex. A user may explicitly choose any currently available model. The runner does not silently downgrade to Medium or Low.

AGY may have its own skills installed. The delegated prompt tells it to use execution-focused skills such as TDD, systematic debugging, and verification, while skipping a new brainstorming/PRD/spec/plan cycle for an already-approved worker task. Process documents are created only when the delegated task explicitly asks for them.

Each AGY invocation is a single bounded worker by default; it is told not to spawn subagents. Codex decides whether a task needs additional workers.

## Run artifacts

Run state is stored outside tracked project files:

```text
<git-common-dir>/codex-agy-worker/runs/<run-id>/
  manifest.json
  prompt.txt
  stdout.txt
  stderr.txt
```

Large AGY responses remain file-backed until Codex needs them. Empty stdout, timeouts, scope violations, test failures, and target movement block integration.

## Safety boundaries

- The plugin never adds `--dangerously-skip-permissions`.
- AGY receives a guarded `PATH`: local read-only Git inspection is allowed, while Git mutations and `gh`/`glab` commands are blocked. The supervising runner performs verified commit, fast-forward, and cleanup operations outside that guard.
- AGY's mode and sandbox flags are defense in depth, not an operating-system security boundary.
- Review findings and claimed test results are untrusted until Codex verifies them.
- The runner never automatically reverts user changes, rebases verified work, resolves conflicts, pushes branches, or deletes failed workers.
- A failed isolated worker can be deleted only with the explicit `cleanup --force-failed` recovery command.
- Direct mode refuses target files that already contain uncommitted work.

## Development

```bash
scripts/validate.sh
scripts/validate-install.sh
```

Live tests use disposable repositories only:

```bash
scripts/test-live.sh all
```

## License

MIT
