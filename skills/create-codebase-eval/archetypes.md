# Execution & Judging Playbooks (Headless + Isolated Subagents)

Choose the right runner for the run size so users get fast feedback without a wall of chat subagents:

- **`> 12` trials** (full 20–40 case baselines or `reps: 3` merge sign-offs): **prefer `scripts/eval_runner.py`** (single quiet terminal command, lockfile-stripped single-shot bundles, prompt caching, cheap fast-model judge + memoization, adaptive `2-of-3` early stopping, and `--dry-run` cost preview).
- **`<= 12` trials** (6-case smoke test, Stage-1 fast dev screen `--screen-from`, or coding tasks needing isolated git worktrees): **isolated subagents** work with zero API keys.

---

## 1. Quiet Headless Runner (Recommended for Full Sweeps)

```bash
# Preview exact trial count, average tokens, and estimated USD cost first
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id baseline-1 --reps 3 --adaptive --baseline --dry-run

# Run quietly with single progress line, prompt caching, cheap judge, and budget cap
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id baseline-1 --reps 3 --adaptive --baseline --max-cost 20

# Supports --backend anthropic | openai | xai | cmd
# Example with any local CLI agent:
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id smoke-1 --reps 1 --backend cmd --cmd "claude -p"
```

---

## 2. Isolated Subagent Mode (Zero API Keys, Small Batches & Worktree Tasks)

### Strict Isolation & Anti-Leakage Protocol
1. Plan with opaque shuffled trial IDs (`t01`, `t02`, ...):
   `python3 <SKILL_DIR>/scripts/eval_store.py plan-run <suite_dir> [--screen-from <base>] [--reps 1|3] [--adaptive] [--use-cache]`
2. Pass ONLY `<suite_dir>`, `<run_id>`, `<trial_id>`, and `<output_path>` to subagents—never read `holdout` cases in the parent thread.
3. Use `--with-bundle` on `render-sut-input` for `git_diff` / `github_pr` cases so lockfiles are already stripped and key file snapshots are inline—cutting subagent turns by 3–5x.
4. Forbid `git log` past `<head>` and reading current working-tree source files (except `AGENTS.md` and `sut.target_artifact`).
5. Never touch the user's primary working tree. For `git_task` coding evals, pre-create temporary detached `/tmp/eval-wt-*` worktrees sequentially (avoiding `.git` lock races), symlink `node_modules` / venv if present, run hidden `eval_store.py run-checks` *after* coding subagents return (so no agent can see or tamper with ground-truth tests), and remove every temporary worktree immediately after.

### A. Detection / Classification Reviewer Subagent Template
```text
Blind evaluation trial `<trial_id>` for run `<run_id>`.

STRICT ANTI-LEAKAGE:
- Do NOT read `<suite_dir>/cases/` directly.
- Do NOT run `git log` past `<head>`, do NOT fetch PR comments/commits after `<head>`,
  and do NOT read current working-tree source files (except `AGENTS.md` and `sut.target_artifact`).

Steps:
1. Run:
   python3 <SKILL_DIR>/scripts/eval_store.py render-sut-input <suite_dir> --run <run_id> --trial <trial_id> --with-bundle
2. Read `AGENTS.md` and `sut.target_artifact` (if configured & present).
3. Review the pre-bundled lockfile-stripped diff and file snapshots in `context_bundle`
   (only run `git -C <repo_root> show <head>:<path>` if you need an extra caller file not in the bundle).
4. Write valid JSON to `<output_path>`:
   - detection:      {"trial_id":"<trial_id>","findings":[{"severity":"important"|"nit","location":"file:line","summary":"...","details":"..."}]}
   - classification: {"trial_id":"<trial_id>","label":"...","criteria":{...},"rationale":"..."}
5. Reply ONLY: DONE <trial_id>
```

### B. Generation / Coding Task Subagent Template
```text
Blind coding evaluation trial `<trial_id>` inside isolated worktree `/tmp/eval-wt-<run_id>-<trial_id>`.

STRICT ANTI-LEAKAGE:
- Perform ALL file reads, edits, and commands strictly inside `/tmp/eval-wt-<run_id>-<trial_id>`.
- Do NOT read the main repo directly and do NOT inspect commits newer than the worktree's `HEAD`.

Steps:
1. Run: `python3 <SKILL_DIR>/scripts/eval_store.py render-sut-input <suite_dir> --run <run_id> --trial <trial_id>`
2. Read `CONTRIBUTING.md` / `sut.target_artifact` and relevant files inside the worktree.
3. Follow `sut.instructions` to address `input.prompt`, verifying with the repo's tests/typecheck/lint inside the worktree.
4. Capture `git -C <worktree_path> diff` and changed files, and write JSON to `<output_path>`:
   `{"trial_id":"<trial_id>","response":"concise summary","diff":"<git diff>","changed_files":[...]}`
5. Do NOT remove the worktree (the harness runs hidden checks and removes it next). Reply ONLY: DONE <trial_id>
```

---

## 3. Fast Grading: Auto-Grade First, Batched Judge Second

1. Always run deterministic `auto-grade` first (grades 100% of clean controls, classifications, empty outputs, and pure-check coding tasks for `$0`):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py auto-grade <suite_dir> <run_id>
   ```
2. For remaining ungraded positive/rubric trials, launch **batched Judge subagents** (8–10 trials per subagent instead of 1 per trial) so chat stays clean and holdout stays blind:

```text
You are an impartial evaluation judge for run `<run_id>` trials: <tid1>, <tid2>, ...

For EACH trial `<tid>` independently:
1. Run `python3 <SKILL_DIR>/scripts/eval_store.py render-judge-input <suite_dir> --run <run_id> --trial <tid>`.
2. Grade strictly by archetype:
   - detection: match each `expected.findings` item ONLY if a finding identifies the SAME
     root-cause defect/mechanism and relevant file/symbol; record exact `severity`, 0-based
     `matched_output_index` (or null), and short quoted `reason`. Put unmatched findings in `extras`.
   - generation: evaluate each binary `expected.rubric` item with quoted `evidence` and `reason`;
     set `passed: true` ONLY when `checks_passed` AND every rubric item pass.
3. Write valid JSON to `<grade_path>`.
4. Do NOT disclose any individual trial verdicts in your reply. Reply ONLY: GRADED BATCH <N>
```

3. If the run used `--adaptive`, resolve tiebreakers after grading initial reps:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py next-tiebreakers <suite_dir> <run_id>
   ```
   Execute and grade ONLY the returned tiebreaker trials, then call `summarize`.
