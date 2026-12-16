# Polish Edge States Recipes

Concrete visual-only patterns (zero audio) for web and native SwiftUI/AppKit. Adapt to the target app's existing framework, toast library, and design tokens — never introduce parallel styling systems.

---

## 1. Web: Optimistic delete + hover-pausing countdown Undo toast

Prefer deferring the destructive API call until the toast timer completes (so Undo is 100% lossless and never needs a server "undelete" endpoint). If the backend supports soft-delete/restore, fire optimistically and call restore on Undo.

Key details:
- **Pause on hover and focus** (`mouseenter`, `focusin`) so reaching for Undo never races the timer.
- **Pause when tab is hidden** (`document.visibilitychange`).
- **Keep keyboard Undo alive briefly** after the toast fades (e.g. 15s) or until the next destructive action.
- **Announce accessibly** with `role="status"` and `aria-live="polite"`.
- **Single-track SVG countdown ring** with round caps (`stroke-linecap="round"`).

```tsx
export function startUndoCountdown({
  durationMs = 5000,
  onProgress,
  onExpire,
}: {
  durationMs?: number;
  onProgress: (frac: number) => void;
  onExpire: () => void;
}) {
  let remaining = durationMs;
  let last = performance.now();
  let paused = false;
  let rafId = 0;
  let stopped = false;

  const tick = (now: number) => {
    if (stopped) return;
    const dt = now - last;
    last = now;
    if (!paused && document.visibilityState === "visible") {
      remaining = Math.max(0, remaining - dt);
    }
    onProgress(1 - remaining / durationMs);
    if (remaining > 0) rafId = requestAnimationFrame(tick);
    else onExpire();
  };

  rafId = requestAnimationFrame(tick);
  return {
    pause() { paused = true; },
    resume() { paused = false; last = performance.now(); },
    cancel() { stopped = true; cancelAnimationFrame(rafId); },
  };
}
```

---

## 2. SwiftUI / AppKit: Reversible Trash & Bulk Clear Undo (`⌘Z`)

Never discard `resultingItemURL` when moving a file to Trash, and snapshot in-memory lists/configurations before clearing or resetting so `⌘Z` or an inline footer button restores cleanly with zero modal interrogation.

```swift
// Capture the Trash URL so the exact file can be put back on Cmd+Z
struct TrashedItem {
    let originalURL: URL
    let trashedURL: URL
}

func moveToTrash(_ file: URL) throws -> TrashedItem {
    var resulting: NSURL?
    try FileManager.default.trashItem(at: file, resultingItemURL: &resulting)
    guard let trashedURL = resulting as URL? else {
        throw CocoaError(.fileWriteUnknown)
    }
    return TrashedItem(originalURL: file, trashedURL: trashedURL)
}

func restoreFromTrash(_ item: TrashedItem) throws {
    try FileManager.default.moveItem(at: item.trashedURL, to: item.originalURL)
}
```

Pair with a calm inline status in the panel footer (`Moved to Trash · Undo ⌘Z`) rather than a floating HUD or confirmation sheet.

---

## 3. Web: In-place same-button morphing confirmation (`Copy` -> `Copied`)

Never swap `<button>Copy</button>` for a second `<button>Copied</button>` — mutate the *same* button and lock its `min-width` so neighboring controls never jump. Render only the active label inside a keyed span with `@starting-style` blur-scale entry so neither screen readers nor text-scraping tests ever see `"Copy linkCopied"`.

```css
.morph-content {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  opacity: 1;
  transform: scale(1);
  filter: blur(0);
  transition:
    opacity 160ms cubic-bezier(0.23, 1, 0.32, 1),
    transform 160ms cubic-bezier(0.23, 1, 0.32, 1),
    filter 160ms ease;

  @starting-style {
    opacity: 0;
    transform: scale(0.94);
    filter: blur(2px);
  }
}
@media (prefers-reduced-motion: reduce) {
  .morph-content {
    transform: none !important;
    filter: none !important;
  }
}
```

Reset timer: `1600ms` for copy/save confirmations, cleared on unmount or re-click.

---

## 4. Delayed loading (>300ms) + progressive status micro-copy

A spinner or `"Loading..."` that flashes for 90ms makes fast work feel slower than showing nothing until 300ms elapses. Once past 300ms:
- Show geometry-matched skeletons (for lists/cards) or factual phase text (`Checking changes…` -> `Reconciling 12 items…`).
- Never use joke theater (`Reticulating splines…`).
- Keep previous data visible during background refreshes so panels never flash blank on reopen.

---

## 5. Zero-dead-end empty search & earned zero-states

Separate **true zero-data** from **filtered-to-zero**:
- **Filtered-to-zero:** repeat the active query clearly and offer both keyboard (`Esc`) and clickable recovery (`Clear Filter`, plus `Create "<query>"` when creation makes sense). In SwiftUI, pass `actionTitle`/`action` into `ContentUnavailableView` / `UnavailableMessage`.
- **Earned zero-state (clearing the last active item):** quiet radial tint in the app's existing accent/success token, one restrained geometric mark matching the app's icon stroke weight, one plain sentence (`All clear for this afternoon.`), and a calm next-step button if relevant.

---

## 6. Actionable error recovery

Replace dead strings (`Something went wrong`, `Error 500`, `Failed to load`) with:
1. **What failed** in plain terms (`Couldn't save your changes.`)
2. **Whether user input is safe** (`Your edits are still here.`)
3. **One immediate recovery action** (`Retry` button, or System Settings deep link on macOS permission errors).
