# Codebase Eval Skills

Stop guessing whether edits to `REVIEW.md`, `AGENTS.md`, `.cursor/rules`, skills, or model upgrades actually improve on your real codebase. These two skills mine your repository's own history — local git clones or remote GitHub repos (`owner/repo`, zero clone required for PR review evals) — and turn it into a living eval suite stored under `.evals/<suite>/`.

## Install

Install both skills:

```bash
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/codebase-eval
```

Or install individually:

```bash
npx skills add ericzakariasson/skills --skill create-codebase-eval
npx skills add ericzakariasson/skills --skill maintain-codebase-eval
```

## Skills

- `create-codebase-eval`: mines git reverts, bug-fix PRs, PR review comment threads (accepted catches and declined false-alarm traps), issues, and matched clean control PRs to build a new `.evals/<suite>/` suite. Starts with a 60-second **6-PR smoke test**, then scales to 16–20+ cases with a **blind ~1/3 holdout** and double baselines to measure run-to-run variance.
- `maintain-codebase-eval`: keeps an existing `.evals/<suite>/` suite fresh and trustworthy over time — watermark-aware incremental PR/comment sync, drift and saturation audits, human noise labeling (`real` vs `noise`), Stage-1 fail-fast dev screens, and blind-holdout before/after comparisons when tuning rules, skills, or models.

## Supported Eval Archetypes

- **Detection** — PR code review / bug & convention catching (measures **Bugs Caught** + **Clean-PR Flags**)
- **Generation** — coding/bug-fix tasks or codebase Q&A graded deterministically by real unit tests, typecheck, and lint inside isolated git worktrees + binary rubrics
- **Classification** — PR risk, triage, or approvals labeling (100% deterministic grading)

## How It Runs

Powered by a zero-dependency Python 3.9+ CLI (`scripts/eval.py`):
- **Pre-materialized blind prompt files**: `eval.py prep` strips lockfiles (`pnpm-lock.yaml`, `bun.lock`, `MODULE.bazel.lock`, `Package.resolved`, etc.), shuffles opaque trial IDs (`t01`, `t02`, ...), and writes self-contained `blind/tXX.md` files so reviewers/subagents never see expected answers or hunt for script paths.
- **Runs anywhere**: execute trials via isolated agent subagents or pass `--cmd "<cli>" --workers 8` (e.g. `--cmd "claude -p"`) to run any subscription or CLI headlessly with a single progress line.
- **Deterministic first**: `eval.py score` auto-grades 100% of clean controls, classifications, empty outputs, and pure-check coding tasks for `$0`, emits batched `judge/batch_*.md` files only when LLM judging is needed, and prints a plain-English **5-Second Scorecard**:

```text
BOTTOM LINE   2 of 3 (67%) [95% CI 21%..94%] · 0.33 flags/clean PR  (run=smoke-1, reps=1)

REAL BUGS / TASKS TESTED (dev)
  ✓ pr-142         Caught   Unchecked auth allowlist on re-authorization shortcut
  ✓ pr-189         Caught   Unbounded Promise.all bursts DB connections during pagination
  ✗ pr-204         Missed   Awaited async token mint inside page-exit keepalive flush

CLEAN PRS / CONTROLS TESTED (dev)
  ✓ pr-210         Clean    0 minor notes
  ✓ pr-214         Clean    2 minor notes
  ! pr-218         1 Flag(s) [ex-3a91c0f2b1] Deleted test coverage for still-live fallback branch
```
