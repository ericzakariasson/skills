# skills

A personal collection of agent skills. Each skill is a folder under `skills/` with a `SKILL.md` entry point and the reference files it loads on demand.

## Install

Install every skill in this repo:

```bash
npx skills add ericzakariasson/skills
```

Install a single skill:

```bash
npx skills add ericzakariasson/skills --skill game-builder
```

Install a bundle folder (`skills/ui` or `skills/codebase-eval`):

```bash
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/ui
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/codebase-eval
```

List the available skills without installing anything:

```bash
npx skills add ericzakariasson/skills --list
```

### Companion skills (recommended for UI craft)

The five UI craft skills (`polish-edge-states`, `keyboard-first-ui`, `tactile-ui-polish`, `signature-ui-details`, `declutter-ui`) are report-first by default, support live isolated **Before vs. Proposed** previews via `+ preview` (delegating to Emil's `prototype` visual picker without touching production code), and hand off directly to Emil Kowalski's and Benji Taylor's skills for animation engineering, worst-case UI stress testing, and faux product-UI demos. Install them too:

```bash
npx skills add emilkowalski/skills
npx skills add benjitaylor/skills --skill stageshow
```

## Skills

### UI Craft (`skills/ui/`)

- `polish-edge-states`: audits and upgrades unhappy paths and in-between states (web + SwiftUI/AppKit) — optimistic delete with Undo, in-place morphing confirmations, delayed (>300ms) progressive loading states, zero-dead-end empty searches, and earned zero-states.
- `keyboard-first-ui`: audits and upgrades keyboard ergonomics, focus restoration, direct inline editing, discoverable chord hints, and restrained spatial continuity while keeping keyboard-triggered actions instant (0ms).
- `tactile-ui-polish`: audits and upgrades purely visual micro-response and optical craft (web + SwiftUI/AppKit) — pointer-down press detents, custom ease-out curves, optical alignment (`text-box` trim, nested radii, `tabular-nums` / `.monospacedDigit()`), accessible rolling counters, touch-safe hover gating, and reduced motion.
- `signature-ui-details`: finds and builds 1–2 bespoke, domain-native signature UI details under a strict taste budget while rejecting generic AI clichés (confetti, sparkles, purple glows, cutesy error jokes).
- `declutter-ui`: pure subtraction pass (web + SwiftUI/AppKit) that cuts visual noise, duplicate confirmations, box-in-a-box framing, badge/keycap wallpaper, and chatty copy without removing load-bearing clarity or accessibility.

### Codebase Evals (`skills/codebase-eval/`)

- `create-codebase-eval`: turns any local or cloud GitHub repository's real history — git reverts, bug-fix PRs, PR review comment threads (accepted catches and declined false-alarm traps), issues, and clean control PRs — into a version-controlled eval suite (`.evals/`) for PR code review, coding agents, rules, skills, or classifiers, with blind holdouts, lockfile-stripped blind prompt files, and a 5-Second Scorecard.
- `maintain-codebase-eval`: keeps an existing `.evals/` codebase eval fresh and statistically trustworthy over time — watermark-aware incremental PR/comment sync, drift and saturation audits, human noise labeling (`real` vs `noise`), Stage-1 fail-fast dev screens, and blind-holdout before/after comparisons when tuning rules, skills, or models.

### Other

- `game-builder`: builds playable homage games through a planner, builder, and critic loop that repeats until in-game captures hold up next to real shipped-game screenshots.
- `game-builder-blender-assets`: companion for 3D games that authors hero characters and other camera-critical meshes in Blender and exports GLB, one asset per specialist subagent.
- `grok-bot-story`: lets any Grok Bot build its user a personal story Page from their own activity data, an 8-step walkthrough that ends with a share card they can save or copy.

## Codebase Evals (`create-codebase-eval` & `maintain-codebase-eval`)

Stop guessing whether edits to `REVIEW.md`, `AGENTS.md`, `.cursor/rules`, skills, or model upgrades actually improve on your real codebase. These two skills mine your repository's own history — local git clones or remote GitHub repos (`owner/repo`, no clone required for PR review evals) — and turn it into a living eval suite stored under `.evals/<suite>/`.

```bash
npx skills add ericzakariasson/skills --skill create-codebase-eval
npx skills add ericzakariasson/skills --skill maintain-codebase-eval
```

**How it works:**

1. **Create (`/create-codebase-eval`)** — Mines real bug-introducing PRs, reverts, accepted PR review catches, declined false-alarm comments, and matched clean PRs. Starts with a 60-second **6-PR smoke test** (3 real bugs + 3 clean controls), then scales to 16–20+ cases with a **blind ~1/3 holdout** and double baselines to measure run-to-run variance. Supports **Detection** (PR code review), **Generation** (coding/bug-fix tasks graded by real unit tests, typecheck, and lint in isolated worktrees), and **Classification** (PR risk / triage).
2. **Maintain (`/maintain-codebase-eval`)** — Syncs newly merged PRs and review comment threads since your last watermark, flags drifted/stale or saturated cases, lets you adjudicate clean-PR flags (`real` vs `noise`), runs a cheap **Stage-1 dev screen** before full blind-holdout sign-off, and compares before/after runs.
3. **Run anywhere** — Powered by a zero-dependency Python 3.9+ CLI (`scripts/eval.py`). Pre-materializes lockfile-stripped blind prompt files (`blind/t01.md`..), auto-grades clean controls and deterministic tests for `$0`, works with isolated subagents or any CLI (`--cmd "claude -p" --workers 8`), and outputs a plain-English **5-Second Scorecard**:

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

## Credits

The five UI craft skills (`polish-edge-states`, `keyboard-first-ui`, `tactile-ui-polish`, `signature-ui-details`, `declutter-ui`) build alongside and reference:

- **Emil Kowalski** — [`emilkowalski/skills`](https://github.com/emilkowalski/skills) (`emil-design-eng`, `find-animation-opportunities`, `remove-animations`, `apple-design`, `gestures`, `break-ui`, `prototype`, `ask-sonner`, `fix-layout-shift`).
- **Benji Taylor** — [`benjitaylor/skills`](https://github.com/benjitaylor/skills) (`stageshow`, [write-up](https://benji.org/stageshow)).

## License

MIT. See the `LICENSE` file.
