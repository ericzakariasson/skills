---
name: create-codebase-eval
description: >-
  Create a grounded, statistically sound evaluation suite for any local or
  cloud GitHub repository by mining code, git history, pull requests, PR review
  comment threads, issues, docs, and incidents. Use when building a new eval
  for PR code review, bug detection, coding agents, rules, prompts, skills,
  classifiers, or codebase Q&A.
license: MIT
disable-model-invocation: true
---

# Create Codebase Eval

Turn a repository's real history—code, PRs, PR review comment threads, reverts, issues, and incidents—into a version-controlled eval suite (`.evals/<suite-name>/`). Works on **local git repositories** and **remote cloud GitHub repositories (`owner/repo`)** with zero local clone required for PR review evals.

Scripts in this skill (Python 3.9+ stdlib only, zero external packages — resolve `<SKILL_DIR>` to the directory containing this `SKILL.md`):
- [scripts/eval_store.py](scripts/eval_store.py): deterministic store, automatic PR/comment miner, lockfile-stripping diff pre-bundler, blind holdout guard, and statistics CLI
- [scripts/eval_runner.py](scripts/eval_runner.py): quiet headless parallel runner (recommended for `>12` trials; supports Anthropic, OpenAI, xAI, or any `--cmd` CLI)

## Workflow Checklist

```text
Create Codebase Eval Progress:
- [ ] Phase 1: Scope what is being tested, archetype, mutable rules file, and repo target (local or owner/repo)
- [ ] Phase 2: Initialize suite & mine 3 real bug/task cases + 3 matched clean controls
- [ ] Phase 3: Run 2-minute smoke test (`reps: 1`) and present the 5-Second Scorecard
- [ ] Phase 4: Grow dataset (>=20 positives + ~20 matched controls) & pre-bundle diffs
- [ ] Phase 5: Lock blind ~1/3 holdout split (`split`)
- [ ] Phase 6: Run double baseline (`--reps 3 --adaptive`) & save sync watermark
```

---

## Phase 1: Scope the Eval

Ask only what the user didn't already specify:

1. **Repository target**: a local repo path OR a remote GitHub `owner/repo` slug.
2. **What is being tested?** (e.g., PR code review with `REVIEW.md` / `.cursor/rules` / `BUGBOT.md`, a coding agent with `AGENTS.md` / `CONTRIBUTING.md`, a skill/prompt, or a risk/triage classifier)
3. **Archetype**:
   - `detection` — catch real bugs, security flaws, or codebase conventions (measures **Recall** + **Noise on clean PRs**)
   - `classification` — predict categorical, ordinal, or criteria labels (measures **Accuracy** + **Macro-F1**)
   - `generation` — coding tasks, bug fixes, refactors, or codebase Q&A (measures **Hard Checks** like tests/tsc/lint + **Rubric Pass Rate**)
4. **Rules/prompt file being tuned** (optional, e.g., `REVIEW.md`, `AGENTS.md`, `.cursor/rules/foo.mdc`, `SKILL.md`).
5. **Suite location**: defaults to `.evals/<suite-name>/` inside the repo (or a user-chosen folder for zero-clone cloud repos).

---

## Phase 2: Initialize & Mine 3 + 3 Starter Cases

1. Run the one-command miner first (scans git reverts/fixes + GitHub PR review threads split into **accepted catches** vs **declined false-alarm comments** + clean merged PRs):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py mine <repo_path_or_owner/repo> --since YYYY-MM-DD --limit-comments 200
   ```
   See [mining-playbooks.md](mining-playbooks.md) for deeper mining across issues, incidents, docs, and repo-native bug queues.
2. Initialize the suite:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py init .evals/<suite> \
     --name <suite> --archetype <detection|classification|generation> \
     --sut-desc "<concise description>" [--repo <path> | --github <owner/repo>] \
     [--target-artifact <path>] [--sut-instructions "<instructions>"] [--reps 3]
   ```
3. Propose **3 positive cases + 3 matched clean controls** first. Enforce all **4 admission gates** on every case:
   - **Clean attribution**: defect/signal is present in `head` and absent in `base` (never trust `git blame` without checking both).
   - **Observable from inputs**: an expert given only what the reviewer/agent sees could succeed.
   - **Real impact**: users/maintainers genuinely care (prefer PRs `<1,500` non-lockfile lines so reviews stay fast and affordable).
   - **Recency & neutral naming**: record `occurred_at`; use **neutral case IDs** (`pr-142`, `commit-a1b2c3`, `case-001`) and raw unedited `pr_title` strings (never encode `pos`/`ctrl` or the bug description in IDs!).
