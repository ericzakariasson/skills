---
name: create-codebase-eval
description: >-
  Create a grounded evaluation suite for any local or cloud GitHub repository
  by mining git reverts, bug-fix PRs, PR review comment threads (accepted
  catches and declined false-alarm traps), issues, and clean control PRs. Use
  when building a new eval for PR code review, coding agents, rules, skills,
  prompts, classifiers, or codebase Q&A.
license: MIT
disable-model-invocation: true
---

# Create Codebase Eval

Turn a repository's real history into a version-controlled eval suite (`.evals/<suite>/`) with a **5-Second Scorecard**—works on **local repos** and **remote GitHub repos (`owner/repo`)** with zero cloning needed for PR review evals.

Files in this skill (resolve `<SKILL_DIR>` to this skill's directory):
- [scripts/eval.py](scripts/eval.py): zero-dependency Python 3.9+ CLI (`mine`, `init`, `add`, `split`, `prep`, `check`, `score`, `compare`, `audit`)
- [reference.md](reference.md): case JSON schemas, admission gates, and isolated subagent / Judge templates

## Workflow

```text
- [ ] 1. Scope target repo (local path or owner/repo), archetype, and rules file
- [ ] 2. Mine & save 3 real bug/task cases + 3 clean control PRs
- [ ] 3. Run 60-second smoke test (reps: 1) and present the 5-Second Scorecard
- [ ] 4. Grow to 16–20+ positives + matched controls and lock ~1/3 blind holdout
- [ ] 5. Run two baselines (measure variance) and save the sync watermark
```

---

## Step 1: Scope

Ask only what wasn't already specified:
1. **Repo**: local path or GitHub `owner/repo` slug.
2. **Archetype**:
   - `detection` — PR code review / bug & convention catching (measures **Bugs Caught** + **Clean-PR Flags**)
   - `generation` — coding/bug-fix tasks or codebase Q&A (measures **Tests/Lint/Typecheck** + **Rubric**)
   - `classification` — PR risk, triage, or approvals labeling (measures **Accuracy**)
3. **Rules/prompt file being tested** (optional, e.g. `REVIEW.md`, `.cursor/BUGBOT.md`, `AGENTS.md`, `CONTRIBUTING.md`, `SKILL.md`).

---

## Step 2: Mine 3 Real Cases + 3 Clean Controls

1. Run the one-command miner first:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py mine <repo_or_owner/repo> --since YYYY-MM-DD
   ```
   It surfaces **reverts**, **accepted PR review catches** (*"Fixed in `<sha>`"*), **declined review comments** (false-alarm traps), **bug-fix PRs**, and **clean merged control PRs**.
2. Initialize the suite:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py init .evals/<suite> \
     --name <suite> --archetype <detection|classification|generation> \
     --desc "<what is being tested>" [--repo <path> | --github <owner/repo>] [--rules <path>]
   ```
3. Pick **3 positive cases + 3 matched clean controls** that pass all 4 admission gates (clean attribution in `head` vs `base`, observable from inputs alone, real impact under ~1,500 lines, neutral case IDs like `pr-142` and raw `pr_title` — see [reference.md](reference.md)). Confirm with the user, then save:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py add .evals/<suite> --file <cases.json>
   ```

---

## Step 3: 60-Second Smoke Test & 5-Second Scorecard

1. Prepare self-contained, lockfile-stripped blind prompt files (`runs/smoke-1/blind/t01.md`..):
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py prep .evals/<suite> smoke-1 --reps 1
   ```
   *(Or run any CLI headlessly in parallel with `--cmd "<cli>" --workers 8`, e.g. `--cmd "claude -p"`.)*
2. In subagent mode, launch 6 parallel isolated subagents: each simply reads its `blind/tXX.md` file (zero `<SKILL_DIR>` path hunting or Python calls!) and writes `outputs/tXX.json` (see [reference.md](reference.md)). For `git_task` coding evals, pre-create temporary `/tmp/eval-wt-*` worktrees and run hidden `eval.py check` after subagents finish.
3. Score:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py score .evals/<suite> smoke-1
   ```
   - `score` deterministically auto-grades 100% of clean controls, classifications, empty outputs, and pure-check coding tasks.
   - If any positive/rubric trials need LLM grading, `score` writes ready-to-read batched prompts (`runs/smoke-1/judge/batch_1.md`). Launch **1 batched Judge subagent per batch file**, then re-run `eval.py score` to print the **5-Second Scorecard**.
4. Present the **5-Second Scorecard** (prefer a clean visual Canvas when supported; in chat keep it brief with zero internal jargon like `SUT`, `t01`, `extras`, or `dataset_hash`): **Bottom Line** → **Real Bugs Tested** → **Clean PRs Tested** → **What To Change Next**.

---

## Step 4–5: Grow, Lock Blind Holdout & Measure Variance

1. Grow to **16–20+ positives + matched clean controls** before tuning rules, then lock ~1/3 into a blind holdout (never reveals IDs):
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py split .evals/<suite>
   ```
2. Run **two identical baselines** (`prep ... --baseline`) to measure natural run-to-run variance, compare them (`eval.py compare .evals/<suite> base-1 base-2`), label any clean-PR flags (`eval.py label`), and record the sync watermark:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py watermark .evals/<suite> --set-head --note "Initial baseline"
   ```

## Hard Rules

- **Double-blind**: reviewers/agents read ONLY `blind/tXX.md`; never expose `case_id`, `expected`, or git commits after `<head>`.
- **Blind holdout**: never read `cases/<id>.json` for `split: "holdout"` cases in the parent thread.
- **Protect the working tree**: never check out historical commits in the user's primary repo; use temporary `/tmp/eval-wt-*` worktrees and delete them after checks.
