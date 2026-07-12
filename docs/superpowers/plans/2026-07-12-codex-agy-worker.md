# Codex AGY Worker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build, validate, personally install, live-test, and publicly publish a Codex plugin that safely delegates review and implementation work to the local AGY CLI.

**Architecture:** A compact Python standard-library runner exposes lifecycle commands and stores file-backed run manifests under the repository Git common directory. A Codex skill supervises model selection, direct versus isolated execution, diff review, independent testing, integration, and cleanup; Codex remains the final authority.

**Tech Stack:** Python 3.10+ standard library, Bash, Git, Codex plugin/marketplace manifests, `unittest`, AGY CLI 1.1.1+ compatible capability probing, GitHub CLI.

## Global Constraints

- Write all repository source, tests, CLI text, skill instructions, and documentation in English.
- Never invoke `agy --dangerously-skip-permissions` automatically.
- Discover models from `agy models` for every new run; automatically select only High or Thinking tiers unless explicitly overridden.
- Direct mode never commits automatically.
- Isolated mode never commits, integrates, or cleans up before independent Codex verification.
- Integration must be fast-forward only and must fail if the target branch moved.
- Preserve failed, cancelled, unsafe, and unverified runs for inspection.
- Use only the Python standard library in the shipped runtime.
- Develop and smoke-test through the personal marketplace before public GitHub publication.

## File Map

- `plugins/codex-agy-worker/.codex-plugin/plugin.json`: Codex plugin manifest and UI metadata.
- `plugins/codex-agy-worker/skills/agy-worker/SKILL.md`: runtime workflow, mode policy, model policy, and verification contract.
- `plugins/codex-agy-worker/scripts/agy_worker.py`: executable CLI entry point and command routing.
- `plugins/codex-agy-worker/scripts/agy_worker_lib/models.py`: AGY discovery, capability probing, selection, and fallback.
- `plugins/codex-agy-worker/scripts/agy_worker_lib/process.py`: bounded subprocess execution and process-group termination.
- `plugins/codex-agy-worker/scripts/agy_worker_lib/state.py`: manifest schema, atomic JSON writes, artifact paths, and updates.
- `plugins/codex-agy-worker/scripts/agy_worker_lib/gitops.py`: Git queries, direct baselines, worktrees, scope checks, integration, and cleanup.
- `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`: review/direct/isolated orchestration.
- `.agents/plugins/marketplace.json`: marketplace entry for local and GitHub installation.
- `tests/fake_agy.py`: controllable AGY test double.
- `tests/test_models.py`: model discovery/selection tests.
- `tests/test_process.py`: output, timeout, and signal tests.
- `tests/test_direct.py`: direct-mode guardrail tests.
- `tests/test_isolated.py`: worktree, integration, and cleanup tests.
- `tests/test_cli.py`: command/output and manifest contract tests.
- `scripts/validate.sh`: deterministic source and unit validation.
- `scripts/validate-install.sh`: temporary-`CODEX_HOME` installation smoke test.
- `scripts/test-live.sh`: disposable-repository live AGY smoke harness.
- `README.md`, `LICENSE`: public installation, usage, safety boundaries, and MIT license.

---

### Task 1: Plugin scaffold, state schema, and dynamic model discovery

**Files:**
- Create: `.agents/plugins/marketplace.json`
- Create: `plugins/codex-agy-worker/.codex-plugin/plugin.json`
- Create: `plugins/codex-agy-worker/scripts/agy_worker.py`
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/__init__.py`
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/state.py`
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/models.py`
- Create: `tests/fake_agy.py`
- Create: `tests/test_models.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Produces: `discover_models(agy_bin: str) -> list[str]`
- Produces: `select_model(models: Sequence[str], task_class: str, requested: str | None) -> str`
- Produces: `probe_capabilities(agy_bin: str) -> CapabilitySet`
- Produces: `RunPaths.create(git_common_dir: Path, run_id: str) -> RunPaths`
- Produces: `write_manifest(path: Path, data: Mapping[str, object]) -> None`
- Produces: CLI commands `doctor` and `models`.

