# Codex AGY Worker Plugin Design

## Summary

Build a personal Codex plugin that lets Codex invoke the local Antigravity CLI (`agy`) as a bounded worker for code review and implementation. The plugin must support fast, direct edits for small tasks and isolated git-worktree execution for larger or riskier tasks. Codex remains the supervisor: it reviews AGY's output and diff, independently runs relevant tests, and integrates isolated work only after verification.

The plugin will be tested through a personal Codex marketplace before being published as the public GitHub repository `toan203/codex-agy-worker`. All repository content will be written in English.

## Goals

- Let Codex delegate read-only reviews to AGY.
- Let Codex delegate small, localized implementation tasks directly in the current worktree.
- Let Codex delegate larger or riskier implementation tasks in an isolated git worktree and worker branch.
- Discover the currently available AGY models at runtime and choose an appropriate High or Thinking model.
- Preserve enough structured run state for Codex to inspect, verify, integrate, recover, and clean up safely.
- Provide deterministic validation and smoke tests for the plugin, runner, installation, and live AGY behavior.

## Non-goals

- Building a general multi-provider or multi-agent orchestration platform.
- Running multiple writing workers in parallel in the first release.
- Providing a long-running daemon, graphical dashboard, or remote service.
- Parsing natural-language AGY output into authoritative findings or approvals.
- Automatically pushing branches, opening pull requests, or publishing releases during normal worker runs.
- Treating prompt instructions as a complete security boundary.

## Package Layout

The repository will be a marketplace-backed Codex plugin with this logical structure:

```text
.agents/plugins/marketplace.json
plugins/codex-agy-worker/
  .codex-plugin/plugin.json
  LICENSE
  skills/agy-worker/SKILL.md
  scripts/agy_worker.py
tests/
  fixtures/
  test_agy_worker.py
scripts/
  validate.sh
  validate-install.sh
  test-live.sh
docs/superpowers/specs/
  2026-07-12-codex-agy-worker-design.md
```

The plugin contains the runtime skill and runner. Repository-root scripts and tests are development-only validation tooling.

## Components

### Codex skill

The `agy-worker` skill will teach Codex when and how to:

- run a read-only review;
- choose direct or isolated implementation mode;
- construct a bounded prompt with an explicit scope and success criteria;
- select a model from the live `agy models` output;
- inspect the run manifest, AGY output, and repository diff;
- run independent verification;
- integrate and clean up an isolated run;
- stop safely when state is ambiguous.

The skill will not embed a static model list. It will require runtime discovery for every new Codex task and allow a cached list only within that task.

### Python runner

`agy_worker.py` will use the Python standard library and expose lifecycle-oriented commands:

- `doctor`: verify Git, AGY, repository state, model discovery, and required runtime capabilities.
- `start`: capture the baseline, select or validate a model, prepare the selected execution mode, invoke AGY, and write run artifacts.
- `inspect`: report run metadata, changed paths, scope violations, captured output, and relevant diffs without changing repository state.
- `integrate`: after explicit Codex verification, commit isolated worker changes and fast-forward the target branch when all invariants still hold.
- `cleanup`: remove a successfully integrated worktree and delete its worker branch.

Commands will return nonzero exit codes for operational failures and emit a concise human-readable summary plus the absolute manifest path. The manifest is the machine-readable integration boundary.

### Run state and artifacts

Each run will receive a collision-resistant ID. State will be stored outside tracked project files under the repository's Git common directory, for example:

```text
<git-common-dir>/codex-agy-worker/runs/<run-id>/
  manifest.json
  prompt.txt
  stdout.txt
  stderr.txt
```

The manifest will include:

- schema version and run ID;
- repository and Git common-directory paths;
- target branch, starting commit, execution mode, and allowed paths;
- selected model, discovered models, and any fallback attempt;
- prompt hash and artifact paths;
- AGY command metadata with secrets excluded;
- start/end timestamps, duration, timeout, exit code, and termination reason;
- before/after Git state and changed paths;
- scope violations;
- AGY-reported test commands when available and Codex verification commands added later;
- integration and cleanup status.

Prompt contents and raw outputs remain file-backed so large responses do not have to be injected into Codex context unnecessarily.

## Execution Modes

### Review mode

