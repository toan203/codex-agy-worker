# Codex AGY Worker Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix six confirmed safety/correctness defects, add quality-ranked model fallback and opt-in AGY-internal subagents, and align all public/runtime documentation.

**Architecture:** Keep the existing standard-library modules and strengthen their boundaries: `models.py` owns live-model policy, `process.py` owns command execution safety, `gitops.py` owns canonical repository state, and `workflow.py` owns attempts and lifecycle invariants. The runner remains one supervised top-level AGY process; optional AGY-internal subagents share its isolated worktree and are authorized through explicit CLI/manifest fields.

**Tech Stack:** Python 3.10+ standard library, `unittest`, Git, Bash, Codex plugin manifests, AGY CLI 1.1.1-compatible capability probing.

## Global Constraints

- Keep Codex responsible for scope, independent verification, integration, and cleanup.
- Use only Python's standard library in shipped plugin runtime code.
- Never pass `--dangerously-skip-permissions`.
- Never automatically select Medium or Low models, including explicit requests.
- Never fallback after timeout, interruption, workspace mutation, or a detected guard-policy violation.
- Never automatically checkout, rebase, revert, push, or clean failed worker state.
- Enable AGY-internal subagents only for isolated implementation after user opt-in and a positive Codex eligibility decision; cap the prompt contract at three.
- Preserve failed and unsafe artifacts for inspection.
- Update `README.md` and the shipped `SKILL.md` in the same change as behavior.

---

### Task 1: Live model policy, fallback chain, and attempt history

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/models.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/state.py`
- Modify: `tests/fake_agy.py`
- Modify: `tests/test_models.py`
- Modify: `tests/test_direct.py`

**Interfaces:**
- Produces: `model_family(model: str) -> str | None`
- Produces: `fallback_candidates(models: Sequence[str], selected: str) -> list[str]`
- Produces: ordered manifest arrays `attempts` and `skipped_models`.
- Preserves: `select_model(models, task_class, requested=None) -> str`.

- [ ] **Step 1: Write failing model-policy tests**

Add tests asserting the approved defaults and exclusions:

```python
def test_normal_task_prefers_flash_high(self):
    self.assertEqual(select_model(MODELS, "normal"), "Gemini 3.5 Flash (High)")

def test_sonnet_is_explicit_only(self):
    self.assertNotEqual(select_model(MODELS, "normal"), "Claude Sonnet 4.6 (Thinking)")
    self.assertEqual(
        select_model(MODELS, "normal", "Claude Sonnet 4.6 (Thinking)"),
        "Claude Sonnet 4.6 (Thinking)",
    )

def test_medium_and_low_requests_are_rejected(self):
    for model in ("Gemini 3.5 Flash (Medium)", "Gemini 3.5 Flash (Low)"):
        with self.assertRaises(ModelSelectionError):
            select_model([model], "normal", model)
```

- [ ] **Step 2: Write failing fallback-history tests**

Extend the fake AGY executable with JSON-configured per-model exit codes and diagnostics, then assert an Opus quota failure tries Pro and Flash, never Sonnet, and stores one artifact record per attempt:

```python
self.assertEqual(
    [attempt["model"] for attempt in manifest["attempts"]],
    ["Claude Opus 4.6 (Thinking)", "Gemini 3.1 Pro (High)", "Gemini 3.5 Flash (High)"],
)
self.assertIn(
    {"model": "Claude Sonnet 4.6 (Thinking)", "reason": "shared_quota_exhausted"},
    manifest["skipped_models"],
)
```

Also test that Gemini Pro quota still tries Flash and that mutation, timeout, interruption, or guard diagnostics stop the chain.

- [ ] **Step 3: Run focused tests and confirm red state**

Run:

```bash
python3 -m unittest tests.test_models tests.test_direct -v
```

Expected: failures for normal selection, rejected tiers, multi-attempt history, and chain behavior.

- [ ] **Step 4: Implement model classification and approved chains**

Implement case-preserving live-name selection with exact approved categories:

```python
def is_approved_model(model: str) -> bool:
    return "(Thinking)" in model or "(High)" in model

