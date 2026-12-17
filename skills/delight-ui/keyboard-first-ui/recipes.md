# Keyboard-First UI Recipes

Pure visual/ergonomic patterns (zero audio, zero animation on keyboard-initiated triggers) for web and macOS SwiftUI/AppKit.

---

## 1. Web: Guarded single-key & chord shortcut router

Always guard editable elements and IME composition (`e.isComposing`), and unwind `Escape` in a predictable stack order.

```ts
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

export function attachShortcuts(handlers: Record<string, (e: KeyboardEvent) => void>) {
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.isComposing) return;
    if (e.key === "Escape" && handlers.Escape) {
      handlers.Escape(e);
      return;
    }
    if (isEditableTarget(e.target)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    const fn = handlers[e.key];
    if (fn) {
      e.preventDefault();
      fn(e);
    }
  };
  window.addEventListener("keydown", onKeyDown);
  return () => window.removeEventListener("keydown", onKeyDown);
}
```

---

## 2. SwiftUI / AppKit: Home-row `⌃N`/`⌃P` + modifier-held `⌘1`–`⌘9` peek

In type-to-filter panels, bare `j`/`k` must type `"j"`/`"k"`. Bind standard macOS Emacs home-row chords (`⌃N` down, `⌃P` up) instead, and reveal `⌘1`–`⌘9` badges on the first 9 rows *only while `⌘` is held* (zero resting visual clutter, `0ms` instant reveal):

```swift
// In NSEvent key router (alongside upArrow / downArrow):
if modifiers == [.control] {
    switch event.charactersIgnoringModifiers?.lowercased() {
    case "n": return .move(.down)
    case "p": return .move(.up)
    default: break
    }
}

// Track Command-held state via NSEvent.addLocalMonitorForEvents(matching: .flagsChanged)
// to flip `model.isCommandHeld = event.modifierFlags.contains(.command)` with zero animation.
```

---

## 3. Web: Focus-stack restoration on overlay open/close

Never leave focus stranded on `document.body` after closing a modal, popover, or shortcut sheet.

```ts
export function createFocusReturn() {
  let previous: HTMLElement | null = null;
  return {
    capture() {
      previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    },
    restore() {
      if (previous && document.contains(previous)) {
        previous.focus({ preventScroll: true });
      }
      previous = null;
    },
  };
}
```

---

## 4. Direct inline edit (zero modal detour)

Trigger on double-click or `Enter` on the focused row. Select the existing text on mount, commit on `Enter` or blur (reverting empty values back to the prior title), and cancel cleanly on `Escape` while keeping row focus.

---

## 5. Restrained FLIP spatial continuity (user-reordered lists only)

Use FLIP *only* when an item changes position due to an explicit user reorder or small-list filter where teleporting loses track of the item. Never run FLIP on 100+ row virtual lists or rapid keyboard jumps.

```ts
export function captureTops(container: HTMLElement, selector = "[data-flip-id]") {
  const map = new Map<string, number>();
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return map;
  container.querySelectorAll<HTMLElement>(selector).forEach((el) => {
    const id = el.dataset.flipId;
    if (id) map.set(id, el.getBoundingClientRect().top);
  });
  return map;
}

export function playFlip(
  container: HTMLElement,
  prevTops: Map<string, number>,
  selector = "[data-flip-id]",
) {
  if (prevTops.size === 0) return;
  container.querySelectorAll<HTMLElement>(selector).forEach((el) => {
    const id = el.dataset.flipId;
    if (!id) return;
    const oldTop = prevTops.get(id);
    if (oldTop === undefined) return;
    const dy = oldTop - el.getBoundingClientRect().top;
    if (Math.abs(dy) < 1) return;
    el.style.transition = "none";
    el.style.transform = `translateY(${dy}px)`;
    requestAnimationFrame(() => {
      el.style.transition = "transform 200ms cubic-bezier(0.23, 1, 0.32, 1)";
      el.style.transform = "translateY(0)";
    });
  });
}
```