- [ ] **Step 1: Generate the plugin scaffold with the official helper**

Run from `/Users/toannm/.codex/skills/.system/plugin-creator`:

```bash
python3 scripts/create_basic_plugin.py codex-agy-worker \
  --path /Users/toannm/Documents/Codex/2026-07-12/new-chat/outputs/codex-agy-worker/plugins \
  --marketplace-path /Users/toannm/Documents/Codex/2026-07-12/new-chat/outputs/codex-agy-worker/.agents/plugins/marketplace.json \
  --with-skills --with-scripts --with-marketplace
```

Expected: plugin and marketplace manifests are created without placeholder values.

- [ ] **Step 2: Write failing model-selection and manifest tests**

Add tests that use a fake executable returning this changing inventory:

```python
MODELS = [
    "Gemini 3.5 Flash (High)",
    "Gemini 3.1 Pro (High)",
    "Claude Sonnet 4.6 (Thinking)",
    "Claude Opus 4.6 (Thinking)",
]

def test_small_task_prefers_flash_high(self):
    self.assertEqual(select_model(MODELS, "small", None), "Gemini 3.5 Flash (High)")

def test_complex_task_prefers_opus_thinking(self):
    self.assertEqual(select_model(MODELS, "complex", None), "Claude Opus 4.6 (Thinking)")

def test_never_automatically_selects_medium(self):
    with self.assertRaises(ModelSelectionError):
        select_model(["Gemini 3.5 Flash (Medium)"], "small", None)

def test_requested_current_model_wins(self):
    self.assertEqual(select_model(MODELS, "normal", MODELS[1]), MODELS[1])
```

Also assert that `doctor --json` reports AGY version, required flags, live models, Git availability, and a nonzero status when a required capability is absent.

- [ ] **Step 3: Run the tests and confirm the expected import failures**

Run:

```bash
python3 -m unittest tests.test_models tests.test_cli -v
```

Expected: FAIL because `agy_worker_lib.models`, manifest helpers, and CLI commands do not exist.

- [ ] **Step 4: Implement state, capability, and model modules**

Implement immutable capability data and deterministic selection categories:

```python
@dataclass(frozen=True)
class CapabilitySet:
    version: str
    has_print: bool
    has_print_timeout: bool
    has_model: bool
    has_mode: bool
    has_sandbox: bool

def select_model(models, task_class, requested=None):
    available = [model.strip() for model in models if model.strip()]
    if requested:
        if requested not in available:
            raise ModelSelectionError(f"Requested model is unavailable: {requested}")
        return requested
    eligible = [m for m in available if "(High)" in m or "(Thinking)" in m]
    predicates = {
        "small": (lambda m: "Flash" in m and "(High)" in m),
        "normal": (lambda m: ("Sonnet" in m and "(Thinking)" in m) or ("Pro" in m and "(High)" in m)),
        "complex": (lambda m: "Opus" in m and "(Thinking)" in m),
    }
    for model in eligible:
        if predicates[task_class](model):
            return model
    if eligible:
        return eligible[0]
    raise ModelSelectionError("No High or Thinking AGY model is available")
```

Implement atomic manifests by writing JSON to a sibling temporary file, flushing and `os.fsync`-ing it, then replacing the destination with `os.replace`.

- [ ] **Step 5: Implement the executable CLI and doctor output**

Use `argparse` subcommands, resolve imports relative to the installed script, return stable exit codes, and keep JSON on stdout with diagnostics on stderr. `doctor --json` must call `agy --version`, `agy --help`, and `agy models` without modifying configuration.

- [ ] **Step 6: Run focused tests and validate manifests**

Run:

```bash
python3 -m unittest tests.test_models tests.test_cli -v
python3 /Users/toannm/.codex/skills/.system/plugin-creator/scripts/validate_plugin.py plugins/codex-agy-worker
```

Expected: all focused tests pass and plugin validation reports success.

