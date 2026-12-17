# Runner & Batched Judge Playbooks

Resolve `<SKILL_DIR>` to the directory containing `SKILL.md`:
- `<SKILL_DIR>/scripts/eval_store.py`
- `<SKILL_DIR>/scripts/eval_runner.py`

## 1. Quiet Headless Runner (Preferred for `>12` Trials)

```bash
# Stage-1 fast dev screen (~30-60s)
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id screen-1 --screen-from <baseline_id> --use-cache --compare <baseline_id>

# Stage-2 full blind-holdout sign-off with adaptive 2-of-3 early stopping
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id cand-1 --reps 3 --adaptive --use-cache --dry-run
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id cand-1 --reps 3 --adaptive --use-cache --max-cost 20 --compare <baseline_id>

# Path-scoped rule edit (reuses cached outputs for PRs outside the glob)
python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> \
  --run-id cand-2 --reps 3 --adaptive --use-cache --path-scope "apps/web/*" --compare <baseline_id>
```

---

## 2. Isolated Subagent Mode (Zero API Keys, Best for `<=12` Trials)

1. Plan blind shuffled trials (`t01`, `t02`, ...):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py plan-run <suite_dir> \
     [--screen-from <baseline_id>] [--reps 1|3] [--adaptive] [--use-cache] [--baseline] --note "<note>"
   ```
2. Launch **Reviewer/Agent subagents** in parallel waves (4–6 per wave) using `--with-bundle` so lockfiles are stripped and surrounding files are inline:
   ```text
   Blind evaluation trial `<trial_id>` for run `<run_id>`.
   STRICT ANTI-LEAKAGE: Do NOT read `<suite_dir>/cases/` directly, do NOT run `git log` past `<head>`,
   do NOT fetch PR comments/commits after `<head>`, and do NOT read current working-tree source files
   (except `AGENTS.md` and `sut.target_artifact`).

   1. Run: `python3 <SKILL_DIR>/scripts/eval_store.py render-sut-input <suite_dir> --run <run_id> --trial <trial_id> --with-bundle`
   2. Read `AGENTS.md` and `sut.target_artifact` (if present).
   3. Review `context_bundle` (or perform `git_task` strictly inside a pre-created detached `/tmp/eval-wt-<run_id>-<trial_id>` worktree).
   4. Write valid JSON to `<output_path>`:
      - detection:      {"trial_id":"<trial_id>","findings":[{"severity":"important"|"nit","location":"file:line","summary":"...","details":"..."}]}
      - classification: {"trial_id":"<trial_id>","label":"...","criteria":{...},"rationale":"..."}
      - generation:     {"trial_id":"<trial_id>","response":"...","diff":"...","changed_files":[...]}
   5. Reply ONLY: DONE <trial_id>
   ```
3. Run deterministic `auto-grade` first (grades 100% of clean controls, classifications, empty outputs, and pure-check code tasks for `$0`):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py auto-grade <suite_dir> <run_id>
   ```
4. Grade remaining positive/rubric trials in **batched Judge subagents** (8–10 trials per subagent):
   ```text
   Impartial evaluation judge for run `<run_id>` trials: <tid1>, <tid2>, ...
   For each `<tid>` independently:
   1. Run `python3 <SKILL_DIR>/scripts/eval_store.py render-judge-input <suite_dir> --run <run_id> --trial <tid>`.
   2. Grade strictly (root-cause match + exact severity for detection; quoted evidence per binary rubric item for generation) and write valid JSON to `<grade_path>`.
   3. Do NOT reveal individual trial contents/verdicts. Reply ONLY: GRADED BATCH <N>
   ```
5. If `--adaptive`, run `next-tiebreakers <suite_dir> <run_id>`, execute & grade only the returned tiebreakers, then run `summarize` and `compare`.