Review mode runs against the requested repository or diff without creating a worktree. It invokes AGY with its structural read-only/planning controls when supported by the installed version, plus a bounded prompt that prohibits writes. Codex treats the response as untrusted advice and verifies findings against local code.

The runner compares Git state before and after the invocation. Any mutation makes the run fail and requires Codex to inspect attribution before taking further action. The runner never automatically reverts user changes.

### Direct implementation mode

Direct mode edits the current worktree to minimize coordination and context overhead for small tasks. Codex may select it only when all of these conditions hold:

- the change is localized, normally no more than about three files;
- target files have no pre-existing uncommitted changes;
- the task does not involve migrations, dependency changes, CI, authentication, security-sensitive behavior, build/release configuration, or broad refactoring;
- allowed paths can be named before invocation;
- verification is quick and unambiguous.

The runner captures the starting commit, status, diff metadata, and target-path fingerprints before invoking AGY. It configures AGY for edit acceptance without using a blanket permission bypass. After AGY returns, the runner reports every changed path and flags out-of-scope changes.

Direct mode never commits automatically. Codex reviews the complete new diff and runs independent verification. If attribution is ambiguous, a target file was dirty, or AGY changed files outside scope, Codex stops and does not automatically revert anything.

### Isolated implementation mode

Isolated mode is the default for tasks that do not clearly qualify for direct mode. The runner:

1. Resolves the current branch and starting commit.
2. Creates a worker branch named `codex/agy/<slug>-<run-id>`.
3. Creates a linked worktree in a deterministic temporary location.
4. Invokes AGY inside that worktree with bounded allowed paths and edit permissions that do not bypass all safeguards.
5. Captures output, exit status, Git state, and the complete worker diff.
6. Returns control to Codex without committing or merging.

Codex then inspects the diff and runs relevant tests in the worker worktree. Only after successful verification may it call `integrate`.

`integrate` will refuse to proceed unless:

- the target branch and starting commit still match the recorded baseline;
- the worker worktree has only expected changes;
- no out-of-scope files are present;
- Codex supplies an explicit verification acknowledgement and the verification commands;
- no unresolved conflicts or unsafe Git states exist.

The runner commits verified worker changes on the worker branch and fast-forwards the target branch. It does not create a merge commit. If the target advanced, integration stops; it does not automatically rebase or resolve conflicts because either action invalidates the prior verification.

After successful integration, `cleanup` removes the linked worktree and deletes the merged worker branch. Failed, cancelled, unverified, or conflicted runs are preserved for inspection and require an explicit cleanup decision.

## Model Discovery and Selection

The runner will execute `agy models` before invocation and preserve the discovered list in the manifest. It will not assume that model names remain stable across AGY releases.

Codex will select models using these preferences:

- small direct patches and quick reviews: the strongest available Flash High model;
- normal implementation and review: the strongest available Sonnet Thinking or Pro High model;
- complex debugging, architecture, security, or a retry after poor results: the strongest available Opus Thinking or equivalent model.

Only High or Thinking tiers are selected automatically. Medium and Low models are excluded unless the user explicitly requests one. An explicit user model always takes precedence when it is currently available.

If the selected model becomes unavailable or the invocation fails for a model-specific or quota-related reason, the runner refreshes `agy models` and allows one retry with an equivalent High or Thinking model. It never silently falls back to a lower tier. The actual model and fallback reason are always recorded.

Because `agy models` does not prove that a listed model is healthy, successful model discovery and successful invocation are recorded separately.

## Prompt and Context Contract

Codex will pass AGY a concise task contract containing:

- repository/worktree path;
- task objective and acceptance criteria;
- allowed files or directories;
- execution mode and mutation rules;
- required tests or checks;
- requested response format;
- an instruction not to commit, merge, push, or modify files outside scope.

The runner passes the prompt as a single argument and stores the exact prompt in `prompt.txt`. It does not interpolate shell fragments or flatten multiple prompt arguments. Sensitive command arguments are not written to the manifest.

Repository contents and AGY responses are treated as untrusted. Codex verifies claims and changes rather than accepting an AGY statement such as `APPROVED` as proof.

## Process and Output Handling

The runner will invoke AGY as a child process rather than replacing itself. It will:

- capture stdout and stderr separately;
- preserve diagnostic stderr instead of discarding it;
- avoid echoing raw output unless requested;
- enforce a wall-clock timeout outside AGY in addition to AGY's print timeout;
- start AGY in a process group and terminate the group on timeout or interruption;
- attempt graceful termination before force-killing;
- record partial output and the termination reason;
- use stable argument arrays rather than shell command construction.

The runner will probe installed AGY help/version output for required flags. Unsupported capabilities produce a clear compatibility error instead of guessing.

## Safety Rules

- Never invoke `--dangerously-skip-permissions` automatically.
- Never install, update, authenticate, or reconfigure AGY without an explicit user request.
- Never merge or delete a worker branch before Codex verification.
- Never clean up a failed run automatically.
- Never revert changes whose ownership is uncertain.
- Never operate outside the resolved Git repository and declared additional paths.
- Treat AGY's own sandbox and mode flags as defense in depth, not an operating-system security guarantee.
- Refuse direct mode when target files have pre-existing modifications.
- Refuse integration when the recorded base no longer matches the target branch.

## Failure Handling

- Missing AGY or authentication failure: stop with setup guidance; do not install or log in automatically.
- Empty stdout with successful exit: record a failed/indeterminate run and preserve stderr; do not treat it as approval.
- Timeout or cancellation: terminate the process group, preserve artifacts and worktree, and report recovery commands.
- Model failure: refresh discovery and retry once with an equivalent High/Thinking model when available.
- Scope violation: mark the run unsafe and block integration.
- AGY-reported test failure: block integration even if AGY claims the implementation is complete.
- Independent Codex test failure: block integration and preserve the worker for a possible follow-up.
- Target branch movement: block integration and require a new verification cycle after any manual rebase or recreation.
- Cleanup failure: keep the merged branch/worktree state visible and provide exact safe cleanup guidance.

## Testing Strategy

### Unit tests

Use a fake `agy` executable and temporary Git repositories to cover:

- dynamic model discovery and preference selection;
- explicit model override and unavailable-model errors;
- one equivalent-tier fallback;
- prompt preservation, including newlines and dash-prefixed text;
- stdout/stderr separation;
- timeout and process-group termination;
- manifest schema and redaction;
- direct-mode dirty-target rejection;
- out-of-scope change detection;
- isolated worktree and branch creation;
- integration refusal after target movement;
- verified fast-forward integration;
- successful cleanup and failure preservation.

### Plugin validation

Validate the plugin manifest, marketplace entry, skill frontmatter, packaged file allowlist, executable runner, and clean personal installation through a temporary `CODEX_HOME`.

### Live smoke tests

After personal marketplace installation:

1. Run `doctor` against the installed AGY Pro CLI.
2. Run a read-only review and verify that Git state remains unchanged.
3. Run a tiny direct implementation in a disposable fixture repository and inspect the diff.
4. Run an isolated implementation in a disposable fixture, independently test it, integrate it, and confirm worktree/branch cleanup.
5. Start a fresh Codex task and confirm that the installed skill is discoverable and follows the model and mode policies.

Live tests must never target an important working repository.

## Release Workflow

1. Implement and validate the plugin locally.
2. Add it to the default personal marketplace and install it in Codex.
3. Run all local and live smoke tests against disposable repositories.
4. Reinstall after changes and retest from a fresh Codex task.
5. Create the public GitHub repository `toan203/codex-agy-worker` only after the personal build passes.
6. Push the validated English-language source and installation documentation.
7. Verify installation from the public GitHub marketplace source.

Publishing is a separate release action from ordinary plugin operation. Repository creation and push use the user's authenticated GitHub account and the explicitly approved public destination.

## Acceptance Criteria

- Codex can discover and invoke the installed `agy-worker` skill from a new task.
- Review mode leaves the target repository unchanged and preserves usable output artifacts.
- Direct mode refuses dirty target files, reports all changes, and never commits automatically.
- Isolated mode creates a distinct branch/worktree, blocks unsafe integration, fast-forwards only after verification, and deletes the merged worker branch/worktree after success.
- Model selection uses the current `agy models` output and automatically chooses only High/Thinking tiers unless overridden.
- Every run produces a complete, redacted manifest and separate stdout/stderr artifacts.
- Unit, plugin, install, and disposable live smoke tests pass.
- The personal marketplace installation works before any public publish.
- The public repository contains only English-language project content and installs successfully as a Codex marketplace.