def model_family(model: str) -> str | None:
    if "Opus" in model or "Sonnet" in model:
        return "claude"
    if "Gemini" in model:
        return "gemini"
    return None
```

Select Flash High for small/normal, Opus Thinking for complex, accept Sonnet only through `requested`, and reject Medium/Low requests. Build fallback candidates as Pro High then Flash High for Opus/Sonnet and Flash High for Pro.

- [ ] **Step 5: Replace one fallback with an attempt loop**

Refactor `_run_with_optional_fallback` to allocate immutable `stdout.attempt-N.txt` and `stderr.attempt-N.txt`, refresh live models between attempts, classify quota diagnostics, and stop on unsafe conditions. Return the final `RunResult`, final model, refreshed inventory, `attempts`, and `skipped_models`; populate schema version 2 manifests while retaining a compatibility `fallback` summary.

- [ ] **Step 6: Run focused and full tests**

Run:

```bash
python3 -m unittest tests.test_models tests.test_direct tests.test_cli -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: all model, attempt, CLI, and legacy lifecycle tests pass.

- [ ] **Step 7: Commit model policy**

```bash
git add plugins/codex-agy-worker/scripts/agy_worker_lib tests/fake_agy.py tests/test_models.py tests/test_direct.py
git commit -m "feat: add ranked AGY model fallback"
```

### Task 2: Opt-in AGY-internal subagent contract

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_direct.py`
- Modify: `tests/test_isolated.py`

**Interfaces:**
- Adds CLI flags: `--subagents-user-opt-in`, `--allow-subagents`, `--subagents-reason`.
- Adds `WorkerConfig.subagents_user_opt_in: bool`, `subagents_allowed: bool`, and `subagents_reason: str | None`.
- Adds manifest fields `subagents_user_opt_in`, `subagents_allowed`, `subagents_max`, and `subagents_reason`.

- [ ] **Step 1: Write failing authorization and prompt tests**

Add CLI/workflow tests for rejected review/direct enablement, missing opt-in/reason, eligible isolated enablement, Flash automatic selection, and prompt contents:

```python
self.assertTrue(manifest["subagents_user_opt_in"])
self.assertTrue(manifest["subagents_allowed"])
self.assertEqual(manifest["subagents_max"], 3)
self.assertIn("at most 3 subagents", delegated_prompt)
self.assertIn("must not delegate further", delegated_prompt)
```

- [ ] **Step 2: Run focused tests and confirm red state**

Run:

```bash
python3 -m unittest tests.test_cli tests.test_direct tests.test_isolated -v
```

Expected: parser/config fields and subagent validation are absent.

- [ ] **Step 3: Implement CLI/config validation**

Add the three flags to `start`. Reject `--allow-subagents` unless execution is isolated, opt-in is present, and reason is nonempty. Use a fixed maximum of three. When enabled without an explicit model, select the normal Flash High policy regardless of task class.

- [ ] **Step 4: Implement bounded prompt and manifest fields**

For disabled runs, preserve the existing no-delegation instruction. For enabled isolated runs, instruct main AGY to create no more than three subagents, prevent nested delegation, keep all work inside the shared allowed paths/worktree, and report roles/work items without claiming that Codex controls internal models.

- [ ] **Step 5: Run focused and full tests**

Run:

```bash
python3 -m unittest tests.test_cli tests.test_direct tests.test_isolated -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: all tests pass and disabled runs retain the one-worker contract.

- [ ] **Step 6: Commit subagent policy**

```bash
git add plugins/codex-agy-worker/scripts tests/test_cli.py tests/test_direct.py tests/test_isolated.py
git commit -m "feat: add opt-in AGY subagent contract"
```