- [ ] **Step 7: Commit the scaffold and discovery layer**

```bash
git add .agents plugins tests
git commit -m "feat: scaffold AGY worker and dynamic model discovery"
```

---

### Task 2: Bounded AGY process execution and artifact capture

**Files:**
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/process.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/state.py`
- Create: `tests/test_process.py`
- Modify: `tests/fake_agy.py`

**Interfaces:**
- Consumes: `RunPaths`, `write_manifest`, `CapabilitySet`, selected model.
- Produces: `RunResult(exit_code, timed_out, interrupted, duration_seconds, stdout_path, stderr_path)`.
- Produces: `run_agy(command: Sequence[str], paths: RunPaths, timeout_seconds: float) -> RunResult`.

- [ ] **Step 1: Write failing output and timeout tests**

Cover separate stdout/stderr, empty successful stdout, multiline prompt preservation, dash-prefixed prompts, timeout termination, partial output retention, and a child process that ignores `SIGTERM`.

```python
def test_captures_stdout_and_stderr_separately(self):
    result = run_agy(self.fake_command("split-output"), self.paths, 5)
    self.assertEqual(self.paths.stdout.read_text(), "answer\n")
    self.assertEqual(self.paths.stderr.read_text(), "diagnostic\n")
    self.assertEqual(result.exit_code, 0)

def test_timeout_kills_process_group_and_preserves_partial_output(self):
    result = run_agy(self.fake_command("spawn-and-hang"), self.paths, 0.2)
    self.assertTrue(result.timed_out)
    self.assertIn("started", self.paths.stdout.read_text())
```

- [ ] **Step 2: Run the tests and verify missing implementation failures**

```bash
python3 -m unittest tests.test_process -v
```

Expected: FAIL because `run_agy` and `RunResult` do not exist.

- [ ] **Step 3: Implement process-group execution**

Use `subprocess.Popen(..., start_new_session=True)` with file handles for stdout/stderr. On timeout or `KeyboardInterrupt`, send `SIGTERM` to the process group, wait up to five seconds, then send `SIGKILL`. Return partial artifacts and a termination reason. Never construct a shell command string.

- [ ] **Step 4: Add the internal AGY timeout and exact prompt argument**

Build argument arrays in this order:

```python
[
    agy_bin,
    "--model", selected_model,
    "--mode", agy_mode,
    "--sandbox",
    *add_dir_args,
    "--print", prompt,
    "--print-timeout", format_duration(internal_timeout_seconds),
]
```

Use capability probing to omit only optional `--sandbox`; reject missing print, timeout, model, or mode support.

- [ ] **Step 5: Run process and regression tests**

```bash
python3 -m unittest tests.test_process tests.test_models tests.test_cli -v
```

Expected: all tests pass with no surviving fake child process.

- [ ] **Step 6: Commit bounded execution**

```bash
git add plugins/codex-agy-worker/scripts tests
git commit -m "feat: add bounded AGY process execution"
```

---

### Task 3: Review and direct implementation workflows

**Files:**
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/gitops.py`
- Create: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker.py`
- Create: `tests/test_direct.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- Produces: `GitBaseline(commit, branch, status_entries, path_hashes)`.
- Produces: `start_review(...) -> Path` and `start_direct(...) -> Path`, returning the manifest path.
- Produces: CLI `start --kind review|implement --execution review|direct` and `inspect RUN_ID`.

- [ ] **Step 1: Write failing review/direct guardrail tests**

Create temporary Git repositories and assert:

```python
def test_direct_rejects_dirty_allowed_file(self):
    self.repo.write("src/app.py", "user change\n")
    with self.assertRaises(UnsafeRepositoryState):
        start_direct(self.repo.path, ["src/app.py"], self.prompt, self.config)

def test_direct_flags_out_of_scope_changes(self):
    manifest = self.run_fake_direct(changes={"src/app.py": "ok", "README.md": "bad"})
    self.assertEqual(manifest["scope_violations"], ["README.md"])
    self.assertEqual(manifest["status"], "unsafe")

def test_review_fails_if_repository_changes(self):
    manifest = self.run_fake_review(changes={"unexpected.txt": "bad"})
    self.assertEqual(manifest["status"], "unsafe")
```

