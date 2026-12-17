# Signature UI Details Catalog

Domain metaphors, concrete visual-only recipes (zero audio) for web & native Apple apps, and the Banned Cliché List.

---

## Banned Cliché List (auto-reject)

Never propose or implement these unless the user explicitly asks for them by name:
- Confetti, fireworks, or particle bursts on routine actions
- Sparkle, magic-wand, or purple-glow styling to indicate "AI" or "smart" features
- Cutesy error copy ("Oopsie!", "Gremlins ate this", "Whoops-a-daisy")
- Unsolicited mascots, floating characters, or winking emoji avatars
- Floating HUD banners on 100+/day global shortcuts (e.g., flashing `"LEFT HALF"` when the window itself just moved)
- Permanent pulsing/breathing dots or glowing gradient borders on static UI
- Parallax tilt cards that make text blurry or harder to click
- Any sound effect or Web Audio chime

---

## Domain-to-Metaphor Field Guide

Start from the product's core object — what physical artifact or live gauge does it echo?

| Product domain | Physical / craft metaphor | Example signature moment (1 per app) |
|---|---|---|
| Window manager / macOS utility | Live layout gauge, precision drafting | Menu bar template icon whose filled pane mirrors the last snapped window cut (`Left Half`, `Top Right`, `Maximize`); brief 900ms menu-bar checkmark after headless OCR copy |
| Tasks / notes / docs | Paper, fountain pen, ledger | Exact-width left-to-right ink strike-through; subtle margin bookmark fold on pinned note |
| Finance / billing / checkout | Receipt, physical card, ledger | 3D card flip only when focusing CVC; crisp perforated tear edge on paid receipt; hanging currency sign |
| Time / calendar / scheduling | Watchmaking, daylight | Tiny live-ticking analog clock icon showing actual local time; hairline "now" indicator moving continuously |
| Code / terminal / dev tools | Drafting table, precision gauge | Asymmetric press-and-hold on destructive deploy/purge; instant diff-stat bar reflecting exact line ratio |
| Media / reading / bookmarks | Vinyl, bookbinding, index cards | Subtle reading-progress hairline integrated into header border; cover-art tinted ambient scrim on detail header |

---

## Concrete Visual Recipes

### 1. Asymmetric `clip-path` hold-to-confirm (destructive bulk actions)

Slow and deliberate while holding (`1.2s–2s linear`); instant, snappy forgiveness on early release (`200ms var(--ease-out)`). Eliminates confirmation modals for destructive actions while preventing misclicks.

```css
.hold-btn {
  position: relative;
  overflow: hidden;
  user-select: none;
  -webkit-user-select: none;
  transition: transform 140ms cubic-bezier(0.23, 1, 0.32, 1);
}
.hold-btn:active { transform: scale(0.97); }

/* Release: fast snap-back */
.hold-btn .hold-fill {
  position: absolute;
  inset: 0;
  background: var(--danger-soft, rgba(199, 53, 43, 0.14));
  clip-path: inset(0 100% 0 0);
  transition: clip-path 200ms cubic-bezier(0.23, 1, 0.32, 1);
  pointer-events: none;
}

/* Hold: slow, linear, unmistakable commitment */
.hold-btn[data-holding="true"] .hold-fill {
  clip-path: inset(0 0 0 0);
  transition: clip-path 1200ms linear;
}
```

Accessibility requirement: support both `pointerdown`/`pointerup`/`pointerleave`/`pointercancel` AND `keydown`/`keyup` on `Space` or `Enter` (clearing the hold timer cleanly on blur or release).

---

### 2. Exact-width ink strike-through

Wraps only the text span (`display: inline-block; position: relative`) so the stroke tracks the actual title width instead of the full container row.

```css
.ink-title { position: relative; display: inline-block; }
.ink-title::after {
  content: "";
  position: absolute;
  left: -1px; right: -1px; top: 52%;
  height: 1.5px;
  background: currentColor;
  opacity: 0.55;
  border-radius: 2px;
  transform-origin: left center;
  transform: scaleX(0);
  transition: transform 220ms cubic-bezier(0.23, 1, 0.32, 1);
}
.ink-title[data-done="true"]::after { transform: scaleX(1); }
@media (prefers-reduced-motion: reduce) {
  .ink-title::after { transition-duration: 0.01ms; }
}
```

---

### 3. Live-data icons (real-time clock or live macOS menu bar state)

A tiny `18–24px` icon that silently reflects live app state instead of staying frozen (e.g. actual local clock hands in a calendar header, or a macOS template menu bar icon whose inner filled pane mirrors the last `UnitRect` window placement using the same pixel-snapped concentric radii). Zero prose needed — users discover it on day 2 and remember it forever.

---

### 4. Restrained pointer specular edge (<=5% opacity)

Gated behind `@media (hover: hover) and (pointer: fine)` and disabled under `prefers-reduced-motion`. Update `--mx`/`--my` only on a leaf overlay element (never a parent container with many children) to avoid cascading CSS custom property recalculation.

```css
@media (hover: hover) and (pointer: fine) {
  .specular-leaf {
    pointer-events: none;
    position: absolute;
    inset: 0;
    border-radius: inherit;
    opacity: 0;
    transition: opacity 240ms ease;
    background: radial-gradient(
      340px circle at var(--mx, 50%) var(--my, 0%),
      rgba(255, 255, 255, 0.045),
      transparent 65%
    );
  }
}
```