### Task 3: Harden Git guard command execution

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/process.py`
- Modify: `tests/test_process.py`

**Interfaces:**
- Preserves: `create_command_guards(paths: RunPaths, workspace: Path) -> dict[str, str]`.
- Produces: guard exit code 97 for pager, external-diff, and textconv hooks.

- [ ] **Step 1: Write failing marker-file tests**

Use the generated guard in a disposable repository and attempt:

```python
["git", "grep", "--open-files-in-pager=sh -c 'touch marker'", "needle"]
["git", "grep", "-Osh -c 'touch marker'", "needle"]
["git", "diff", "--ext-diff"]
["git", "show", "--textconv", "HEAD"]
```

Assert exit code 97 and that no marker exists. Keep positive tests for ordinary `status`, `diff`, `log`, and `grep`.

- [ ] **Step 2: Run guard tests and confirm red state**

Run:

```bash
python3 -m unittest tests.test_process.ProcessTests.test_command_guards_allow_git_inspection_and_block_remote_writes -v
```

Expected: pager execution currently succeeds or dangerous options reach real Git.

- [ ] **Step 3: Implement per-command option rejection and inert environment**

Reject attached and separate pager forms plus `--ext-diff` and `--textconv`. Before `os.execv`, set `GIT_PAGER=cat`, `PAGER=cat`, and remove `GIT_EXTERNAL_DIFF`. Preserve all existing global-option and remote-CLI blocks.

- [ ] **Step 4: Run process and full tests**

Run:

```bash
python3 -m unittest tests.test_process -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: marker tests and all existing process tests pass.

- [ ] **Step 5: Commit guard hardening**

```bash
git add plugins/codex-agy-worker/scripts/agy_worker_lib/process.py tests/test_process.py
git commit -m "fix: block Git inspection command hooks"
```

### Task 4: Canonical fingerprint and path safety

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/gitops.py`
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `tests/test_isolated.py`
- Modify: `tests/test_direct.py`

**Interfaces:**
- Preserves: `diff_fingerprint(repo: Path) -> str`.
- Adds: `UnsupportedDirtyPath(GitOperationError)` for directory entries.

- [ ] **Step 1: Write failing canonical-state tests**

Add tests that compare fingerprints before/after staging a new file, distinguish content/deletion/executable-bit/symlink changes, stream a large file, reject a nested repository with `UnsupportedDirtyPath`, and allow `scope_violations(["src/app.py"], ["."]) == []`.

- [ ] **Step 2: Write failing relative-worktree and new-file integration tests**

Start an isolated worker with `worktree_root=Path("relative-workers")`; assert the manifest stores an absolute worker path and cleanup removes the registered worktree. Add a worker that creates a new allowed file, verify it, integrate it, and assert success.

- [ ] **Step 3: Run focused tests and confirm red state**

Run:

```bash
python3 -m unittest tests.test_isolated tests.test_direct -v
```

Expected: failures for staging stability, nested directory handling, dot scope, relative root, and new-file integration.

- [ ] **Step 4: Implement canonical streaming fingerprints**

Iterate sorted dirty paths and hash path, entry type, Git-relevant executable bit, and streamed content/link target/deletion sentinel. Raise `UnsupportedDirtyPath` for directories. Do not use Git patch text as fingerprint input.

- [ ] **Step 5: Implement root scope and absolute worktree paths**

Treat an allowed root of `.` as matching every repository-relative path. Resolve a configured worktree root before joining the run ID, creating directories, invoking Git, or storing the manifest.

- [ ] **Step 6: Run focused and full tests**

Run:

```bash
python3 -m unittest tests.test_isolated tests.test_direct -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: all fingerprint, path, and lifecycle tests pass.

- [ ] **Step 7: Commit repository-state fixes**

```bash
git add plugins/codex-agy-worker/scripts/agy_worker_lib/gitops.py plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py tests/test_isolated.py tests/test_direct.py
git commit -m "fix: stabilize verified worker state"
```

### Task 5: Exact-branch integration invariant

**Files:**
- Modify: `plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py`
- Modify: `tests/test_isolated.py`

