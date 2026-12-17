---
name: maintain-codebase-eval
description: >-
  Maintain, refresh, audit, and tune an existing codebase eval suite over time
  on local or cloud GitHub repositories. Use when syncing newly merged PRs,
  review comment threads, reverts, or incidents since the last watermark,
  auditing for stale or saturated cases, labeling unexpected flags on clean PRs,
  running fast dev screens or blind-holdout comparisons after editing rules,
  skills, prompts, or models.
license: MIT
disable-model-invocation: true
---

# Maintain Codebase Eval

Keep an existing `.evals/<suite>/` suite fresh, fast to iterate on, and trustworthy as the codebase, rules, and models change.

Files in this skill (resolve `<SKILL_DIR>` to this skill's directory):
- [scripts/eval.py](scripts/eval.py): zero-dependency Python 3.9+ CLI (`audit`, `mine`, `add`, `retire`, `split`, `prep`, `score`, `label`, `compare`, `watermark`)
- [reference.md](reference.md): drift triage table, holdout hygiene, and keep/revert decision matrix

## Step 0: Health Check First

Locate `.evals/<suite>/config.json` and run:
```bash
python3 <SKILL_DIR>/scripts/eval.py audit .evals/<suite> [--cutoff-date YYYY-MM-DD]
```
Give a 2-sentence plain-English health summary (case counts, commits since last sync, moved files, aging cases, unlabeled clean-PR flags, variance status) and pick the right mode below.

---

## Modes

### 1. Sync New PRs & Review Comments (Since Watermark)
```bash
python3 <SKILL_DIR>/scripts/eval.py mine .evals/<suite>
```
`mine` automatically resumes from the saved watermark and returns new **reverts**, **accepted PR review catches**, **declined false-alarm comments** (hard-negative controls or `"Do not flag"` rule leads), **bug-fix PRs**, **clean controls**, and **governance/rules edits**.
- Confirm new cases with the user, save via `eval.py add`, update `eval.py split` if holdout is active, and advance the watermark (`eval.py watermark .evals/<suite> --set-head --note "<summary>"`).
- Remind the user that changing `dataset_hash` requires two fresh `--baseline` runs before attributing future score changes to rule edits.

### 2. Audit Drift, Staleness & Saturation
Use [reference.md](reference.md) to triage missing commits, deleted/moved files, superseded rules, aging public-repo cases, or saturation (`>= 95%` pass rate). Always retire obsolete cases with an audit trail rather than deleting files:
```bash
python3 <SKILL_DIR>/scripts/eval.py retire .evals/<suite> <case_id> --reason "<why>"
```

### 3. Label Clean-PR Flags (`real` vs `noise`)
1. List unlabeled flags on clean `dev` PRs: `eval.py show .evals/<suite> <run_id> --extras`.
2. Inspect the diff, recommend `real` (valid catch excluded from Noise) or `noise` (false positive kept in Noise), confirm with the user, then save & re-score:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py label .evals/<suite> <ex-id> <real|noise> --note "<reason>"
   python3 <SKILL_DIR>/scripts/eval.py score .evals/<suite> <run_id>
   ```

### 4. Two-Stage Tune & Compare (Dev-Only Hillclimb)
Never burn a full sweep on an untested rule draft:
1. **Diagnose `dev` misses only** (`eval.py show .evals/<suite> <baseline_id> --misses`). Propose **one minimal, generalizable edit** to the rules/skill/prompt file (never name test PR numbers or case symbols) and apply after approval.
2. **Stage 1 — Fast Dev Screen (~60s)**: tests *only* prior `dev` misses + 4 regression guards + 5 clean controls at `reps: 1`:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py prep .evals/<suite> screen-1 --screen-from <baseline_id> [--cmd "<cli>"]
   python3 <SKILL_DIR>/scripts/eval.py score .evals/<suite> screen-1
   ```
   If Stage 1 doesn't fix the misses or spikes clean-PR flags, stop and refine immediately.
3. **Stage 2 — Full Blind-Holdout Check**: once Stage 1 passes, run the full suite (`prep .evals/<suite> cand-1 --reps 3` or matching baseline `reps`), grade, and compare:
   ```bash
   python3 <SKILL_DIR>/scripts/eval.py compare .evals/<suite> <baseline_id> cand-1
   ```
4. Present a crisp **5-Second Scorecard** (prefer a clean visual Canvas when supported; zero jargon): **Verdict** (Keep or Revert — Dev delta, Blind Holdout delta, Clean-PR flags, and whether it beat run-to-run variance) → **What Flipped** → **Disappeared Clean-PR Flags check**.

---

## Hard Rules
- **Never peek at holdout**: never read `cases/<id>.json` for `split: "holdout"` cases.
- **Never delete cases silently**: always use `eval.py retire --reason ...`.
- **Re-baseline on dataset change**: run two identical `--baseline` runs whenever `dataset_hash` changes.
- **Check disappeared clean-PR flags**: whenever noise drops, verify you didn't silently suppress real catches.
