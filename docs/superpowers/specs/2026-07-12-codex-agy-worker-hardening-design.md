# Codex AGY Worker Hardening Design

## Summary

Harden the existing `codex-agy-worker` plugin after two independent AGY reviews and local reproductions identified six concrete security or correctness defects. The update also replaces the current single arbitrary fallback with a quality-ranked, multi-attempt model policy that reflects AGY quota behavior.

Codex remains the supervisor. AGY output, diffs, and claimed test results stay untrusted; integration remains verification-gated and fast-forward-only. The shipped runtime continues to use only the Python standard library.

## Goals

- Prevent allowlisted Git inspection commands from launching external commands.
- Make verification fingerprints stable across untracked, staged, and tracked representations of the same working-tree change.
- Reject unsupported nested repository directory entries safely instead of crashing or accepting an unverifiable sentinel.
- Integrate an isolated worker only into the exact branch from which it was created.
- Resolve custom worktree roots consistently and avoid orphaned worktrees.
- Treat `--allow .` as permission for the repository root.
- Select and fall back between live AGY models using the approved quality and quota policy.
- Preserve every model attempt as an inspectable artifact and manifest record.
- Allow bounded AGY-internal subagents for heavy isolated implementation only after user opt-in and a Codex eligibility decision.
- Update public and runtime documentation to match the implemented behavior.

## Non-goals

- Providing an operating-system security sandbox for AGY.
- Supporting Medium or Low models, including explicit requests.
- Automatically rebasing, checking out, or repairing a target branch that moved.
- Supporting nested Git repositories or new submodules as worker output in this update.
- Adding user-configurable ranking files or a general model-provider orchestration framework.
- Giving Codex direct lifecycle, model, or reasoning control over AGY-internal subagents when AGY CLI exposes no such structured capability.
- Changing direct-versus-isolated mode selection rules beyond the confirmed defects.

## Confirmed Defects

The update addresses these locally reproduced failures:

1. `git grep -O/--open-files-in-pager` can execute a command through the generated Git guard.
2. `diff_fingerprint()` changes after a new file is staged, blocking valid isolated integration.
3. `integrate()` fast-forwards whichever branch is currently checked out instead of requiring the recorded target branch.
4. A relative `--worktree-root` is resolved differently by Git and Python and can leave an orphaned worktree.
5. An allowed root of `.` rejects every repository-relative changed path.
6. An untracked nested Git repository is returned as a directory entry and makes `diff_fingerprint()` raise `IsADirectoryError`.

## Model Policy

### Automatic selection

The runner discovers the current inventory with `agy models` for every run. It then uses these defaults:

| Task class | Automatic model |
| --- | --- |
| `small` | strongest available Gemini Flash High |
| `normal` | strongest available Gemini Flash High |
| `complex` | strongest available Claude Opus Thinking |

For `small` and `normal`, absence of a live Gemini Flash High model is a clear selection failure unless the user explicitly requested another approved live model. For `complex`, an unavailable Opus is skipped and initial selection continues through Gemini Pro High and then Gemini Flash High. Medium and Low models are never eligible.

Claude Sonnet Thinking is excluded from automatic selection and automatic fallback because it shares the same effective quota pool as Opus. Sonnet remains valid when the user explicitly requests its exact live model name.

### Fallback order

The approved automatic chains are:

```text
Opus Thinking   -> Gemini Pro High -> Gemini Flash High -> fail
Sonnet Thinking -> Gemini Pro High -> Gemini Flash High -> fail
Gemini Pro High -> Gemini Flash High -> fail
Gemini Flash High -> fail
```

Only currently listed models whose names match an approved family and `Thinking` or `High` tier are candidates. Medium and Low are always excluded, including when explicitly requesting one; this tightens the previous policy.

Each model is attempted at most once. Before a fallback attempt, the runner refreshes `agy models` and removes candidates that are no longer live.

Fallback is permitted only after a nonzero exit when the attempt did not time out, was not interrupted, and made no workspace change. Any mutation, timeout, or interruption ends the chain immediately.

Quota classification affects skipping:

- An Opus or Sonnet quota failure exhausts the Claude/other quota pool, so no other Claude model is attempted.
- A Gemini Pro quota failure does not eliminate Gemini Flash because Flash has a distinct, larger usable credit allocation.
- A non-quota failure removes only the failed model.

Quota classification is based on the captured AGY diagnostic text. Unknown diagnostics are treated as ordinary nonzero failures rather than quota failures. Classification changes candidate selection only; it never converts a failed attempt into success.

### Attempt artifacts and manifest

Every invocation receives separate immutable stdout and stderr artifacts, named by attempt number. The manifest records:

- `requested_model`: exact user selection, or null for automatic selection;
- `selected_model`: the model that ultimately completed successfully, or the final attempted model when the run fails;
- `attempts`: ordered records containing model, timestamps, duration, exit code, timeout/interruption flags, empty-output state, diagnostic classification, workspace-change state, and artifact paths;
- `skipped_models`: model plus the reason it was not attempted, such as shared quota exhaustion, disallowed tier, no longer live, or already attempted.

