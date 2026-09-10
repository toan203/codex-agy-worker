---
name: agy-worker
description: Delegate code review, second opinions, debugging, planning, and implementation to the local Antigravity CLI (agy) as a supervised Codex worker. Use when the user asks Codex to call AGY or Antigravity, asks for an AGY review, wants AGY to implement code, or when Codex needs a bounded direct or isolated worker for an independent coding pass.
---

# AGY Worker

Use AGY as a worker while keeping Codex responsible for scope, verification, integration, and cleanup.

## Locate the runner

Resolve the installed runner from this skill, never from the repository being changed:

```bash
skill_path="/absolute/path/to/skills/agy-worker/SKILL.md"
plugin_root="$(cd "$(dirname "$skill_path")/../.." && pwd)"
runner="$plugin_root/scripts/agy_worker.py"
```

Run `python3 "$runner" doctor --repo /absolute/repo --json` before the first delegation in each Codex task. Do not install, update, authenticate, or reconfigure AGY unless the user explicitly asks.

## Select the execution mode

Choose one mode:

- `review`: inspect code without writing. Treat AGY output as advice and verify every useful finding locally.
- `direct`: edit the current worktree only for a small, localized change, normally no more than three files.
- `isolated`: use a dedicated worker branch and linked worktree for every task that does not clearly qualify for direct mode.

Use direct mode only when allowed paths are explicit, verification is quick, and target files have no pre-existing changes. Never use direct mode for migrations, dependencies, CI, authentication, security-sensitive behavior, build or release configuration, or broad refactoring.

## Discover and select a model

Run `agy models` through `doctor` or the runner for every new run. Do not rely on versioned model names remembered from earlier tasks. The runner accepts older display-name output and newer AGY table output; for table output it passes the first-column canonical model ID back to `--model`. Model family names and High/Thinking labels are matched case-insensitively, including lowercase AGY model IDs such as `gemini-3.8-flash-high`. Automatic selection uses only these live categories:

Only High or Thinking models are eligible.

- `small`: Gemini Flash High;
- `normal`: Gemini Flash High;
- `complex`: Opus Thinking if live, then Gemini Pro High, then Gemini Flash High.

Sonnet is explicit-only when live: use it only when the user selects its exact currently available Thinking name. Reject Medium and Low even when requested.

When `doctor` reports AGY `effort` support, the runner passes `--effort high` by default. You may pass `--effort medium` or `--effort high` for manual runs when the task calls for it. Do not pass or request `low`.

After a nonzero model failure before any workspace change, let the runner follow its live ranked chain: Opus or Sonnet to Gemini Pro High to Gemini Flash High; Gemini Pro High to Gemini Flash High. Never retry after a timeout, interruption, guard violation, or workspace mutation. Opus and Sonnet share a quota pool, so an Opus quota failure also skips Sonnet; a Gemini Pro quota failure may still try Flash. Inspect `attempts` and `skipped_models` in the manifest rather than trusting a fallback summary.

## Construct a bounded prompt

Include the objective, acceptance criteria, allowed paths, required checks, and response requirements. Tell AGY not to commit, merge, push, or edit outside scope. Avoid secrets and unrelated private data.

The runner passes the prompt as one argument, exposes the active repository with `--add-dir`, and stores the prompt as an artifact. Prefer a concise contract over copying repository contents into the prompt. Read repository source code directly when AGY needs evidence; do not restrict review to Codex-provided excerpts.

For review and verification, explicitly permit AGY to use relevant evidence sources: repository files, project-local instructions, installed skills, MCP tools, Internet/web documentation, and external source code references. Ask AGY to report which sources it used and separate repository evidence from external references. Avoid secrets and unrelated private data.

Treat implementation as an already-approved worker task. Tell AGY to use installed skills selectively for TDD, systematic debugging, and verification, but not to restart brainstorming or create a PRD, design spec, implementation plan, or process documentation unless the task explicitly requests that artifact. Direct mode requires the smallest viable patch; isolated mode may reason through a brief plan in its response without creating planning files.

Keep one AGY process as one worker by default. AGY-internal subagents require user opt-in plus a Codex decision that review/verification needs independent evidence gathering, or that isolated implementation is heavy, independently partitionable, low-overlap, bounded, and independently verifiable. Never enable them for direct execution.

When eligible, pass `--subagents-user-opt-in --allow-subagents --subagents-reason "concise reason"`. Enabling subagents still requires user opt-in and a nonempty Codex reason. The runner selects Gemini Flash High unless the user chose another approved live model. The prompt permits the main AGY process to manage at most three internal subagents, forbids nested delegation, and keeps all work in the same repository or isolated worktree and scope. Codex controls the main AGY model; AGY controls internal roles and any per-subagent model or reasoning choices its current capabilities support. Codex still reviews and verifies the combined final output or diff as one worker result.

When the user explicitly asks for Gemini to review/verify or implement a complex task and the work meets the same independent, low-overlap, bounded, and independently verifiable standard, Codex may authorize AGY `/teamwork`. Pass `--teamwork-user-opt-in --allow-teamwork --teamwork-reason "concise reason"` together with a Gemini High model. The runner rejects `/teamwork` unless the selected model is Gemini High. The prompt permits `/teamwork` with at most three internal teammates, forbids nested delegation, and keeps Codex responsible for reviewing and verifying the combined output or diff.