- [ ] **Step 2: Run tests and verify missing workflow failures**

```bash
python3 -m unittest tests.test_direct -v
```

Expected: FAIL because Git baselines and review/direct workflows do not exist.

- [ ] **Step 3: Implement Git baselines and scope checks**

Use `git -C <repo>` argument arrays. Resolve the top level and common directory, require a branch for implementation, parse `git status --porcelain=v1 -z`, and fingerprint allowed paths before invocation. Compare the complete before/after status while preserving pre-existing unrelated changes. Never call reset, checkout, restore, clean, or stash.

- [ ] **Step 4: Implement review and direct starts**

Review uses AGY plan mode and records mutation as unsafe. Direct mode rejects dirty allowed paths, requires at least one normalized repository-relative allowed path, uses accept-edits mode, and never commits. Both write the exact prompt and manifest before invocation, then atomically update final state.

- [ ] **Step 5: Implement concise inspection**

`inspect RUN_ID --json` prints the full manifest. Default inspection prints status, model, duration, exit state, changed paths, scope violations, artifact paths, and `git diff --stat`; raw AGY output remains file-backed unless `--show-output` is supplied.

- [ ] **Step 6: Run direct and complete unit suites**

```bash
python3 -m unittest tests.test_direct -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: all tests pass; temporary repositories retain intentional user changes.

- [ ] **Step 7: Commit review/direct workflows**

```bash
git add plugins/codex-agy-worker/scripts tests
git commit -m "feat: add review and direct AGY workflows"
```

---

### Task 4: Isolated worktree lifecycle, verification gate, integration, and cleanup

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/gitops.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker.py`
- Create: `tests/test_isolated.py`

**Interfaces:**
- Produces: `start_isolated(...) -> Path`.
- Produces: `record_verification(run_id: str, commands: Sequence[str]) -> None`.
- Produces: `integrate(run_id: str, commit_message: str) -> None`.
- Produces: `cleanup(run_id: str) -> None`.
- Produces: CLI execution `isolated` plus commands `verify`, `integrate`, and `cleanup`.

- [ ] **Step 1: Write failing isolated lifecycle tests**

Cover branch/worktree creation, no automatic commit, verification requirement, scope violations, target movement, fast-forward integration, cleanup, and failed-run preservation.

```python
def test_integration_requires_verification(self):
    run_id = self.start_isolated_change()
    with self.assertRaises(VerificationRequired):
        integrate(run_id, "feat: worker change")

def test_target_movement_blocks_integration(self):
    run_id = self.start_isolated_change()
    self.record_verification(run_id, ["python3 -m unittest"])
    self.advance_target_branch()
    with self.assertRaises(TargetMoved):
        integrate(run_id, "feat: worker change")

def test_success_fast_forwards_then_cleans_worker(self):
    run_id = self.start_isolated_change()
    self.record_verification(run_id, ["python3 -m unittest"])
    integrate(run_id, "feat: worker change")
    cleanup(run_id)
    self.assertFalse(self.worker_path.exists())
    self.assertFalse(self.branch_exists(self.worker_branch))
```

- [ ] **Step 2: Run isolated tests and verify failures**

```bash
python3 -m unittest tests.test_isolated -v
```

Expected: FAIL because isolated lifecycle functions are missing.

- [ ] **Step 3: Implement worker branch and worktree creation**

Create `codex/agy/<slug>-<run-id>` at the recorded commit and a deterministic directory under `${TMPDIR:-/tmp}/codex-agy-worker/<repo-hash>/<run-id>`. Reject detached HEAD, unborn branches, existing names, or ambiguous repository state. Invoke AGY with the worktree as its working directory.

- [ ] **Step 4: Implement the verification record**

Require one or more exact commands plus an explicit `--passed` flag. Record the current worker diff hash with the commands and timestamp. Integration must reject verification if the diff hash changes afterward.