**Interfaces:**
- Preserves: `integrate(repo: Path, run_id: str, commit_message: str) -> None`.
- Raises: `TargetMoved` when the target worktree is not on the recorded branch.

- [ ] **Step 1: Write the failing wrong-branch regression test**

Create a worker from `feature`, switch the target worktree to another branch at the same starting commit, record verification, and assert:

```python
with self.assertRaises(TargetMoved):
    integrate(self.repo, run_id, "feat: worker change")
self.assertEqual(self.git("rev-parse", "feature"), starting_commit)
```

- [ ] **Step 2: Run the test and confirm current unsafe success**

Run:

```bash
python3 -m unittest tests.test_isolated.IsolatedWorkflowTests.test_active_branch_change_blocks_integration -v
```

Expected: FAIL because integration fast-forwards the currently checked-out branch.

- [ ] **Step 3: Add exact active-branch validation**

After `capture_baseline(target)`, compare `current_target.branch` with `manifest["target_branch"]` and raise `TargetMoved("Target worktree is no longer on the recorded branch")` before any worker staging or commit.

- [ ] **Step 4: Run isolated and full tests**

Run:

```bash
python3 -m unittest tests.test_isolated -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

Expected: wrong-branch and target-movement tests pass; successful exact-branch integration still fast-forwards.

- [ ] **Step 5: Commit branch invariant**

```bash
git add plugins/codex-agy-worker/scripts/agy_worker_lib/workflow.py tests/test_isolated.py
git commit -m "fix: integrate only into recorded target branch"
```

### Task 6: Runtime contract, public documentation, and complete validation

**Files:**
- Modify: `plugins/codex-agy-worker/skills/agy-worker/SKILL.md`
- Modify: `README.md`
- Modify: `tests/test_skill_contract.py`
- Modify: `scripts/test-live.sh`

**Interfaces:**
- Documents all model, subagent, guard, fingerprint, branch, recovery, and verification behavior implemented by Tasks 1-5.

- [ ] **Step 1: Write failing skill-contract assertions**

Require the shipped skill to mention Flash for small/normal, Opus for complex, Sonnet explicit-only, no Medium/Low, ranked attempts, exact active branch, stable fingerprint, nested-repository refusal, user opt-in, isolated-only subagents, cap three, and main-AGY ownership.

- [ ] **Step 2: Run the contract test and confirm red state**

Run:

```bash
python3 -m unittest tests.test_skill_contract -v
```

Expected: FAIL because current docs describe the old selection/fallback and single-worker contract.

- [ ] **Step 3: Update shipped skill and README**

Document the exact CLI flags, selection/fallback tables, quota behavior, attempt artifacts, safety invariants, subagent authorization rules, and recovery behavior. Keep the instruction to discover live names rather than embedding a complete static inventory.

- [ ] **Step 4: Extend disposable live smoke coverage**

Keep review/direct/isolated fixtures and add assertions that the manifest contains schema version 2 attempt fields. Do not enable AGY-internal subagents in unattended live smoke tests because the CLI cannot expose structured subagent telemetry.

- [ ] **Step 5: Run deterministic validation**

Run:

```bash
scripts/validate.sh
scripts/validate-install.sh
```

Expected: all unit/contract/plugin/install checks pass. If official validators are unavailable, the script must report that skip while all remaining checks pass.

- [ ] **Step 6: Run disposable live validation**

Run:

```bash
scripts/test-live.sh all
```

Expected: review leaves its fixture unchanged, direct produces only its allowed diff, isolated verifies/integrates/cleans successfully, and every fixture is disposable.

- [ ] **Step 7: Commit documentation and validation**

```bash
git add README.md plugins/codex-agy-worker/skills/agy-worker/SKILL.md tests/test_skill_contract.py scripts/test-live.sh docs/superpowers/plans/2026-07-12-codex-agy-worker-hardening.md
git commit -m "docs: document hardened AGY worker contract"
```
