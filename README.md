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

- `polish-edge-states`: audits and upgrades unhappy paths and in-between states (web + SwiftUI/AppKit) — optimistic delete with Undo, in-place morphing confirmations, delayed (>300ms) progressive loading states, zero-dead-end empty searches, and earned zero-states.
- `keyboard-first-ui`: audits and upgrades keyboard ergonomics, focus restoration, direct inline editing, discoverable chord hints, and restrained spatial continuity while keeping keyboard-triggered actions instant (0ms).
- `tactile-ui-polish`: audits and upgrades purely visual micro-response and optical craft (web + SwiftUI/AppKit) — pointer-down press detents, custom ease-out curves, optical alignment (`text-box` trim, nested radii, `tabular-nums` / `.monospacedDigit()`), accessible rolling counters, touch-safe hover gating, and reduced motion.
- `signature-ui-details`: finds and builds 1–2 bespoke, domain-native signature UI details under a strict taste budget while rejecting generic AI clichés (confetti, sparkles, purple glows, cutesy error jokes).
- `declutter-ui`: pure subtraction pass (web + SwiftUI/AppKit) that cuts visual noise, duplicate confirmations, box-in-a-box framing, badge/keycap wallpaper, and chatty copy without removing load-bearing clarity or accessibility.
- `game-builder`: builds playable homage games through a planner, builder, and critic loop that repeats until in-game captures hold up next to real shipped-game screenshots.
- `game-builder-blender-assets`: companion for 3D games that authors hero characters and other camera-critical meshes in Blender and exports GLB, one asset per specialist subagent.
- `grok-bot-story`: lets any Grok Bot build its user a personal story Page from their own activity data, an 8-step walkthrough that ends with a share card they can save or copy.
- `create-codebase-eval`: turns any local or cloud GitHub repository's real history — git reverts, bug-fix PRs, PR review comment threads (accepted catches and declined false-alarm traps), issues, and clean control PRs — into a version-controlled eval suite (`.evals/`) for PR code review, coding agents, rules, skills, or classifiers, with blind holdouts, lockfile-stripped pre-bundling, and a 5-Second Scorecard.
- `maintain-codebase-eval`: keeps an existing `.evals/` codebase eval fresh and statistically trustworthy over time — watermark-aware incremental PR/comment sync, drift and saturation audits, human noise labeling (`real` vs `noise`), Stage-1 fail-fast dev screens, adaptive 2-of-3 early stopping, and blind-holdout before/after comparisons when tuning rules, skills, or models.

## Credits

The five UI craft skills (`polish-edge-states`, `keyboard-first-ui`, `tactile-ui-polish`, `signature-ui-details`, `declutter-ui`) build alongside and reference:

- **Emil Kowalski** — [`emilkowalski/skills`](https://github.com/emilkowalski/skills) (`emil-design-eng`, `find-animation-opportunities`, `remove-animations`, `apple-design`, `gestures`, `break-ui`, `prototype`, `ask-sonner`, `fix-layout-shift`).
- **Benji Taylor** — [`benjitaylor/skills`](https://github.com/benjitaylor/skills) (`stageshow`, [write-up](https://benji.org/stageshow)).

## License

MIT. See the `LICENSE` file.