- [ ] **Step 5: Implement safe integration**

Recheck the target ref equals the starting commit, worker paths are in scope, verification matches the current diff, and the worker has changes. Stage only recorded in-scope paths in the worker, commit there, and execute `git merge --ff-only <worker-branch>` from the target worktree. Record the commit hash and integrated status.

- [ ] **Step 6: Implement explicit cleanup**

Allow cleanup only after integration unless `--force-failed` is explicitly supplied. Remove the linked worktree with normal `git worktree remove` and delete the fully merged branch with `git branch -d`. Never use forced worktree removal or `git branch -D` in the default path.

- [ ] **Step 7: Run isolated and complete unit suites**

```bash
python3 -m unittest tests.test_isolated -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: all tests pass and `git worktree list --porcelain` has no leaked fixture worktrees.

- [ ] **Step 8: Commit the isolated lifecycle**

```bash
git add plugins/codex-agy-worker/scripts tests
git commit -m "feat: add isolated AGY worker lifecycle"
```

---

### Task 5: Codex skill, public documentation, and deterministic validation

**Files:**
- Create: `plugins/codex-agy-worker/skills/agy-worker/SKILL.md`
- Create: `README.md`
- Create: `LICENSE`
- Create: `plugins/codex-agy-worker/LICENSE`
- Create: `scripts/validate.sh`
- Create: `scripts/validate-install.sh`
- Modify: `plugins/codex-agy-worker/.codex-plugin/plugin.json`
- Modify: `.agents/plugins/marketplace.json`
- Create: `tests/test_skill_contract.py`

**Interfaces:**
- Consumes: all runner CLI commands and manifest fields.
- Produces: an auto-triggering `agy-worker` skill and installable marketplace plugin.

- [ ] **Step 1: Write failing skill-contract tests**

Assert that the skill description triggers on AGY delegation, review, worker implementation, direct mode, and isolated mode. Assert that the body requires live model discovery, High/Thinking automatic selection, dirty-target rejection, Codex diff review, independent tests, fast-forward integration, and successful cleanup.

- [ ] **Step 2: Run the contract test and verify failure**

```bash
python3 -m unittest tests.test_skill_contract -v
```

Expected: FAIL because the final skill does not exist.

- [ ] **Step 3: Write the concise runtime skill**

Keep `SKILL.md` under 500 lines, use imperative instructions, resolve the runner from the installed skill path, and describe the exact lifecycle without duplicating public installation documentation. Include stop conditions and commands for inspecting preserved failed runs.

- [ ] **Step 4: Write README and licenses**

Document requirements, personal/GitHub marketplace installation, review/direct/isolated examples, dynamic model policy, run artifacts, safety boundaries, validation, known platform assumptions, and uninstall/cleanup. Copy the MIT license byte-for-byte into the plugin package.

- [ ] **Step 5: Implement deterministic validation scripts**

`validate.sh` must run JSON parsing, Python compilation, `bash -n`, plugin validation, skill validation, file allowlist checks, and the entire `unittest` suite. `validate-install.sh` must use a temporary `CODEX_HOME`, add the repository marketplace, install the plugin, locate the cached plugin, and run installed `doctor` with a fake AGY.

- [ ] **Step 6: Run all validation**

```bash
scripts/validate.sh
scripts/validate-install.sh
```

Expected: both scripts exit 0 and report their installed cache path.

- [ ] **Step 7: Commit the finished plugin package**

```bash
git add .agents plugins scripts tests README.md LICENSE
git commit -m "feat: package Codex AGY worker plugin"
```

---

### Task 6: Personal marketplace installation and disposable live AGY smoke tests

**Files:**
- Create: `scripts/test-live.sh`
- Modify: `README.md`
- Modify: tests or runtime files only for defects demonstrated by smoke tests.

**Interfaces:**
- Consumes: packaged plugin, authenticated AGY Pro CLI, personal marketplace.
- Produces: validated personal installation and live-test evidence.

- [ ] **Step 1: Implement the disposable live-test harness**

Create a temporary Git repository containing a tiny Python function and `unittest` test. Provide subcommands or flags for read-only review, direct change, and isolated change. Print the temporary path before running and preserve it on failure; remove it on success.

- [ ] **Step 2: Validate source before installation**

```bash
scripts/validate.sh
scripts/validate-install.sh
```

Expected: all deterministic checks pass.

- [ ] **Step 3: Install into the default personal marketplace**

Use the plugin-creator personal marketplace flow to place/update the plugin under the default personal plugin directory and update `~/.agents/plugins/marketplace.json`. Validate the generated marketplace and install with the current Codex CLI. Do not hand-edit an existing marketplace entry during iteration; use the cachebuster/update helper.

- [ ] **Step 4: Run live doctor and read-only review**

Run installed `doctor --json`, confirm only High/Thinking models are eligible, invoke a review on the disposable fixture, and confirm byte-for-byte that Git status/diff did not change.

- [ ] **Step 5: Run a tiny live direct implementation**

Ask AGY to make one localized function change in one clean allowed file. Inspect the complete diff, run the fixture test independently, and confirm no automatic commit exists.

- [ ] **Step 6: Run a tiny live isolated implementation**

Ask AGY to implement one bounded change in a worker worktree. Inspect the diff, independently run the fixture tests, record verification, integrate by fast-forward, clean up, and confirm the worker branch/worktree no longer exists.

- [ ] **Step 7: Revalidate after any smoke-test fix**

```bash
scripts/validate.sh
scripts/validate-install.sh
```

Expected: deterministic checks and all live smoke modes pass.

- [ ] **Step 8: Commit live-test support and fixes**

```bash
git add scripts README.md plugins tests
git commit -m "test: add live AGY worker smoke coverage"
```

---

### Task 7: Final review and public GitHub marketplace publication

**Files:**
- Modify: release-facing files only when final review finds a demonstrated issue.

**Interfaces:**
- Consumes: fully tested personal plugin and authenticated GitHub account `toan203`.
- Produces: public repository `https://github.com/toan203/codex-agy-worker` and verified public installation.