The runner uses trusted local AGY execution by default: it passes `--dangerously-skip-permissions` and does not pass `--sandbox`, because Codex and AGY are both local trusted tools and Antigravity cannot prompt for permissions in headless mode. This does not disable the runner's Git and remote command guards, allowed-path checks, dirty-target checks, mutation detection, verification gate, or fast-forward integration invariants. Use `--require-agy-permissions` and optionally `--agy-sandbox` only when the user wants AGY's own permission prompts restored for a strict run.

Inspect effective AGY permission state in the manifest. Default trusted-local runs record `agy_permissions_mode: trusted_local`, `skip_agy_permissions: true`, and `dangerous_permissions_allowed: true` because AGY's `--dangerously-skip-permissions` flag is active. Strict runs record `agy_permissions_mode: strict_prompts`.

## Start a review

```bash
python3 "$runner" start \
  --repo /absolute/repo \
  --execution review \
  --task-class normal \
  --prompt "Review the requested change. Do not modify files. Return concrete findings with paths and evidence."
```

After completion, inspect the manifest and stdout artifact. Confirm Git state is unchanged. Separate confirmed local facts from AGY suggestions.

For evidence-heavy review, allow AGY to inspect source code and external evidence:

```bash
python3 "$runner" start \
  --repo /absolute/repo \
  --execution review \
  --task-class normal \
  --prompt "Review with repository and external evidence. Do not modify files." \
  --subagents-user-opt-in --allow-subagents \
  --subagents-reason "independent evidence checks"
```

If a strict run exits without stdout because headless mode auto-denied a tool permission, the runner writes a structured headless permission request into stdout for both zero and nonzero exits, records `headless_permission_denied` in the attempt classification, and does not fall back to another model. Treat that as a failed strict-permission run that needs a targeted AGY permission rule or a rerun without `--require-agy-permissions`, not as review output.

## Start a direct implementation

List every allowed path before invocation:

```bash
python3 "$runner" start \
  --repo /absolute/repo \
  --execution direct \
  --task-class small \
  --allow src/example.py \
  --prompt "Implement the bounded change in src/example.py and run the focused test. Do not commit."
```

Stop if the runner rejects dirty targets or reports a scope violation. After AGY returns, review the complete diff and run independent verification. Direct mode never commits automatically.

## Start an isolated implementation

```bash
python3 "$runner" start \
  --repo /absolute/repo \
  --execution isolated \
  --task-class normal \
  --allow src/ \
  --allow tests/ \
  --prompt "Implement the requested change only in src/ and tests/. Do not commit, merge, or push."
```

Use the printed manifest path to find the run ID and worker worktree. Inspect the complete worker diff and run the relevant tests yourself inside that worktree.

Record verification only after tests pass:

```bash
python3 "$runner" verify RUN_ID \
  --repo /absolute/repo \
  --passed \
  --command "python3 -m unittest discover -s tests -p 'test_*.py'"
```

Integrate only when the target branch has not moved and the verified diff is unchanged:

```bash
python3 "$runner" integrate RUN_ID \
  --repo /absolute/repo \
  --message "feat: describe the verified change"
```

Integration is fast-forward only. After successful integration, remove the worker branch and worktree:

```bash
python3 "$runner" cleanup RUN_ID --repo /absolute/repo
```

Integration requires the target worktree to remain on the recorded target branch at the recorded commit. It also requires the current canonical fingerprint to match verification. Do not checkout another branch, rebase, or refresh verification automatically when either invariant fails.

## Inspect and recover

```bash
python3 "$runner" inspect RUN_ID --repo /absolute/repo
python3 "$runner" inspect RUN_ID --repo /absolute/repo --json
```

Keep failed, cancelled, unsafe, conflicted, or unverified runs for inspection. Never automatically revert user changes or delete a failed worker. If attribution is unclear, stop and ask the user.

A nested Git repository appears as an unverifiable directory entry. Treat that as unsafe, preserve the worker, and do not record verification or integrate it.

After inspection, explicitly abandon a failed worker only when its changes are no longer needed:

```bash
python3 "$runner" cleanup RUN_ID --repo /absolute/repo --force-failed
```

## Safety rules

- Use trusted local AGY permissions by default; only restore AGY permission prompts with `--require-agy-permissions` when the user explicitly wants strict Antigravity prompting.
- Read repository source code, installed skills, MCP tools, Internet/web documentation, and external source code references when needed for evidence.
- Preserve proxy environment variables so trusted AGY web/MCP evidence gathering works behind proxy-configured networks.
- Keep the runner's read-only Git and remote-CLI command guards enabled for every AGY invocation.
- Treat any Git guard command-execution hook violation as terminal; do not fallback to another model.
- Never accept an empty successful stdout response as approval.
- Treat a synthesized headless permission stdout as a permission request, not as AGY's review or implementation result.
- Never treat AGY's statement that tests passed as independent verification.
- Never integrate out-of-scope changes.
- Never rebase or resolve target movement automatically after verification.
- Never cleanup an isolated worker before successful integration.
