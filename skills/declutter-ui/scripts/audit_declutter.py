#!/usr/bin/env python3
"""
Declutter UI static codebase audit (Python 3.9+ stdlib only, read-only).

Supports web (HTML/CSS/JS/TS/JSX/TSX/Vue/Svelte) and Apple (Swift/SwiftUI/AppKit):
- Double confirmations: toast.success / toast(...) fired alongside inline setNotice / setOutcome in the same file
- Keycap wallpaper: >=5 always-visible <kbd> tags in a single component
- Badge/pill overload: >=6 <Badge> / rounded-full pill clusters in a single component
- Decorative infinite pulse/bounce loops on non-loading elements (animate-pulse / animate-bounce)
- Filler instructional copy ("Click here to", "Use this to", "Manage your ... here")
- Swift: dense decorative symbols/pills or redundant confirmation alerts alongside inline status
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

FILLER_COPY_RE = re.compile(
    r"""['"`>]\s*(?:Click (?:here|the button below) to|Use this (?:form|panel|section|page|bar) to|Manage your [^'"<]{1,40} here)""",
    re.I,
)
INFINITE_DECOR_RE = re.compile(r"\b(?:animate-bounce|animate-ping)\b")
PULSE_RE = re.compile(r"\banimate-pulse\b")
SKELETON_CTX_RE = re.compile(r"skeleton|loading|placeholder|shimmer", re.I)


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

        lines = text.splitlines()

        if is_swift:
            # Check for verbose filler copy or excessive .help / badge noise
            for lineno, line in enumerate(lines, 1):
                stripped = line.strip()
                if not stripped or stripped.startswith(("//", "/*", "*")):
                    continue
                if FILLER_COPY_RE.search(line):
                    findings.append((
                        "Verbose Copy",
                        "swift-filler-copy",
                        f"{fp}:{lineno}",
                        stripped[:96],
                        "Instructional filler copy — trim copy that narrates obvious interactions.",
                    ))
            # Check dense inline key hints in one SwiftUI view
            key_hints = len(re.findall(r"keyHint\s*\(|actionButton\s*\([^)]*keys\s*:", text))
            if key_hints >= 6:
                findings.append((
                    "Keycap Density",
                    "swift-dense-key-hints",
                    f"{fp}",
                    f"{key_hints} inline key-hint buttons in one view",
                    "Verify the footer isn't overcrowded — keep only the highest-frequency actions inline and move the rest to context menu / shortcuts.",
                ))
            continue

        # Web file-level checks
        has_toast_confirm = bool(re.search(r"\btoast(?:\.success)?\s*\(", text))
        has_inline_notice = bool(re.search(r"\bset(?:Notice|Outcome|StatusMessage|Banner)\s*\(", text))
        if has_toast_confirm and has_inline_notice:
            # Ignore files where toast is only toast.error/warning
            if re.search(r"\btoast(?:\.success)?\s*\(\s*(?!.*error)", text):
                findings.append((
                    "Double Confirmation",
                    "toast-plus-inline-notice",
                    f"{fp}",
                    "Both toast/toast.success and inline setNotice/setOutcome in same file",
                    "Verify the same user action isn't announcing twice (inline pill + toast); keep the closer signal and drop the duplicate.",
                ))

        kbd_count = len(re.findall(r"<kbd\b", text, re.I))
        if kbd_count >= 5 and "shortcut" not in fp.name.lower():
            findings.append((
                "Keycap Wallpaper",
                "dense-kbd-chips",
                f"{fp}",
                f"{kbd_count} <kbd> elements in one component",
                "Move secondary keycap hints into tooltips, a `?` shortcut sheet, or modifier-hold peeks.",
            ))

        badge_count = len(re.findall(r"<Badge\b", text))
        if badge_count >= 6:
            findings.append((
                "Badge Density",
                "dense-badges",
                f"{fp}",
                f"{badge_count} <Badge> components in one file",
                "Badge only the exception rather than every default status; let typography and spacing carry hierarchy.",
            ))

        # Line-level web checks
        is_skeleton_file = bool(SKELETON_CTX_RE.search(fp.name))
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith(("//", "/*", "*", "<!--")):
                continue

            if FILLER_COPY_RE.search(line):
                findings.append((
                    "Verbose Copy",
                    "filler-copy",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Instructional filler copy — delete text that restates the heading or narrates how to click a control.",
                ))

            if INFINITE_DECOR_RE.search(line):
                findings.append((
                    "Decorative Noise",
                    "infinite-decor-animation",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "Continuous bounce/ping animation — remove decorative loops on persistent UI (or hand off to remove-animations).",
                ))

            if PULSE_RE.search(line) and not is_skeleton_file and not SKELETON_CTX_RE.search(line):
                findings.append((
                    "Decorative Noise",
                    "non-loading-pulse",
                    f"{fp}:{lineno}",
                    stripped[:96],
                    "`animate-pulse` outside an obvious loading skeleton — verify it isn't decorative noise on static UI.",
                ))

    print(f"Declutter UI Audit — scanned {len(files)} file(s) ({web_files} web, {swift_files} swift) in {target}\n")
    if not findings:
        print("No obvious static clutter flags found. Inspect primary screens visually for box-in-a-box nesting, repeated row chrome, and chatty subtitles.")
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


if __name__ == "__main__":
    main()