- [ ] **Step 1: Run verification-before-completion checks**

```bash
scripts/validate.sh
scripts/validate-install.sh
scripts/test-live.sh all
git status --short
git log --oneline --decorate -10
```

Expected: all checks pass, the worktree is clean, and commits are intentional.

- [ ] **Step 2: Perform a final code and security review**

Review process execution, path normalization, manifest redaction, Git commands, integration invariants, cleanup conditions, prompt construction, and marketplace packaging. Fix only confirmed issues and rerun Step 1 after changes.

- [ ] **Step 3: Confirm GitHub identity and repository availability**

```bash
gh auth status
gh repo view toan203/codex-agy-worker
```

Expected: authentication belongs to or can publish under `toan203`; `gh repo view` reports not found before creation or shows the explicitly intended repository.

- [ ] **Step 4: Create and push the public repository**

```bash
gh repo create toan203/codex-agy-worker --public --source=. --remote=origin --push \
  --description "Use Antigravity CLI as a supervised Codex review and coding worker."
```

Expected: the public repository is created and `main` is pushed.

- [ ] **Step 5: Verify public marketplace installation in a temporary Codex home**

```bash
tmp_home="$(mktemp -d)"
CODEX_HOME="$tmp_home" codex plugin marketplace add toan203/codex-agy-worker --ref main
CODEX_HOME="$tmp_home" codex plugin add codex-agy-worker@codex-agy-worker
CODEX_HOME="$tmp_home" codex plugin list
rm -rf "$tmp_home"
```

Expected: the public marketplace and plugin install successfully and appear in the plugin list.

- [ ] **Step 6: Report publication and installation commands**

Provide the GitHub URL, tested commit hash, personal installation status, live smoke-test results, public installation verification, and concise usage examples. Include Codex app View/Share links using the installed marketplace path when applicable.
