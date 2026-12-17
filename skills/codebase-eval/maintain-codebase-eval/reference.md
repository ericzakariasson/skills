# Maintain Codebase Eval Reference

## 1. Drift & Staleness Triage

| Signal from `eval.py audit` | What to check | Action |
|-----------------------------|---------------|--------|
| `missing_commits` | Shallow clone, force-push, or deleted integration branch | `git fetch --unshallow` or resolve via batch merge parent; if gone, `eval.py retire` |
| `moved_files` | Subsystem was deleted, renamed, or rewritten | Keep `git_diff` cases if the bug *pattern* still applies; `retire` if dead or if `generation` tests target deleted paths |
| `aging` / `pre_cutoff` | Public-repo case is >180 days old or predates model cutoff | Keep on private repos if still relevant; on public repos, sync newer post-cutoff PRs and retire oldest ones |
| Governance file edits | `REVIEW.md`, `.cursor/BUGBOT.md`, `.cursor/rules/`, or ADRs changed | Check whether any `dev` case's expectation contradicts the new rule; update or `retire` with reason |
| Saturation (`>= 95%`) | Suite no longer differentiates rule or model improvements | Run `eval.py mine` for harder bugs (multi-file state, concurrency, auth, subtle PR review catches) |
| Underpowered (`< 16` positives) | Confidence intervals too wide to trust subtle rule tweaks | Grow the suite before tuning rules |
| Missing variance baseline | `dataset_hash`, `model`, or `reps` changed | Run two identical `--baseline` runs before comparing edits |

---

## 2. Keep vs. Revert Decision Matrix

| Dev Delta | Blind Holdout Delta | Clean-PR Flags | Decision |
|-----------|---------------------|----------------|----------|
| Up > baseline variance | Flat or up | Flat/down, no real catches vanished | **Keep** |
| Up | Down noticeably | Any | **Revert** (likely overfit to `dev`) |
| Flat | Flat | Down meaningfully & vanished flags are confirmed noise | **Keep** (precision win) |
| Any | Any | Real bug catches vanished on clean PRs | **Refine** (rule is too blunt) |
| Within baseline variance | Flat | Flat | **Revert** (avoid prompt bloat without signal) |

---

## 3. Running Blind Trials & Batched Judges

1. Prepare blind prompt files (`blind/t01.md`..):
   - Fast Stage-1 screen: `python3 <SKILL_DIR>/scripts/eval.py prep .evals/<suite> screen-1 --screen-from <baseline_id>`
   - Full sweep: `python3 <SKILL_DIR>/scripts/eval.py prep .evals/<suite> cand-1 --reps 3`
   - Optional headless parallel CLI: append `--cmd "<cli>" --workers 8` (e.g. `--cmd "claude -p"`).
2. In subagent mode, each subagent simply reads `<blind_path>` and writes `<output_path>`, replying `DONE <tid>`.
3. Run `python3 <SKILL_DIR>/scripts/eval.py score .evals/<suite> <run_id>`:
   - Auto-grades 100% of clean controls, classifications, empty outputs, and pure-check code tasks.
   - If any positives/rubrics need LLM grading, `score` writes `runs/<run_id>/judge/batch_*.md`. Launch **1 batched Judge subagent per batch file** (replying only `GRADED BATCH`), then re-run `score` to print the 5-Second Scorecard.

---

## 4. Holdout Hygiene
- `eval.py split` is append-only: existing `holdout` cases never move back to `dev`.
- After `> 10` tuning rounds on the same holdout, sync fresh PRs via `eval.py mine`, add them, and run `eval.py split` so unseen cases replenish the holdout.
