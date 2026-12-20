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

## Real OSS Results (Zero-Clone)

Tested end-to-end with zero local clones (`eval.py init --github <owner/repo>`) on post-cutoff Oct–Dec 2026 PRs across 5 active open-source repositories spanning Go, TypeScript, JavaScript, Python, and Rust.

### 5-Repo Before → After (`Baseline` vs `+ REVIEW.md`)

Each repo used **12 real PRs** (6 review-caught pre-fix bugs + 6 matched 0-comment merged controls) with a **chronological 50/50 split** (older 6 PRs in `dev`, newest 6 PRs sealed in `holdout`). Each repo's `REVIEW.md` was authored strictly from its public `AGENTS.md` + `dev`-only baseline errors — never seeing any holdout PR — and all trials were graded by an independent headless judge.

#### Claude Sonnet 4.6 (`baseline` → `+ REVIEW.md`)

| Repo | Language | Dev Bugs | Blind Holdout Bugs | Dev Flags/Clean PR | Blind Holdout Flags/Clean PR |
| --- | --- | --- | --- | --- | --- |
| [`caddyserver/caddy`](https://github.com/caddyserver/caddy) | Go | 1/3 → 1/3 | 0/3 → 0/3 | 1.33 → 0.33 | 0.67 → 0.67 |
| [`vercel/ai`](https://github.com/vercel/ai) | TypeScript | 0/3 → 1/3 | 1/3 → 1/2 | 1.67 → 1.33 | 1.33 → 1.00 |
| [`sveltejs/svelte`](https://github.com/sveltejs/svelte) | JS / TS | 0/3 → 2/3 | 0/3 → 0/3 | 1.33 → 1.50 | 1.67 → 0.67 |
| [`vllm-project/vllm`](https://github.com/vllm-project/vllm) | Python | 0/3 → 0/3 | 0/3 → 0/3 | 1.67 → 1.33 | 2.00 → 1.00 |
| [`astral-sh/ruff`](https://github.com/astral-sh/ruff) | Rust | 0/3 → 0/3 | 0/3 → 0/3 | 0.33 → 0.67 | 0.67 → 0.67 |
| **Total (5 repos)** | | **1/15 → 4/15** | **1/15 → 1/14** | **1.27 → 1.00 (-21%)** | **1.27 → 0.80 (-37%)** |

#### Claude Opus 4.6 (`clean-baseline` → `+ REVIEW.md`, with surrounding file snapshots)

| Repo | Language | Dev Bugs | Blind Holdout Bugs | Dev Flags/Clean PR | Blind Holdout Flags/Clean PR |
| --- | --- | --- | --- | --- | --- |
| [`caddyserver/caddy`](https://github.com/caddyserver/caddy) | Go | 0/3 → 2/3 | 0/3 → 0/3 | 0.00 → 0.00 | 0.00 → 0.00 |
| [`vercel/ai`](https://github.com/vercel/ai) | TypeScript | 0/3 → 0/3 | 0/2 → 0/3 | 0.00 → 0.00 | 0.00 → 0.00 |
| [`sveltejs/svelte`](https://github.com/sveltejs/svelte) | JS / TS | 0/3 → 0/2 | 0/3 → 0/3 | 0.00 → 0.00 | 0.00 → 0.00 |
| [`vllm-project/vllm`](https://github.com/vllm-project/vllm) | Python | 0/3 → 0/3 | 0/3 → 0/3 | 0.33 → 0.00 | 0.33 → 0.00 |
| [`astral-sh/ruff`](https://github.com/astral-sh/ruff) | Rust | 0/3 → 0/3 | 0/3 → 0/3 | 0.00 → 0.00 | 0.00 → 0.00 |
| **Total (5 repos)** | | **0/15 → 2/14** | **0/14 → 0/15** | **0.07 → 0.00** | **0.07 → 0.00** |

### Three Key Findings

1. **`REVIEW.md` reliably cuts false-alarm noise on unseen PRs:** Across all 5 repos, adding a concise `REVIEW.md` cut blind-holdout clean-PR noise by **-37%** on Sonnet 4.6 (`1.27 → 0.80` flags/clean PR; Svelte `-60%`, vLLM `-50%`) and drove Opus 4.6 noise to **0.00 flags/clean PR** across all 5 repos.
2. **Without a blind holdout, `REVIEW.md` edits fool you via dev overfitting:** On `sveltejs/svelte` (Sonnet 4.6) and `caddyserver/caddy` (Opus 4.6), `dev` recall jumped **0% → 67%** while **blind holdout stayed 0%**. A locked holdout catches rules that memorize past bugs instead of generalizing to future PRs.
3. **For catching deep cross-file bugs, reasoning capability matters more than rules alone:** In separate smoke runs across 6 OSS repos (`astral-sh/ruff`, `caddyserver/caddy`, `vercel/ai`, `fastapi/fastapi`, `honojs/hono`, `vitejs/vite`), a frontier reasoning reviewer caught **6/14 (43%)** of real pre-merge bugs blind at `important` (including [`astral-sh/ruff#31993`](https://github.com/astral-sh/ruff/pull/31993), [`#32012`](https://github.com/astral-sh/ruff/pull/32012), [`caddyserver/caddy#8205`](https://github.com/caddyserver/caddy/pull/8205), [`#8369`](https://github.com/caddyserver/caddy/pull/8369), [`vercel/ai#26392`](https://github.com/vercel/ai/pull/26392), and [`fastapi/fastapi#16350`](https://github.com/fastapi/fastapi/pull/16350)) — and even caught real bugs already merged to `main` on 0-comment PRs, including [`vercel/ai#26460`](https://github.com/vercel/ai/pull/26460) (`mediaProcessing` added to the schema/docs without wiring it into GenerateContent) and [`vitejs/vite#24478`](https://github.com/vitejs/vite/pull/24478) (hoisted `cssCodeSplit` check regressed from `this.environment.config` to root `config`).