The existing top-level `fallback` field remains readable for schema compatibility but is no longer the authoritative history. New manifests use a schema version increment and derive any compatibility summary from `attempts`.

## Opt-in AGY Subagents

AGY-internal subagents are disabled by default. A user must opt in for the current task before Codex may enable them. The opt-in grants Codex permission to decide whether subagents are appropriate; it does not force Codex to enable them.

Codex may enable subagents only when all of these rules hold:

- execution mode is `isolated` implementation;
- the workload is heavy enough to benefit from parallel implementation;
- the task can be partitioned into at least two independent work items with low file overlap;
- allowed paths remain explicit and bounded;
- focused and final independent verification commands are known;
- the task is not predominantly sequential work around one shared implementation hotspot.

When subagents are enabled, automatic model selection uses Gemini Flash High regardless of the normal task-class default. An exact approved model requested by the user still takes precedence. The main AGY process may create at most three subagents and must not allow those subagents to delegate further.

Codex controls the main AGY model and reasoning tier through the root `--model` argument. The main AGY process controls task decomposition, subagent roles, coordination, and aggregation. AGY CLI 1.1.1 does not expose structured per-subagent lifecycle, model, or reasoning controls, so the runner does not claim to enforce those details. The prompt asks main AGY to choose subagent agents or reasoning levels when supported and to report the actual choices when observable.

All AGY subagents share the same isolated worktree, allowed paths, sanitized environment, Git guard, timeout, and no-commit/no-push contract. Main AGY must report the number of subagents used, each role or work item, and the combined tests it ran. Codex still treats the result as one untrusted worker output: it reviews the complete final diff and independently verifies the whole worktree before integration.

The `start` CLI accepts `--subagents-user-opt-in`, `--allow-subagents`, and `--subagents-reason`. `--allow-subagents` requires user opt-in, isolated execution, and a nonempty reason; it is rejected for review and direct execution. The maximum is fixed at three rather than exposed as a user-adjustable flag in this release.

The runner records `subagents_user_opt_in`, `subagents_allowed`, `subagents_max` (three when enabled, otherwise zero), and `subagents_reason` in the manifest. These fields describe authorization and prompt constraints, not independently verified AGY-internal telemetry. If Codex needs direct per-worker model or lifecycle control, it must launch separate top-level isolated AGY runs instead of using AGY-internal subagents.

## Git Command Guard

The guard remains defense in depth rather than an OS security boundary, but every command it labels read-only must avoid command-execution hooks.

The generated wrapper will:

- reject `git grep -O`, `git grep --open-files-in-pager`, and their attached-value forms;
- reject external diff and text-conversion options such as `--ext-diff` and `--textconv` on allowlisted commands;
- force non-executing pager behavior and remove external-diff environment hooks before invoking real Git;
- continue blocking `-c`, `--config-env`, external `-C` paths, alternate Git/work-tree namespaces, Git mutations, `gh`, and `glab`;
- preserve normal read-only status, diff, log, show, grep, file listing, revision, blame, object, and merge-base operations.

Regression tests must attempt real marker-file execution through pager and external-diff paths and prove the marker is not created.

## Canonical Verification Fingerprint

`diff_fingerprint()` will no longer combine Git patch text for tracked files with raw bytes for untracked files. It will compute one canonical working-tree representation for every dirty path:

- repository-relative path;
- entry type: regular file, symlink, or missing/deleted;
- executable/permission mode relevant to Git;
- streamed file bytes for regular files;
- link target for symlinks;
- an explicit deletion sentinel for missing paths.

The same content therefore produces the same fingerprint before and after `git add`. Files are streamed in chunks rather than loaded wholly into memory.

If Git reports a directory as one dirty entry, the runner raises a clear unsafe-state error. This represents an untracked nested repository or equivalent boundary whose contents Git does not enumerate normally. The run is preserved for inspection and cannot be verified or integrated.

Tests cover new files, staged/unstaged transitions, modifications, deletions, executable-bit changes, symlinks, large streamed inputs, and nested repositories.

## Branch-Safe Integration

An isolated worker is created from the exact current branch and commit recorded at start. Before integration, the runner must establish all of these invariants:

- the target worktree is still on `manifest["target_branch"]`;
- that branch ref still equals `manifest["starting_commit"]`;
- target dirty paths and hashes match the recorded target baseline;
- worker changed paths are nonempty and within scope;
- the current canonical fingerprint equals the independently verified fingerprint.

If the active branch changed, integration raises `TargetMoved`. The runner does not checkout the original branch, merge into another branch, rebase, or refresh verification automatically. Only after all invariants pass may it stage the allowed paths, confirm the fingerprint remains stable, commit in the worker, and fast-forward the target.

## Path and Worktree Handling

`normalize_allowed_paths()` retains repository-relative and traversal checks. A normalized root of `.` explicitly permits every repository-relative changed path.

