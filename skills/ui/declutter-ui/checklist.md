# Declutter UI Checklist

Concrete subtraction patterns and the **Never Subtract** safety list for web and SwiftUI/AppKit.

---

## High-leverage subtraction patterns

### 1. Say every confirmation once
- If an action already confirms **where the user's eye is** (an in-place button morph `Copy -> Copied`, an inline status pill under a form, or a newly added row appearing right in front of them), delete the secondary toast announcing the exact same thing.
- Keep toasts for **off-screen or reversible outcomes** (Undo after removing an item, background sync errors, or actions triggered from a closed panel).

### 2. Collapse box-in-a-box framing
- **Rule of one container:** a group of controls needs at most *one* visual frame (surface fill *or* hairline border *or* whitespace grouping — rarely all three stacked).
- Inside a modal, drawer, or popover (which is *already* an elevated surface), drop inner card borders around ordinary rows and use padding + subtle dividers instead.
- On dark themes, prefer subtle surface elevation steps over high-contrast borders around every section.

### 3. Quiet keycap & badge wallpaper
- One quiet keycap hint (like `/` inside an empty search box that vanishes when typing) helps; six permanent `<kbd>` pills across a header create visual static.
- Move secondary shortcut hints into hover tooltips, a `?` shortcut sheet, or a **modifier-held peek** (e.g. revealing `⌘1`–`⌘9` only while `⌘` is held).
- Mark the **exception**, not the default: if 19 of 20 rows are "Active", drop the 19 green `"Active"` pills and badge only the 1 `"Paused"` exception.

### 4. Cut copy that restates the UI
- Delete subtitles that paraphrase the heading right above them (`"Settings"` / `"Manage your settings here."`).
- Delete instructional filler (`"Click the button below to…"`, `"Use this filter to filter results"`).
- Trim redundant punctuation (exclamation marks on routine confirmations, trailing ellipses on labels that don't open a dialog).

### 5. Kill permanent decorative motion & noise
- Remove `animate-pulse`, `animate-bounce`, or infinite glow loops on non-loading badges/buttons (and hand off broader motion subtraction to `remove-animations` from `emilkowalski/skills`).
- Cap signature details at 1–2 per app (`signature-ui-details`); if earlier polish passes stacked 4–5 tricks on one view, keep the strongest one and strip the rest.

---

## Never subtract (safety list)

Never cut these during a declutter pass:
- **Accessible names & live regions:** `.sr-only` text, `aria-label`, `aria-live`, `role="status"`, `accessibilityLabel`.
- **Keyboard focus indicators:** `focus-visible` outlines or active row selection highlights.
- **Safety copy on irreversible actions:** explicit consequences before deleting an account, revoking credentials, or wiping unrecoverable data.
- **Undo / recovery affordances:** inline `Undo` actions, clickable `Clear filter` on empty searches, and retry buttons on errors.
- **Labels on ambiguous icons:** never collapse an unclear icon+label button into a mystery icon just to save pixels.
