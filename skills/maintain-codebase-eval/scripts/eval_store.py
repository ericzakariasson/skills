#!/usr/bin/env python3
"""Deterministic local store, pre-bundler, holdout guard, and statistics CLI for codebase evals.

Zero third-party dependencies (Python 3.9+ stdlib only).
Used by `create-codebase-eval` and `maintain-codebase-eval` skills to provide:
  - strict SUT blinding via shuffled opaque trial IDs (t01, t02, ...)
  - strict holdout blinding (never exposes individual holdout cases on show/compare)
  - lockfile-stripping git diff & context pre-bundling (1-shot reviews, 3-5x fewer tokens)
  - Stage-1 fail-fast dev screens (--screen-from <baseline_run_id>)
  - unbiased adaptive 2-of-3 early stopping (--adaptive + next-tiebreakers)
  - content-addressed trial caching (--use-cache, optional --path-scope glob)
  - deterministic auto-grading for classification, pure-check generation, & detection controls
  - majority-vote aggregation with 95% Wilson CIs, baseline variance, & McNemar p-values
  - codebase drift, staleness, cutoff, and saturation audits
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import math
import random
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


ARCHETYPES = ("detection", "classification", "generation")
KINDS = ("positive", "control")
SPLITS = ("dev", "holdout")
DEFAULT_MIN_POSITIVES_FOR_SPLIT = 20
LARGE_DIFF_LINE_WARNING = 1500

NOISE_PATHSPECS = (
    ":!bun.lock",
    ":!bun.lockb",
    ":!package-lock.json",
    ":!yarn.lock",
    ":!pnpm-lock.yaml",
    ":!Cargo.lock",
    ":!poetry.lock",
    ":!Gemfile.lock",
    ":!composer.lock",
    ":!go.sum",
    ":!MODULE.bazel.lock",
    ":!schema.graphql",
    ":!skills-sync-lock.json",
    ":!*.snap",
    ":!*.min.js",
    ":!*.min.css",
    ":!dist/*",
    ":!build/*",
    ":!.next/*",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def default_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=False)
        fh.write("\n")
    tmp.replace(path)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_str(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    return sha256_bytes(path.read_bytes())


def stable_extra_id(case_id: str, summary: str, location: str = "") -> str:
    norm = re.sub(r"\s+", " ", f"{case_id}|{location}|{summary}".strip().lower())
    return "ex-" + sha256_str(norm)[:10]


def normalize_file_loc(location: str) -> str:
    return location.split(":")[0].strip().lower()


def git_cmd(repo: Path, args: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo)] + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    return proc.returncode, proc.stdout, proc.stderr.strip()


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    """Return 95% Wilson score interval as (low, high) in [0.0, 1.0]."""
    if total <= 0:
        return (0.0, 0.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def exact_mcnemar_pvalue(b: int, c: int) -> float:
    """Two-sided exact binomial test on discordant pairs (b = A-only, c = B-only)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2.0 ** n)
    return min(1.0, 2.0 * tail)


def load_config(suite_dir: Path) -> Dict[str, Any]:
    cfg_path = suite_dir / "config.json"
    if not cfg_path.is_file():
        raise SystemExit(f"Error: suite config not found at {cfg_path}")
    return read_json(cfg_path)


def save_config(suite_dir: Path, cfg: Dict[str, Any]) -> None:
    write_json(suite_dir / "config.json", cfg)


def load_labels(suite_dir: Path) -> Dict[str, Any]:
    labels_path = suite_dir / "labels.json"
    if not labels_path.is_file():
        return {"extras": {}}
    data = read_json(labels_path)
    data.setdefault("extras", {})
    return data


def save_labels(suite_dir: Path, labels: Dict[str, Any]) -> None:
    write_json(suite_dir / "labels.json", labels)


def load_cases(suite_dir: Path, include_retired: bool = False) -> List[Dict[str, Any]]:
    cases_dir = suite_dir / "cases"
    if not cases_dir.is_dir():
        return []
    cases: List[Dict[str, Any]] = []
    for path in sorted(cases_dir.glob("*.json")):
        case = read_json(path)
        if not include_retired and case.get("status", "active") != "active":
            continue
        cases.append(case)
    return cases


def load_case_by_id(suite_dir: Path, case_id: str) -> Dict[str, Any]:
    path = suite_dir / "cases" / f"{case_id}.json"
    if not path.is_file():
        raise SystemExit(f"Error: case '{case_id}' not found at {path}")
    return read_json(path)