`start_isolated()` resolves a configured `worktree_root` to an absolute path before directory creation or `git worktree add`. The manifest always stores the absolute worker path. Default temporary roots retain their current per-repository separation.

Failure after worktree creation must leave enough manifest or error context for inspection and explicit cleanup. The runner does not silently delete a partially created worker whose attribution is uncertain.

## Error Handling

- Git guard violation: command exits with the guard-specific nonzero code and stops the attempt chain even when no workspace mutation occurred; a safety-policy violation is not a model-availability failure.
- Missing user opt-in or failed subagent eligibility rule: run one main AGY worker and keep the no-delegation prompt contract.
- Unsupported directory entry: mark the run unsafe or failed with a concrete path and preserve it.
- Model exhaustion: mark the run failed, retain every attempt artifact, and report the attempted/skipped chain.
- Branch mismatch or movement: raise `TargetMoved` before staging or committing worker changes.
- Fingerprint mismatch: raise `VerificationRequired` and preserve the worker.
- Relative-root setup failure: report the resolved absolute path and preserve any registered worktree for explicit recovery.

## Testing Strategy

Tests remain standard-library `unittest` tests using disposable Git repositories and `tests/fake_agy.py`.

### Model tests

- small and normal choose Gemini Flash High;
- complex chooses Opus Thinking;
- Sonnet is never automatic but an exact live request succeeds;
- Medium and Low are rejected;
- Opus/Sonnet fall back to Gemini Pro then Gemini Flash;
- Opus quota skips Sonnet;
- Gemini Pro quota still attempts Gemini Flash;
- every candidate is tried at most once;
- mutation, timeout, and interruption stop fallback;
- refreshed live inventory controls each next attempt;
- manifest attempt and skipped-model histories match the artifacts.

### Guard tests

- allowed inspection commands still work;
- Git mutation, remote CLIs, config injection, and external paths remain blocked;
- pager, external-diff, and textconv execution attempts cannot create marker files.

### Git and workflow tests

- fingerprints are stable before and after staging new files;
- content, deletion, mode, and symlink changes alter fingerprints;
- nested repositories fail safely with an actionable error;
- `--allow .` permits all repository paths;
- a relative worktree root creates and cleans one absolute worker path;
- switching the target worktree to another branch blocks integration;
- advancing the recorded branch still blocks integration;
- verified new files integrate successfully.

### Subagent policy tests

- subagents remain disabled without explicit user opt-in;
- opt-in alone does not enable subagents when execution is review/direct or the workload is not independently partitionable;
- eligible isolated heavy work selects Gemini Flash High unless the user requested another approved model;
- the delegated prompt caps AGY-internal subagents at three, forbids nested delegation, and preserves the shared scope and Git contract;
- the manifest records authorization, Codex's decision, cap, and reason without claiming unobservable per-subagent telemetry.

### Validation

Run, in order:

```bash
python3 -m unittest discover -s tests -p 'test_*.py' -v
scripts/validate.sh
scripts/validate-install.sh
scripts/test-live.sh all
```

Live tests use only disposable repositories and run only after deterministic unit and install validation succeeds.

## Documentation Updates

Update `README.md` and `plugins/codex-agy-worker/skills/agy-worker/SKILL.md` to describe:

- small/normal/complex automatic model selection;
- Sonnet's explicit-request-only status;
- the Thinking/High-only fallback chains and quota-pool semantics;
- multi-attempt artifacts and manifest inspection;
- exact-source-branch integration checks;
- stable canonical verification fingerprints and nested-repository refusal;
- Git guard command-execution protections and their defense-in-depth boundary;
- recovery behavior when fallback, verification, or integration stops.
- user opt-in, Codex eligibility rules, the three-subagent cap, Gemini Flash preference for heavy parallel work, and the boundary between Codex supervision and main-AGY subagent management.

Update tests that enforce the skill contract so documentation drift fails validation.

## Acceptance Criteria

- All six confirmed defects have regression tests that fail against the current implementation and pass after the update.
- Automatic selection uses Gemini Flash High for small and normal tasks and Opus Thinking for complex tasks.
- Sonnet is used only when explicitly requested.
- Automatic fallback never selects Medium or Low and follows the approved live-model chains.
- Opus/Sonnet quota exhaustion skips the shared Claude pool; Gemini Pro failure still permits Gemini Flash.
- Every attempt and skip decision is inspectable from the manifest and file-backed artifacts.
- AGY-internal subagents are enabled only after user opt-in and a positive Codex eligibility decision, only for isolated implementation, and are capped by contract at three.
- Heavy parallel AGY work automatically uses Gemini Flash High unless the user explicitly selects another approved live model.
- Documentation states that main AGY—not Codex—manages internal subagent roles and any per-subagent model/reasoning choices supported by AGY.
- Isolated workers integrate only into the unchanged branch and commit from which they were created.
- README and shipped skill instructions match the implementation.
- Unit validation, clean temporary installation, and disposable live review/direct/isolated tests pass.
- The repository contains no unrelated refactor or dependency addition.
