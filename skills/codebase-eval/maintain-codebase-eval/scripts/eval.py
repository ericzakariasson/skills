#!/usr/bin/env python3
"""Lean, zero-dependency CLI for `create-codebase-eval` and `maintain-codebase-eval`.

Python 3.9+ stdlib only. Works on local git repos and cloud GitHub repos (`owner/repo`).

Core commands:
  mine     Scan git reverts/fixes + GitHub PR review threads (accepted catches vs declined traps)
  init     Create a new .evals/<suite>/ directory
  add      Validate and add cases from JSON file or stdin (-)
  split    Lock ~1/3 stratified blind holdout (never reveals IDs by default)
  prep     Build lockfile-stripped, self-contained blind prompt files (blind/t01.md..); optional --cmd parallel run
  check    Run deterministic expected.checks (tests/tsc/lint/regex) inside a worktree
  score    Auto-grade controls/classifications/pure-checks, emit batched judge prompts if needed, print 5-Second Scorecard
  compare  Diff Dev, Blind Holdout, Clean-PR flags, and run-to-run variance between two runs
  audit    Check drift, missing commits, aging cases, watermark lag, and saturation
  label    Mark an unexpected clean-PR flag as `real` or `noise`
  retire   Mark a stale case as retired without deleting history
  show     Inspect dev misses, clean-PR flags, or a single dev case (blocks holdout)
  watermark Show or update the incremental sync watermark
"""

from __future__ import annotations

import argparse
import concurrent.futures
import fnmatch
import hashlib
import json
import math
import random
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


ARCHETYPES = ("detection", "classification", "generation")
KINDS = ("positive", "control")
MIN_POSITIVES_FOR_SPLIT = 16
LARGE_DIFF_LINES = 1500

NOISE_GLOBS = (
    "bun.lock", "bun.lockb", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "Cargo.lock", "poetry.lock", "uv.lock", "pdm.lock", "pixi.lock", "flake.lock",
    "Gemfile.lock", "composer.lock", "go.sum",
    "MODULE.bazel.lock", "schema.graphql", "skills-sync-lock.json",
    "Package.resolved", "*.pbxproj", "*.xcstrings", "*.snap",
    "*.min.js", "*.min.css", "dist/*", "build/*", ".next/*",
)

