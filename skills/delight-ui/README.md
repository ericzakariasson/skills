# Delight UI Skills

Five focused UI craft skills for web (HTML/CSS/JS/TS/React/Vue/Svelte) and native Apple (SwiftUI/AppKit) apps. All five are report-first by default, support live isolated **Before vs. Proposed** previews via `+ preview` (delegating to Emil Kowalski's `prototype` visual picker without touching production code), and enforce zero audio.

## Install

Install the full Delight UI bundle:

```bash
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/delight-ui
```

Install an individual skill:

```bash
npx skills add ericzakariasson/skills --skill polish-edge-states
```

## Skills

- `polish-edge-states`: audits and upgrades unhappy paths and in-between states — optimistic delete with Undo, in-place morphing confirmations, delayed (>300ms) progressive loading states, zero-dead-end empty searches, and earned zero-states.
- `keyboard-first-ui`: audits and upgrades keyboard ergonomics, focus restoration, direct inline editing, discoverable chord hints, and restrained spatial continuity while keeping keyboard-triggered actions instant (0ms).
- `tactile-ui-polish`: audits and upgrades purely visual micro-response and optical craft — pointer-down press detents, custom ease-out curves, optical alignment (`text-box` trim, nested radii, `tabular-nums` / `.monospacedDigit()`), accessible rolling counters, touch-safe hover gating, and reduced motion.
- `signature-ui-details`: finds and builds 1–2 bespoke, domain-native signature UI details under a strict taste budget while rejecting generic AI clichés (confetti, sparkles, purple glows, cutesy error jokes).
- `declutter-ui`: pure subtraction pass that cuts visual noise, duplicate confirmations, box-in-a-box framing, badge/keycap wallpaper, and chatty copy without removing load-bearing clarity or accessibility.

## Companion skills & credits

These five skills build alongside and hand off directly to:

- **Emil Kowalski** — [`emilkowalski/skills`](https://github.com/emilkowalski/skills) (`emil-design-eng`, `find-animation-opportunities`, `remove-animations`, `apple-design`, `gestures`, `break-ui`, `prototype`, `ask-sonner`, `fix-layout-shift`)
- **Benji Taylor** — [`benjitaylor/skills`](https://github.com/benjitaylor/skills) (`stageshow`, [write-up](https://benji.org/stageshow))

```bash
npx skills add emilkowalski/skills
npx skills add benjitaylor/skills --skill stageshow
```
