# Maintenance Playbooks: Sync, Drift Audit & Hygiene

## 1. Incremental Signal Sync (Since Watermark)

Start with the one-command watermark-aware miner—it automatically reads `watermark.last_synced_commit` and `watermark.last_synced_at` from `.evals/<suite>/config.json` (and works on both local repos and cloud GitHub `owner/repo` suites):

```bash
python3 <SKILL_DIR>/scripts/eval_store.py mine .evals/<suite> --limit-comments 200
```

It returns five curated buckets since the last sync:
- **Reverts** and **bug-fix PRs/commits** (escaped-bug leads)
- **Accepted PR review catches** (threads where the author replied *"fixed"* or pushed a fixup commit)
- **Declined / pushed-back PR review comments** (human-verified false positives — great as hard-negative controls or `"Do not flag"` rule candidates)
- **Clean merged PRs** (matched control candidates)
- **Governance / rules file edits** (check if existing eval expectations shifted)

For deeper manual git inspection if needed:
```bash
git log <last_synced_commit>..HEAD --grep="^Revert" --oneline
git log <last_synced_commit>..HEAD --stat -- \
  REVIEW.md BUGBOT.md .cursor/BUGBOT.md AGENTS.md CLAUDE.md .cursor/rules/ docs/adr/
```

---

## 2. Drift & Staleness Audit Checklist

When `eval_store.py audit` reports issues, triage each category:

| Signal from `audit` | What to check | Action |
|---------------------|---------------|--------|
| `missing_git_objects` | History was shallow-cloned, force-pushed, or merged via deleted branch | Fetch full history (`git fetch --unshallow`) or resolve via batch merge second parent; if permanently gone, `retire-case` |
| `deleted_or_moved_files` | Subsystem was removed, renamed, or rewritten | Keep historical `git_diff` cases if the bug *pattern* still applies; `retire-case` if the subsystem is dead or `generation` checks target deleted paths |
| `aging_or_pre_cutoff` | Public-repo case predates current model cutoff or is >180 days old | Keep if private repo and still relevant; on public repos, add newer post-cutoff cases and gradually retire memorized ones |
| Governance file diff | `REVIEW.md` / `.cursor/rules/` / ADRs changed since case creation | Check whether any `dev` case's expected finding or rubric contradicts the new rule; update or `retire-case` with explanation |
| `Saturation warning (>=95%)` | Suite no longer differentiates prompt or model improvements | Mine harder cases: cross-file state bugs, concurrency/auth invariants, subtle PR comment catches, or stricter rubric checks |
| `Underpowered (<20 positives)` | Confidence intervals are too wide to trust rule tuning | Grow the suite before tuning `target_artifact` |
| `Run-to-run variance not measured` | `dataset_hash`, `model`, or `reps` changed | Run two identical `--baseline` runs before comparing edits |

---

## 3. Judge Drift & Calibration Checks

Periodically (every ~5 maintenance cycles or after changing the judging model):
1. Spot-check 3–5 `dev` cases from the latest run with `eval_store.py show <suite> <run_id> --case <id> --include-outputs`.
2. Confirm the judge isn't giving false credit for vague comments or penalizing valid alternative implementations on `generation` cases.
3. If judge mistakes repeat across cases, tighten the case's `expected.findings[].description` or `expected.rubric[].criterion` (note: this updates `dataset_hash` and requires fresh double baselines).

---

## 4. Holdout Hygiene

- **Append-only**: `eval_store.py split` never moves an existing `holdout` case into `dev`.
- **No peeking**: never inspect individual `holdout` case JSON files, trial outputs, or grades in the parent thread.
- **When holdout wears out**: after `> 10` tuning iterations against the same holdout split, sync 10+ fresh post-watermark cases and run `split` so unseen cases enter `holdout`, and retire the oldest saturated cases.

---

## 5. Decision Matrix for Keeping vs Reverting an Edit

| Dev Delta | Blind Holdout Delta | Clean-PR Flags / Disappeared Catches | Recommendation |
|-----------|---------------------|--------------------------------------|----------------|
| Up > baseline drift (`p <= 0.10`) | Flat or up | Noise flat/down, no real catches disappeared | **Keep** |
| Up | Down noticeably | Any | **Revert** (likely overfit to `dev`) |
| Flat or within baseline drift | Flat | Noise down meaningfully & disappeared flags are confirmed noise | **Keep** (precision win) |
| Any | Any | Real catches disappeared on clean PRs | **Investigate / Refine** (rule is too blunt) |
| Within baseline drift | Flat | Noise flat | **Revert** (don't add prompt bloat without signal) |
