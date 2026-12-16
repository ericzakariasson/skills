# Tactile UI Polish Recipes

Pure visual & optical craft recipes (zero audio) for web and SwiftUI/AppKit.

---

## 1. Web: Custom easing tokens & pointer-down press detent

Built-in CSS `ease-out` is too weak; `ease-in` delays initial response and feels slow.

```css
:root {
  --ease-out: cubic-bezier(0.23, 1, 0.32, 1);
  --ease-in-out: cubic-bezier(0.77, 0, 0.175, 1);
  --ease-drawer: cubic-bezier(0.32, 0.72, 0, 1);
}

.btn {
  transition:
    transform 140ms var(--ease-out),
    background-color 140ms ease,
    border-color 140ms ease,
    color 140ms ease;
}

.btn:active {
  transform: scale(0.97);
}
```

Scale guidelines: `0.97` for standard buttons, `0.95` for small icon buttons, `0.985` for large cards/tiles.

---

## 2. Web: Origin-aware popovers & never `scale(0)`

```css
.popover {
  transform-origin: var(--transform-origin, top center);
  opacity: 1;
  transform: scale(1);
  transition:
    transform 160ms var(--ease-out),
    opacity 160ms var(--ease-out);

  @starting-style {
    opacity: 0;
    transform: scale(0.95);
  }
}
```

---

## 3. Web: Optical craft quartet

```css
/* 1. Optically center labels inside pills, badges, and icon+label buttons */
.optical-label {
  text-box: trim-both cap alphabetic;
}

/* 2. Nested concentric radii: R_outer = R_inner + padding */
.outer-box { border-radius: 14px; padding: 4px; }
.outer-box > .inner-pill { border-radius: 10px; }

/* 3. Prevent horizontal jitter in live counters, timers, and aligned tables */
.numeric { font-variant-numeric: tabular-nums; }

/* 4. Center a currency figure on its digits, hanging the sign off the left */
.centered-amount { position: relative; display: inline-block; }
.centered-amount .currency-sign { position: absolute; right: 100%; margin-right: 1px; }
```

---

## 4. SwiftUI / AppKit: Optical & tactile equivalents

```swift
// 1. Live filter/match/item counts never jitter adjacent buttons
Text(countLabel)
    .font(.subheadline)
    .monospacedDigit()
    .foregroundStyle(.secondary)

// 2. Tactile press detent on custom plain buttons (respecting Reduce Motion)
struct TactilePlainButtonStyle: ButtonStyle {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .scaleEffect(configuration.isPressed && !reduceMotion ? 0.96 : 1)
            .opacity(configuration.isPressed ? 0.85 : 1)
            .animation(.easeOut(duration: 0.12), value: configuration.isPressed)
    }
}

// 3. Concentric radii: innerRadius = max(0, outerRadius - inset)
// 4. Overlapping corner badges on thumbnails: subtle shadow halo for light+dark separation
Image(nsImage: badgeIcon)
    .shadow(color: .black.opacity(0.18), radius: 2, y: 1)
```

---

## 5. Web: Accessible rolling digit counter (user-triggered updates only)

Always pair an `aria-hidden="true"` visual reel with a single `.sr-only` live value so screen readers read `"4"`, never `"0 1 2 3 4 5 6 7 8 9"`. Animate only on user-triggered changes, never on initial mount.

```css
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.odometer { display: inline-flex; height: 1.2em; overflow: hidden; font-variant-numeric: tabular-nums; }
.odometer-col { display: inline-flex; flex-direction: column; height: 1.2em; transition: transform 240ms var(--ease-out); }
.odometer-digit { height: 1.2em; line-height: 1.2em; text-align: center; }

@media (prefers-reduced-motion: reduce) {
  .odometer-col { transition-duration: 0.01ms; }
}
```

---

## 6. Web: Touch-safe hover & gentler reduced motion

```css
@media (hover: hover) and (pointer: fine) {
  .card-action:hover {
    transform: translateY(-1px);
  }
}

@media (prefers-reduced-motion: reduce) {
  .popover, .toast, .drawer {
    transform: none !important;
    transition: opacity 150ms ease !important;
  }
}
```
