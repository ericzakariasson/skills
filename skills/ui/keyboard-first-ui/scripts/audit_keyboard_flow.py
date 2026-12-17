#!/usr/bin/env python3
"""
Keyboard-First UI static codebase audit (Python 3.9+ stdlib only, read-only).

Supports web (HTML/CSS/JS/TS/JSX/TSX/Vue/Svelte) and Apple (Swift/SwiftUI/AppKit):
- Clickable <div> / <span> elements lacking tabIndex/role/keyboard handlers
- Global keydown listeners lacking editable-input guards (inspects full file for named handler)
- Slow CSS transitions (>=300ms) or Tailwind duration-300+ on high-frequency nav/tab/command surfaces
- Search inputs missing `/` focus shortcut, or missing Escape handlers
- Swift: NSEvent arrow handlers missing Ctrl+N/Ctrl+P home-row nav, numbered shortcuts without UI hints,
  or keyboard panels missing `.withoutAnimations()`
"""

import os
import re
import sys
from collections import defaultdict
from pathlib import Path

WEB_EXTS = {".html", ".htm", ".css", ".scss", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte"}
SWIFT_EXTS = {".swift"}
ALL_EXTS = WEB_EXTS | SWIFT_EXTS

SKIP_DIRS = {
    "node_modules", ".git", ".build", "dist", "build", ".next", ".nuxt",
    ".turbo", "coverage", "vendor", "__pycache__", ".venv", "DerivedData",
}
SKIP_FILE_RE = re.compile(r"(?:\.test\.|\.spec\.|\.stories\.|\.d\.ts$|Tests?\.swift$)", re.I)

CLICKABLE_NON_INTERACTIVE = re.compile(r"<(?:div|span)\b[^>]*\bonClick\s*=", re.I)
KEYBOARD_HANDLER = re.compile(r"\b(?:onKeyDown|onKeyUp|onKeyPress|tabIndex|role\s*=)", re.I)
GLOBAL_KEYDOWN = re.compile(r"(?:window|document)\.addEventListener\s*\(\s*['\"]keydown['\"]\s*,\s*([A-Za-z0-9_$.]+)?")
EDITABLE_GUARD = re.compile(
    r"(?:tagName|INPUT|TEXTAREA|isContentEditable|contentEditable|isEditable|closest\s*\(\s*['\"][^'\"]*input)",
    re.I,
)
CSS_SLOW_NAV = re.compile(
    r"\btransition(?:-duration)?\s*:[^;]*(?<![.\d])(?:[3-9]\d{2}ms|[1-9](?:\.\d+)?s|0\.[3-9]\d*s)\b",
    re.I,
)
NAV_CONTEXT = re.compile(r"\b(?:tab|nav|menu|command|palette|shortcut|popover|listbox)\b", re.I)
TW_SLOW_NAV = re.compile(r"\bduration-(?:300|400|500|700|1000)\b")


def collect_files(root: Path):
    if root.is_file():
        return [root] if root.suffix.lower() in ALL_EXTS else []
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            if SKIP_FILE_RE.search(fn):
                continue
            p = Path(dirpath) / fn
            if p.suffix.lower() in ALL_EXTS:
                out.append(p)
    return sorted(out)


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    if not target.exists():
        print(f"Path not found: {target}", file=sys.stderr)
        sys.exit(1)

    files = collect_files(target)
    findings = []

    web_files = 0
    swift_files = 0
    has_search_input = False
    has_slash_shortcut = False
    has_escape_handler = False

    for fp in files:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        is_swift = fp.suffix.lower() in SWIFT_EXTS
        if is_swift:
            swift_files += 1
        else:
            web_files += 1

        if is_swift:
            if re.search(r"KeyCode\.escape|\.escape\b", text):
                has_escape_handler = True

            # Check arrow-key routers for Ctrl+N / Ctrl+P home-row navigation
            if "KeyCode.upArrow" in text and "KeyCode.downArrow" in text:
                if not re.search(r"\[?\.control\]?", text):
                    findings.append((
                        "Keyboard Ergonomics",
                        "swift-missing-ctrl-nav",
                        f"{fp}",
                        "NSEvent router handles upArrow/downArrow without .control",
                        "Consider adding Ctrl+N / Ctrl+P alongside arrow keys so hands stay on home row (especially in type-to-filter panels).",
                    ))

            # Check numbered shortcut support (Cmd+1..9) without visual row hint
            if "digitKeyCodes" in text or "pasteRow(" in text:
                findings.append((
                    "Discoverability",
                    "swift-check-numbered-hints",
                    f"{fp}",
                    "Supports Cmd+1..9 row shortcut",
                    "Verify rows surface a quiet Cmd+1..9 hint (e.g. while Command is held) so users actually discover it.",
                ))

            # Check keyboard-driven panels for animations
            if ("NSPanel" in text or "PanelModel" in text) and re.search(r"\bwithAnimation\s*\(|\.animation\s*\(", text):
                if "withoutAnimations" not in text and "animation = nil" not in text:
                    findings.append((
                        "Latency Budget",
                        "swift-animated-keyboard-panel",
                        f"{fp}",
                        "Animation inside panel view/controller",
                        "Keyboard-triggered panels feel fastest at 0ms (`.withoutAnimations()` / `transaction.animation = nil`).",
                    ))
            continue

        # Web checks
        if re.search(r'type=["\']search["\']|placeholder=["\'][^"\']*(?:Search|Filter)', text, re.I):
            has_search_input = True
        if re.search(r"""key\s*(?:===?|!==?)\s*['"]/['"]""", text):
            has_slash_shortcut = True
        if re.search(r"""['"]Escape['"]""", text):
            has_escape_handler = True

        file_has_editable_guard = bool(EDITABLE_GUARD.search(text))
        lines = text.splitlines()
        recent_selector = ""

        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "/*", "*", "<!--")):
                continue

            if "{" in line and ":" not in line.split("{")[0]:
                recent_selector = line

            if CLICKABLE_NON_INTERACTIVE.search(line) and not KEYBOARD_HANDLER.search(line):
                findings.append((
                    "Keyboard Accessibility",
                    "clickable-non-interactive",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Clickable non-button element without keyboard/focus support — use <button> or add roving tabindex + Enter/Space.",
                ))

            m_kd = GLOBAL_KEYDOWN.search(line)
            if m_kd and not file_has_editable_guard:
                findings.append((
                    "Shortcut Safety",
                    "unguarded-global-keydown",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Global keydown listener with no editable-target guard detected in file — ensure single-key shortcuts ignore INPUT/TEXTAREA/contentEditable.",
                ))

            if fp.suffix.lower() in {".css", ".scss"}:
                if CSS_SLOW_NAV.search(line) and (NAV_CONTEXT.search(line) or NAV_CONTEXT.search(recent_selector)):
                    findings.append((
                        "Latency Budget",
                        "slow-high-freq-transition",
                        f"{fp}:{lineno}",
                        stripped[:96],
                        "High-frequency nav/tab/menu transition >=300ms — cut to 0ms for keyboard triggers or <=180ms for pointer cues.",
                    ))
            elif TW_SLOW_NAV.search(line) and NAV_CONTEXT.search(line):
                findings.append((
                    "Latency Budget",
                    "slow-high-freq-transition",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Tailwind duration-300+ on nav/tab/menu element — keep high-frequency switches instant (0ms) or <=180ms.",
                ))

    project_gaps = []
    if web_files and has_search_input and not has_slash_shortcut:
        project_gaps.append(("Keyboard Ergonomics", "missing-search-shortcut", "Search/filter input found with no `/` shortcut to focus it."))
    if files and not has_escape_handler:
        project_gaps.append(("Keyboard Ergonomics", "missing-escape-unwind", "No `Escape` handler detected — check overlays, inline edits, and search filters unwind cleanly."))

    print(f"Keyboard-First UI Audit — scanned {len(files)} file(s) ({web_files} web, {swift_files} swift) in {target}\n")
    if not findings and not project_gaps:
        print("No obvious static keyboard/flow friction found. Walk the app's primary create -> navigate -> edit -> close loop keyboard-only.")
        return

    grouped = defaultdict(list)
    for cat, rid, loc, snippet, advice in findings:
        grouped[cat].append((rid, loc, snippet, advice))

    for cat, items in grouped.items():
        print(f"[{cat}] ({len(items)})")
        for rid, loc, snippet, advice in items:
            print(f"  - {loc} ({rid})")
            print(f"    code: {snippet}")
            print(f"    hint: {advice}")
        print()

    if project_gaps:
        print("[Project-Wide Checks]")
        for cat, rid, msg in project_gaps:
            print(f"  - ({rid}) [{cat}] {msg}")


if __name__ == "__main__":
    main()