ACCEPT_RE = re.compile(
    r"\b(fixed(\s+in)?|good catch|addressed|done|updated|resolved(\s+in)?|pushed a fix|applied|fair point|great catch|will fix)\b",
    re.IGNORECASE,
)
DECLINE_RE = re.compile(
    r"\b(declin(e|ing|ed)|intentional(ly)?|by design|won'?t fix|wontfix|not a bug|false positive|already handled|disagree|keeping as|no change|incorrect|not needed|out of scope|safe here|works as intended)\b",
    re.IGNORECASE,
)
GITHUB_SLUG_RE = re.compile(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")
PR_NUM_RE = re.compile(r"\(#(\d+)\)")
HEX_SHA_RE = re.compile(r"\b([0-9a-f]{7,40})\b")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")


def read_json(p: Path) -> Any:
    return json.loads(p.read_text(encoding="utf-8"))


def write_json(p: Path, data: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha_file(p: Path) -> Optional[str]:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.is_file() else None


def extra_id_of(case_id: str, summary: str, location: str = "") -> str:
    norm = re.sub(r"\s+", " ", f"{case_id}|{location}|{summary}".strip().lower())
    return "ex-" + sha(norm)[:10]


def is_github_slug(s: str) -> bool:
    return bool(GITHUB_SLUG_RE.match(s.strip())) and not Path(s).exists()


def git_run(repo: Path, args: List[str]) -> Tuple[int, str]:
    p = subprocess.run(["git", "-C", str(repo)] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace")
    return p.returncode, p.stdout


def gh_run(cwd: Path, args: List[str], timeout: int = 35) -> Tuple[int, str, str]:
    try:
        p = subprocess.run(["gh"] + args, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", timeout=timeout)
        return p.returncode, p.stdout, p.stderr.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def github_slug_of(repo: Path) -> Optional[str]:
    rc, url = git_run(repo, ["remote", "get-url", "origin"])
    if rc != 0:
        return None
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url.strip())
    return m.group(1) if m else None


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def mcnemar_p(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    return min(1.0, 2.0 * sum(math.comb(n, i) for i in range(k + 1)) / (2.0 ** n))


def load_cfg(suite: Path) -> Dict[str, Any]:
    p = suite / "config.json"
    if not p.is_file():
        raise SystemExit(f"Error: config.json not found in {suite}")
    return read_json(p)


def load_cases(suite: Path, include_retired: bool = False) -> List[Dict[str, Any]]:
    d = suite / "cases"
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        c = read_json(p)
        if include_retired or c.get("status", "active") == "active":
            out.append(c)
    return out


def load_case(suite: Path, cid: str) -> Dict[str, Any]:
    p = suite / "cases" / f"{cid}.json"
    if not p.is_file():
        raise SystemExit(f"Error: case '{cid}' not found")
    return read_json(p)


def dataset_hash(cases: List[Dict[str, Any]]) -> str:
    items = [
        {"id": c["id"], "status": c.get("status", "active"), "split": c.get("split", "dev"), "kind": c["kind"], "input": c["input"], "expected": c["expected"]}
        for c in sorted(cases, key=lambda x: x["id"])
    ]
    return sha(json.dumps(items, sort_keys=True, separators=(",", ":")))[:16]


def strip_diff_noise(raw_diff: str) -> Tuple[str, int, int, List[str]]:
    sections = re.split(r"(?=^diff --git )", raw_diff, flags=re.MULTILINE)
    kept, files = [], []
    raw_n = clean_n = 0
    for sec in sections:
        if not sec.strip():
            continue
        lines = sum(1 for ln in sec.splitlines() if (ln.startswith("+") or ln.startswith("-")) and not ln.startswith(("+++", "---")))
        raw_n += lines
        m = re.match(r"^diff --git a/(.+?) b/(.+?)$", sec.splitlines()[0])
        fpath = m.group(2) if m else ""
        if fpath and any(fnmatch.fnmatch(fpath, g) or fnmatch.fnmatch(Path(fpath).name, g) for g in NOISE_GLOBS):
            continue
        if fpath:
            files.append(fpath)
        clean_n += lines
        kept.append(sec)
    return "".join(kept), raw_n, clean_n, files


def _hunk_windows(diff_text: str) -> Dict[str, List[Tuple[int, int]]]:
    wins: Dict[str, List[Tuple[int, int]]] = {}
    cur = ""
    for ln in diff_text.splitlines():
        if ln.startswith("diff --git "):
            m = re.match(r"^diff --git a/(.+?) b/(.+?)$", ln)
            cur = m.group(2) if m else ""
        elif cur and ln.startswith("@@ "):
            m = re.search(r"\+(\d+)(?:,(\d+))?", ln)
            if m:
                start = int(m.group(1))
                span = int(m.group(2)) if m.group(2) is not None else 1
                wins.setdefault(cur, []).append((max(1, start - 80), start + max(1, span) + 80))
    return wins


def _slice_around_hunks(txt: str, ranges: List[Tuple[int, int]], budget: int) -> str:
    if len(txt) <= budget:
        return txt
    if not ranges:
        return txt[:budget] + "\n... [truncated] ...\n"
    lines = txt.splitlines()
    merged: List[List[int]] = []
    for a, b in sorted(ranges):
        a, b = max(1, a), min(len(lines), b)
        if merged and a <= merged[-1][1] + 5:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    parts, used = [], 0
    for a, b in merged:
        block = f"// lines {a}-{b} of {len(lines)}\n" + "\n".join(f"{i}: {lines[i-1]}" for i in range(a, b + 1))
        if used + len(block) > budget:
            rem = budget - used
            if rem > 200:
                parts.append(block[:rem] + "\n... [truncated] ...")
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)


def fetch_clean_bundle(suite: Path, cfg: Dict[str, Any], case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    inp = case.get("input", {})
    itype = inp.get("type")
    if itype not in ("git_diff", "github_pr"):
        return None
    bpath = suite / "bundles" / f"{case['id']}.json"
    ref = inp.get("ref") or {}
    if bpath.is_file():
        cached = read_json(bpath)
        if cached.get("snapshot_v") == 2 and ((cached.get("base") == ref.get("base") and cached.get("head") == ref.get("head")) or (cached.get("pr") and cached.get("pr") == inp.get("pr"))):
            return cached

    repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
    slug = cfg.get("github_repo")
    base, head = ref.get("base"), ref.get("head")
    pr_num = inp.get("pr") or (case.get("provenance") or {}).get("pr")
    raw_diff = ""
    snapshots: Dict[str, str] = {}

    if repo and (repo / ".git").exists() and base and head:
        rc, out = git_run(repo, ["diff", "--unified=4", f"{base}..{head}"])
        if rc == 0:
            raw_diff = out
    elif slug:
        if base and head:
            rc, out, _ = gh_run(Path.cwd(), ["api", "-H", "Accept: application/vnd.github.v3.diff", f"repos/{slug}/compare/{base}...{head}"])
            if rc == 0:
                raw_diff = out
        if not raw_diff and pr_num:
            rc, out, _ = gh_run(Path.cwd(), ["pr", "diff", str(pr_num), "-R", slug])
            if rc == 0:
                raw_diff = out

    if not raw_diff:
        return None
    clean_diff, raw_n, clean_n, changed_files = strip_diff_noise(raw_diff)
    truncated = len(clean_diff) > 48000
    diff_text = clean_diff[:48000] + ("\n... [diff truncated] ...\n" if truncated else "")

    if head and ((repo and (repo / ".git").exists()) or slug):
        wins = _hunk_windows(clean_diff)
        ordered = list(dict.fromkeys(list(inp.get("files") or []) + changed_files))
        # Prioritize production source files over tests/docs so context budget focuses on changed logic
        ordered.sort(key=lambda f: (1 if re.search(r"(^|/)(tests?|__tests__|docs?|examples?)/|(\.|_)(test|spec)\.", f, re.IGNORECASE) else 0))
        used, max_total, per_file = 0, 32000, 9000
        for fpath in ordered:
            if used >= max_total:
                break
            txt = ""
            if repo and (repo / ".git").exists():
                rc, out = git_run(repo, ["show", f"{head}:{fpath}"])
                if rc == 0:
                    txt = out
            elif slug:
                rc, out, _ = gh_run(Path.cwd(), ["api", "-H", "Accept: application/vnd.github.raw", f"repos/{slug}/contents/{fpath}?ref={head}"])
                if rc == 0:
                    txt = out
            if txt:
                chunk = _slice_around_hunks(txt, wins.get(fpath, []), min(per_file, max_total - used))
                snapshots[fpath] = chunk
                used += len(chunk)

    bundle = {
        "snapshot_v": 2, "base": base, "head": head, "pr": pr_num,
        "raw_lines": raw_n, "clean_lines": clean_n, "stripped_lines": max(0, raw_n - clean_n),
        "changed_files": changed_files, "diff": diff_text, "snapshots": snapshots,
    }
    write_json(bpath, bundle)
    return bundle


def extract_json_obj(text: str) -> Dict[str, Any]:
    dec = json.JSONDecoder()
    # 1. Prefer the last fenced ```json ... ``` object
    for m in reversed(list(re.finditer(r"```json\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE))):
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    # 2. Scan all '{' positions via raw_decode; prefer last dict carrying eval schema keys
    cands: List[Dict[str, Any]] = []
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx == -1:
            break
        try:
            obj, end = dec.raw_decode(text, idx)
            if isinstance(obj, dict):
                cands.append(obj)
            pos = max(idx + 1, end)
        except json.JSONDecodeError:
            pos = idx + 1
    for obj in reversed(cands):
        if any(k in obj for k in ("findings", "trial_id", "label", "response")):
            return obj
    if cands:
        return cands[-1]
    raise ValueError("No valid JSON object found in model output")


def first_line(body: str, limit: int = 110) -> str:
    for ln in (body or "").splitlines():
        s = re.sub(r"^#+\s*", "", ln).strip()
        if s and not s.startswith(("<!--", "```", ">")):
            return (s[: limit - 1] + "…") if len(s) > limit else s
    return ""


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    if (suite / "config.json").exists() and not args.force:
        raise SystemExit(f"Suite already exists at {suite} (use --force to overwrite)")
    repo = Path(args.repo).resolve() if args.repo else (None if args.github else Path.cwd().resolve())
    slug = args.github or (github_slug_of(repo) if (repo and (repo / ".git").exists()) else None)
    head_sha = None
    if repo and (repo / ".git").exists():
        rc, out = git_run(repo, ["rev-parse", "HEAD"])
        head_sha = out.strip() if rc == 0 else None
    elif slug:
        rc, out, _ = gh_run(Path.cwd(), ["api", f"repos/{slug}/commits?per_page=1", "--jq", ".[0].sha"])
        head_sha = out.strip() if rc == 0 else None

    cfg = {
        "name": args.name,
        "archetype": args.archetype,
        "created_at": now_iso(),
        "repo_root": str(repo) if repo else None,
        "github_repo": slug,
        "sut": {
            "description": args.desc,
            "rules_file": args.rules,
            "instructions": args.instructions or "",
        },
        "eval": {"model": args.model or "session-default", "reps": args.reps, "holdout_ratio": 0.33},
        "watermark": {"last_synced_at": now_iso(), "last_synced_commit": head_sha, "note": "Initial suite"},
    }
    (suite / "cases").mkdir(parents=True, exist_ok=True)
    (suite / "runs").mkdir(parents=True, exist_ok=True)
    write_json(suite / "config.json", cfg)
    if not (suite / "labels.json").exists():
        write_json(suite / "labels.json", {"extras": {}})
    print(json.dumps({"status": "initialized", "suite": str(suite), "github_repo": slug, "watermark": cfg["watermark"]}, indent=2))


def cmd_add(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    raw = json.load(sys.stdin) if args.file == "-" else read_json(Path(args.file))
    items = raw if isinstance(raw, list) else [raw]
    added, warnings = [], []
    for c in items:
        for req in ("id", "kind", "input", "expected"):
            if req not in c:
                raise SystemExit(f"Case missing '{req}'")
        cid = str(c["id"])
        if c["kind"] not in KINDS:
            raise SystemExit(f"Invalid kind '{c['kind']}' (use positive or control)")
        if re.search(r"(^|[-_.])(pos|positive|ctrl|control|healthy|buggy|bypass|leak)([-_.]|$)", cid.lower()):
            warnings.append(f"'{cid}' hints at kind/bug; prefer neutral IDs like 'pr-142' or 'case-001'.")
        c.setdefault("status", "active")
        c.setdefault("split", "dev")
        c.setdefault("provenance", {})
        c.setdefault("created_at", now_iso())
        dest = suite / "cases" / f"{cid}.json"
        if dest.exists() and not args.overwrite:
            raise SystemExit(f"Case '{cid}' already exists (use --overwrite)")
        write_json(dest, c)
        added.append(cid)
        if not args.no_bundle:
            b = fetch_clean_bundle(suite, cfg, c)
            if b and b["clean_lines"] > LARGE_DIFF_LINES:
                warnings.append(f"'{cid}' has {b['clean_lines']} changed lines (>{LARGE_DIFF_LINES}); large PRs cost more.")

    cases = load_cases(suite)
    pos = sum(1 for x in cases if x["kind"] == "positive")
    ctrl = sum(1 for x in cases if x["kind"] == "control")
    print(json.dumps({"added": added, "active": len(cases), "positives": pos, "controls": ctrl, "dataset_hash": dataset_hash(cases), "warnings": warnings}, indent=2))


def cmd_retire(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    c = load_case(suite, args.case_id)
    c["status"] = "retired"
    c["retired_at"] = now_iso()
    c["retired_reason"] = args.reason
    write_json(suite / "cases" / f"{c['id']}.json", c)
    print(json.dumps({"retired": args.case_id, "dataset_hash": dataset_hash(load_cases(suite))}, indent=2))


def cmd_split(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    cases = load_cases(suite)
    pos = [c for c in cases if c["kind"] == "positive"]
    if len(pos) < MIN_POSITIVES_FOR_SPLIT and not args.force:
        raise SystemExit(f"Need >= {MIN_POSITIVES_FOR_SPLIT} positive cases to lock holdout (have {len(pos)}). Grow the suite or pass --force.")
    ratio = cfg["eval"].get("holdout_ratio", 0.33)
    rng = random.Random(args.seed)
    moved = 0
    for kind in KINDS:
        grp = [c for c in cases if c["kind"] == kind]
        target = max(1, int(round(len(grp) * ratio))) if len(grp) >= 3 else 0
        existing = [c for c in grp if c.get("split") == "holdout"]
        need = target - len(existing)
        if need <= 0:
            continue
        cands = sorted([c for c in grp if c.get("split", "dev") != "holdout"], key=lambda x: x["id"])
        rng.shuffle(cands)
        for ch in cands[:need]:
            ch["split"] = "holdout"
            write_json(suite / "cases" / f"{ch['id']}.json", ch)
            moved += 1
    cases = load_cases(suite)
    cnt = Counter((c.get("split", "dev"), c["kind"]) for c in cases)
    print(json.dumps({"newly_locked_holdout": moved, "counts": {f"{s}_{k}": cnt[(s, k)] for s in ("dev", "holdout") for k in KINDS}, "dataset_hash": dataset_hash(cases)}, indent=2))


def _default_task(arch: str) -> str:
    if arch == "detection":
        return (
            "Review this pull request diff and surrounding file context for real bugs, logic errors, "
            "edge cases, security/concurrency issues, and behavioral regressions. "
            "Report concrete defects as `severity: \"important\"`, minor suggestions as `severity: \"nit\"`, "
            "or return an empty `findings` array if the change is clean."
        )
    if arch == "classification":
        return "Classify this artifact according to the active rules and label schema."
    return "Implement the requested fix cleanly inside your isolated worktree."


def _read_repo_context(cfg: Dict[str, Any]) -> str:
    parts = []
    repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
    instr = cfg["sut"].get("instructions") or _default_task(cfg.get("archetype", "detection"))
    parts.append("## Instructions\n" + instr)
    if repo and (repo / "AGENTS.md").is_file():
        parts.append("## Repository Context (AGENTS.md)\n" + (repo / "AGENTS.md").read_text(encoding="utf-8", errors="replace")[:16000])
    rf = cfg["sut"].get("rules_file")
    if rf:
        rp = Path(rf) if Path(rf).is_absolute() else ((repo / rf) if repo else Path(rf))
        if rp.is_file():
            parts.append(f"## Active Rules ({rf})\n" + rp.read_text(encoding="utf-8", errors="replace")[:16000])
    return "\n\n".join(parts)


def _schema_instructions(arch: str, tid: str) -> str:
    if arch == "detection":
        return (
            f'Return ONLY valid JSON: `{{"trial_id":"{tid}","findings":[{{"severity":"important"|"nit","location":"file:line","summary":"short title","details":"root cause"}}]}}` '
            '(empty `findings` array if clean).'
        )
    if arch == "classification":
        return f'Return ONLY valid JSON: `{{"trial_id":"{tid}","label":"<label>","criteria":{{}},"rationale":"brief reason"}}`.'
    return f'Return ONLY valid JSON: `{{"trial_id":"{tid}","response":"summary","diff":"","changed_files":[]}}`.'


def cmd_prep(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    cases = load_cases(suite)
    if not cases:
        raise SystemExit("No active cases in suite")

    if args.screen_from:
        base_sum = _compute_summary(suite, args.screen_from)
        dev_map = {c["id"]: c for c in cases if c.get("split", "dev") == "dev"}
        missed = sorted({m["case_id"] for m in base_sum["dev"]["misses"] if m["case_id"] in dev_map})
        rng = random.Random(args.seed)
        caught = sorted(cid for cid, c in dev_map.items() if c["kind"] == "positive" and cid not in missed)
        ctrls = sorted(cid for cid, c in dev_map.items() if c["kind"] == "control")
        rng.shuffle(caught)
        rng.shuffle(ctrls)
        selected = [dev_map[cid] for cid in sorted(set(missed + caught[: args.guards] + ctrls[: args.controls]))]
        reps = args.reps or 1
    else:
        selected = [c for c in cases if args.split == "all" or c.get("split", "dev") == args.split]
        if args.sample and args.sample < len(selected):
            rng = random.Random(args.seed)
            pos = [c for c in selected if c["kind"] == "positive"]
            ctrl = [c for c in selected if c["kind"] == "control"]
            rng.shuffle(pos)
            rng.shuffle(ctrl)
            half = args.sample // 2
            selected = sorted(pos[: max(1, half)] + ctrl[: args.sample - max(1, half)], key=lambda x: x["id"])
        reps = args.reps or int(cfg["eval"].get("reps", 3))

    run_id = args.run_id or default_run_id()
    rdir = suite / "runs" / run_id
    if rdir.exists() and not args.force:
        raise SystemExit(f"Run '{run_id}' already exists (pass --force to overwrite)")
    for sub in ("blind", "outputs", "checks", "grades", "judge"):
        (rdir / sub).mkdir(parents=True, exist_ok=True)

    raw_trials = [{"case_id": c["id"], "split": c.get("split", "dev"), "rep": r} for c in selected for r in range(1, reps + 1)]
    rng_t = random.Random(args.seed + len(raw_trials))
    rng_t.shuffle(raw_trials)
    width = max(2, len(str(len(raw_trials))))
    static_ctx = _read_repo_context(cfg)
    arch = cfg["archetype"]
    rf = cfg["sut"].get("rules_file")
    repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
    rules_hash = sha_file(Path(rf) if (rf and Path(rf).is_absolute()) else (repo / rf)) if (rf and (repo or Path(rf).is_absolute())) else None

    trials_meta: Dict[str, Any] = {}
    tasks = []
    for idx, tr in enumerate(raw_trials, start=1):
        tid = f"t{idx:0{width}d}"
        c = load_case(suite, tr["case_id"])
        inp = c["input"]
        blind_path = rdir / "blind" / f"{tid}.md"
        out_path = rdir / "outputs" / f"{tid}.json"
        chk_path = rdir / "checks" / f"{tid}.json"
        grd_path = rdir / "grades" / f"{tid}.json"

        # Materialize a self-contained blind prompt file (zero case_id, expected, or spoilers!)
        sections = [f"# Blind Evaluation Trial `{tid}`", static_ctx]
        if inp.get("pr_title"):
            sections.append(f"## Pull Request Title\n{inp['pr_title']}")
        if inp.get("prompt"):
            sections.append(f"## Task\n{inp['prompt']}")
        if inp.get("type") in ("git_diff", "github_pr"):
            b = fetch_clean_bundle(suite, cfg, c)
            if b:
                sections.append("## Diff (lockfiles stripped)\n```diff\n" + b["diff"] + "\n```")
                if b.get("snapshots"):
                    snaps = "\n\n".join(f"### {k}\n```\n{v}\n```" for k, v in b["snapshots"].items())
                    sections.append("## Surrounding Files at Head\n" + snaps)
        elif inp.get("type") == "artifact":
            p_val = inp.get("payload")
            sections.append("## Artifact\n" + (p_val if isinstance(p_val, str) else json.dumps(p_val, indent=2)))
        elif inp.get("type") == "git_task":
            sections.append(f"## Base Commit\n`{(inp.get('ref') or {}).get('base', '')}` — perform all edits strictly inside your isolated worktree.")
        if args.cmd:
            sections.append("## Output Format\nFirst briefly trace the changed code paths and invariants. Then end your response with a single ```json ... ``` block containing ONLY:\n" + _schema_instructions(arch, tid) + "\nDo not write any files.")
        else:
            sections.append("## Output Format\n" + _schema_instructions(arch, tid) + f"\nWrite the JSON object to `{out_path}`.")
        blind_path.write_text("\n\n".join(s for s in sections if s) + "\n", encoding="utf-8")

        trials_meta[tid] = {
            "case_id": c["id"], "split": tr["split"], "rep": tr["rep"],
            "blind_path": str(blind_path), "output_path": str(out_path),
            "checks_path": str(chk_path) if c["expected"].get("checks") else None,
            "grade_path": str(grd_path),
        }
        tasks.append({"trial_id": tid, "blind_path": str(blind_path), "output_path": str(out_path)})

    meta = {
        "run_id": run_id, "created_at": now_iso(), "archetype": arch,
        "model": args.model or cfg["eval"].get("model", "session-default"),
        "reps": reps, "is_baseline": bool(args.baseline), "note": args.note or "",
        "screen_from": args.screen_from, "dataset_hash": dataset_hash(selected),
        "rules_hash": rules_hash, "case_ids": [c["id"] for c in selected], "trials": trials_meta,
    }
    write_json(rdir / "run.json", meta)

    # Optional universal parallel --cmd execution (works with any CLI/subscription, zero API tables!)
    if args.cmd:
        start = time.time()
        done = errs = 0

        def run_one(t: Dict[str, Any]) -> bool:
            prompt_text = Path(t["blind_path"]).read_text(encoding="utf-8")
            proc = subprocess.run(args.cmd, input=prompt_text, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=240)
            out_p = Path(t["output_path"])
            if proc.returncode != 0:
                return False
            try:
                obj = extract_json_obj(proc.stdout)
            except Exception:
                if out_p.is_file():
                    obj = read_json(out_p)
                else:
                    return False
            obj["trial_id"] = t["trial_id"]
            write_json(out_p, obj)
            return True

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = [pool.submit(run_one, t) for t in tasks]
            for fut in concurrent.futures.as_completed(futs):
                done += 1
                try:
                    if not fut.result():
                        errs += 1
                except Exception:
                    errs += 1
                sys.stderr.write(f"\r[{done}/{len(tasks)}] blind trials done · {errs} errors · {int(time.time() - start)}s")
                sys.stderr.flush()
        sys.stderr.write("\n")

    print(json.dumps({"run_id": run_id, "cases": len(selected), "trials": len(tasks), "blind_dir": str(rdir / "blind"), "tasks": tasks}, indent=2))


def cmd_check(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    meta = read_json(suite / "runs" / args.run_id / "run.json")
    tr = meta["trials"][args.trial]
    c = load_case(suite, tr["case_id"])
    workdir = Path(args.workdir).resolve()
    results, all_ok = [], True
    for i, chk in enumerate(c["expected"].get("checks", [])):
        cid = chk.get("id", f"chk-{i+1}")
        ctype = chk.get("type", "command")
        ok, detail = False, ""
        if ctype == "command":
            try:
                p = subprocess.run(chk["cmd"], cwd=str(workdir), shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=int(chk.get("timeout_sec", 120)))
                ok = p.returncode == int(chk.get("expect_exit_code", 0))
                detail = f"exit={p.returncode}; tail={(p.stdout + p.stderr)[-300:]}"
            except subprocess.TimeoutExpired:
                detail = "timeout"
        elif ctype == "file_regex":
            fp = workdir / chk["path"]
            ok = fp.is_file() and (bool(re.search(chk["pattern"], fp.read_text(errors="replace"), re.MULTILINE)) == bool(chk.get("expect_match", True)))
            detail = f"file_regex ok={ok}"
        all_ok = all_ok and ok
        results.append({"id": cid, "passed": ok, "detail": detail})
    out_p = Path(tr["checks_path"] or (suite / "runs" / args.run_id / "checks" / f"{args.trial}.json"))
    write_json(out_p, {"trial_id": args.trial, "all_passed": all_ok, "checks": results})
    print(f"CHECKS {args.trial} passed={all_ok} ({sum(1 for r in results if r['passed'])}/{len(results)})")


def _auto_grade_run(suite: Path, cfg: Dict[str, Any], run_id: str) -> Tuple[int, List[str]]:
    rdir = suite / "runs" / run_id
    meta = read_json(rdir / "run.json")
    arch = cfg["archetype"]
    auto_cnt = 0
    still_need: List[str] = []

    for tid, tr in sorted(meta["trials"].items()):
        gpath, opath = Path(tr["grade_path"]), Path(tr["output_path"])
        if gpath.is_file():
            continue
        if not opath.is_file():
            continue
        c = load_case(suite, tr["case_id"])
        out = read_json(opath)

        if arch == "classification":
            exp = c["expected"]
            ok = True
            grade: Dict[str, Any] = {"trial_id": tid, "rep": tr["rep"], "archetype": "classification"}
            if "label" in exp:
                pred, gold = str(out.get("label", "")).strip(), str(exp["label"]).strip()
                ok = pred.lower() == gold.lower()
                grade.update({"expected_label": gold, "predicted_label": pred})
            if "criteria" in exp:
                pc = out.get("criteria") or {}
                ok = ok and all(str(pc.get(k, "")).strip().lower() == str(v).strip().lower() for k, v in exp["criteria"].items())
            grade["passed"] = ok
            write_json(gpath, grade)
            auto_cnt += 1
        elif arch == "generation" and not c["expected"].get("rubric"):
            cpath = Path(tr["checks_path"]) if tr.get("checks_path") else None
            if cpath and cpath.is_file():
                chk = read_json(cpath)
                write_json(gpath, {"trial_id": tid, "rep": tr["rep"], "archetype": "generation", "checks_passed": bool(chk["all_passed"]), "rubric_results": [], "passed": bool(chk["all_passed"])})
                auto_cnt += 1
        elif arch == "detection":
            findings = out.get("findings") or []
            if c["kind"] == "control":
                extras = [{"severity": str(f.get("severity", "nit")).lower(), "location": str(f.get("location", "")), "summary": str(f.get("summary", ""))} for f in findings if isinstance(f, dict)]
                write_json(gpath, {"trial_id": tid, "rep": tr["rep"], "archetype": "detection", "finding_matches": [], "extras": extras})
                auto_cnt += 1
            elif len(findings) == 0:
                matches = [{"finding_id": ef["id"], "matched": False, "severity": None, "matched_output_index": None, "reason": "No findings reported."} for ef in c["expected"].get("findings", [])]
                write_json(gpath, {"trial_id": tid, "rep": tr["rep"], "archetype": "detection", "finding_matches": matches, "extras": []})
                auto_cnt += 1
            else:
                still_need.append(tid)
        else:
            still_need.append(tid)

    return auto_cnt, still_need


def _write_judge_batches(suite: Path, cfg: Dict[str, Any], run_id: str, tids: List[str], batch_size: int = 8) -> List[str]:
    rdir = suite / "runs" / run_id
    meta = read_json(rdir / "run.json")
    arch = cfg["archetype"]
    batch_files = []
    for bidx in range(0, len(tids), batch_size):
        chunk = tids[bidx : bidx + batch_size]
        bpath = rdir / "judge" / f"batch_{(bidx // batch_size) + 1}.md"
        lines = [
            f"# Impartial Judge Batch ({arch}) — Run `{run_id}`",
            "Grade each trial below independently and write one valid JSON file to its listed `grade_path`.",
            "Do NOT reveal individual trial details in chat (some trials may be blind holdout). Reply ONLY: `GRADED BATCH`.",
            "",
        ]
        if arch == "detection":
            lines.append('Detection grade schema: `{"trial_id":"...","archetype":"detection","finding_matches":[{"finding_id":"...","matched":true|false,"severity":"important"|"nit"|null,"matched_output_index":0|null,"reason":"short quote"}],"extras":[{"severity":"...","location":"...","summary":"..."}]}`')
            lines.append("Match ONLY if a finding identifies the SAME root-cause defect and relevant file/symbol.")
        else:
            lines.append('Generation grade schema: `{"trial_id":"...","archetype":"generation","checks_passed":true|false,"rubric_results":[{"id":"...","passed":true|false,"evidence":"quote","reason":"..."}],"passed":true|false}`')
            lines.append("Set `passed: true` ONLY if `checks_passed` AND every rubric item pass.")
        for tid in chunk:
            tr = meta["trials"][tid]
            c = load_case(suite, tr["case_id"])
            payload = {
                "trial_id": tid,
                "grade_path": tr["grade_path"],
                "expected": c["expected"],
                "sut_output": read_json(Path(tr["output_path"])),
                "checks": read_json(Path(tr["checks_path"])) if (tr.get("checks_path") and Path(tr["checks_path"]).is_file()) else None,
            }
            lines.append(f"\n## Trial `{tid}` → write to `{tr['grade_path']}`\n```json\n{json.dumps(payload, indent=2)}\n```")
        bpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
        batch_files.append(str(bpath))
    return batch_files


def _compute_summary(suite: Path, run_id: str) -> Dict[str, Any]:
    cfg = load_cfg(suite)
    labels = read_json(suite / "labels.json") if (suite / "labels.json").is_file() else {"extras": {}}
    ex_labels = labels.get("extras", {})
    rdir = suite / "runs" / run_id
    meta = read_json(rdir / "run.json")
    arch = cfg["archetype"]
    majority = (meta["reps"] // 2) + 1

    cases_by_id = {cid: load_case(suite, cid) for cid in meta["case_ids"]}
    grades_by_case: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    missing = 0
    for tid, tr in meta["trials"].items():
        gp = Path(tr["grade_path"])
        if gp.is_file():
            g = read_json(gp)
            g.setdefault("rep", tr["rep"])
            grades_by_case[tr["case_id"]].append(g)
        else:
            missing += 1

    def score_split(clist: List[Dict[str, Any]]) -> Dict[str, Any]:
        caught = total = ctrl_reviews = ctrl_imp = ctrl_all = ctrl_unlabeled = 0
        outcomes: Dict[str, bool] = {}
        case_rows: List[Dict[str, Any]] = []
        misses: List[Dict[str, Any]] = []
        extras_all: List[Dict[str, Any]] = []

        for c in clist:
            cid = c["id"]
            gs = grades_by_case.get(cid, [])
            if not gs:
                case_rows.append({"case_id": cid, "kind": c["kind"], "ok": None, "note": "Unscored (no trial output)"})
                continue
            if arch == "detection":
                if c["kind"] == "positive":
                    for f in c["expected"].get("findings", []):
                        fid = f["id"]
                        total += 1
                        hits = 0
                        any_hits = 0
                        reasons = []
                        for g in gs:
                            m = next((x for x in g.get("finding_matches", []) if x.get("finding_id") == fid), None)
                            if m and m.get("matched"):
                                any_hits += 1
                                sev = str(m.get("severity", "important")).lower()
                                if f.get("min_severity", "important") == "any" or sev in ("important", "critical", "high", "security"):
                                    hits += 1
                            if m and m.get("reason"):
                                reasons.append(m["reason"])
                        ok = hits >= majority
                        outcomes[f"{cid}::{fid}"] = ok
                        if ok:
                            caught += 1
                        else:
                            misses.append({"case_id": cid, "finding_id": fid, "description": f["description"], "matched_any": any_hits, "reasons": reasons[:2]})
                        case_rows.append({"case_id": cid, "kind": "positive", "ok": ok, "note": reasons[0][:90] if reasons else f["description"][:90]})
                else:
                    c_imp = c_nit = 0
                    top_flag = None
                    for g in gs:
                        ctrl_reviews += 1
                        for ex in g.get("extras", []):
                            sev = str(ex.get("severity", "nit")).lower()
                            loc = str(ex.get("location", ""))
                            sm = str(ex.get("summary", ""))
                            eid = extra_id_of(cid, sm, loc)
                            lbl = ex_labels.get(eid, {}).get("label")
                            if lbl == "real":
                                continue
                            ctrl_all += 1
                            if sev in ("important", "critical", "high", "security"):
                                ctrl_imp += 1
                                c_imp += 1
                                if lbl is None:
                                    ctrl_unlabeled += 1
                                if top_flag is None:
                                    top_flag = f"[{eid}] {sm}"
                            else:
                                c_nit += 1
                            extras_all.append({"extra_id": eid, "case_id": cid, "severity": sev, "location": loc, "summary": sm, "label": lbl})
                    case_rows.append({"case_id": cid, "kind": "control", "ok": c_imp == 0, "imp": c_imp, "nit": c_nit, "note": top_flag or f"{c_nit} minor notes"})
            else:
                passes = sum(1 for g in gs if g.get("passed"))
                ok = passes >= majority
                outcomes[cid] = ok
                if c["kind"] == "positive" or arch == "classification":
                    total += 1
                    if ok:
                        caught += 1
                    else:
                        misses.append({"case_id": cid, "passes": passes, "reps": len(gs)})
                case_rows.append({"case_id": cid, "kind": c["kind"], "ok": ok, "note": f"{passes}/{len(gs)} passed"})

        lo, hi = wilson_ci(caught, total)
        return {
            "caught": caught, "total": total, "rate": (caught / total) if total else 0.0,
            "ci95": [round(lo, 4), round(hi, 4)],
            "ctrl_reviews": ctrl_reviews,
            "noise_imp": round(ctrl_imp / ctrl_reviews, 3) if ctrl_reviews else 0.0,
            "noise_all": round(ctrl_all / ctrl_reviews, 3) if ctrl_reviews else 0.0,
            "unlabeled_imp": ctrl_unlabeled,
            "outcomes": outcomes, "misses": misses, "rows": case_rows, "extras": extras_all,
        }

    dev = score_split([c for c in cases_by_id.values() if c.get("split", "dev") == "dev"])
    hold = score_split([c for c in cases_by_id.values() if c.get("split") == "holdout"])
    summary = {"run_id": run_id, "scored_at": now_iso(), "meta": meta, "missing_grades": missing, "dev": dev, "holdout": hold}
    write_json(rdir / "summary.json", summary)
    return summary


def cmd_score(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    auto_cnt, need = _auto_grade_run(suite, cfg, args.run_id)
    if need:
        batches = _write_judge_batches(suite, cfg, args.run_id, need)
        print(json.dumps({"auto_graded": auto_cnt, "needs_judge_count": len(need), "judge_batches": batches}, indent=2))
        return

    s = _compute_summary(suite, args.run_id)
    d, h, m = s["dev"], s["holdout"], s["meta"]
    if args.json:
        safe_h = {k: h[k] for k in ("caught", "total", "rate", "ci95", "noise_imp", "noise_all")}
        print(json.dumps({"run_id": args.run_id, "dev": {k: v for k, v in d.items() if k not in ("extras", "outcomes")}, "holdout_aggregate_only": safe_h}, indent=2))
        return

    # Native 5-Second Scorecard!
    pct = d["rate"] * 100.0
    lo, hi = d["ci95"][0] * 100.0, d["ci95"][1] * 100.0
    noise_str = f" · {d['noise_imp']:.2f} flags/clean PR" if m["archetype"] == "detection" and d["ctrl_reviews"] else ""
    print(f"BOTTOM LINE   {d['caught']} of {d['total']} ({pct:.0f}%) [95% CI {lo:.0f}%..{hi:.0f}%]{noise_str}  (run={args.run_id}, reps={m['reps']})")
    if h["total"] > 0 or h["ctrl_reviews"] > 0:
        hpct = h["rate"] * 100.0
        hnoise = f" · {h['noise_imp']:.2f} flags/clean PR" if m["archetype"] == "detection" and h["ctrl_reviews"] else ""
        print(f"BLIND HOLDOUT {h['caught']} of {h['total']} ({hpct:.0f}%){hnoise}  (aggregate only)")
    if s["missing_grades"]:
        print(f"WARNING       {s['missing_grades']} trial outputs missing")

    pos_rows = [r for r in d["rows"] if r["kind"] == "positive"]
    ctrl_rows = [r for r in d["rows"] if r["kind"] == "control"]
    if pos_rows:
        print("\nREAL BUGS / TASKS TESTED (dev)")
        for r in pos_rows:
            mark = "?" if r["ok"] is None else ("✓" if r["ok"] else "✗")
            status = "Unscored" if r["ok"] is None else ("Caught" if r["ok"] else "Missed")
            print(f"  {mark} {r['case_id']:<14} {status:<9} {r['note']}")
    if ctrl_rows:
        print("\nCLEAN PRS / CONTROLS TESTED (dev)")
        for r in ctrl_rows:
            mark = "?" if r["ok"] is None else ("✓" if r["ok"] else "!")
            status = "Unscored" if r["ok"] is None else ("Clean" if r["ok"] else f"{r.get('imp', 1)} Flag(s)")
            print(f"  {mark} {r['case_id']:<14} {status:<10} {r['note']}")
    if d["unlabeled_imp"]:
        print(f"\nNEXT          {d['unlabeled_imp']} flag(s) on clean PRs waiting for review -> `eval.py label <suite> <ex-id> real|noise`")


def cmd_show(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    s = _compute_summary(suite, args.run_id)
    if args.case:
        c = load_case(suite, args.case)
        if c.get("split") == "holdout":
            raise SystemExit(f"BLIND HOLDOUT GUARD: '{args.case}' is in holdout and cannot be inspected.")
        trials = []
        for tid, tr in sorted(s["meta"]["trials"].items()):
            if tr["case_id"] == args.case:
                trials.append({
                    "trial_id": tid, "rep": tr["rep"],
                    "grade": read_json(Path(tr["grade_path"])) if Path(tr["grade_path"]).is_file() else None,
                    "output": read_json(Path(tr["output_path"])) if (args.include_outputs and Path(tr["output_path"]).is_file()) else None,
                })
        print(json.dumps({"case": c, "trials": trials}, indent=2))
    elif args.misses:
        print(json.dumps({"run_id": args.run_id, "dev_misses": s["dev"]["misses"]}, indent=2))
    elif args.extras:
        exs = [e for e in s["dev"]["extras"] if e["label"] is None and e["severity"] in ("important", "critical", "high", "security")]
        print(json.dumps({"run_id": args.run_id, "dev_unlabeled_flags": exs}, indent=2))
    else:
        cmd_score(argparse.Namespace(suite_dir=str(suite), run_id=args.run_id, json=False))


def cmd_label(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    p = suite / "labels.json"
    labels = read_json(p) if p.is_file() else {"extras": {}}
    labels["extras"][args.extra_id] = {"label": args.label, "note": args.note or "", "at": now_iso()}
    write_json(p, labels)
    print(json.dumps({"saved": args.extra_id, "label": args.label}))


def _baseline_drift(suite: Path, dhash: str, model: str, reps: int) -> Optional[float]:
    bases = []
    for rdir in sorted((suite / "runs").iterdir()):
        sp = rdir / "summary.json"
        if sp.is_file():
            s = read_json(sp)
            m = s["meta"]
            if m.get("is_baseline") and m.get("dataset_hash") == dhash and m.get("model") == model and m.get("reps") == reps:
                bases.append(s)
    if len(bases) < 2:
        return None
    by_rules: Dict[Any, List[Dict[str, Any]]] = defaultdict(list)
    for b in bases:
        by_rules[b["meta"].get("rules_hash")].append(b)
    diffs = [abs(g[i]["dev"]["rate"] - g[j]["dev"]["rate"]) for g in by_rules.values() if len(g) >= 2 for i in range(len(g)) for j in range(i + 1, len(g))]
    return round(max(diffs), 4) if diffs else None


def cmd_compare(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    sa, sb = _compute_summary(suite, args.run_a), _compute_summary(suite, args.run_b)
    ma, mb = sa["meta"], sb["meta"]
    parity = [f"{k}: {ma.get(k)} != {mb.get(k)}" for k in ("archetype", "model", "reps", "dataset_hash") if ma.get(k) != mb.get(k)]

    def paired(oa: Dict[str, bool], ob: Dict[str, bool]) -> Tuple[List[str], List[str], float]:
        shared = sorted(set(oa) & set(ob))
        gained = [k for k in shared if (not oa[k]) and ob[k]]
        lost = [k for k in shared if oa[k] and (not ob[k])]
        return gained, lost, round(mcnemar_p(len(lost), len(gained)), 4)

    dg, dl, dp = paired(sa["dev"]["outcomes"], sb["dev"]["outcomes"])
    hg, hl, hp = paired(sa["holdout"]["outcomes"], sb["holdout"]["outcomes"])
    drift = _baseline_drift(suite, mb["dataset_hash"], mb["model"], mb["reps"])
    ddelta = round(sb["dev"]["rate"] - sa["dev"]["rate"], 4)
    hdelta = round(sb["holdout"]["rate"] - sa["holdout"]["rate"], 4) if sb["holdout"]["total"] else None

    ex_b_files = {(e["case_id"], e["location"].split(":")[0].lower()) for e in sb["dev"]["extras"] if e["severity"] in ("important", "critical", "high", "security")}
    disappeared = [e for e in sa["dev"]["extras"] if e["severity"] in ("important", "critical", "high", "security") and (e["case_id"], e["location"].split(":")[0].lower()) not in ex_b_files]

    if args.json:
        print(json.dumps({"parity_warnings": parity, "dev_delta": ddelta, "dev_gained": dg, "dev_lost": dl, "dev_p": dp, "holdout_delta": hdelta, "holdout_gained_count": len(hg), "holdout_lost_count": len(hl), "baseline_drift": drift, "disappeared_dev_flags": disappeared}, indent=2))
        return

    print(f"COMPARE       {args.run_a} -> {args.run_b}")
    if parity:
        print(f"PARITY WARN   {'; '.join(parity)}")
    print(f"DEV           {sa['dev']['rate']*100:.1f}% -> {sb['dev']['rate']*100:.1f}% ({ddelta*100:+.1f} pts, +{len(dg)}/-{len(dl)}, p={dp}) · flags/clean PR: {sa['dev']['noise_imp']:.2f} -> {sb['dev']['noise_imp']:.2f}")
    if hdelta is not None:
        print(f"BLIND HOLDOUT {sa['holdout']['rate']*100:.1f}% -> {sb['holdout']['rate']*100:.1f}% ({hdelta*100:+.1f} pts, +{len(hg)}/-{len(hl)}) · flags/clean PR: {sa['holdout']['noise_imp']:.2f} -> {sb['holdout']['noise_imp']:.2f}")
    if drift is not None:
        verdict = "exceeds baseline variance" if abs(ddelta) > drift else "within baseline variance"
        print(f"VARIANCE      {verdict} (|delta|={abs(ddelta)*100:.1f}% vs drift={drift*100:.1f}%)")
    else:
        print("VARIANCE      not measured yet (run two identical --baseline runs)")
    if dg:
        print("NEWLY CAUGHT  " + ", ".join(dg))
    if dl:
        print("NEWLY MISSED  " + ", ".join(dl))
    if disappeared:
        print(f"DISAPPEARED   {len(disappeared)} clean-PR flag(s) vanished — spot-check they weren't real catches")


def cmd_audit(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
    cases = load_cases(suite)
    pos = sum(1 for c in cases if c["kind"] == "positive")
    ctrl = sum(1 for c in cases if c["kind"] == "control")
    hold = sum(1 for c in cases if c.get("split") == "holdout")
    dhash = dataset_hash(cases)
    warns = []
    if pos < MIN_POSITIVES_FOR_SPLIT:
        warns.append(f"Small set ({pos} positives); aim for >= {MIN_POSITIVES_FOR_SPLIT} before trusting rule tuning.")
    if pos >= MIN_POSITIVES_FOR_SPLIT and hold == 0:
        warns.append("No blind holdout locked yet; run `split`.")
    if pos >= MIN_POSITIVES_FOR_SPLIT and _baseline_drift(suite, dhash, cfg["eval"]["model"], cfg["eval"]["reps"]) is None:
        warns.append("Run-to-run variance not measured for current dataset_hash; run two --baseline runs.")

    missing_commits, moved_files, aging = [], [], []
    now = datetime.now(timezone.utc)
    for c in cases:
        disp = f"<holdout:{sha(c['id'])[:6]}>" if c.get("split") == "holdout" else c["id"]
        if repo and (repo / ".git").exists():
            ref = c.get("input", {}).get("ref") or {}
            for k in ("base", "head", "commit"):
                if ref.get(k) and git_run(repo, ["cat-file", "-e", f"{ref[k]}^{{commit}}"])[0] != 0:
                    missing_commits.append({"case": disp, "sha": ref[k]})
            for f in c.get("input", {}).get("files", []):
                if not (repo / f).exists():
                    moved_files.append({"case": disp, "path": f})
        occ = c.get("occurred_at")
        if occ:
            try:
                odt = datetime.fromisoformat(occ.replace("Z", "+00:00"))
                if odt.tzinfo is None:
                    odt = odt.replace(tzinfo=timezone.utc)
                if args.cutoff_date and occ < args.cutoff_date:
                    aging.append({"case": disp, "date": occ, "reason": "pre_cutoff"})
                elif (now - odt).days > args.freshness_days:
                    aging.append({"case": disp, "date": occ, "age_days": (now - odt).days})
            except ValueError:
                pass

    wm = cfg.get("watermark") or {}
    since_wm = None
    if repo and (repo / ".git").exists() and wm.get("last_synced_commit"):
        rc, out = git_run(repo, ["rev-list", "--count", f"{wm['last_synced_commit']}..HEAD"])
        if rc == 0 and out.strip().isdigit():
            since_wm = int(out.strip())

    print(json.dumps({"suite": cfg["name"], "dataset_hash": dhash, "cases": len(cases), "positives": pos, "controls": ctrl, "holdout": hold, "commits_since_watermark": since_wm, "warnings": warns, "missing_commits": missing_commits, "moved_files": moved_files, "aging": aging}, indent=2))


def cmd_watermark(args: argparse.Namespace) -> None:
    suite = Path(args.suite_dir).resolve()
    cfg = load_cfg(suite)
    wm = cfg.setdefault("watermark", {})
    if args.set_head or args.note:
        wm["last_synced_at"] = now_iso()
        if args.set_head:
            repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
            if repo and (repo / ".git").exists():
                rc, out = git_run(repo, ["rev-parse", "HEAD"])
                if rc == 0:
                    wm["last_synced_commit"] = out.strip()
            elif cfg.get("github_repo"):
                rc, out, _ = gh_run(Path.cwd(), ["api", f"repos/{cfg['github_repo']}/commits?per_page=1", "--jq", ".[0].sha"])
                if rc == 0:
                    wm["last_synced_commit"] = out.strip()
        if args.note:
            wm["note"] = args.note
        write_json(suite / "config.json", cfg)
    print(json.dumps(wm, indent=2))


def cmd_mine(args: argparse.Namespace) -> None:
    raw_t = args.target
    repo: Optional[Path] = None
    slug: Optional[str] = None
    since_commit: Optional[str] = None
    since_date: Optional[str] = args.since

    if is_github_slug(raw_t):
        slug = raw_t.strip()
    else:
        tp = Path(raw_t).resolve()
        if (tp / "config.json").is_file():
            cfg = load_cfg(tp)
            repo = Path(cfg["repo_root"]).resolve() if cfg.get("repo_root") else None
            slug = cfg.get("github_repo") or (github_slug_of(repo) if (repo and (repo / ".git").exists()) else None)
            wm = cfg.get("watermark") or {}
            if not args.since and not args.ignore_watermark:
                since_commit = wm.get("last_synced_commit")
                since_date = (wm.get("last_synced_at") or "")[:10] or None
        else:
            repo = tp
            if not (repo / ".git").exists():
                raise SystemExit(f"'{raw_t}' is neither a local git repo nor a GitHub 'owner/repo'")
            slug = github_slug_of(repo)

    has_git = bool(repo and (repo / ".git").exists())
    gh_cwd = repo if has_git else Path.cwd()
    reverts, fixes, gov, accepted, declined, controls = [], [], [], [], [], []

    if has_git and repo:
        rng = f"{since_commit}..HEAD" if since_commit else "HEAD"
        sargs = [f"--since={since_date}"] if (since_date and not since_commit) else []
        for grep, bucket, is_rev in (("^Revert\\|^revert(", reverts, True), ("^fix(\\|^fix:\\|hotfix\\|regression", fixes, False)):
            rc, out = git_run(repo, ["log", rng] + sargs + [f"--grep={grep}", "-i", "--format=%H\t%cs\t%s", "-n", "40"])
            if rc == 0:
                for ln in out.splitlines():
                    p = ln.split("\t", 2)
                    if len(p) == 3 and (p[2].lower().startswith("revert") == is_rev):
                        m = PR_NUM_RE.search(p[2])
                        bucket.append({"sha": p[0][:11], "date": p[1], "pr": int(m.group(1)) if m else None, "subject": p[2]})
        rc, gout = git_run(repo, ["log", rng] + sargs + ["--format=%h %cs %s", "-n", "10", "--", "REVIEW.md", "BUGBOT.md", ".cursor/BUGBOT.md", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".cursor/rules"])
        if rc == 0:
            gov = [x for x in gout.splitlines() if x.strip()]

    gh_status = "skipped"
    if slug and not args.no_github:
        per_page = min(100, max(10, args.limit))
        pages = max(1, (args.limit + per_page - 1) // per_page)
        comments: List[Dict[str, Any]] = []
        ok_gh = True
        for pg in range(1, pages + 1):
            rc, out, err = gh_run(gh_cwd, ["api", f"repos/{slug}/pulls/comments?sort=created&direction=desc&per_page={per_page}&page={pg}"])
            if rc != 0:
                gh_status = f"gh_unavailable ({err[:100]})"
                ok_gh = False
                break
            batch = json.loads(out)
            if not batch:
                break
            comments.extend(batch)
            if len(batch) < per_page:
                break

        if ok_gh:
            gh_status = f"ok ({len(comments)} comments from {slug})"
            by_id = {c["id"]: c for c in comments if "id" in c}
            replies: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
            roots: Dict[int, Dict[str, Any]] = {}
            for c in comments:
                pid = c.get("in_reply_to_id")
                if pid:
                    replies[pid].append(c)
                    if pid in by_id:
                        roots[pid] = by_id[pid]
                else:
                    roots[c["id"]] = c

            for rid, reps in replies.items():
                root = roots.get(rid)
                if root is None:
                    continue
                reps.sort(key=lambda r: r.get("created_at", ""))
                first = root
                dt = (reps[-1].get("created_at") or "")[:10]
                if since_date and dt and dt < since_date:
                    continue
                summary = first_line(root.get("body", ""))
                if not summary:
                    continue
                pr_s = (first.get("pull_request_url") or "").rsplit("/", 1)[-1]
                joined = "\n".join(r.get("body", "") for r in reps)
                entry = {
                    "pr": int(pr_s) if pr_s.isdigit() else None, "date": dt,
                    "path": first.get("path", ""), "summary": summary,
                    "replier": (reps[-1].get("user") or {}).get("login", ""), "reply": first_line(reps[-1].get("body", ""), 120),
                    "pre_fix_commit": (first.get("original_commit_id") or "")[:11] or None,
                }
                if re.search(r"\b(fixed\s+in\s+[0-9a-f]{7,40}|good catch)\b", joined, re.IGNORECASE):
                    accepted.append(entry)
                elif DECLINE_RE.search(joined):
                    declined.append(entry)
                elif ACCEPT_RE.search(joined) or (first.get("original_commit_id") and first.get("commit_id") and first["original_commit_id"] != first["commit_id"]):
                    accepted.append(entry)

            for rid, root in roots.items():
                if rid in replies:
                    continue
                dt = (root.get("created_at") or "")[:10]
                if since_date and dt and dt < since_date:
                    continue
                if root.get("original_commit_id") and root.get("commit_id") and root["original_commit_id"] != root["commit_id"]:
                    pr_s = (root.get("pull_request_url") or "").rsplit("/", 1)[-1]
                    accepted.append({"pr": int(pr_s) if pr_s.isdigit() else None, "date": dt, "path": root.get("path", ""), "summary": first_line(root.get("body", "")), "reply": "(outdated after push)", "pre_fix_commit": root["original_commit_id"][:11]})

            rc_fx, fx_out, _ = gh_run(gh_cwd, ["pr", "list", "-R", slug, "--state", "merged", "--search", "fix OR bug OR crash OR revert", "--limit", "25", "--json", "number,title,mergedAt,mergeCommit"])
            if rc_fx == 0 and fx_out.strip():
                seen = {f.get("pr") for f in fixes if f.get("pr")}
                for pr in json.loads(fx_out):
                    dt, t = (pr.get("mergedAt") or "")[:10], pr.get("title", "")
                    if re.search(r"^[^A-Za-z0-9]*bump\b|version packages", t, re.IGNORECASE):
                        continue
                    if (not since_date or dt >= since_date) and pr["number"] not in seen:
                        fixes.append({"sha": ((pr.get("mergeCommit") or {}).get("oid") or "")[:11], "date": dt, "pr": pr["number"], "subject": f"{t} (#{pr['number']})"})

            rc_pr, pr_out, _ = gh_run(gh_cwd, ["pr", "list", "-R", slug, "--state", "merged", "--limit", "40", "--json", "number,title,mergedAt,additions,deletions,changedFiles,mergeCommit"])
            if rc_pr == 0 and pr_out.strip():
                for pr in json.loads(pr_out):
                    dt, t = (pr.get("mergedAt") or "")[:10], pr.get("title", "")
                    loc = int(pr.get("additions", 0)) + int(pr.get("deletions", 0))
                    if (since_date and dt < since_date) or re.search(r"^[^A-Za-z0-9]*(revert|fix|hotfix|bump)\b|release|version packages|update translations", t, re.IGNORECASE) or not (10 <= loc <= 1200):
                        continue
                    controls.append({"pr": pr["number"], "date": dt, "sha": ((pr.get("mergeCommit") or {}).get("oid") or "")[:11], "files": pr.get("changedFiles", 0), "loc": loc, "title": t})
                    if len(controls) >= 12:
                        break

    res = {"target": slug or str(repo), "github_status": gh_status, "reverts": reverts[:10], "accepted_catches": accepted[:15], "declined_traps": declined[:15], "bug_fixes": fixes[:15], "clean_controls": controls[:12], "governance_edits": gov[:8]}
    if args.json:
        print(json.dumps(res, indent=2))
        return

    print(f"MINED {res['target']} ({gh_status})")
    print(f"Leads: {len(reverts)} reverts · {len(accepted)} accepted catches · {len(declined)} declined traps · {len(fixes)} bug-fix PRs · {len(controls)} clean controls")
    for title, items, fmt in (
        ("Reverts", reverts[:5], lambda x: f"{x['date']} {x['sha']}  {x['subject']}"),
        ("Accepted PR review catches (verified bugs)", accepted[:6], lambda x: f"PR #{x['pr']} ({x['date']}) {x['path']}: {x['summary'][:65]} -> {x.get('reply','')[:60]}"),
        ("Declined review comments (false-alarm traps)", declined[:6], lambda x: f"PR #{x['pr']} ({x['date']}) {x['path']}: {x['summary'][:60]} -> {x.get('reply','')[:60]}"),
        ("Bug-fix PRs / commits", fixes[:6], lambda x: f"{x['date']} {x['sha']}  {x['subject']}"),
        ("Clean merged PR candidates", controls[:6], lambda x: f"PR #{x['pr']} ({x['date']}, {x['files']}f, {x['loc']} LOC) {x['title']}"),
    ):
        if items:
            print(f"\n{title}:")
            for it in items:
                print("  -", fmt(it))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Lean codebase eval CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("mine")
    sp.add_argument("target")
    sp.add_argument("--since", default=None)
    sp.add_argument("--ignore-watermark", action="store_true")
    sp.add_argument("--limit", type=int, default=200)
    sp.add_argument("--no-github", action="store_true")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_mine)

    sp = sub.add_parser("init")
    sp.add_argument("suite_dir")
    sp.add_argument("--name", required=True)
    sp.add_argument("--archetype", choices=ARCHETYPES, required=True)
    sp.add_argument("--desc", required=True)
    sp.add_argument("--repo", default=None)
    sp.add_argument("--github", default=None)
    sp.add_argument("--rules", default=None)
    sp.add_argument("--instructions", default="")
    sp.add_argument("--model", default="session-default")
    sp.add_argument("--reps", type=int, default=3)
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("add")
    sp.add_argument("suite_dir")
    sp.add_argument("--file", required=True)
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--no-bundle", action="store_true")
    sp.set_defaults(func=cmd_add)

    sp = sub.add_parser("retire")
    sp.add_argument("suite_dir")
    sp.add_argument("case_id")
    sp.add_argument("--reason", required=True)
    sp.set_defaults(func=cmd_retire)

    sp = sub.add_parser("split")
    sp.add_argument("suite_dir")
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_split)

    sp = sub.add_parser("prep")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id", nargs="?", default=None)
    sp.add_argument("--reps", type=int, default=None)
    sp.add_argument("--split", choices=("all", "dev"), default="all")
    sp.add_argument("--sample", type=int, default=None)
    sp.add_argument("--screen-from", default=None)
    sp.add_argument("--guards", type=int, default=4)
    sp.add_argument("--controls", type=int, default=5)
    sp.add_argument("--baseline", action="store_true")
    sp.add_argument("--model", default=None)
    sp.add_argument("--note", default="")
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--cmd", default=None, help="Optional CLI command to execute all blind trials in parallel (reads prompt on stdin)")
    sp.add_argument("--workers", type=int, default=8)
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_prep)

    sp = sub.add_parser("check")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("trial")
    sp.add_argument("workdir")
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("score")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_score)

    sp = sub.add_parser("show")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("--case", default=None)
    sp.add_argument("--include-outputs", action="store_true")
    sp.add_argument("--misses", action="store_true")
    sp.add_argument("--extras", action="store_true")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("label")
    sp.add_argument("suite_dir")
    sp.add_argument("extra_id")
    sp.add_argument("label", choices=("real", "noise"))
    sp.add_argument("--note", default="")
    sp.set_defaults(func=cmd_label)

    sp = sub.add_parser("compare")
    sp.add_argument("suite_dir")
    sp.add_argument("run_a")
    sp.add_argument("run_b")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_compare)

    sp = sub.add_parser("audit")
    sp.add_argument("suite_dir")
    sp.add_argument("--freshness-days", type=int, default=180)
    sp.add_argument("--cutoff-date", default=None)
    sp.set_defaults(func=cmd_audit)

    sp = sub.add_parser("watermark")
    sp.add_argument("suite_dir")
    sp.add_argument("--set-head", action="store_true")
    sp.add_argument("--note", default=None)
    sp.set_defaults(func=cmd_watermark)

    return p


if __name__ == "__main__":
    a = build_parser().parse_args()
    a.func(a)