def compute_dataset_hash(cases: List[Dict[str, Any]]) -> str:
    canonical_items = []
    for c in sorted(cases, key=lambda x: x["id"]):
        canonical_items.append(
            {
                "id": c["id"],
                "status": c.get("status", "active"),
                "split": c.get("split", "dev"),
                "kind": c["kind"],
                "input": c["input"],
                "expected": c["expected"],
            }
        )
    blob = json.dumps(canonical_items, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256_bytes(blob)[:16]


def compute_trial_cache_key(
    case: Dict[str, Any],
    model: str,
    target_artifact_hash: Optional[str],
    sut_instructions: str,
    include_target_hash: bool = True,
) -> str:
    payload = {
        "case_id": case["id"],
        "input": case["input"],
        "model": model,
        "sut_instructions_hash": sha256_str(sut_instructions)[:16],
        "target_artifact_hash": target_artifact_hash if include_target_hash else "unchanged-out-of-scope",
    }
    return sha256_str(json.dumps(payload, sort_keys=True, separators=(",", ":")))[:20]


def validate_case(case: Dict[str, Any], archetype: str) -> None:
    required = ("id", "kind", "input", "expected", "provenance")
    for key in required:
        if key not in case:
            raise SystemExit(f"Error: case missing required field '{key}'")
    cid = str(case["id"])
    if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$", cid):
        raise SystemExit(f"Error: invalid case id '{cid}' (use letters, digits, ., _, -)")
    if re.search(r"(^|[-_.])(pos|positive|ctrl|control|healthy|buggy|bypass|leak|overflow)([-_.]|$)", cid.lower()):
        print(
            f"Warning: case id '{cid}' may hint at kind or bug mechanism; prefer neutral IDs like 'pr-142' or 'case-001'.",
            file=sys.stderr,
        )
    if case["kind"] not in KINDS:
        raise SystemExit(f"Error: kind must be one of {KINDS}, got {case['kind']!r}")
    split = case.get("split", "dev")
    if split not in SPLITS:
        raise SystemExit(f"Error: split must be one of {SPLITS}, got {split!r}")
    if not isinstance(case["input"], dict) or "type" not in case["input"]:
        raise SystemExit("Error: case.input must be an object with a 'type' field")

    exp = case["expected"]
    if not isinstance(exp, dict):
        raise SystemExit("Error: case.expected must be an object")

    if archetype == "detection":
        findings = exp.get("findings")
        if case["kind"] == "positive":
            if not isinstance(findings, list) or len(findings) == 0:
                raise SystemExit("Error: positive detection case requires non-empty expected.findings list")
            for idx, f in enumerate(findings):
                if not isinstance(f, dict) or not f.get("id") or not f.get("description"):
                    raise SystemExit(f"Error: finding #{idx} needs 'id' and 'description'")
        else:
            exp.setdefault("findings", [])
    elif archetype == "classification":
        has_label = "label" in exp
        has_criteria = isinstance(exp.get("criteria"), dict) and len(exp["criteria"]) > 0
        if not (has_label or has_criteria):
            raise SystemExit("Error: classification case requires expected.label or expected.criteria")
    elif archetype == "generation":
        checks = exp.get("checks", [])
        rubric = exp.get("rubric", [])
        if not checks and not rubric:
            raise SystemExit("Error: generation case requires expected.checks and/or expected.rubric")
        for idx, r in enumerate(rubric):
            if not isinstance(r, dict) or not r.get("id") or not r.get("criterion"):
                raise SystemExit(f"Error: rubric item #{idx} needs 'id' and 'criterion'")


# ---------------------------------------------------------------------------
# Lockfile-stripping context pre-bundler
# ---------------------------------------------------------------------------


def build_git_diff_bundle(
    repo: Path,
    case: Dict[str, Any],
    max_diff_chars: int = 48000,
    max_context_chars: int = 24000,
) -> Optional[Dict[str, Any]]:
    inp = case.get("input", {})
    if inp.get("type") != "git_diff":
        return None
    ref = inp.get("ref") or {}
    base, head = ref.get("base"), ref.get("head")
    if not base or not head:
        return None

    # Measure raw vs stripped diff size
    rc_raw, raw_stat, _ = git_cmd(repo, ["diff", "--numstat", f"{base}..{head}"])
    raw_lines = 0
    if rc_raw == 0:
        for line in raw_stat.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
                raw_lines += int(parts[0]) + int(parts[1])

    pathspec = ["--", "."] + list(NOISE_PATHSPECS)
    rc_diff, clean_diff, _ = git_cmd(repo, ["diff", "--unified=4", f"{base}..{head}"] + pathspec)
    if rc_diff != 0:
        return None

    rc_files, names_out, _ = git_cmd(repo, ["diff", "--name-only", f"{base}..{head}"] + pathspec)
    changed_files = [f.strip() for f in names_out.splitlines() if f.strip()] if rc_files == 0 else []

    clean_lines = sum(
        1 for ln in clean_diff.splitlines() if (ln.startswith("+") or ln.startswith("-")) and not ln.startswith(("+++", "---"))
    )
    diff_truncated = len(clean_diff) > max_diff_chars
    diff_text = clean_diff[:max_diff_chars] + ("\n... [diff truncated for token budget] ...\n" if diff_truncated else "")

    # Pre-pack compact snapshots of changed source files at <head> so single-shot
    # reviews can inspect callers/surrounding functions without extra tool calls.
    file_snapshots: Dict[str, str] = {}
    used_chars = 0
    priority_files = list(dict.fromkeys(list(inp.get("files") or []) + changed_files))
    for fpath in priority_files:
        if used_chars >= max_context_chars:
            break
        if any(fnmatch.fnmatch(fpath, pat[2:]) for pat in NOISE_PATHSPECS):
            continue
        rc_show, content, _ = git_cmd(repo, ["show", f"{head}:{fpath}"])
        if rc_show != 0 or not content:
            continue
        budget = min(6000, max_context_chars - used_chars)
        if len(content) > budget:
            snippet = content[:budget] + "\n... [file truncated] ...\n"
        else:
            snippet = content
        file_snapshots[fpath] = snippet
        used_chars += len(snippet)

    return {
        "bundle_version": 1,
        "base": base,
        "head": head,
        "raw_changed_lines": raw_lines,
        "clean_changed_lines": clean_lines,
        "stripped_lines": max(0, raw_lines - clean_lines),
        "changed_files": changed_files,
        "diff_truncated": diff_truncated,
        "diff": diff_text,
        "file_snapshots": file_snapshots,
    }


GITHUB_SLUG_RE = re.compile(r"^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$")


def is_github_slug(text: str) -> bool:
    return bool(GITHUB_SLUG_RE.match(text.strip())) and not Path(text).exists()


def _strip_diff_noise(raw_diff: str) -> Tuple[str, int, int, List[str]]:
    """Filter lockfiles/generated files out of a unified diff string."""
    sections = re.split(r"(?=^diff --git )", raw_diff, flags=re.MULTILINE)
    kept: List[str] = []
    changed_files: List[str] = []
    raw_lines = 0
    clean_lines = 0
    noise_globs = [p[2:] for p in NOISE_PATHSPECS] + ["Package.resolved", "*.pbxproj", "*.xcstrings"]

    for sec in sections:
        if not sec.strip():
            continue
        sec_lines = sum(
            1 for ln in sec.splitlines()
            if (ln.startswith("+") or ln.startswith("-")) and not ln.startswith(("+++", "---"))
        )
        raw_lines += sec_lines
        m = re.match(r"^diff --git a/(.+?) b/(.+?)$", sec.splitlines()[0])
        fpath = m.group(2) if m else ""
        if fpath and any(fnmatch.fnmatch(fpath, g) or fnmatch.fnmatch(Path(fpath).name, g) for g in noise_globs):
            continue
        if fpath:
            changed_files.append(fpath)
        clean_lines += sec_lines
        kept.append(sec)

    return "".join(kept), raw_lines, clean_lines, changed_files


def build_github_diff_bundle(
    slug: str,
    case: Dict[str, Any],
    max_diff_chars: int = 48000,
) -> Optional[Dict[str, Any]]:
    inp = case.get("input", {})
    ref = inp.get("ref") or {}
    pr_num = inp.get("pr") or (case.get("provenance") or {}).get("pr")
    base, head = ref.get("base"), ref.get("head")

    raw_diff = ""
    if base and head:
        rc, out, _ = _run_gh(
            Path.cwd(),
            ["api", "-H", "Accept: application/vnd.github.v3.diff", f"repos/{slug}/compare/{base}...{head}"],
            timeout=45,
        )
        if rc == 0 and out.strip():
            raw_diff = out
    if not raw_diff and pr_num:
        rc, out, _ = _run_gh(Path.cwd(), ["pr", "diff", str(pr_num), "-R", slug], timeout=45)
        if rc == 0 and out.strip():
            raw_diff = out
    if not raw_diff:
        return None

    clean_diff, raw_lines, clean_lines, changed_files = _strip_diff_noise(raw_diff)
    diff_truncated = len(clean_diff) > max_diff_chars
    diff_text = clean_diff[:max_diff_chars] + ("\n... [diff truncated for token budget] ...\n" if diff_truncated else "")
    return {
        "bundle_version": 1,
        "source": f"github:{slug}",
        "pr": pr_num,
        "base": base,
        "head": head,
        "raw_changed_lines": raw_lines,
        "clean_changed_lines": clean_lines,
        "stripped_lines": max(0, raw_lines - clean_lines),
        "changed_files": changed_files,
        "diff_truncated": diff_truncated,
        "diff": diff_text,
        "file_snapshots": {},
    }


def get_or_build_bundle(suite_dir: Path, cfg: Dict[str, Any], case: Dict[str, Any], rebuild: bool = False) -> Optional[Dict[str, Any]]:
    itype = case.get("input", {}).get("type")
    if itype not in ("git_diff", "github_pr"):
        return None
    bpath = suite_dir / "bundles" / f"{case['id']}.json"
    ref = case["input"].get("ref") or {}
    if bpath.is_file() and not rebuild:
        cached = read_json(bpath)
        if (cached.get("base") == ref.get("base") and cached.get("head") == ref.get("head")) or (
            cached.get("pr") and cached.get("pr") == case["input"].get("pr")
        ):
            return cached
    gh_slug = cfg.get("github_repo")
    repo = Path(cfg.get("repo_root", ".")).resolve() if cfg.get("repo_root") else None
    bundle = None
    if repo and (repo / ".git").exists() and itype == "git_diff":
        bundle = build_git_diff_bundle(repo, case)
    if bundle is None and gh_slug:
        bundle = build_github_diff_bundle(gh_slug, case)
    if bundle is not None:
        write_json(bpath, bundle)
    return bundle


# ---------------------------------------------------------------------------
# Cache lookup across prior runs
# ---------------------------------------------------------------------------


def _find_cached_trial(
    suite_dir: Path,
    cache_key: str,
    use_base_key: bool = False,
) -> Optional[Tuple[Path, Optional[Path]]]:
    runs_dir = suite_dir / "runs"
    if not runs_dir.is_dir():
        return None
    field = "base_cache_key" if use_base_key else "cache_key"
    for rdir in sorted(runs_dir.iterdir(), reverse=True):
        mpath = rdir / "run.json"
        if not mpath.is_file():
            continue
        meta = read_json(mpath)
        for tr in (meta.get("trials") or {}).values():
            if tr.get(field) != cache_key:
                continue
            opath = Path(tr["output_path"])
            gpath = Path(tr["grade_path"])
            if opath.is_file():
                return (opath, gpath if gpath.is_file() else None)
    return None


# ---------------------------------------------------------------------------
# Subcommand implementations
# ---------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg_path = suite_dir / "config.json"
    if cfg_path.exists() and not args.force:
        raise SystemExit(f"Error: suite already exists at {suite_dir} (pass --force to overwrite config)")

    repo_path = Path(args.repo).resolve() if args.repo else (None if args.github else Path.cwd().resolve())
    gh_slug = args.github or (_github_repo_slug(repo_path) if (repo_path and (repo_path / ".git").exists()) else None)
    watermark: Dict[str, Any] = {
        "last_synced_at": utc_now_iso(),
        "last_synced_commit": None,
        "last_synced_pr": None,
        "note": "Initial suite creation",
    }
    if repo_path and (repo_path / ".git").exists():
        rc, sha, _ = git_cmd(repo_path, ["rev-parse", "HEAD"])
        if rc == 0 and sha.strip():
            watermark["last_synced_commit"] = sha.strip()
    elif gh_slug:
        rc, sha, _ = _run_gh(Path.cwd(), ["api", f"repos/{gh_slug}/commits?per_page=1", "--jq", ".[0].sha"])
        if rc == 0 and sha.strip():
            watermark["last_synced_commit"] = sha.strip()

    cfg: Dict[str, Any] = {
        "schema_version": 2,
        "name": args.name,
        "archetype": args.archetype,
        "created_at": utc_now_iso(),
        "repo_root": str(repo_path) if repo_path else None,
        "github_repo": gh_slug,
        "sut": {
            "description": args.sut_desc,
            "target_artifact": args.target_artifact,
            "instructions": args.sut_instructions or "",
            "subagent_type": args.subagent_type or "generalPurpose",
        },
        "eval_settings": {
            "model": args.model or "session-default",
            "reps": args.reps,
            "holdout_ratio": args.holdout_ratio,
            "min_positives_for_split": DEFAULT_MIN_POSITIVES_FOR_SPLIT,
            "majority_rule": "strict_gt_half",
            "ordinal_order": args.ordinal_order.split(",") if args.ordinal_order else [],
        },
        "watermark": watermark,
    }

    (suite_dir / "cases").mkdir(parents=True, exist_ok=True)
    (suite_dir / "runs").mkdir(parents=True, exist_ok=True)
    (suite_dir / "bundles").mkdir(parents=True, exist_ok=True)
    save_config(suite_dir, cfg)
    if not (suite_dir / "labels.json").exists():
        save_labels(suite_dir, {"extras": {}})

    print(json.dumps({"status": "initialized", "suite_dir": str(suite_dir), "watermark": watermark}, indent=2))


def cmd_add_case(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    raw = json.load(sys.stdin) if args.file == "-" else read_json(Path(args.file))
    items = raw if isinstance(raw, list) else [raw]
    added = []
    size_warnings = []

    for case in items:
        case.setdefault("status", "active")
        case.setdefault("split", "dev")
        case.setdefault("source", "real")
        case.setdefault("created_at", utc_now_iso())
        case.setdefault("notes", "")
        validate_case(case, cfg["archetype"])
        dest = suite_dir / "cases" / f"{case['id']}.json"
        if dest.exists() and not args.overwrite:
            raise SystemExit(f"Error: case '{case['id']}' already exists (pass --overwrite to replace)")
        write_json(dest, case)
        added.append(case["id"])

        if not args.no_bundle and case.get("input", {}).get("type") in ("git_diff", "github_pr"):
            b = get_or_build_bundle(suite_dir, cfg, case, rebuild=True)
            if b and b["clean_changed_lines"] > LARGE_DIFF_LINE_WARNING:
                size_warnings.append(
                    f"{case['id']}: {b['clean_changed_lines']} changed lines (>{LARGE_DIFF_LINE_WARNING}); large PRs inflate review cost."
                )

    cases = load_cases(suite_dir)
    pos = sum(1 for c in cases if c["kind"] == "positive")
    ctrl = sum(1 for c in cases if c["kind"] == "control")
    hold = sum(1 for c in cases if c.get("split") == "holdout")
    out: Dict[str, Any] = {
        "added": added,
        "active_total": len(cases),
        "positives": pos,
        "controls": ctrl,
        "holdout": hold,
        "dataset_hash": compute_dataset_hash(cases),
    }
    if size_warnings:
        out["size_warnings"] = size_warnings
    print(json.dumps(out, indent=2))


def cmd_bundle(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    cases = load_cases(suite_dir)
    bundled = 0
    total_raw = 0
    total_clean = 0
    oversized = []
    for c in cases:
        if c.get("input", {}).get("type") not in ("git_diff", "github_pr"):
            continue
        b = get_or_build_bundle(suite_dir, cfg, c, rebuild=args.rebuild)
        if b:
            bundled += 1
            total_raw += b["raw_changed_lines"]
            total_clean += b["clean_changed_lines"]
            if b["clean_changed_lines"] > LARGE_DIFF_LINE_WARNING:
                cid = "<holdout>" if c.get("split") == "holdout" else c["id"]
                oversized.append({"case": cid, "clean_lines": b["clean_changed_lines"]})
    print(
        json.dumps(
            {
                "bundled_cases": bundled,
                "raw_changed_lines": total_raw,
                "clean_changed_lines": total_clean,
                "stripped_noise_lines": max(0, total_raw - total_clean),
                "oversized_cases": oversized,
            },
            indent=2,
        )
    )


def cmd_retire_case(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    case = load_case_by_id(suite_dir, args.case_id)
    case["status"] = "retired"
    case["retired_at"] = utc_now_iso()
    case["retired_reason"] = args.reason
    write_json(suite_dir / "cases" / f"{case['id']}.json", case)
    cases = load_cases(suite_dir)
    print(
        json.dumps(
            {
                "retired": args.case_id,
                "reason": args.reason,
                "active_total": len(cases),
                "dataset_hash": compute_dataset_hash(cases),
            },
            indent=2,
        )
    )


def cmd_split(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    cases = load_cases(suite_dir)
    min_pos = cfg["eval_settings"].get("min_positives_for_split", DEFAULT_MIN_POSITIVES_FOR_SPLIT)
    positives = [c for c in cases if c["kind"] == "positive"]
    if len(positives) < min_pos and not args.force:
        raise SystemExit(
            f"Refusing to lock holdout split with only {len(positives)} positive cases "
            f"(recommended >= {min_pos}). Grow the set first or pass --force."
        )

    ratio = args.holdout_ratio if args.holdout_ratio is not None else cfg["eval_settings"].get("holdout_ratio", 0.33)
    rng = random.Random(args.seed)
    moved: List[str] = []

    for kind in KINDS:
        group = [c for c in cases if c["kind"] == kind]
        if not group:
            continue
        target_holdout = max(1, int(round(len(group) * ratio))) if len(group) >= 3 else 0
        existing_holdout = [c for c in group if c.get("split") == "holdout"]
        need = target_holdout - len(existing_holdout)
        if need <= 0:
            continue
        candidates = [c for c in group if c.get("split", "dev") != "holdout"]
        candidates.sort(key=lambda c: c["id"])
        rng.shuffle(candidates)
        for chosen in candidates[:need]:
            chosen["split"] = "holdout"
            write_json(suite_dir / "cases" / f"{chosen['id']}.json", chosen)
            moved.append(chosen["id"])

    cases = load_cases(suite_dir)
    counts = Counter((c.get("split", "dev"), c["kind"]) for c in cases)
    result: Dict[str, Any] = {
        "status": "split_updated",
        "newly_assigned_to_holdout_count": len(moved),
        "counts": {f"{s}_{k}": counts[(s, k)] for s in SPLITS for k in KINDS},
        "dataset_hash": compute_dataset_hash(cases),
    }
    if args.reveal_ids:
        result["newly_assigned_ids"] = moved
    print(json.dumps(result, indent=2))


def cmd_plan_run(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    cases = load_cases(suite_dir)
    if not cases:
        raise SystemExit("Error: no active cases in suite")

    screen_meta = None
    if args.screen_from:
        # Stage-1 fail-fast dev screen: all prior dev misses + N regression guards + M controls
        bdir = suite_dir / "runs" / args.screen_from
        spath = bdir / "summary.json"
        base_sum = read_json(spath) if spath.is_file() else compute_summary(suite_dir, args.screen_from)
        dev_cases = {c["id"]: c for c in cases if c.get("split", "dev") == "dev"}
        missed_ids = sorted({m["case_id"] for m in base_sum["dev"]["misses"] if m["case_id"] in dev_cases})
        rng = random.Random(args.seed)
        caught_pos = sorted(
            cid for cid, c in dev_cases.items() if c["kind"] == "positive" and cid not in missed_ids
        )
        ctrl_ids = sorted(cid for cid, c in dev_cases.items() if c["kind"] == "control")
        rng.shuffle(caught_pos)
        rng.shuffle(ctrl_ids)
        chosen_ids = missed_ids + caught_pos[: args.guards] + ctrl_ids[: args.controls]
        selected = [dev_cases[cid] for cid in sorted(set(chosen_ids))]
        screen_meta = {
            "screen_from": args.screen_from,
            "prior_dev_misses": len(missed_ids),
            "regression_guards": min(args.guards, len(caught_pos)),
            "control_guards": min(args.controls, len(ctrl_ids)),
        }
        split_filter = "dev"
    else:
        split_filter = args.split
        selected = [c for c in cases if split_filter == "all" or c.get("split", "dev") == split_filter]
        if args.sample is not None and args.sample < len(selected):
            rng = random.Random(args.seed)
            pos = [c for c in selected if c["kind"] == "positive"]
            ctrl = [c for c in selected if c["kind"] == "control"]
            rng.shuffle(pos)
            rng.shuffle(ctrl)
            half = args.sample // 2
            chosen = pos[: max(1, half)] + ctrl[: args.sample - max(1, half)]
            if len(chosen) < args.sample:
                remaining = [c for c in selected if c not in chosen]
                chosen.extend(remaining[: args.sample - len(chosen)])
            selected = sorted(chosen, key=lambda c: c["id"])

    run_id = args.run_id or default_run_id()
    run_dir = suite_dir / "runs" / run_id
    if run_dir.exists() and not args.force:
        raise SystemExit(f"Error: run '{run_id}' already exists")
    (run_dir / "outputs").mkdir(parents=True, exist_ok=True)
    (run_dir / "grades").mkdir(parents=True, exist_ok=True)
    (run_dir / "checks").mkdir(parents=True, exist_ok=True)

    default_reps = 1 if args.screen_from else int(cfg["eval_settings"].get("reps", 3))
    reps = args.reps if args.reps is not None else default_reps
    adaptive = bool(args.adaptive and reps >= 3)
    initial_reps = (reps // 2) + 1 if adaptive else reps  # 2 for reps=3

    model = args.model or cfg["eval_settings"].get("model", "session-default")
    target_artifact = cfg["sut"].get("target_artifact")
    target_hash = None
    if target_artifact:
        art_path = Path(target_artifact)
        if not art_path.is_absolute():
            art_path = Path(cfg.get("repo_root", ".")) / art_path
        target_hash = sha256_file(art_path)

    dataset_hash = compute_dataset_hash(selected)
    sut_instr = cfg["sut"].get("instructions", "")

    raw_trials = []
    for c in selected:
        cid = c["id"]
        needs_checks = bool(c["expected"].get("checks"))
        needs_judge = (
            (cfg["archetype"] == "detection" and c["kind"] == "positive")
            or (cfg["archetype"] == "generation" and bool(c["expected"].get("rubric")))
        )
        in_scope = True
        if args.path_scope:
            cfiles = c.get("input", {}).get("files") or []
            in_scope = any(fnmatch.fnmatch(f, args.path_scope) for f in cfiles) if cfiles else True

        ckey_full = compute_trial_cache_key(c, model, target_hash, sut_instr, include_target_hash=True)
        ckey_base = compute_trial_cache_key(c, model, target_hash, sut_instr, include_target_hash=False)
        for rep in range(1, reps + 1):
            # Adaptive 2-of-3: for positive cases, rep 3 is a tiebreaker only if reps 1 & 2 disagree.
            # For control cases, keep all controls on the same rep count (initial_reps) so noise stays unbiased!
            if adaptive and c["kind"] == "control" and rep > initial_reps:
                continue
            phase = "tiebreaker" if (adaptive and rep > initial_reps) else "initial"
            raw_trials.append(
                {
                    "case_id": cid,
                    "kind": c["kind"],
                    "split": c.get("split", "dev"),
                    "rep": rep,
                    "phase": phase,
                    "in_scope": in_scope,
                    "cache_key": f"{ckey_full}:r{rep}",
                    "base_cache_key": f"{ckey_base}:r{rep}",
                    "needs_checks": needs_checks,
                    "needs_judge_subagent": needs_judge,
                }
            )

    rng_trials = random.Random(args.seed + len(raw_trials))
    rng_trials.shuffle(raw_trials)
    width = max(2, len(str(len(raw_trials))))
    trial_map: Dict[str, Dict[str, Any]] = {}
    tasks = []
    cached_hits = 0
    deferred_tiebreakers = 0

    for idx, tr in enumerate(raw_trials, start=1):
        tid = f"t{idx:0{width}d}"
        out_path = run_dir / "outputs" / f"{tid}.json"
        chk_path = (run_dir / "checks" / f"{tid}.json") if tr["needs_checks"] else None
        grd_path = run_dir / "grades" / f"{tid}.json"

        reused_from_cache = False
        if args.use_cache and tr["phase"] == "initial":
            hit = _find_cached_trial(
                suite_dir,
                tr["cache_key"] if tr["in_scope"] else tr["base_cache_key"],
                use_base_key=not tr["in_scope"],
            )
            if hit is not None:
                src_out, src_grd = hit
                shutil.copy2(src_out, out_path)
                if src_grd is not None:
                    shutil.copy2(src_grd, grd_path)
                reused_from_cache = True
                cached_hits += 1

        trial_map[tid] = {
            "case_id": tr["case_id"],
            "split": tr["split"],
            "rep": tr["rep"],
            "phase": tr["phase"],
            "skipped_early_stop": False,
            "reused_from_cache": reused_from_cache,
            "cache_key": tr["cache_key"],
            "base_cache_key": tr["base_cache_key"],
            "output_path": str(out_path),
            "checks_path": str(chk_path) if chk_path else None,
            "grade_path": str(grd_path),
            "needs_judge_subagent": tr["needs_judge_subagent"],
        }

        if tr["phase"] == "tiebreaker":
            deferred_tiebreakers += 1
        elif not reused_from_cache:
            tasks.append(
                {
                    "trial_id": tid,
                    "output_path": str(out_path),
                    "checks_path": str(chk_path) if chk_path else None,
                    "grade_path": str(grd_path),
                    "needs_judge_subagent": tr["needs_judge_subagent"],
                }
            )

    meta = {
        "run_id": run_id,
        "created_at": utc_now_iso(),
        "archetype": cfg["archetype"],
        "split_filter": split_filter,
        "sample": args.sample,
        "screen": screen_meta,
        "reps": reps,
        "adaptive": adaptive,
        "model": model,
        "is_baseline": bool(args.baseline),
        "note": args.note or "",
        "dataset_hash": dataset_hash,
        "target_artifact": target_artifact,
        "target_artifact_hash": target_hash,
        "case_ids": [c["id"] for c in selected],
        "trials": trial_map,
    }
    write_json(run_dir / "run.json", meta)

    print(
        json.dumps(
            {
                "run_id": run_id,
                "run_dir": str(run_dir),
                "archetype": cfg["archetype"],
                "model": model,
                "reps": reps,
                "adaptive": adaptive,
                "screen": screen_meta,
                "dataset_hash": dataset_hash,
                "total_cases": len(selected),
                "initial_trials_to_run": len(tasks),
                "cached_hits": cached_hits,
                "deferred_tiebreakers": deferred_tiebreakers,
                "tasks": tasks,
            },
            indent=2,
        )
    )


def _trial_passed_positive(case: Dict[str, Any], grade: Dict[str, Any], archetype: str) -> bool:
    if archetype == "detection":
        matches = {m["finding_id"]: m for m in grade.get("finding_matches", [])}
        for f in case["expected"].get("findings", []):
            m = matches.get(f["id"])
            req_sev = f.get("min_severity", "important")
            if not m or not m.get("matched"):
                return False
            sev = str(m.get("severity", "important")).lower()
            if req_sev != "any" and sev not in ("important", "critical", "high", "security"):
                return False
        return True
    return bool(grade.get("passed"))


def cmd_next_tiebreakers(args: argparse.Namespace) -> None:
    """Resolve adaptive 2-of-3 early stopping after initial reps are graded."""
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    run_dir = suite_dir / "runs" / args.run_id
    meta = read_json(run_dir / "run.json")
    if not meta.get("adaptive"):
        print(json.dumps({"run_id": args.run_id, "adaptive": False, "tiebreakers": [], "skipped_early_stop": 0}, indent=2))
        return

    archetype = cfg["archetype"]
    trials = meta.get("trials") or {}
    by_case: Dict[str, List[Tuple[str, Dict[str, Any]]]] = defaultdict(list)
    for tid, tr in sorted(trials.items()):
        by_case[tr["case_id"]].append((tid, tr))

    needed = []
    skipped = 0
    for cid, items in by_case.items():
        case = load_case_by_id(suite_dir, cid)
        init_outcomes = []
        tie_items = []
        for tid, tr in items:
            if tr.get("phase") == "tiebreaker":
                tie_items.append((tid, tr))
            else:
                gpath = Path(tr["grade_path"])
                if not gpath.is_file():
                    raise SystemExit(f"Error: initial trial '{tid}' is not graded yet; grade all initial trials first.")
                init_outcomes.append(_trial_passed_positive(case, read_json(gpath), archetype))

        if not tie_items:
            continue
        # If all initial reps agree (all True or all False), majority is already decided!
        unanimous = len(set(init_outcomes)) == 1
        for tid, tr in tie_items:
            if unanimous:
                tr["skipped_early_stop"] = True
                skipped += 1
            else:
                tr["skipped_early_stop"] = False
                if not Path(tr["output_path"]).is_file():
                    needed.append(
                        {
                            "trial_id": tid,
                            "output_path": tr["output_path"],
                            "checks_path": tr.get("checks_path"),
                            "grade_path": tr["grade_path"],
                            "needs_judge_subagent": tr["needs_judge_subagent"],
                        }
                    )

    write_json(run_dir / "run.json", meta)
    print(
        json.dumps(
            {
                "run_id": args.run_id,
                "adaptive": True,
                "skipped_early_stop": skipped,
                "tiebreakers_needed": len(needed),
                "tasks": needed,
            },
            indent=2,
        )
    )


def _resolve_trial(suite_dir: Path, run_id: str, trial_id: str) -> Dict[str, Any]:
    run_path = suite_dir / "runs" / run_id / "run.json"
    if not run_path.is_file():
        raise SystemExit(f"Error: run '{run_id}' not found at {run_path}")
    meta = read_json(run_path)
    trials = meta.get("trials") or {}
    if trial_id not in trials:
        raise SystemExit(f"Error: trial '{trial_id}' not found in run '{run_id}'")
    return trials[trial_id]


def cmd_render_sut_input(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    if args.run_id and args.trial:
        tr = _resolve_trial(suite_dir, args.run_id, args.trial)
        case = load_case_by_id(suite_dir, tr["case_id"])
        tid = args.trial
    else:
        if not args.case_id:
            raise SystemExit("Error: pass either (--run <run_id> --trial <trial_id>) or <case_id>")
        case = load_case_by_id(suite_dir, args.case_id)
        tid = "blind-trial"

    sanitized: Dict[str, Any] = {
        "trial_id": tid,
        "archetype": cfg["archetype"],
        "repo_root": cfg.get("repo_root"),
        "sut": cfg["sut"],
        "input": case["input"],
    }
    if args.with_bundle:
        bundle = get_or_build_bundle(suite_dir, cfg, case)
        if bundle is not None:
            sanitized["context_bundle"] = bundle
    print(json.dumps(sanitized, indent=2))


def cmd_render_judge_input(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    if args.run_id and args.trial:
        tr = _resolve_trial(suite_dir, args.run_id, args.trial)
        case = load_case_by_id(suite_dir, tr["case_id"])
        out_path = Path(args.output_path or tr["output_path"])
        chk_path_str = args.checks_path or tr.get("checks_path")
        trial_label: Dict[str, Any] = {"trial_id": args.trial, "rep": tr["rep"]}
    else:
        if not args.case_id or not args.output_path:
            raise SystemExit("Error: pass either (--run <run_id> --trial <trial_id>) or (<case_id> <output_path>)")
        case = load_case_by_id(suite_dir, args.case_id)
        out_path = Path(args.output_path)
        chk_path_str = args.checks_path
        trial_label = {"case_id": case["id"]}

    sut_output = read_json(out_path)
    checks_data = read_json(Path(chk_path_str)) if (chk_path_str and Path(chk_path_str).is_file()) else None

    payload = {
        **trial_label,
        "archetype": cfg["archetype"],
        "kind": case["kind"],
        "input": case["input"],
        "expected": case["expected"],
        "notes": case.get("notes", ""),
        "sut_output": sut_output,
        "deterministic_checks": checks_data,
    }
    print(json.dumps(payload, indent=2))


def cmd_run_checks(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    if args.run_id and args.trial:
        tr = _resolve_trial(suite_dir, args.run_id, args.trial)
        case_id = tr["case_id"]
        out_path = Path(args.out_path or tr["checks_path"])
        label = args.trial
    else:
        if not args.case_id or not args.out_path:
            raise SystemExit("Error: pass (--run <run_id> --trial <trial_id>) or (--case <id> --out <path>)")
        case_id = args.case_id
        out_path = Path(args.out_path)
        label = case_id

    case = load_case_by_id(suite_dir, case_id)
    checks = case["expected"].get("checks", [])
    workdir = Path(args.workdir).resolve()
    results = []
    all_passed = True

    for idx, chk in enumerate(checks):
        cid = chk.get("id", f"chk-{idx + 1}")
        ctype = chk.get("type", "command")
        passed = False
        detail = ""

        if ctype == "command":
            timeout = int(chk.get("timeout_sec", 120))
            try:
                proc = subprocess.run(
                    chk["cmd"],
                    cwd=str(workdir),
                    shell=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=timeout,
                )
                expected_rc = int(chk.get("expect_exit_code", 0))
                passed = proc.returncode == expected_rc
                combined = (proc.stdout + "\n" + proc.stderr).strip()
                if passed and chk.get("stdout_regex"):
                    if not re.search(chk["stdout_regex"], proc.stdout, re.MULTILINE):
                        passed = False
                        detail = f"stdout did not match regex {chk['stdout_regex']!r}"
                if not detail:
                    detail = f"exit={proc.returncode} (expected {expected_rc}); output_tail={combined[-400:]}"
            except subprocess.TimeoutExpired:
                passed = False
                detail = f"timed out after {timeout}s"
        elif ctype == "file_regex":
            fpath = workdir / chk["path"]
            if not fpath.is_file():
                passed = False
                detail = f"file missing: {chk['path']}"
            else:
                text = fpath.read_text(encoding="utf-8", errors="replace")
                matched = bool(re.search(chk["pattern"], text, re.MULTILINE))
                want = bool(chk.get("expect_match", True))
                passed = matched == want
                detail = f"matched={matched} (wanted {want})"
        else:
            passed = False
            detail = f"unsupported check type: {ctype}"

        if not passed:
            all_passed = False
        results.append({"id": cid, "type": ctype, "passed": passed, "detail": detail})

    write_json(out_path, {"trial_label": label, "all_passed": all_passed, "checks": results})
    print(f"CHECKS {label} passed={all_passed} ({sum(1 for r in results if r['passed'])}/{len(results)})")


def _iter_run_trials(run_dir: Path, meta: Dict[str, Any], include_skipped: bool = False) -> List[Dict[str, Any]]:
    if meta.get("trials"):
        items = []
        for tid, tr in sorted(meta["trials"].items()):
            if not include_skipped and tr.get("skipped_early_stop"):
                continue
            items.append(
                {
                    "trial_id": tid,
                    "case_id": tr["case_id"],
                    "rep": tr["rep"],
                    "phase": tr.get("phase", "initial"),
                    "skipped_early_stop": bool(tr.get("skipped_early_stop")),
                    "output_path": Path(tr["output_path"]),
                    "checks_path": Path(tr["checks_path"]) if tr.get("checks_path") else None,
                    "grade_path": Path(tr["grade_path"]),
                }
            )
        return items
    items = []
    for cid in meta["case_ids"]:
        for rep in range(1, meta["reps"] + 1):
            items.append(
                {
                    "trial_id": f"{cid}__rep{rep}",
                    "case_id": cid,
                    "rep": rep,
                    "phase": "initial",
                    "skipped_early_stop": False,
                    "output_path": run_dir / "outputs" / f"{cid}__rep{rep}.json",
                    "checks_path": run_dir / "checks" / f"{cid}__rep{rep}.json",
                    "grade_path": run_dir / "grades" / f"{cid}__rep{rep}.json",
                }
            )
    return items


def cmd_auto_grade(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    run_dir = suite_dir / "runs" / args.run_id
    meta = read_json(run_dir / "run.json")
    archetype = cfg["archetype"]
    ordinal_order = cfg["eval_settings"].get("ordinal_order") or []
    graded = 0
    skipped = 0

    for tr in _iter_run_trials(run_dir, meta):
        cid = tr["case_id"]
        rep = tr["rep"]
        case = load_case_by_id(suite_dir, cid)
        out_path = tr["output_path"]
        grade_path = tr["grade_path"]
        if grade_path.exists() and not args.overwrite:
            skipped += 1
            continue
        if not out_path.is_file():
            continue

        sut_out = read_json(out_path)
        if archetype == "classification":
            exp = case["expected"]
            grade: Dict[str, Any] = {"case_id": cid, "rep": rep, "trial_id": tr["trial_id"], "archetype": "classification"}
            if "label" in exp:
                pred = str(sut_out.get("label", "")).strip()
                gold = str(exp["label"]).strip()
                grade["expected_label"] = gold
                grade["predicted_label"] = pred
                grade["passed"] = pred.lower() == gold.lower()
                if ordinal_order and gold in ordinal_order and pred in ordinal_order:
                    grade["ordinal_error"] = abs(ordinal_order.index(pred) - ordinal_order.index(gold))
            if "criteria" in exp:
                pred_crit = sut_out.get("criteria") or {}
                crit_res = {}
                all_ok = True
                for k, v in exp["criteria"].items():
                    ok = str(pred_crit.get(k, "")).strip().lower() == str(v).strip().lower()
                    crit_res[k] = {"expected": v, "predicted": pred_crit.get(k), "passed": ok}
                    if not ok:
                        all_ok = False
                grade["criteria_results"] = crit_res
                grade["passed"] = grade.get("passed", True) and all_ok
            write_json(grade_path, grade)
            graded += 1
        elif archetype == "generation" and not case["expected"].get("rubric"):
            checks_path = tr["checks_path"]
            if not checks_path or not checks_path.is_file():
                continue
            chk = read_json(checks_path)
            grade = {
                "case_id": cid,
                "rep": rep,
                "trial_id": tr["trial_id"],
                "archetype": "generation",
                "checks_passed": bool(chk["all_passed"]),
                "checks": chk["checks"],
                "rubric_results": [],
                "passed": bool(chk["all_passed"]),
            }
            write_json(grade_path, grade)
            graded += 1
        elif archetype == "detection":
            findings = sut_out.get("findings") or []
            if case["kind"] == "control":
                extras = [
                    {
                        "severity": str(f.get("severity", "nit")).lower(),
                        "location": str(f.get("location", "")),
                        "summary": str(f.get("summary", "")),
                    }
                    for f in findings
                    if isinstance(f, dict)
                ]
                write_json(
                    grade_path,
                    {
                        "case_id": cid,
                        "rep": rep,
                        "trial_id": tr["trial_id"],
                        "archetype": "detection",
                        "finding_matches": [],
                        "extras": extras,
                    },
                )
                graded += 1
            elif len(findings) == 0:
                write_json(
                    grade_path,
                    {
                        "case_id": cid,
                        "rep": rep,
                        "trial_id": tr["trial_id"],
                        "archetype": "detection",
                        "finding_matches": [
                            {
                                "finding_id": ef["id"],
                                "matched": False,
                                "severity": None,
                                "matched_output_index": None,
                                "reason": "Reviewer returned no findings.",
                            }
                            for ef in case["expected"].get("findings", [])
                        ],
                        "extras": [],
                    },
                )
                graded += 1

    print(json.dumps({"run_id": args.run_id, "auto_graded": graded, "skipped_existing": skipped}, indent=2))


# ---------------------------------------------------------------------------
# Scoring / Summarizing
# ---------------------------------------------------------------------------


def _score_detection(
    cases_by_id: Dict[str, Dict[str, Any]],
    grades_by_case: Dict[str, List[Dict[str, Any]]],
    reps: int,
    labels: Dict[str, Any],
) -> Dict[str, Any]:
    majority = (reps // 2) + 1
    extras_labels = labels.get("extras", {})

    def agg_split(case_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        expected_total = 0
        expected_caught = 0
        item_outcomes: Dict[str, bool] = {}
        misses: List[Dict[str, Any]] = []

        control_reviews = 0
        control_total_comments = 0
        control_important_noise = 0
        control_real_excluded = 0
        unlabeled_important_extras = 0
        extras_records: List[Dict[str, Any]] = []

        for c in case_list:
            cid = c["id"]
            c_grades = grades_by_case.get(cid, [])
            if c["kind"] == "positive":
                for f in c["expected"].get("findings", []):
                    fid = f["id"]
                    item_key = f"{cid}::{fid}"
                    expected_total += 1
                    req_sev = f.get("min_severity", "important")
                    matched_important = 0
                    matched_any = 0
                    reasons = []
                    for g in c_grades:
                        matches = {m["finding_id"]: m for m in g.get("finding_matches", [])}
                        m = matches.get(fid)
                        if m and m.get("matched"):
                            matched_any += 1
                            sev = str(m.get("severity", "important")).lower()
                            if req_sev == "any" or sev in ("important", "critical", "high", "security"):
                                matched_important += 1
                            if m.get("reason"):
                                reasons.append(m["reason"])
                        elif m and m.get("reason"):
                            reasons.append(m["reason"])
                    caught = matched_important >= majority
                    item_outcomes[item_key] = caught
                    if caught:
                        expected_caught += 1
                    else:
                        misses.append(
                            {
                                "case_id": cid,
                                "finding_id": fid,
                                "description": f["description"],
                                "matched_any": matched_any,
                                "matched_important": matched_important,
                                "reps": len(c_grades),
                                "needed": majority,
                                "reasons": reasons[:3],
                            }
                        )
            else:
                for g in c_grades:
                    control_reviews += 1
                    for ex in g.get("extras", []):
                        summary = str(ex.get("summary", "")).strip()
                        location = str(ex.get("location", "")).strip()
                        sev = str(ex.get("severity", "nit")).lower()
                        eid = ex.get("extra_id") or stable_extra_id(cid, summary, location)
                        lbl = extras_labels.get(eid, {}).get("label")
                        is_important = sev in ("important", "critical", "high", "security")
                        if lbl == "real":
                            control_real_excluded += 1
                        else:
                            control_total_comments += 1
                            if is_important:
                                control_important_noise += 1
                                if lbl is None:
                                    unlabeled_important_extras += 1
                        extras_records.append(
                            {
                                "extra_id": eid,
                                "case_id": cid,
                                "rep": g.get("rep"),
                                "severity": sev,
                                "location": location,
                                "summary": summary,
                                "label": lbl,
                            }
                        )

        lo, hi = wilson_ci(expected_caught, expected_total)
        noise_all = (control_total_comments / control_reviews) if control_reviews else 0.0
        noise_imp = (control_important_noise / control_reviews) if control_reviews else 0.0
        return {
            "primary_metric": "recall",
            "caught": expected_caught,
            "total_findings": expected_total,
            "rate": (expected_caught / expected_total) if expected_total else 0.0,
            "ci95": [round(lo, 4), round(hi, 4)],
            "control_reviews": control_reviews,
            "noise_comments_per_review": round(noise_all, 3),
            "noise_important_per_review": round(noise_imp, 3),
            "real_extras_excluded": control_real_excluded,
            "unlabeled_important_extras": unlabeled_important_extras,
            "item_outcomes": item_outcomes,
            "misses": misses,
            "extras": extras_records,
        }

    dev_cases = [c for c in cases_by_id.values() if c.get("split", "dev") == "dev"]
    hold_cases = [c for c in cases_by_id.values() if c.get("split") == "holdout"]
    return {"dev": agg_split(dev_cases), "holdout": agg_split(hold_cases)}


def _score_classification(
    cases_by_id: Dict[str, Dict[str, Any]],
    grades_by_case: Dict[str, List[Dict[str, Any]]],
    reps: int,
) -> Dict[str, Any]:
    majority = (reps // 2) + 1

    def agg_split(case_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        total = len(case_list)
        right = 0
        item_outcomes: Dict[str, bool] = {}
        misses: List[Dict[str, Any]] = []
        confusion: Dict[str, int] = Counter()
        ordinal_errors: List[float] = []
        per_class_tp: Dict[str, int] = Counter()
        per_class_fp: Dict[str, int] = Counter()
        per_class_fn: Dict[str, int] = Counter()

        for c in case_list:
            cid = c["id"]
            c_grades = grades_by_case.get(cid, [])
            passes = sum(1 for g in c_grades if g.get("passed"))
            ok = passes >= majority
            item_outcomes[cid] = ok
            gold = str(c["expected"].get("label", "criteria"))
            pred_counts = Counter(str(g.get("predicted_label", "")) for g in c_grades)
            maj_pred = pred_counts.most_common(1)[0][0] if pred_counts else ""
            confusion[f"{gold} -> {maj_pred}"] += 1
            for g in c_grades:
                if "ordinal_error" in g:
                    ordinal_errors.append(float(g["ordinal_error"]))
            if ok:
                right += 1
                per_class_tp[gold] += 1
            else:
                per_class_fn[gold] += 1
                per_class_fp[maj_pred] += 1
                misses.append(
                    {
                        "case_id": cid,
                        "expected": gold,
                        "predicted_majority": maj_pred,
                        "passes": passes,
                        "reps": len(c_grades),
                        "needed": majority,
                    }
                )

        classes = sorted(set(per_class_tp) | set(per_class_fn))
        f1s = []
        for cls in classes:
            tp, fp, fn = per_class_tp[cls], per_class_fp[cls], per_class_fn[cls]
            denom = 2 * tp + fp + fn
            f1s.append((2 * tp / denom) if denom else 0.0)
        lo, hi = wilson_ci(right, total)
        return {
            "primary_metric": "accuracy",
            "caught": right,
            "total_findings": total,
            "rate": (right / total) if total else 0.0,
            "ci95": [round(lo, 4), round(hi, 4)],
            "macro_f1": round((sum(f1s) / len(f1s)) if f1s else 0.0, 4),
            "ordinal_mae": round(sum(ordinal_errors) / len(ordinal_errors), 3) if ordinal_errors else None,
            "confusion": dict(confusion),
            "item_outcomes": item_outcomes,
            "misses": misses,
            "extras": [],
        }

    dev_cases = [c for c in cases_by_id.values() if c.get("split", "dev") == "dev"]
    hold_cases = [c for c in cases_by_id.values() if c.get("split") == "holdout"]
    return {"dev": agg_split(dev_cases), "holdout": agg_split(hold_cases)}


def _score_generation(
    cases_by_id: Dict[str, Dict[str, Any]],
    grades_by_case: Dict[str, List[Dict[str, Any]]],
    reps: int,
) -> Dict[str, Any]:
    majority = (reps // 2) + 1

    def agg_split(case_list: List[Dict[str, Any]]) -> Dict[str, Any]:
        pos_total = pos_passed = ctrl_total = ctrl_passed = 0
        checks_ok = checks_all = rubric_ok = rubric_all = 0
        item_outcomes: Dict[str, bool] = {}
        misses: List[Dict[str, Any]] = []

        for c in case_list:
            cid = c["id"]
            c_grades = grades_by_case.get(cid, [])
            rep_passes = 0
            fail_reasons = []
            for g in c_grades:
                chk_ok = g.get("checks_passed", True)
                rub_items = g.get("rubric_results", [])
                rub_ok = all(r.get("passed") for r in rub_items) if rub_items else True
                if "checks_passed" in g:
                    checks_all += 1
                    if chk_ok:
                        checks_ok += 1
                for r in rub_items:
                    rubric_all += 1
                    if r.get("passed"):
                        rubric_ok += 1
                    elif r.get("reason"):
                        fail_reasons.append(f"{r.get('id')}: {r.get('reason')}")
                if bool(g.get("passed", chk_ok and rub_ok)):
                    rep_passes += 1

            ok = rep_passes >= majority
            item_outcomes[cid] = ok
            if c["kind"] == "positive":
                pos_total += 1
                if ok:
                    pos_passed += 1
                else:
                    misses.append({"case_id": cid, "passes": rep_passes, "reps": len(c_grades), "needed": majority, "reasons": fail_reasons[:4]})
            else:
                ctrl_total += 1
                if ok:
                    ctrl_passed += 1
                else:
                    misses.append({"case_id": cid, "kind": "control", "passes": rep_passes, "reps": len(c_grades), "needed": majority, "reasons": fail_reasons[:4]})

        lo, hi = wilson_ci(pos_passed, pos_total)
        return {
            "primary_metric": "pass_rate",
            "caught": pos_passed,
            "total_findings": pos_total,
            "rate": (pos_passed / pos_total) if pos_total else 0.0,
            "ci95": [round(lo, 4), round(hi, 4)],
            "control_passed": ctrl_passed,
            "control_total": ctrl_total,
            "control_pass_rate": round(ctrl_passed / ctrl_total, 4) if ctrl_total else None,
            "checks_pass_rate": round(checks_ok / checks_all, 4) if checks_all else None,
            "rubric_pass_rate": round(rubric_ok / rubric_all, 4) if rubric_all else None,
            "item_outcomes": item_outcomes,
            "misses": misses,
            "extras": [],
        }

    dev_cases = [c for c in cases_by_id.values() if c.get("split", "dev") == "dev"]
    hold_cases = [c for c in cases_by_id.values() if c.get("split") == "holdout"]
    return {"dev": agg_split(dev_cases), "holdout": agg_split(hold_cases)}


def compute_summary(suite_dir: Path, run_id: str) -> Dict[str, Any]:
    cfg = load_config(suite_dir)
    labels = load_labels(suite_dir)
    run_dir = suite_dir / "runs" / run_id
    meta = read_json(run_dir / "run.json")
    cases_by_id = {cid: load_case_by_id(suite_dir, cid) for cid in meta["case_ids"]}

    grades_by_case: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    missing_grades = 0
    skipped_early_stop = 0
    for tr in _iter_run_trials(run_dir, meta, include_skipped=True):
        if tr["skipped_early_stop"]:
            skipped_early_stop += 1
            continue
        gpath = tr["grade_path"]
        if gpath.is_file():
            g = read_json(gpath)
            g.setdefault("rep", tr["rep"])
            grades_by_case[tr["case_id"]].append(g)
        else:
            missing_grades += 1

    archetype = cfg["archetype"]
    if archetype == "detection":
        scored = _score_detection(cases_by_id, grades_by_case, meta["reps"], labels)
    elif archetype == "classification":
        scored = _score_classification(cases_by_id, grades_by_case, meta["reps"])
    else:
        scored = _score_generation(cases_by_id, grades_by_case, meta["reps"])

    summary = {
        "run_id": run_id,
        "scored_at": utc_now_iso(),
        "meta": meta,
        "missing_grades": missing_grades,
        "skipped_early_stop": skipped_early_stop,
        "dev": scored["dev"],
        "holdout": scored["holdout"],
    }
    write_json(run_dir / "summary.json", summary)
    return summary


def _public_holdout_view(hold: Dict[str, Any]) -> Dict[str, Any]:
    keys = (
        "primary_metric",
        "caught",
        "total_findings",
        "rate",
        "ci95",
        "control_reviews",
        "noise_comments_per_review",
        "noise_important_per_review",
        "macro_f1",
        "ordinal_mae",
        "control_passed",
        "control_total",
        "control_pass_rate",
        "checks_pass_rate",
        "rubric_pass_rate",
    )
    return {k: hold[k] for k in keys if k in hold}


def cmd_summarize(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    summary = compute_summary(suite_dir, args.run_id)
    meta = summary["meta"]
    dev = summary["dev"]
    hold = summary["holdout"]

    if args.json:
        safe = {
            "run_id": summary["run_id"],
            "meta": {k: v for k, v in meta.items() if k != "trials"},
            "missing_grades": summary["missing_grades"],
            "skipped_early_stop": summary["skipped_early_stop"],
            "dev": {k: v for k, v in dev.items() if k not in ("extras", "item_outcomes")},
            "holdout_aggregate_only": _public_holdout_view(hold),
        }
        print(json.dumps(safe, indent=2))
        return

    mode_tag = " [Stage-1 screen]" if meta.get("screen") else (" [adaptive 2-of-3]" if meta.get("adaptive") else "")
    print(f"Run {meta['run_id']}{mode_tag} ({meta['archetype']}, model={meta['model']}, reps={meta['reps']}, hash={meta['dataset_hash']})")
    if summary["missing_grades"]:
        print(f"WARNING     {summary['missing_grades']} trial grades missing!")
    if summary["skipped_early_stop"]:
        print(f"Early-stop  saved {summary['skipped_early_stop']} unanimous tiebreaker trials")

    def fmt_split(label: str, s: Dict[str, Any]) -> None:
        n = s["total_findings"]
        if n == 0:
            print(f"{label:<11} no cases")
            return
        pct = s["rate"] * 100.0
        lo, hi = s["ci95"][0] * 100.0, s["ci95"][1] * 100.0
        print(f"{label:<11} {s['caught']} of {n} ({pct:.1f}%)  [95% CI: {lo:.0f}%..{hi:.0f}%]")
        if meta["archetype"] == "detection" and s.get("control_reviews", 0) > 0:
            extra_note = ""
            if label == "Dev" and s.get("unlabeled_important_extras", 0) > 0:
                extra_note = f" ({s['unlabeled_important_extras']} unlabeled on clean PRs: run `show --extras`)"
            print(
                f"{'  Noise':<11} {s['noise_comments_per_review']:.2f} comments/clean PR, "
                f"{s['noise_important_per_review']:.2f} important{extra_note}"
            )
        elif meta["archetype"] == "classification":
            print(f"{'  Macro-F1':<11} {s['macro_f1']:.3f}" + (f"  Ordinal MAE: {s['ordinal_mae']}" if s.get("ordinal_mae") is not None else ""))
        elif meta["archetype"] == "generation":
            parts = []
            if s.get("checks_pass_rate") is not None:
                parts.append(f"checks={s['checks_pass_rate'] * 100:.1f}%")
            if s.get("rubric_pass_rate") is not None:
                parts.append(f"rubric={s['rubric_pass_rate'] * 100:.1f}%")
            if s.get("control_total"):
                parts.append(f"controls={s['control_passed']}/{s['control_total']}")
            if parts:
                print(f"{'  Detail':<11} " + ", ".join(parts))

    fmt_split("Dev", dev)
    if hold["total_findings"] > 0 or hold.get("control_reviews", 0) > 0:
        fmt_split("Holdout*", hold)
        print("            (*Holdout is blind: aggregate scores only)")
    if not meta.get("screen") and dev["total_findings"] + hold["total_findings"] < DEFAULT_MIN_POSITIVES_FOR_SPLIT:
        print(f"Margin      Small N ({dev['total_findings'] + hold['total_findings']} positives). Aim for >= {DEFAULT_MIN_POSITIVES_FOR_SPLIT} before tuning.")


def cmd_show(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    run_dir = suite_dir / "runs" / args.run_id
    summary_path = run_dir / "summary.json"
    summary = read_json(summary_path) if summary_path.is_file() else compute_summary(suite_dir, args.run_id)

    if args.case:
        case = load_case_by_id(suite_dir, args.case)
        if case.get("split") == "holdout":
            raise SystemExit(
                f"BLIND HOLDOUT GUARD: '{args.case}' is in split=holdout. "
                "Individual holdout cases cannot be inspected during tuning."
            )
        trials = []
        for tr in _iter_run_trials(run_dir, summary["meta"]):
            if tr["case_id"] != args.case:
                continue
            gpath, opath = tr["grade_path"], tr["output_path"]
            trials.append(
                {
                    "trial_id": tr["trial_id"],
                    "rep": tr["rep"],
                    "grade": read_json(gpath) if gpath.is_file() else None,
                    "output": read_json(opath) if (args.include_outputs and opath.is_file()) else None,
                }
            )
        trials.sort(key=lambda t: t["rep"])
        print(json.dumps({"case": case, "trials": trials}, indent=2))
        return

    if args.misses:
        print(json.dumps({"run_id": args.run_id, "split": "dev", "misses": summary["dev"]["misses"]}, indent=2))
        return

    if args.extras:
        extras = summary["dev"].get("extras", [])
        if not args.all_extras:
            extras = [e for e in extras if e.get("label") is None and e.get("severity") in ("important", "critical", "high", "security")]
        grouped: Dict[str, Dict[str, Any]] = {}
        for ex in extras:
            eid = ex["extra_id"]
            if eid not in grouped:
                grouped[eid] = {
                    "extra_id": eid,
                    "case_id": ex["case_id"],
                    "severity": ex["severity"],
                    "location": ex["location"],
                    "summary": ex["summary"],
                    "label": ex["label"],
                    "occurrences": 0,
                }
            grouped[eid]["occurrences"] += 1
        print(json.dumps({"run_id": args.run_id, "split": "dev", "extras": list(grouped.values())}, indent=2))
        return

    print(
        json.dumps(
            {
                "run_id": args.run_id,
                "meta": {k: v for k, v in summary["meta"].items() if k != "trials"},
                "dev_misses_count": len(summary["dev"]["misses"]),
                "holdout_aggregate_only": _public_holdout_view(summary["holdout"]),
            },
            indent=2,
        )
    )


def cmd_label(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    labels = load_labels(suite_dir)
    labels["extras"][args.extra_id] = {
        "label": args.label,
        "note": args.note or "",
        "labeled_at": utc_now_iso(),
    }
    save_labels(suite_dir, labels)
    print(json.dumps({"extra_id": args.extra_id, "label": args.label, "saved": True}, indent=2))


def _find_baseline_variance(suite_dir: Path, dataset_hash: str, model: str, reps: int) -> Optional[Dict[str, Any]]:
    runs_dir = suite_dir / "runs"
    matching = []
    for rdir in sorted(runs_dir.iterdir()):
        spath = rdir / "summary.json"
        if not spath.is_file():
            continue
        s = read_json(spath)
        m = s["meta"]
        if m.get("is_baseline") and m.get("dataset_hash") == dataset_hash and m.get("model") == model and m.get("reps") == reps:
            matching.append(s)
    if len(matching) < 2:
        return None
    by_art: Dict[Any, List[Dict[str, Any]]] = defaultdict(list)
    for s in matching:
        by_art[s["meta"].get("target_artifact_hash")].append(s)
    diffs = []
    pair_ids = []
    for group in by_art.values():
        if len(group) >= 2:
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    diffs.append(abs(group[i]["dev"]["rate"] - group[j]["dev"]["rate"]))
                    pair_ids.append((group[i]["run_id"], group[j]["run_id"]))
    if not diffs:
        return None
    return {"baseline_pairs": pair_ids, "max_dev_rate_drift": round(max(diffs), 4)}


def cmd_compare(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    sa = compute_summary(suite_dir, args.run_a)
    sb = compute_summary(suite_dir, args.run_b)
    ma, mb = sa["meta"], sb["meta"]

    parity_warnings = []
    for field in ("archetype", "model", "reps", "dataset_hash"):
        if ma.get(field) != mb.get(field):
            parity_warnings.append(f"{field}: {ma.get(field)!r} vs {mb.get(field)!r}")

    def paired_stats(oa: Dict[str, bool], ob: Dict[str, bool]) -> Dict[str, Any]:
        shared = sorted(set(oa) & set(ob))
        gained = [k for k in shared if (not oa[k]) and ob[k]]
        lost = [k for k in shared if oa[k] and (not ob[k])]
        return {
            "shared_items": len(shared),
            "gained_count": len(gained),
            "lost_count": len(lost),
            "gained": gained,
            "lost": lost,
            "mcnemar_p": round(exact_mcnemar_pvalue(len(lost), len(gained)), 4),
        }

    dev_paired = paired_stats(sa["dev"]["item_outcomes"], sb["dev"]["item_outcomes"])
    hold_paired = paired_stats(sa["holdout"]["item_outcomes"], sb["holdout"]["item_outcomes"])
    hold_paired_blind = {k: v for k, v in hold_paired.items() if k not in ("gained", "lost")}

    # Compare disappeared extras by (case_id, normalized_file) so minor wording
    # shifts on the same file don't look like false disappearances.
    ex_a = [
        e for e in sa["dev"].get("extras", [])
        if e.get("severity") in ("important", "critical", "high", "security")
    ]
    ex_b_file_keys = {
        (e["case_id"], normalize_file_loc(e.get("location", "")))
        for e in sb["dev"].get("extras", [])
        if e.get("severity") in ("important", "critical", "high", "security")
    }
    seen_disp = set()
    disappeared = []
    for e in ex_a:
        fk = (e["case_id"], normalize_file_loc(e.get("location", "")))
        if fk not in ex_b_file_keys and e["extra_id"] not in seen_disp:
            seen_disp.add(e["extra_id"])
            disappeared.append(
                {
                    "extra_id": e["extra_id"],
                    "case_id": e["case_id"],
                    "location": e["location"],
                    "summary": e["summary"],
                    "label": e["label"],
                }
            )

    variance = _find_baseline_variance(suite_dir, mb["dataset_hash"], mb["model"], mb["reps"])
    dev_delta = round(sb["dev"]["rate"] - sa["dev"]["rate"], 4)
    hold_delta = round(sb["holdout"]["rate"] - sa["holdout"]["rate"], 4) if sb["holdout"]["total_findings"] else None

    chance_verdict = "not_measured (run two identical --baseline runs on this dataset_hash)"
    if variance is not None:
        drift = variance["max_dev_rate_drift"]
        if abs(dev_delta) > max(drift, 0.0) and dev_paired["mcnemar_p"] <= 0.10:
            chance_verdict = f"likely_more_than_chance (|delta|={abs(dev_delta):.3f} > baseline_drift={drift:.3f}, p={dev_paired['mcnemar_p']})"
        elif abs(dev_delta) > drift:
            chance_verdict = f"above_observed_drift_but_small_n (|delta|={abs(dev_delta):.3f} > drift={drift:.3f}, p={dev_paired['mcnemar_p']})"
        else:
            chance_verdict = f"within_baseline_noise (|delta|={abs(dev_delta):.3f} <= baseline_drift={drift:.3f})"

    report = {
        "run_a": args.run_a,
        "run_b": args.run_b,
        "parity_warnings": parity_warnings,
        "dev": {
            "rate_a": round(sa["dev"]["rate"], 4),
            "rate_b": round(sb["dev"]["rate"], 4),
            "delta": dev_delta,
            "ci95_b": sb["dev"]["ci95"],
            "paired": dev_paired,
            "noise_important_a": sa["dev"].get("noise_important_per_review"),
            "noise_important_b": sb["dev"].get("noise_important_per_review"),
        },
        "holdout_aggregate_only": {
            "rate_a": round(sa["holdout"]["rate"], 4),
            "rate_b": round(sb["holdout"]["rate"], 4),
            "delta": hold_delta,
            "ci95_b": sb["holdout"]["ci95"],
            "paired_counts_only": hold_paired_blind,
            "noise_important_a": sa["holdout"].get("noise_important_per_review"),
            "noise_important_b": sb["holdout"].get("noise_important_per_review"),
        },
        "run_to_run_variance": {
            "baseline_variance": variance,
            "verdict": chance_verdict,
        },
        "disappeared_dev_important_extras": disappeared,
    }
    print(json.dumps(report, indent=2))


def cmd_audit(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    repo = Path(args.repo).resolve() if args.repo else Path(cfg.get("repo_root", ".")).resolve()
    cases = load_cases(suite_dir)
    now = datetime.now(timezone.utc)
    cutoff_dt = datetime.fromisoformat(args.cutoff_date + "T00:00:00+00:00") if args.cutoff_date else None

    findings: Dict[str, List[Any]] = {
        "missing_git_objects": [],
        "deleted_or_moved_files": [],
        "aging_or_pre_cutoff": [],
        "suite_health_warnings": [],
    }

    pos_count = sum(1 for c in cases if c["kind"] == "positive")
    ctrl_count = sum(1 for c in cases if c["kind"] == "control")
    hold_count = sum(1 for c in cases if c.get("split") == "holdout")

    if pos_count < DEFAULT_MIN_POSITIVES_FOR_SPLIT:
        findings["suite_health_warnings"].append(
            f"Underpowered: {pos_count} active positives (recommend >= {DEFAULT_MIN_POSITIVES_FOR_SPLIT} before tuning)."
        )
    if cfg["archetype"] == "detection" and ctrl_count < max(3, pos_count // 2):
        findings["suite_health_warnings"].append(
            f"Low control coverage: {ctrl_count} clean PRs vs {pos_count} buggy PRs (aim for ~1:1)."
        )
    if pos_count >= DEFAULT_MIN_POSITIVES_FOR_SPLIT and hold_count == 0:
        findings["suite_health_warnings"].append("No holdout split locked yet; run `split`.")

    dhash = compute_dataset_hash(cases)
    var = _find_baseline_variance(suite_dir, dhash, cfg["eval_settings"]["model"], cfg["eval_settings"]["reps"])
    if pos_count >= DEFAULT_MIN_POSITIVES_FOR_SPLIT and var is None:
        findings["suite_health_warnings"].append(
            f"Run-to-run variance not measured for current dataset_hash={dhash}; run two identical --baseline runs."
        )

    run_summaries = []
    for rdir in sorted((suite_dir / "runs").iterdir()):
        spath = rdir / "summary.json"
        if spath.is_file():
            run_summaries.append(read_json(spath))
    if run_summaries:
        latest = run_summaries[-1]
        if latest["dev"]["total_findings"] >= 10 and latest["dev"]["rate"] >= 0.95:
            findings["suite_health_warnings"].append(
                f"Saturation warning: latest run {latest['run_id']} dev score is {latest['dev']['rate'] * 100:.1f}% (>=95%). Mine harder cases."
            )
        unlabeled = latest["dev"].get("unlabeled_important_extras", 0)
        if unlabeled > 0:
            findings["suite_health_warnings"].append(
                f"{unlabeled} unlabeled important comments on clean PRs in {latest['run_id']}; run `show --extras` and `label`."
            )

    for c in cases:
        cid = c["id"]
        display_id = f"<holdout:{sha256_str(cid)[:6]}>" if c.get("split") == "holdout" else cid
        inp = c.get("input", {})
        ref = inp.get("ref") or {}
        for key in ("base", "head", "commit"):
            sha = ref.get(key)
            if sha:
                rc, _, _ = git_cmd(repo, ["cat-file", "-e", f"{sha}^{{commit}}"])
                if rc != 0:
                    findings["missing_git_objects"].append({"case": display_id, "field": key, "sha": sha})
        for fpath in inp.get("files", []):
            if not (repo / fpath).exists():
                findings["deleted_or_moved_files"].append({"case": display_id, "path": fpath})
        occ = c.get("occurred_at")
        if occ:
            try:
                odt = datetime.fromisoformat(occ.replace("Z", "+00:00"))
                if odt.tzinfo is None:
                    odt = odt.replace(tzinfo=timezone.utc)
                age_days = (now - odt).days
                if cutoff_dt and odt < cutoff_dt:
                    findings["aging_or_pre_cutoff"].append({"case": display_id, "occurred_at": occ, "reason": "before_cutoff"})
                elif age_days > args.freshness_days:
                    findings["aging_or_pre_cutoff"].append({"case": display_id, "occurred_at": occ, "age_days": age_days})
            except ValueError:
                pass

    wm = cfg.get("watermark", {})
    commits_since_wm = None
    if wm.get("last_synced_commit"):
        rc, out, _ = git_cmd(repo, ["rev-list", "--count", f"{wm['last_synced_commit']}..HEAD"])
        if rc == 0 and out.strip().isdigit():
            commits_since_wm = int(out.strip())

    print(
        json.dumps(
            {
                "suite": cfg["name"],
                "dataset_hash": dhash,
                "active_cases": len(cases),
                "positives": pos_count,
                "controls": ctrl_count,
                "holdout": hold_count,
                "watermark": wm,
                "commits_since_watermark": commits_since_wm,
                "findings": findings,
            },
            indent=2,
        )
    )


def cmd_watermark(args: argparse.Namespace) -> None:
    suite_dir = Path(args.suite_dir).resolve()
    cfg = load_config(suite_dir)
    repo = Path(args.repo).resolve() if args.repo else Path(cfg.get("repo_root", ".")).resolve()
    wm = cfg.setdefault("watermark", {})

    if args.set_head or args.pr is not None or args.note:
        wm["last_synced_at"] = utc_now_iso()
        if args.set_head:
            rc, sha, _ = git_cmd(repo, ["rev-parse", "HEAD"])
            if rc != 0:
                raise SystemExit("Error: could not resolve git HEAD")
            wm["last_synced_commit"] = sha.strip()
        if args.pr is not None:
            wm["last_synced_pr"] = args.pr
        if args.note:
            wm["note"] = args.note
        save_config(suite_dir, cfg)

    print(json.dumps(wm, indent=2))


# ---------------------------------------------------------------------------
# Automatic PR, review-comment thread, and git history mining
# ---------------------------------------------------------------------------


ACCEPT_RE = re.compile(
    r"\b(fixed(\s+in)?|good catch|addressed|done|updated|resolved(\s+in)?|pushed a fix|applied|fair point|great catch|will fix)\b",
    re.IGNORECASE,
)
DECLINE_RE = re.compile(
    r"\b(declin(e|ing|ed)|intentional(ly)?|by design|won'?t fix|wontfix|not a bug|false positive|already handled|disagree|keeping as|no change|incorrect|not needed|out of scope|safe here|works as intended)\b",
    re.IGNORECASE,
)
HEX_SHA_RE = re.compile(r"\b([0-9a-f]{7,40})\b")
PR_NUM_RE = re.compile(r"\(#(\d+)\)")


def _github_repo_slug(repo: Path) -> Optional[str]:
    rc, url, _ = git_cmd(repo, ["remote", "get-url", "origin"])
    if rc != 0 or not url.strip():
        return None
    u = url.strip()
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", u)
    return m.group(1) if m else None


def _run_gh(repo: Path, args: List[str], timeout: int = 30) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["gh"] + args,
            cwd=str(repo),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return proc.returncode, proc.stdout, proc.stderr.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def _first_clean_line(body: str, max_len: int = 120) -> str:
    for line in (body or "").splitlines():
        s = re.sub(r"^#+\s*", "", line).strip()
        if s and not s.startswith(("<!--", "```", ">")):
            return (s[: max_len - 1] + "…") if len(s) > max_len else s
    return ""


def _local_commit_exists(repo: Path, sha: Optional[str]) -> bool:
    if not sha or len(sha) < 7:
        return False
    rc, _, _ = git_cmd(repo, ["cat-file", "-e", f"{sha}^{{commit}}"])
    return rc == 0


def cmd_mine(args: argparse.Namespace) -> None:
    raw_target = args.target
    since_commit: Optional[str] = None
    since_date: Optional[str] = args.since
    repo: Optional[Path] = None
    slug: Optional[str] = None

    if is_github_slug(raw_target):
        slug = raw_target.strip()
        repo = None
    else:
        target = Path(raw_target).resolve()
        if (target / "config.json").is_file():
            cfg = load_config(target)
            repo_str = args.repo or cfg.get("repo_root")
            repo = Path(repo_str).resolve() if repo_str else None
            slug = cfg.get("github_repo") or (_github_repo_slug(repo) if (repo and (repo / ".git").exists()) else None)
            wm = cfg.get("watermark") or {}
            if not args.since and not args.ignore_watermark:
                since_commit = wm.get("last_synced_commit")
                if wm.get("last_synced_at"):
                    since_date = wm["last_synced_at"][:10]
        else:
            repo = target
            if not (repo / ".git").exists():
                raise SystemExit(f"Error: '{raw_target}' is neither a local git repository nor a GitHub 'owner/repo' slug")
            slug = _github_repo_slug(repo)

    has_local_git = bool(repo and (repo / ".git").exists())
    gh_cwd = repo if has_local_git else Path.cwd()

    # 1. Git commit signals (local git when available, else remote GitHub commits API)
    reverts: List[Dict[str, Any]] = []
    fixes: List[Dict[str, Any]] = []
    governance_changes: List[str] = []

    if has_local_git and repo is not None:
        rev_range = f"{since_commit}..HEAD" if since_commit else "HEAD"
        git_since_args = [f"--since={since_date}"] if (since_date and not since_commit) else []

        rc, rev_out, _ = git_cmd(
            repo,
            ["log", rev_range] + git_since_args + ["--grep=^Revert\\|^revert(", "-i", "--format=%H\t%cs\t%s", "-n", str(args.limit_git)],
        )
        if rc == 0:
            for line in rev_out.splitlines():
                parts = line.split("\t", 2)
                if len(parts) == 3 and parts[2].lower().startswith("revert"):
                    pr_m = PR_NUM_RE.search(parts[2])
                    reverts.append({"sha": parts[0][:11], "date": parts[1], "pr": int(pr_m.group(1)) if pr_m else None, "subject": parts[2]})

        rc, fix_out, _ = git_cmd(
            repo,
            ["log", rev_range] + git_since_args + ["--grep=^fix(\\|^fix:\\|hotfix\\|regression", "-i", "--format=%H\t%cs\t%s", "-n", str(args.limit_git)],
        )
        if rc == 0:
            for line in fix_out.splitlines():
                parts = line.split("\t", 2)
                if len(parts) == 3 and not parts[2].lower().startswith("revert"):
                    pr_m = PR_NUM_RE.search(parts[2])
                    fixes.append({"sha": parts[0][:11], "date": parts[1], "pr": int(pr_m.group(1)) if pr_m else None, "subject": parts[2]})

        rc, gov_out, _ = git_cmd(
            repo,
            ["log", rev_range] + git_since_args + [
                "--format=%h %cs %s", "-n", "15", "--",
                "REVIEW.md", "BUGBOT.md", ".cursor/BUGBOT.md", "AGENTS.md", "CLAUDE.md", "CONTRIBUTING.md", ".cursor/rules",
            ],
        )
        governance_changes = [ln for ln in gov_out.splitlines() if ln.strip()] if rc == 0 else []
    elif slug and not args.no_github:
        # Cloud-only repo: fetch recent commits from GitHub API
        rc_c, out_c, _ = _run_gh(gh_cwd, ["api", f"repos/{slug}/commits?per_page={min(100, max(30, args.limit_git))}"])
        if rc_c == 0 and out_c.strip():
            for cm in json.loads(out_c):
                sha = (cm.get("sha") or "")[:11]
                msg = ((cm.get("commit") or {}).get("message") or "").splitlines()[0]
                dt = (((cm.get("commit") or {}).get("committer") or {}).get("date") or "")[:10]
                if since_date and dt and dt < since_date:
                    continue
                pr_m = PR_NUM_RE.search(msg)
                rec = {"sha": sha, "date": dt, "pr": int(pr_m.group(1)) if pr_m else None, "subject": msg}
                if msg.lower().startswith("revert"):
                    reverts.append(rec)
                elif re.search(r"\b(fix|bug|crash|error|regression|hotfix|review fixes?)\b", msg, re.IGNORECASE):
                    fixes.append(rec)

    # 2. GitHub PR review comment threads & clean control PRs (optional, via `gh`)
    gh_status = "skipped_non_github"
    accepted_catches: List[Dict[str, Any]] = []
    declined_comments: List[Dict[str, Any]] = []
    unreplied_high: List[Dict[str, Any]] = []
    clean_controls: List[Dict[str, Any]] = []

    if slug and not args.no_github:
        per_page = min(100, max(10, args.limit_comments))
        pages = max(1, (args.limit_comments + per_page - 1) // per_page)
        all_comments: List[Dict[str, Any]] = []
        gh_ok = True
        for page_num in range(1, pages + 1):
            rc_gh, out_gh, err_gh = _run_gh(
                gh_cwd,
                ["api", f"repos/{slug}/pulls/comments?sort=created&direction=desc&per_page={per_page}&page={page_num}"],
            )
            if rc_gh != 0:
                gh_status = f"gh_unavailable ({err_gh[:120]})"
                gh_ok = False
                break
            batch = json.loads(out_gh)
            if not isinstance(batch, list) or not batch:
                break
            all_comments.extend(batch)
            if len(batch) < per_page:
                break

        if gh_ok:
            gh_status = f"ok ({len(all_comments)} inline comments fetched from {slug})"
            by_id = {c["id"]: c for c in all_comments if "id" in c}
            replies_by_root: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
            roots: Dict[int, Dict[str, Any]] = {}

            for c in all_comments:
                parent_id = c.get("in_reply_to_id")
                if parent_id:
                    replies_by_root[parent_id].append(c)
                    if parent_id not in roots and parent_id in by_id:
                        roots[parent_id] = by_id[parent_id]
                else:
                    roots[c["id"]] = c

            for root_id, reps in replies_by_root.items():
                root = roots.get(root_id)
                reps.sort(key=lambda r: r.get("created_at", ""))
                first_item = root or reps[0]
                pr_url = first_item.get("pull_request_url", "")
                pr_num = int(pr_url.rsplit("/", 1)[-1]) if pr_url.rsplit("/", 1)[-1].isdigit() else None
                path = first_item.get("path", "")
                line = first_item.get("line") or first_item.get("original_line")
                orig_sha = first_item.get("original_commit_id")
                curr_sha = first_item.get("commit_id")
                root_body = root.get("body", "") if root else ""
                root_author = (root.get("user") or {}).get("login", "") if root else "(earlier comment)"
                title = _first_clean_line(root_body) if root else _first_clean_line(reps[0].get("body", ""))

                reply_texts = [r.get("body", "") for r in reps]
                joined_replies = "\n".join(reply_texts)
                last_reply = reps[-1]
                last_author = (last_reply.get("user") or {}).get("login", "")
                last_excerpt = _first_clean_line(last_reply.get("body", ""), 140)
                created = (last_reply.get("created_at") or "")[:10]

                if since_date and created and created < since_date:
                    continue

                entry: Dict[str, Any] = {
                    "pr": pr_num,
                    "date": created,
                    "path": path,
                    "line": line,
                    "reviewer": root_author,
                    "replier": last_author,
                    "summary": title,
                    "reply": last_excerpt,
                    "pre_fix_commit": orig_sha[:11] if orig_sha else None,
                    "pre_fix_in_local_git": _local_commit_exists(repo, orig_sha) if (has_local_git and repo) else False,
                    "url": first_item.get("html_url", ""),
                }

                explicit_fix = bool(re.search(r"\b(fixed\s+in\s+[0-9a-f]{7,40}|good catch)\b", joined_replies, re.IGNORECASE))
                if explicit_fix:
                    sha_m = HEX_SHA_RE.search(joined_replies)
                    if sha_m:
                        entry["mentioned_fix_sha"] = sha_m.group(1)
                    accepted_catches.append(entry)
                elif DECLINE_RE.search(joined_replies):
                    declined_comments.append(entry)
                elif ACCEPT_RE.search(joined_replies) or (orig_sha and curr_sha and orig_sha != curr_sha):
                    sha_m = HEX_SHA_RE.search(joined_replies)
                    if sha_m:
                        entry["mentioned_fix_sha"] = sha_m.group(1)
                    accepted_catches.append(entry)

            for root_id, root in roots.items():
                if root_id in replies_by_root:
                    continue
                created = (root.get("created_at") or "")[:10]
                if since_date and created and created < since_date:
                    continue
                body = root.get("body", "")
                orig_sha = root.get("original_commit_id")
                curr_sha = root.get("commit_id")
                pr_url = root.get("pull_request_url", "")
                pr_num = int(pr_url.rsplit("/", 1)[-1]) if pr_url.rsplit("/", 1)[-1].isdigit() else None
                item = {
                    "pr": pr_num,
                    "date": created,
                    "path": root.get("path", ""),
                    "line": root.get("line") or root.get("original_line"),
                    "reviewer": (root.get("user") or {}).get("login", ""),
                    "summary": _first_clean_line(body),
                    "pre_fix_commit": orig_sha[:11] if orig_sha else None,
                    "pre_fix_in_local_git": _local_commit_exists(repo, orig_sha) if (has_local_git and repo) else False,
                    "outdated_after_push": bool(orig_sha and curr_sha and orig_sha != curr_sha),
                    "url": root.get("html_url", ""),
                }
                if item["outdated_after_push"]:
                    accepted_catches.append(item)
                elif re.search(r"High Severity|Medium Severity|Security Issue|blocking", body, re.IGNORECASE):
                    unreplied_high.append(item)

            rc_fx, fx_pr_out, _ = _run_gh(
                gh_cwd,
                [
                    "pr", "list", "-R", slug, "--state", "merged",
                    "--search", "fix OR bug OR crash OR revert OR broken",
                    "--limit", "20",
                    "--json", "number,title,mergedAt,additions,deletions,changedFiles,mergeCommit",
                ],
            )
            if rc_fx == 0 and fx_pr_out.strip():
                seen_fix_prs = {f.get("pr") for f in fixes if f.get("pr")}
                for pr in json.loads(fx_pr_out):
                    mdate = (pr.get("mergedAt") or "")[:10]
                    if since_date and mdate and mdate < since_date:
                        continue
                    if pr["number"] in seen_fix_prs:
                        continue
                    msha = (pr.get("mergeCommit") or {}).get("oid") or ""
                    fixes.append(
                        {
                            "sha": msha[:11],
                            "date": mdate,
                            "pr": pr["number"],
                            "subject": f"{pr.get('title', '')} (#{pr['number']})",
                        }
                    )

            rc_pr, pr_out, _ = _run_gh(
                gh_cwd,
                [
                    "pr", "list", "-R", slug, "--state", "merged", "--limit", str(args.limit_prs),
                    "--json", "number,title,mergedAt,additions,deletions,changedFiles,mergeCommit,baseRefOid,headRefOid",
                ],
            )
            if rc_pr == 0 and pr_out.strip():
                prs = json.loads(pr_out)
                for pr in prs:
                    t = pr.get("title", "")
                    mdate = (pr.get("mergedAt") or "")[:10]
                    if since_date and mdate and mdate < since_date:
                        continue
                    if re.search(r"^(revert|fix|hotfix)|release|chore\(release\)", t, re.IGNORECASE):
                        continue
                    loc = int(pr.get("additions", 0)) + int(pr.get("deletions", 0))
                    if loc < 10 or loc > 1200:
                        continue
                    msha = (pr.get("mergeCommit") or {}).get("oid")
                    if has_local_git and repo and (not msha or not _local_commit_exists(repo, msha)):
                        continue
                    clean_controls.append(
                        {
                            "pr": pr["number"],
                            "date": mdate,
                            "sha": msha[:11] if msha else None,
                            "files": pr.get("changedFiles", 0),
                            "loc": loc,
                            "title": t,
                        }
                    )
                    if len(clean_controls) >= 15:
                        break

    accepted_catches.sort(key=lambda x: x.get("date", ""), reverse=True)
    declined_comments.sort(key=lambda x: x.get("date", ""), reverse=True)
    unreplied_high.sort(key=lambda x: x.get("date", ""), reverse=True)

    display_name = repo.name if repo else (slug or raw_target)
    result = {
        "repo": str(repo) if repo else None,
        "github_repo": slug,
        "github_status": gh_status,
        "since_commit": since_commit,
        "since_date": since_date,
        "counts": {
            "reverts": len(reverts),
            "bug_fixes": len(fixes),
            "accepted_review_catches": len(accepted_catches),
            "declined_review_comments": len(declined_comments),
            "unreplied_high_severity": len(unreplied_high),
            "clean_control_candidates": len(clean_controls),
            "governance_changes": len(governance_changes),
        },
        "reverts": reverts[:15],
        "accepted_review_catches": accepted_catches[:20],
        "declined_review_comments": declined_comments[:20],
        "bug_fixes": fixes[:20],
        "unreplied_high_severity": unreplied_high[:15],
        "clean_control_candidates": clean_controls[:15],
        "governance_changes": governance_changes[:10],
    }

    if args.json:
        print(json.dumps(result, indent=2))
        return

    print(f"Mined {display_name} ({gh_status})")
    c = result["counts"]
    print(
        f"Leads: {c['reverts']} reverts · {c['accepted_review_catches']} accepted PR review catches · "
        f"{c['declined_review_comments']} declined/false-alarm comments · {c['bug_fixes']} bug-fix commits · "
        f"{c['clean_control_candidates']} clean control PRs"
    )
    if reverts:
        print("\nReverts (strongest escaped-bug signal):")
        for r in reverts[:6]:
            print(f"  - {r['date']} {r['sha']}  {r['subject']}")
    if accepted_catches:
        print("\nAccepted PR review catches (verified bugs caught in review):")
        for a in accepted_catches[:8]:
            loc_tag = " [local commit]" if a.get("pre_fix_in_local_git") else ""
            rep_note = f" -> {a['replier']}: {a['reply'][:70]}" if a.get("reply") else " (outdated after fixup push)"
            print(f"  - PR #{a['pr']} ({a['date']}) {a['path']}{loc_tag}: {a['summary'][:75]}{rep_note}")
    if declined_comments:
        print("\nDeclined / pushed-back review comments (hard-negative noise traps):")
        for d in declined_comments[:8]:
            print(f"  - PR #{d['pr']} ({d['date']}) {d['path']}: {d['summary'][:65]} -> {d['replier']}: {d['reply'][:70]}")
    if unreplied_high and len(accepted_catches) < 4:
        print("\nHigh/medium severity PR review comments (inspect for pre-fix commits):")
        for u in unreplied_high[:8]:
            print(f"  - PR #{u['pr']} ({u['date']}) {u['path']}: {u['summary'][:80]}")
    if fixes:
        print("\nRecent bug-fix / review-fix PRs & commits:")
        for fx in fixes[:8]:
            print(f"  - {fx['date']} {fx['sha']}  {fx['subject']}")
    if clean_controls:
        print("\nClean merged PR candidates (matched controls):")
        for cl in clean_controls[:6]:
            print(f"  - PR #{cl['pr']} ({cl['date']}, {cl['files']}f, {cl['loc']} LOC) {cl['title']}")
    if governance_changes:
        print("\nRecent rules/governance file edits:")
        for g in governance_changes[:5]:
            print(f"  - {g}")


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Deterministic codebase eval store, bundler & stats CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="Initialize a new eval suite directory")
    sp.add_argument("suite_dir")
    sp.add_argument("--name", required=True)
    sp.add_argument("--archetype", choices=ARCHETYPES, required=True)
    sp.add_argument("--sut-desc", required=True)
    sp.add_argument("--sut-instructions", default="")
    sp.add_argument("--subagent-type", default="generalPurpose")
    sp.add_argument("--target-artifact", default=None)
    sp.add_argument("--model", default="session-default")
    sp.add_argument("--reps", type=int, default=3)
    sp.add_argument("--holdout-ratio", type=float, default=0.33)
    sp.add_argument("--ordinal-order", default=None)
    sp.add_argument("--repo", default=None)
    sp.add_argument("--github", default=None, help="Cloud GitHub 'owner/repo' slug (works without local clone)")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("add-case", help="Validate, pre-bundle, and add cases from JSON file or stdin (-)")
    sp.add_argument("suite_dir")
    sp.add_argument("--file", required=True)
    sp.add_argument("--overwrite", action="store_true")
    sp.add_argument("--no-bundle", action="store_true")
    sp.set_defaults(func=cmd_add_case)

    sp = sub.add_parser("bundle", help="Pre-build lockfile-stripped context bundles for all git_diff cases")
    sp.add_argument("suite_dir")
    sp.add_argument("--rebuild", action="store_true")
    sp.set_defaults(func=cmd_bundle)

    sp = sub.add_parser("retire-case", help="Mark a case as retired without deleting history")
    sp.add_argument("suite_dir")
    sp.add_argument("case_id")
    sp.add_argument("--reason", required=True)
    sp.set_defaults(func=cmd_retire_case)

    sp = sub.add_parser("split", help="Deterministically lock ~1/3 stratified holdout split")
    sp.add_argument("suite_dir")
    sp.add_argument("--holdout-ratio", type=float, default=None)
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--reveal-ids", action="store_true")
    sp.set_defaults(func=cmd_split)

    sp = sub.add_parser("plan-run", help="Plan a blind run (supports --screen-from, --adaptive, --use-cache, --path-scope)")
    sp.add_argument("suite_dir")
    sp.add_argument("--run-id", default=None)
    sp.add_argument("--reps", type=int, default=None)
    sp.add_argument("--split", choices=("all", "dev"), default="all")
    sp.add_argument("--sample", type=int, default=None)
    sp.add_argument("--screen-from", default=None, help="Baseline run_id to build a cheap Stage-1 dev screen from")
    sp.add_argument("--guards", type=int, default=4, help="Caught dev positives to include in --screen-from")
    sp.add_argument("--controls", type=int, default=5, help="Dev controls to include in --screen-from")
    sp.add_argument("--adaptive", action="store_true", help="Enable unbiased 2-of-3 early stopping for reps>=3")
    sp.add_argument("--use-cache", action="store_true", help="Reuse identical prior trial outputs/grades when unchanged")
    sp.add_argument("--path-scope", default=None, help="Glob (e.g. 'apps/web/*') when editing a path-scoped rule")
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--model", default=None)
    sp.add_argument("--baseline", action="store_true")
    sp.add_argument("--note", default="")
    sp.add_argument("--force", action="store_true")
    sp.set_defaults(func=cmd_plan_run)

    sp = sub.add_parser("next-tiebreakers", help="Return only tiebreaker trials needed after initial adaptive reps")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.set_defaults(func=cmd_next_tiebreakers)

    sp = sub.add_parser("render-sut-input", help="Print sanitized SUT input (strips case_id/expected/notes/provenance)")
    sp.add_argument("suite_dir")
    sp.add_argument("case_id", nargs="?", default=None)
    sp.add_argument("--run", dest="run_id", default=None)
    sp.add_argument("--trial", default=None)
    sp.add_argument("--with-bundle", action="store_true", help="Inline pre-built lockfile-stripped diff + file context")
    sp.set_defaults(func=cmd_render_sut_input)

    sp = sub.add_parser("render-judge-input", help="Print isolated judge input combining expected + SUT output")
    sp.add_argument("suite_dir")
    sp.add_argument("case_id", nargs="?", default=None)
    sp.add_argument("output_path", nargs="?", default=None)
    sp.add_argument("--run", dest="run_id", default=None)
    sp.add_argument("--trial", default=None)
    sp.add_argument("--checks-path", default=None)
    sp.set_defaults(func=cmd_render_judge_input)

    sp = sub.add_parser("run-checks", help="Execute deterministic expected.checks in a worktree/workdir")
    sp.add_argument("suite_dir")
    sp.add_argument("workdir")
    sp.add_argument("--run", dest="run_id", default=None)
    sp.add_argument("--trial", default=None)
    sp.add_argument("--case", dest="case_id", default=None)
    sp.add_argument("--out", dest="out_path", default=None)
    sp.set_defaults(func=cmd_run_checks)

    sp = sub.add_parser("auto-grade", help="Deterministically grade classification, pure-check generation, & detection controls")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("--overwrite", action="store_true")
    sp.set_defaults(func=cmd_auto_grade)

    sp = sub.add_parser("summarize", help="Compute majority-vote scores, Wilson CIs, and blind holdout summary")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_summarize)

    sp = sub.add_parser("show", help="Inspect dev misses, dev extras, or a single dev case (blocks holdout)")
    sp.add_argument("suite_dir")
    sp.add_argument("run_id")
    sp.add_argument("--case", default=None)
    sp.add_argument("--include-outputs", action="store_true")
    sp.add_argument("--misses", action="store_true")
    sp.add_argument("--extras", action="store_true")
    sp.add_argument("--all-extras", action="store_true")
    sp.set_defaults(func=cmd_show)

    sp = sub.add_parser("label", help="Adjudicate an unexpected comment on a clean PR as real or noise")
    sp.add_argument("suite_dir")
    sp.add_argument("extra_id")
    sp.add_argument("label", choices=("real", "noise"))
    sp.add_argument("--note", default="")
    sp.set_defaults(func=cmd_label)

    sp = sub.add_parser("compare", help="Compare two runs with parity checks, variance, and disappeared findings")
    sp.add_argument("suite_dir")
    sp.add_argument("run_a")
    sp.add_argument("run_b")
    sp.set_defaults(func=cmd_compare)

    sp = sub.add_parser("audit", help="Audit suite for drift, missing commits, aging, saturation, and health")
    sp.add_argument("suite_dir")
    sp.add_argument("--repo", default=None)
    sp.add_argument("--freshness-days", type=int, default=180)
    sp.add_argument("--cutoff-date", default=None)
    sp.set_defaults(func=cmd_audit)

    sp = sub.add_parser("watermark", help="Show or update incremental sync watermark")
    sp.add_argument("suite_dir")
    sp.add_argument("--set-head", action="store_true")
    sp.add_argument("--repo", default=None)
    sp.add_argument("--pr", type=int, default=None)
    sp.add_argument("--note", default=None)
    sp.set_defaults(func=cmd_watermark)

    sp = sub.add_parser("mine", help="Mine git reverts/fixes and GitHub PR review threads (accepted catches vs declined noise)")
    sp.add_argument("target", help="Path to a git repo OR an existing .evals/<suite> directory (uses watermark)")
    sp.add_argument("--repo", default=None)
    sp.add_argument("--since", default=None, help="YYYY-MM-DD cutoff date")
    sp.add_argument("--ignore-watermark", action="store_true")
    sp.add_argument("--limit-git", type=int, default=40)
    sp.add_argument("--limit-prs", type=int, default=40)
    sp.add_argument("--limit-comments", type=int, default=200)
    sp.add_argument("--no-github", action="store_true", help="Mine local git history only")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_mine)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
