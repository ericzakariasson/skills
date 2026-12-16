#!/usr/bin/env python3
"""
Tactile UI Polish static codebase audit (Python 3.9+ stdlib only, read-only).

Supports web (HTML/CSS/JS/TS/JSX/TSX/Vue/Svelte) and Apple (Swift/SwiftUI/AppKit):
- Web: `transition: all`, `ease-in`, `scale(0)`, sluggish durations (>=400ms, safe against 0.15s!),
  unguarded `:hover` transforms, missing `prefers-reduced-motion`, missing `:active` press scale,
  dynamic numeric displays missing `tabular-nums`
- Swift: `.easeIn`, `.scaleEffect(0)`, live count/match `Text(...)` missing `.monospacedDigit()`,
  `.buttonStyle(.plain)` lacking hover/press state, animations missing `accessibilityReduceMotion`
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

WEB_RULES = [
    (
        "transition-all",
        "Transition Hygiene",
        re.compile(r"\btransition\s*:\s*[^;]*\ball\b"),
        "Avoid `transition: all` — list explicit compositor properties (`transform`, `opacity`, `background-color`).",
    ),
    (
        "ease-in-ui",
        "Easing Quality",
        re.compile(r"\b(?:transition|animation)(?:-timing-function)?\s*:[^;]*\bease-in\b(?!-out)"),
        "`ease-in` starts slowly and feels sluggish on UI — switch to custom `ease-out` (`cubic-bezier(0.23, 1, 0.32, 1)`).",
    ),
    (
        "scale-zero",
        "Entrance Physics",
        re.compile(r"\bscale\s*\(\s*0(?:\.0+)?\s*\)"),
        "Animating from `scale(0)` pops from nothing — start from `scale(0.95)` paired with `opacity: 0`.",
    ),
    (
        "sluggish-duration",
        "Speed Budget",
        # Strictly matches >=400ms (400ms..999ms, 0.4s..0.99s, >=1s) without false-matching 0.15s / 0.2s
        re.compile(r"\btransition(?:-duration)?\s*:[^;]*(?<![.\d])(?:[4-9]\d{2}ms|[1-9]\d*(?:\.\d+)?s|0\.[4-9]\d*s)\b"),
        "Transition >=400ms — verify it's a modal/drawer/toast/decorative exception; tighten standard UI controls to 120–240ms.",
    ),
]

SWIFT_RULES = [
    (
        "swift-ease-in",
        "Easing Quality",
        re.compile(r"\.easeIn\b(?!Out)"),
        "SwiftUI `.easeIn` feels sluggish at interaction start — switch to `.easeOut(duration: 0.15)` or a critically damped spring.",
    ),
    (
        "swift-scale-zero",
        "Entrance Physics",
        re.compile(r"\.scaleEffect\s*\(\s*0(?:\.0+)?\s*\)"),
        "Scaling from `0` pops from nothing — start from `0.95` paired with `opacity(0)`.",
    ),
]

HOVER_SELECTOR = re.compile(r":hover\b")
TRANSFORM_PROP = re.compile(r"\btransform\s*:")
SWIFT_COUNT_TEXT = re.compile(r"Text\s*\([^)]*(?:countLabel|matchCountLabel|items|matches|remaining)", re.I)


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
    has_motion = False
    has_reduced_motion = False
    has_buttons = False
    has_active_press = False
    has_hover_media = False
    has_tabular_nums = False
    has_numeric_display = False
    swift_has_anim = False
    swift_has_reduce_motion = False

    for fp in files:
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue

        is_swift = fp.suffix.lower() in SWIFT_EXTS
        lines = text.splitlines()

        if is_swift:
            swift_files += 1
            if re.search(r"\bwithAnimation\s*\(|\.animation\s*\(\s*\.", text):
                swift_has_anim = True
            if "accessibilityReduceMotion" in text:
                swift_has_reduce_motion = True

            for lineno, line in enumerate(lines, 1):
                stripped = line.strip()
                if not stripped or stripped.startswith(("//", "/*", "*")):
                    continue

                for rule_id, category, pattern, advice in SWIFT_RULES:
                    if pattern.search(line):
                        findings.append((category, rule_id, f"{fp}:{lineno}", stripped[:96], advice))

                if SWIFT_COUNT_TEXT.search(line):
                    block = "\n".join(lines[lineno - 1: min(len(lines), lineno + 6)])
                    if "monospacedDigit" not in block:
                        findings.append((
                            "Optical Craft",
                            "swift-missing-monospaced-digit",
                            f"{fp}:{lineno}",
                            stripped[:96],
                            "Live count/match label lacks `.monospacedDigit()` — digits jitter adjacent controls as values change.",
                        ))

                if ".buttonStyle(.plain)" in line:
                    block = "\n".join(lines[max(0, lineno - 10): min(len(lines), lineno + 5)])
                    if "onHover" not in block and "isHovered" not in block and "isPressed" not in block:
                        findings.append((
                            "Press & Hover Feedback",
                            "swift-plain-button-flat",
                            f"{fp}:{lineno}",
                            stripped[:96],
                            "`.buttonStyle(.plain)` with no hover or press feedback — add subtle hover tint or press detent.",
                        ))
            continue

        # Web checks
        web_files += 1
        if "transition:" in text or "@keyframes" in text or "animation:" in text:
            has_motion = True
        if "prefers-reduced-motion" in text or "useReducedMotion" in text:
            has_reduced_motion = True
        if "<button" in text or re.search(r"\bbutton\b", text):
            has_buttons = True
        if ":active" in text or "active:scale" in text or "whileTap" in text:
            has_active_press = True
        if "hover: hover" in text:
            has_hover_media = True
        if "tabular-nums" in text:
            has_tabular_nums = True
        if re.search(r"(?:counter|count|total|price|amount|timer|percent|progress)", text, re.I):
            has_numeric_display = True

        in_hover_block = False
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "/*", "*", "<!--")):
                continue

            for rule_id, category, pattern, advice in WEB_RULES:
                if pattern.search(line):
                    findings.append((category, rule_id, f"{fp}:{lineno}", stripped[:96], advice))

            if HOVER_SELECTOR.search(line):
                in_hover_block = True
            if in_hover_block and TRANSFORM_PROP.search(line) and not has_hover_media:
                findings.append((
                    "Touch Hygiene",
                    "unguarded-hover-transform",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Hover transform without `@media (hover: hover) and (pointer: fine)` — risks sticky tap states on touch devices.",
                ))
            if "}" in line:
                in_hover_block = False

    project_gaps = []
    if web_files and has_motion and not has_reduced_motion:
        project_gaps.append(("Motion Accessibility", "missing-reduced-motion", "Web motion/transitions found without a `prefers-reduced-motion` guard."))
    if web_files and has_buttons and not has_active_press:
        project_gaps.append(("Press Feedback", "missing-active-detent", "Interactive buttons found with no `:active` press scale (`scale(0.97)`)."))
    if web_files and has_numeric_display and not has_tabular_nums:
        project_gaps.append(("Optical Craft", "missing-tabular-nums", "Dynamic counters/totals detected without `font-variant-numeric: tabular-nums`."))
    if swift_files and swift_has_anim and not swift_has_reduce_motion:
        project_gaps.append(("Motion Accessibility", "swift-missing-reduce-motion", "SwiftUI animations found without `@Environment(\\.accessibilityReduceMotion)`."))

    print(f"Tactile UI Polish Audit — scanned {len(files)} file(s) ({web_files} web, {swift_files} swift) in {target}\n")
    if not findings and not project_gaps:
        print("No obvious static tactile defects found. Inspect optical spacing, nested radii, and popover transform-origin visually.")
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