4. Confirm candidates with the user, then validate, pre-bundle (auto-strips lockfiles), and save:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py add-case .evals/<suite> --file <tmp.json>
   ```

---

## Phase 3: 2-Minute "Aha!" Smoke Test

Run a fast `reps: 1` pass on the first 6 cases to verify wiring, grader accuracy, and immediate signal before scaling:

- **Interactive (zero API keys, `<=12` trials)**: run `eval_store.py plan-run .evals/<suite> --run-id smoke-1 --reps 1`, execute 6 isolated subagents in parallel with `--with-bundle` (see [archetypes.md](archetypes.md)), run `auto-grade` (grades 100% of clean controls, classifications, and pure-check code tasks for `$0`), and grade remaining positives in **1 batched Judge subagent**.
- **Headless (fastest & quietest)**: preview cost with `--dry-run`, then run:
  ```bash
  python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> --run-id smoke-1 --reps 1 --dry-run
  python3 <SKILL_DIR>/scripts/eval_runner.py .evals/<suite> --run-id smoke-1 --reps 1
  ```
- Present results using the **5-Second Scorecard** (prefer a clean visual Canvas when supported; in plain chat keep it to 4 brief sections with zero internal jargon like `SUT`, `t01`, `extras`, or `dataset_hash`):
  1. **Bottom Line (1 sentence)**: e.g., *"Caught 2 of 3 real bugs · 1 flag across 3 clean PRs."*
  2. **Real Bugs Tested**: 1 short line per PR (`Caught` / `Missed` + plain-English reason).
  3. **Clean PRs Tested**: 1 short line per PR (`Clean` vs `1 Flag` + what it complained about).
  4. **What To Change Next**: 1 concrete rule or next step.
  Spot-check 2 `dev` grades with `show --case <id> --include-outputs` to confirm grader alignment.

---

## Phase 4–6: Scale to 20+, Lock Blind Holdout & Measure Variance

1. **Grow the suite**: add batches of 5–8 vetted positives + matched controls until active positives reach **>= 20** (keeping diffs pre-bundled via `eval_store.py bundle .evals/<suite>`).
2. **Lock ~1/3 blind holdout** (never pass `--reveal-ids`):
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py split .evals/<suite>
   ```
3. **Run two identical baselines** (`--baseline`) to measure natural run-to-run variance before editing any rules:
   - **Recommended (`>12` trials)**: run quietly via `eval_runner.py --reps 3 --adaptive --baseline` (adaptive `2-of-3` early stopping saves ~25–30% cost with zero bias; check `--dry-run` first).
   - **Subagent fallback** (no API key/CLI): warn the user that `>12` trials will spawn multiple chat waves, offer `--sample` or `--reps 1` for interactive speed, and batch Judges 8–10 per subagent.
4. Compare `baseline-1` vs `baseline-2` (`eval_store.py compare`), adjudicate unexpected important comments on clean `dev` PRs (`show --extras` → `label`), and save the sync watermark:
   ```bash
   python3 <SKILL_DIR>/scripts/eval_store.py watermark .evals/<suite> --set-head --note "Initial baseline"
   ```

---

## Non-Negotiable Rules

- **Double-blind execution**: always dispatch via opaque shuffled trial IDs (`plan-run` → `render-sut-input --run <id> --trial <tid> --with-bundle`); never expose `case_id`, `kind`, `expected`, or `provenance` to the reviewer/agent under test.
- **No future-history leakage**: forbid `git log` past `<head>` and forbid reading current working-tree source files (read only pre-bundled diffs / `git show <head>:<path>` plus current `AGENTS.md` / rules file).
- **Strict holdout blinding**: never read `cases/<id>.json` for `split: "holdout"` cases in the parent thread; report aggregate holdout numbers only.
- **Deterministic grading first**: always run `auto-grade` (grades 100% of clean controls, classifications, and pure-check code tasks for `$0`) before launching any Judge.

## References

- Case, output, and grade JSON formats: [schemas.md](schemas.md)
- Mining code, git history, PRs, review comment threads, and external context: [mining-playbooks.md](mining-playbooks.md)
- Headless runner & isolated subagent/batched Judge templates: [archetypes.md](archetypes.md)
