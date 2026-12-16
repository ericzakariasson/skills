#!/usr/bin/env python3
"""
Polish Edge States static codebase audit (Python 3.9+ stdlib only, read-only).

Supports web (HTML/JS/TS/JSX/TSX/Vue/Svelte) and Apple (Swift/SwiftUI/AppKit):
- Blocking dialogs: confirm(), alert(), prompt(), NSAlert(), .runModal(), .confirmationDialog()
- Reversible deletes/Trash with no Undo: FileManager.trashItem(..., resultingItemURL: nil), bulk clear/reset
- Sterile empty states (ignoring HTML/JSX attributes like data-slot="empty")
- Bare loading placeholders (ignoring ARIA attributes like aria-label="Loading")
- Clipboard writes needing in-place confirmation verification
- Generic/dead-end error messages
"""

import os
import re
import sys
from collections import defaultdict
from pathlib import Path

WEB_EXTS = {".html", ".htm", ".js", ".jsx", ".ts", ".tsx", ".vue", ".svelte"}
SWIFT_EXTS = {".swift"}
ALL_EXTS = WEB_EXTS | SWIFT_EXTS

SKIP_DIRS = {
    "node_modules", ".git", ".build", "dist", "build", ".next", ".nuxt",
    ".turbo", "coverage", "vendor", "__pycache__", ".venv", "DerivedData",
}
SKIP_FILE_RE = re.compile(r"(?:\.test\.|\.spec\.|\.stories\.|\.d\.ts$|Tests?\.swift$)", re.I)

# Strip non-visible HTML/JSX attributes before checking visible UI text strings
ATTR_STRIP_RE = re.compile(
    r"""\b(?:data-[a-z0-9_-]+|aria-[a-z0-9_-]+|className|class|id|name|key|role|slot|type|variant)\s*=\s*(?:"[^"]*"|'[^']*')""",
    re.I,
)

WEB_RULES = [
    (
        "blocking-confirm",
        "Blocking Dialogs",
        re.compile(r"(?:^|[;({!\s=])(?:window\.)?confirm\s*\([^)]"),
        "Blocking confirm() — for reversible actions, replace with optimistic update + hover-pausing Undo toast.",
        False,
    ),
    (
        "blocking-alert",
        "Blocking Dialogs",
        re.compile(r"(?:^|[;({!\s=])(?:window\.)?alert\s*\([^)]"),
        "Blocking alert() — replace with in-place button confirmation or non-blocking status toast.",
        False,
    ),
    (
        "blocking-prompt",
        "Blocking Dialogs",
        re.compile(r"(?:^|[;({!\s=])(?:window\.)?prompt\s*\([^)]"),
        "Blocking prompt() — replace with inline input or popover anchored to the trigger.",
        False,
    ),
    (
        "sterile-empty-state",
        "Empty & Zero States",
        re.compile(
            r"(?:>|['\"`])\s*(?:No (?:items|tasks|results|data|records|entries|matches|files)(?: found| yet)?|Nothing here|Empty)\.?[\s<'\"]",
            re.I,
        ),
        "Sterile empty copy — differentiate zero-data vs filtered-empty and offer an immediate next/recovery action.",
        True,
    ),
    (
        "bare-loading",
        "Loading States",
        re.compile(r"(?:>|['\"`])\s*Loading(?:\.{1,3}|…)?\s*(?:<|['\"`])"),
        "Bare 'Loading...' placeholder — gate behind >=300ms delay and use geometry-matched skeleton or factual step copy.",
        True,
    ),
    (
        "clipboard-confirmation",
        "In-Place Confirmation",
        re.compile(r"navigator\.clipboard\.writeText\s*\("),
        "Clipboard write — verify the same button morphs in place (Copy -> Check) with locked min-width and auto-reset.",
        False,
    ),
    (
        "generic-error-copy",
        "Error Recovery",
        re.compile(r"['\"`](?:Something went wrong|An error occurred|Unknown error|Failed to load)\.?['\"`]", re.I),
        "Generic error string — state what failed, reassure about user input, and provide an inline Retry/recovery action.",
        True,
    ),
]

SWIFT_RULES = [
    (
        "swift-blocking-alert",
        "Blocking Dialogs",
        re.compile(r"\bNSAlert\s*\(|\.runModal\s*\(|\.confirmationDialog\s*\("),
        "Blocking macOS alert/confirmationDialog — if action is reversible, prefer optimistic update + inline Cmd+Z Undo.",
    ),
    (
        "swift-trash-no-undo",
        "Missing Undo",
        re.compile(r"trashItem\s*\([^)]*resultingItemURL\s*:\s*nil"),
        "Discards `resultingItemURL` on Trash move — capture it so users can Undo (Cmd+Z) and put the file back.",
    ),
    (
        "swift-bulk-reset-no-undo",
        "Missing Undo",
        re.compile(r"(?<!func\s)\b(?:model|configuration|recorder|history)\.(?:resetToDefaults|clear)\s*\(\s*\)"),
        "Bulk clear/reset action — verify an in-memory Undo snapshot + Cmd+Z / inline Undo recovery exists.",
    ),
    (
        "swift-bare-loading",
        "Loading States",
        re.compile(r'Text\s*\(\s*"Loading(?:\.{1,3}|…)?\s*"\s*\)'),
        "Bare 'Loading...' text — gate spinners/loading behind >=300ms or preserve prior content during refresh.",
    ),
    (
        "swift-sterile-empty",
        "Empty & Zero States",
        re.compile(r'(?:Text|title)\s*[:(]\s*"(?:No (?:Matches|Results|Items|Data)|Nothing here|Empty)\.?"', re.I),
        "Empty/no-matches view — verify pointer users have a clickable recovery button (e.g. Clear Filter) alongside Esc.",
    ),
    (
        "swift-generic-error",
        "Error Recovery",
        re.compile(r'"(?:Something went wrong|An error occurred|Unknown error)\.?"', re.I),
        "Generic error copy — state what failed and include a concrete recovery action.",
    ),
]


def is_comment_line(stripped: str) -> bool:
    return stripped.startswith(("//", "/*", "*", "<!--", "#"))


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

    for fp in files:
        try:
            lines = fp.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue

        is_swift = fp.suffix.lower() in SWIFT_EXTS
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or is_comment_line(stripped):
                continue

            if is_swift:
                for rule_id, category, pattern, advice in SWIFT_RULES:
                    if pattern.search(line):
                        findings.append((category, rule_id, f"{fp}:{lineno}", stripped[:96], advice))
            else:
                cleaned = ATTR_STRIP_RE.sub("", line)
                for rule_id, category, pattern, advice, use_cleaned in WEB_RULES:
                    haystack = cleaned if use_cleaned else line
                    if pattern.search(haystack):
                        findings.append((category, rule_id, f"{fp}:{lineno}", stripped[:96], advice))

    print(f"Polish Edge States Audit — scanned {len(files)} file(s) in {target}\n")
    if not findings:
        print("No obvious static edge-state gaps found. Proceed to manual inspection of delete, error, and empty branches.")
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
