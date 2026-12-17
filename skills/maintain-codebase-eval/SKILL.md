---
name: maintain-codebase-eval
description: >-
  Maintain, refresh, audit, and tune an existing codebase eval suite over time
  on local or cloud GitHub repositories. Use when syncing newly merged PRs,
  review comment threads, reverts, or incidents since the last watermark,
  auditing for stale or saturated cases, labeling unexpected comments on clean
  PRs, running fast dev screens or full blind-holdout comparisons after
  prompt/rule/skill/model changes, or hillclimbing a rules file.
license: MIT
disable-model-invocation: true
---

# Maintain Codebase Eval

Keep an existing `.evals/<suite-name>/` suite fresh, fast to iterate on, and statistically trustworthy as code, rules, and models evolve.

Scripts in this skill (Python 3.9+ stdlib only — resolve `<SKILL_DIR>` to the directory containing this `SKILL.md`):
- [scripts/eval_store.py](scripts/eval_store.py): audit, watermark-aware PR/comment miner, labeling, holdout guard, and run comparison
- [scripts/eval_runner.py](scripts/eval_runner.py): quiet headless runner with Stage-1 dev screens, adaptive `2-of-3` early stopping, and trial/judge caching

## Step 0: Locate Suite & Health Check

1. Locate `.evals/<suite>/config.json` (ask if multiple suites exist).
2. Run the automated health audit first:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py audit .evals/<suite> [--cutoff-date YYYY-MM-DD]
   ```
3. Share a short plain-English health summary (case counts, commits since watermark, moved/deleted files, aging cases, unlabeled comments on clean PRs, variance/saturation status) and choose the mode below.

---

## Maintenance Modes

### Mode 1: Sync New Signals (Incremental Mining Since Watermark)

1. Run the watermark-aware miner (automatically resumes from `watermark.last_synced_commit` / `last_synced_at`):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py mine .evals/<suite> --limit-comments 200
   ```
   It splits new signals into **reverts**, **bug-fix PRs**, **accepted PR review catches** (verified bugs), **declined / pushed-back comments** (hard-negative false-alarm traps), **clean control PRs**, and **governance/rules edits**. See [audit-checklist.md](audit-checklist.md).
2. Gate every candidate (clean attribution, observable from inputs, real impact, neutral ID & raw PR title) and pair each positive with a matched clean control PR.
3. Confirm with the user, save (`add-case` automatically pre-bundles & strips lockfiles), update `split` if holdout is active, and advance the watermark:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py add-case .evals/<suite> --file <tmp.json>
   python3 <SKILL_DIR>/scripts/eval_store.py split .evals/<suite>
   python3 <SKILL_DIR>/scripts/eval_store.py watermark .evals/<suite> --set-head [--pr <num>] --note "<summary>"
   ```
4. Remind the user that changing `dataset_hash` requires fresh double baselines before trusting new rule comparisons.

---

### Mode 2: Audit Drift, Staleness & Saturation

Use after big refactors, rule changes, or when scores hit `>= 95%`:
- Triage broken git refs, deleted/renamed files, superseded conventions, aging public-repo cases, and saturation using [audit-checklist.md](audit-checklist.md).
- Rebuild lockfile-stripped bundles if needed (`eval_store.py bundle .evals/<suite> --rebuild`).
- Retire obsolete cases cleanly with an audit trail (never delete files silently):
  ```bash
  python3 <SKILL_DIR>/scripts/eval_store.py retire-case .evals/<suite> <case_id> --reason "<why>"
  ```

---

### Mode 3: Adjudicate Unexpected Comments on Clean PRs (`detection`)

1. List unlabeled important comments on clean `dev` PRs:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py show .evals/<suite> <run_id> --extras
   ```
2. Group semantically identical comments, inspect the underlying diff to give a concrete recommendation, and confirm with the user (`real` = valid unrecorded bug excluded from Noise; `noise` = false positive or intentional choice kept in Noise).
3. Persist labels and re-summarize:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py label .evals/<suite> <extra_id> <real|noise> --note "<reason>"
   python3 <SKILL_DIR>/scripts/eval_store.py summarize .evals/<suite> <run_id>
   ```

---

### Mode 4: Two-Stage Tune & Compare (Fast & Cheap Hillclimbing)

Never burn a full 40-case `reps: 3` sweep on an untested rule draft. Iterate in **two stages**:

1. **Diagnose `dev` misses only** (CLI blocks holdout):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py show .evals/<suite> <baseline_run_id> --misses
   ```
   Propose **one minimal, generalizable edit** to `sut.target_artifact` (never name PR numbers or specific test symbols in rules) and apply after user approval.
2. **Stage 1 — Fast Fail-Fast Dev Screen (~30–60s, ~$0.40–$1)**:
   Tests *only* prior `dev` misses + 4 regression guards + 5 clean controls at `reps: 1`:
   - Headless: `python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> --screen-from <baseline_id> --use-cache --compare <baseline_id>`
   - Subagents: `plan-run --screen-from <baseline_id> --use-cache` → see [runner-templates.md](runner-templates.md).
   If the edit fails to fix the target misses or spikes noise, stop and refine immediately.
3. **Stage 2 — Full Blind-Holdout Merge Sign-Off**:
   Once Stage 1 passes, run the full suite (`dev` + blind `holdout`) with matching `model` and `dataset_hash` (prefer `eval_runner.py --reps 3 --adaptive --use-cache --compare <baseline_id>`, previewing cost with `--dry-run` first; pass `--path-scope "<glob>"` when editing a path-scoped rule to reuse cached trials for untouched subsystems).
4. Present results using the **5-Second Scorecard** (prefer a clean visual Canvas when supported; keep chat prose brief with zero internal jargon like `SUT`, `extras`, or `dataset_hash`):
   - **Verdict**: Keep or Revert in 1 sentence (Dev change, Blind Holdout change, Clean-PR flags change, and whether it beat run-to-run variance).
   - **What Flipped**: 1 plain-English line per newly caught or newly missed `dev` bug.
   - **Clean-PR Sanity Check**: note if any real catches vanished when noise dropped.

---

## Non-Negotiable Rules

- **Never peek at holdout**: never read `cases/<id>.json` for `split: "holdout"` cases.
- **Never delete cases silently**: always use `retire-case --reason ...`.
- **Re-baseline on dataset change**: run two identical `--baseline` runs whenever `dataset_hash` changes.
- **Check disappeared clean-PR comments**: verify a noise drop didn't silently suppress real bug catches.
- **Protect the working tree**: never check out historical commits in the user's primary repo.

## References

- Sync commands, drift triage, saturation, and keep/revert decision matrix: [audit-checklist.md](audit-checklist.md)
- Headless runner & batched subagent templates: [runner-templates.md](runner-templates.md)
