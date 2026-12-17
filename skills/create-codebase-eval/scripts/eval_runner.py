#!/usr/bin/env python3
"""Quiet, parallel headless runner for `create-codebase-eval` and `maintain-codebase-eval`.

Zero third-party dependencies (Python 3.9+ stdlib only).
Eliminates chat subagent clutter on 20-40+ case sweeps while cutting cost & latency 5x-10x:
  - Lockfile-stripped pre-bundled single-shot reviews (no repeated git tool loops)
  - Prompt-cache-ordered payloads (static rules prefix cached across all trials & reps)
  - Deterministic auto-grading on all clean controls ($0) + cheap fast-model Judge
  - Content-addressed trial caching & judge verdict memoization
  - Unbiased adaptive 2-of-3 early stopping (--adaptive)
  - Stage-1 fail-fast dev screens (--screen-from <baseline_run_id>)
  - Upfront --dry-run cost preview and --max-cost USD budget cap

Supported backends (--backend):
  - anthropic (ANTHROPIC_API_KEY) — native ephemeral prompt caching
  - openai    (OPENAI_API_KEY, optional --base-url for any OpenAI-compatible router)
  - xai       (XAI_API_KEY, https://api.x.ai/v1/chat/completions)
  - cmd       (--cmd "<shell command>", reads prompt on stdin, outputs JSON on stdout)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import eval_store as store  # noqa: E402


# Approximate USD per 1M tokens (input, output, cached_input_read) for budgeting only.
PRICE_TABLE: Dict[str, Tuple[float, float, float]] = {
    "claude-opus": (15.0, 75.0, 1.5),
    "claude-sonnet": (3.0, 15.0, 0.3),
    "claude-haiku": (0.8, 4.0, 0.08),
    "gpt-5": (2.5, 10.0, 0.25),
    "gpt-4.1-mini": (0.4, 1.6, 0.04),
    "gpt-4.1": (2.0, 8.0, 0.2),
    "grok-4": (3.0, 15.0, 0.75),
    "grok-3-mini": (0.3, 0.5, 0.075),
}

DEFAULT_MODELS: Dict[str, Tuple[str, str]] = {
    "anthropic": ("claude-sonnet-4-5", "claude-haiku-4-5"),
    "openai": ("gpt-4.1", "gpt-4.1-mini"),
    "xai": ("grok-4", "grok-3-mini"),
    "cmd": ("cli-cmd", "cli-cmd"),
}


def estimate_cost_usd(model: str, in_tok: int, out_tok: int, cached_in_tok: int = 0) -> float:
    low = model.lower()
    in_p, out_p, cache_p = (3.0, 15.0, 0.3)
    for prefix, prices in PRICE_TABLE.items():
        if prefix in low:
            in_p, out_p, cache_p = prices
            break
    uncached = max(0, in_tok - cached_in_tok)
    return (uncached * in_p + cached_in_tok * cache_p + out_tok * out_p) / 1_000_000.0


def extract_json_object(text: str) -> Dict[str, Any]:
    s = text.strip()
    # Strip markdown code fences if present
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", s)
    if fence:
        s = fence.group(1)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    start, end = s.find("{"), s.rfind("}")
    if start != -1 and end > start:
        obj = json.loads(s[start : end + 1])
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"Model response did not contain a valid JSON object: {s[:200]!r}")


def detect_backend(requested: str, cmd_str: Optional[str]) -> str:
    if requested != "auto":
        return requested
    if cmd_str:
        return "cmd"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "anthropic"
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("XAI_API_KEY"):
        return "xai"
    raise SystemExit(
        "No API key or --cmd detected (checked ANTHROPIC_API_KEY, OPENAI_API_KEY, XAI_API_KEY).\n"
        "Either export an API key, pass --backend cmd --cmd '<cli>', or run small batches with Cursor subagents."
    )


def call_llm(
    backend: str,
    model: str,
    static_system: str,
    user_payload: str,
    base_url: Optional[str] = None,
    cmd_str: Optional[str] = None,
    timeout_sec: int = 120,
) -> Tuple[str, int, int, int]:
    """Call LLM and return (text, input_tokens, output_tokens, cached_input_tokens)."""
    if backend == "cmd":
        if not cmd_str:
            raise ValueError("--cmd is required when --backend cmd")
        combined = f"{static_system}\n\n---\n\n{user_payload}\n"
        proc = subprocess.run(
            cmd_str,
            input=combined,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"CLI command failed (exit {proc.returncode}): {proc.stderr[:300]}")
        est_in = len(combined) // 4
        est_out = len(proc.stdout) // 4
        return proc.stdout, est_in, est_out, 0

    if backend == "anthropic":
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not set")
        url = (base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        body = {
            "model": model,
            "max_tokens": 4096,
            "temperature": 0.2,
            # Ephemeral prompt cache on static instructions + AGENTS.md + REVIEW.md
            "system": [
                {
                    "type": "text",
                    "text": static_system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": user_payload,
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                }
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "content-type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = "".join(blk.get("text", "") for blk in data.get("content", []) if blk.get("type") == "text")
        usage = data.get("usage") or {}
        in_tok = int(usage.get("input_tokens", 0)) + int(usage.get("cache_creation_input_tokens", 0)) + int(usage.get("cache_read_input_tokens", 0))
        cached = int(usage.get("cache_read_input_tokens", 0))
        out_tok = int(usage.get("output_tokens", 0))
        return text, in_tok, out_tok, cached

    # OpenAI or xAI chat completions
    if backend == "xai":
        api_key = os.environ.get("XAI_API_KEY")
        if not api_key:
            raise RuntimeError("XAI_API_KEY is not set")
        url = (base_url or "https://api.x.ai/v1").rstrip("/") + "/chat/completions"
    else:
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        url = (base_url or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"

    body = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": static_system},
            {"role": "user", "content": user_payload},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    text = data["choices"][0]["message"]["content"]
    usage = data.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens", 0))
    out_tok = int(usage.get("completion_tokens", 0))
    cached = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
    return text, in_tok, out_tok, cached


# ---------------------------------------------------------------------------
# Prompt builders (prompt-cache ordered: static prefix first, per-case second)
# ---------------------------------------------------------------------------


def build_static_sut_system(cfg: Dict[str, Any]) -> str:
    repo = Path(cfg.get("repo_root", ".")).resolve()
    parts = [
        "You are executing an isolated, blind codebase evaluation trial.",
        "Return ONLY a single valid JSON object matching the requested output schema (no prose outside JSON).",
    ]
    instr = cfg["sut"].get("instructions")
    if instr:
        parts.append("## Task Instructions\n" + instr)

    agents_md = repo / "AGENTS.md"
    if agents_md.is_file():
        parts.append("## Repository Context (AGENTS.md)\n" + agents_md.read_text(encoding="utf-8", errors="replace")[:16000])

    target_art = cfg["sut"].get("target_artifact")
    if target_art:
        art_path = Path(target_art)
        if not art_path.is_absolute():
            art_path = repo / art_path
        if art_path.is_file():
            parts.append(f"## Active Rules ({target_art})\n" + art_path.read_text(encoding="utf-8", errors="replace")[:16000])

    arch = cfg["archetype"]
    if arch == "detection":
        parts.append(
            "## Required JSON Output Schema\n"
            '{"findings": [{"severity": "important" | "nit", "location": "path/to/file:line", '
            '"summary": "concise one-line title", "details": "concrete bug mechanism and evidence"}]}'
        )
    elif arch == "classification":
        parts.append(
            "## Required JSON Output Schema\n"
            '{"label": "<predicted_label>", "criteria": {"<key>": "<value>"}, "rationale": "brief justification"}'
        )
    else:
        parts.append(
            "## Required JSON Output Schema\n"
            '{"response": "final answer or patch explanation", "diff": "", "changed_files": []}'
        )
    return "\n\n".join(parts)


def build_case_user_payload(suite_dir: Path, cfg: Dict[str, Any], case: Dict[str, Any], trial_id: str) -> str:
    inp = case["input"]
    sections = [f"Trial ID: {trial_id}"]
    if inp.get("pr_title"):
        sections.append(f"PR Title: {inp['pr_title']}")
    if inp.get("prompt"):
        sections.append(f"Prompt:\n{inp['prompt']}")

    if inp.get("type") == "git_diff":
        bundle = store.get_or_build_bundle(suite_dir, cfg, case)
        if bundle:
            sections.append("## Diff (lockfiles/generated files stripped)\n```diff\n" + bundle["diff"] + "\n```")
            if bundle.get("file_snapshots"):
                snaps = []
                for fpath, content in bundle["file_snapshots"].items():
                    snaps.append(f"### {fpath} (at head)\n```\n{content}\n```")
                sections.append("## Surrounding File Context at Head\n" + "\n\n".join(snaps))
    elif inp.get("type") == "artifact":
        payload = inp.get("payload")
        sections.append("## Artifact\n" + (payload if isinstance(payload, str) else json.dumps(payload, indent=2)))
    else:
        sections.append("## Input\n" + json.dumps(inp, indent=2))
    return "\n\n".join(sections)


JUDGE_SYSTEM_DETECTION = (
    "You are an impartial code-review evaluation judge. Return ONLY valid JSON.\n"
    "For EACH item in `expected.findings`, set `matched: true` ONLY if an item in `sut_output.findings` "
    "genuinely identifies the SAME root-cause defect/mechanism and relevant file/symbol (not vague keyword overlap). "
    "Record the SUT finding's exact `severity`, 0-based `matched_output_index` (or null), and a short quoted `reason`. "
    "Put every unmatched SUT finding into `extras` as {\"severity\", \"location\", \"summary\"}.\n"
    "Output schema:\n"
    '{"archetype":"detection","finding_matches":[{"finding_id":"...","matched":true,"severity":"important",'
    '"matched_output_index":0,"reason":"..."}],"extras":[{"severity":"nit","location":"...","summary":"..."}]}'
)

JUDGE_SYSTEM_GENERATION = (
    "You are an impartial rubric evaluation judge. Return ONLY valid JSON.\n"
    "Evaluate EACH binary criterion in `expected.rubric` strictly against `sut_output` (and `deterministic_checks` if present). "
    "Require concrete quoted evidence; mark `passed: false` if missing or ambiguous. "
    "Set top-level `passed: true` ONLY if `checks_passed` is true (default true when no checks) AND every rubric item passes.\n"
    "Output schema:\n"
    '{"archetype":"generation","checks_passed":true,"rubric_results":[{"id":"...","passed":true,'
    '"evidence":"...","reason":"..."}],"passed":true}'
)


# ---------------------------------------------------------------------------
# Judge memoization cache
# ---------------------------------------------------------------------------


class JudgeCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.data: Dict[str, Any] = store.read_json(path) if path.is_file() else {}

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        with self.lock:
            return self.data.get(key)

    def put(self, key: str, value: Dict[str, Any]) -> None:
        with self.lock:
            self.data[key] = value
            store.write_json(self.path, self.data)


# ---------------------------------------------------------------------------
# Progress tracker + main runner
# ---------------------------------------------------------------------------


class BudgetTracker:
    def __init__(self, max_cost: float) -> None:
        self.max_cost = max_cost
        self.lock = threading.Lock()
        self.spend_usd = 0.0
        self.in_tokens = 0
        self.out_tokens = 0
        self.cached_tokens = 0
        self.completed = 0
        self.errors = 0
        self.judge_cache_hits = 0
        self.start = time.time()

    def record(self, cost: float, in_t: int, out_t: int, cached_t: int) -> None:
        with self.lock:
            self.spend_usd += cost
            self.in_tokens += in_t
            self.out_tokens += out_t
            self.cached_tokens += cached_t

    def over_budget(self) -> bool:
        with self.lock:
            return self.max_cost > 0 and self.spend_usd >= self.max_cost

    def progress(self, phase: str, done: int, total: int) -> None:
        with self.lock:
            elapsed = int(time.time() - self.start)
            msg = f"\r[{done}/{total}] {phase} · ${self.spend_usd:.2f} est · {elapsed}s elapsed"
            sys.stderr.write(msg.ljust(68))
            sys.stderr.flush()


def run_trial_batch(
    suite_dir: Path,
    cfg: Dict[str, Any],
    run_id: str,
    tasks: List[Dict[str, Any]],
    backend: str,
    model: str,
    static_system: str,
    base_url: Optional[str],
    cmd_str: Optional[str],
    workers: int,
    tracker: BudgetTracker,
    phase_label: str,
) -> int:
    if not tasks:
        return 0
    run_meta = store.read_json(suite_dir / "runs" / run_id / "run.json")
    trials_map = run_meta["trials"]
    done = 0
    errors = 0

    def work(task: Dict[str, Any]) -> Tuple[str, Optional[str]]:
        if tracker.over_budget():
            return task["trial_id"], "budget_exceeded"
        tid = task["trial_id"]
        tr = trials_map[tid]
        case = store.load_case_by_id(suite_dir, tr["case_id"])
        user_payload = build_case_user_payload(suite_dir, cfg, case, tid)
        last_err = None
        for attempt in range(2):
            try:
                text, in_t, out_t, cached_t = call_llm(
                    backend, model, static_system, user_payload, base_url=base_url, cmd_str=cmd_str
                )
                obj = extract_json_object(text)
                obj["trial_id"] = tid
                store.write_json(Path(task["output_path"]), obj)
                tracker.record(estimate_cost_usd(model, in_t, out_t, cached_t), in_t, out_t, cached_t)
                return tid, None
            except (urllib.error.URLError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                last_err = str(exc)
                time.sleep(1.5 * (attempt + 1))
        return tid, last_err

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(work, t) for t in tasks]
        for fut in concurrent.futures.as_completed(futs):
            _, err = fut.result()
            done += 1
            if err:
                errors += 1
                tracker.errors += 1
            tracker.progress(phase_label, done, len(tasks))
    sys.stderr.write("\n")
    return errors


def judge_remaining_trials(
    suite_dir: Path,
    cfg: Dict[str, Any],
    run_id: str,
    backend: str,
    judge_model: str,
    base_url: Optional[str],
    cmd_str: Optional[str],
    workers: int,
    tracker: BudgetTracker,
    jcache: JudgeCache,
) -> int:
    # Step 1: deterministic auto-grade (controls, empty outputs, classification, pure checks)
    store.cmd_auto_grade(argparse.Namespace(suite_dir=str(suite_dir), run_id=run_id, overwrite=False))

    run_dir = suite_dir / "runs" / run_id
    meta = store.read_json(run_dir / "run.json")
    need = []
    for tr in store._iter_run_trials(run_dir, meta):
        if tr["output_path"].is_file() and not tr["grade_path"].is_file():
            need.append(tr)
    if not need:
        return 0

    j_sys = JUDGE_SYSTEM_DETECTION if cfg["archetype"] == "detection" else JUDGE_SYSTEM_GENERATION
    done = 0
    errors = 0

    def work(tr: Dict[str, Any]) -> Optional[str]:
        if tracker.over_budget():
            return "budget_exceeded"
        case = store.load_case_by_id(suite_dir, tr["case_id"])
        sut_out = store.read_json(tr["output_path"])
        chk_data = store.read_json(tr["checks_path"]) if (tr["checks_path"] and tr["checks_path"].is_file()) else None
        sut_out_canonical = {k: v for k, v in sut_out.items() if k not in ("trial_id", "rep")}
        payload = {
            "archetype": cfg["archetype"],
            "kind": case["kind"],
            "expected": case["expected"],
            "sut_output": sut_out_canonical,
            "deterministic_checks": chk_data,
        }
        cache_key = store.sha256_str(judge_model + "|" + json.dumps(payload, sort_keys=True, separators=(",", ":")))[:24]
        cached_grade = jcache.get(cache_key)
        if cached_grade is not None:
            grade = dict(cached_grade)
            grade["trial_id"] = tr["trial_id"]
            grade["rep"] = tr["rep"]
            store.write_json(tr["grade_path"], grade)
            with tracker.lock:
                tracker.judge_cache_hits += 1
            return None

        user_text = json.dumps(payload, indent=2)
        last_err = None
        for attempt in range(2):
            try:
                text, in_t, out_t, cached_t = call_llm(
                    backend, judge_model, j_sys, user_text, base_url=base_url, cmd_str=cmd_str
                )
                grade = extract_json_object(text)
                grade["trial_id"] = tr["trial_id"]
                grade["rep"] = tr["rep"]
                grade.setdefault("archetype", cfg["archetype"])
                store.write_json(tr["grade_path"], grade)
                jcache.put(cache_key, grade)
                tracker.record(estimate_cost_usd(judge_model, in_t, out_t, cached_t), in_t, out_t, cached_t)
                return None
            except (urllib.error.URLError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                last_err = str(exc)
                time.sleep(1.5 * (attempt + 1))
        return last_err

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(work, tr) for tr in need]
        for fut in concurrent.futures.as_completed(futs):
            err = fut.result()
            done += 1
            if err:
                errors += 1
                tracker.errors += 1
            tracker.progress("grading positives", done, len(need))
    sys.stderr.write("\n")
    return errors


def main() -> None:
    p = argparse.ArgumentParser(description="Quiet headless runner for codebase eval suites")
    p.add_argument("suite_dir")
    p.add_argument("--run-id", default=None)
    p.add_argument("--backend", choices=("auto", "anthropic", "openai", "xai", "cmd"), default="auto")
    p.add_argument("--model", default=None)
    p.add_argument("--judge-model", default=None)
    p.add_argument("--base-url", default=None)
    p.add_argument("--cmd", dest="cmd_str", default=None, help="CLI command for --backend cmd")
    p.add_argument("--reps", type=int, default=None)
    p.add_argument("--split", choices=("all", "dev"), default="all")
    p.add_argument("--sample", type=int, default=None)
    p.add_argument("--screen-from", default=None, help="Stage-1 fail-fast dev screen from a baseline run_id")
    p.add_argument("--guards", type=int, default=4)
    p.add_argument("--controls", type=int, default=5)
    p.add_argument("--adaptive", action="store_true", help="Unbiased 2-of-3 early stopping for reps>=3")
    p.add_argument("--use-cache", action="store_true", help="Reuse identical prior trial outputs/grades")
    p.add_argument("--path-scope", default=None)
    p.add_argument("--baseline", action="store_true")
    p.add_argument("--compare", default=None, help="Baseline run_id to compare against after finishing")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--max-cost", type=float, default=25.0, help="Hard USD budget cap (0 = unlimited)")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--note", default="")
    p.add_argument("--dry-run", action="store_true", help="Estimate trials, tokens, and USD cost without calling any API")
    p.add_argument("--force", action="store_true")
    args = p.parse_args()

    suite_dir = Path(args.suite_dir).resolve()
    cfg = store.load_config(suite_dir)

    if args.dry_run:
        # Estimate tokens & cost without mutating runs/ or calling APIs
        cases = store.load_cases(suite_dir)
        if args.screen_from:
            bdir = suite_dir / "runs" / args.screen_from
            spath = bdir / "summary.json"
            base_sum = store.read_json(spath) if spath.is_file() else store.compute_summary(suite_dir, args.screen_from)
            dev_cases = {c["id"]: c for c in cases if c.get("split", "dev") == "dev"}
            missed_ids = sorted({m["case_id"] for m in base_sum["dev"]["misses"] if m["case_id"] in dev_cases})
            caught_pos = sorted(cid for cid, c in dev_cases.items() if c["kind"] == "positive" and cid not in missed_ids)
            ctrl_ids = sorted(cid for cid, c in dev_cases.items() if c["kind"] == "control")
            selected = [dev_cases[cid] for cid in sorted(set(missed_ids + caught_pos[: args.guards] + ctrl_ids[: args.controls]))]
        else:
            selected = [c for c in cases if args.split == "all" or c.get("split", "dev") == args.split]
            if args.sample and args.sample < len(selected):
                selected = selected[: args.sample]
        reps = args.reps if args.reps is not None else (1 if args.screen_from else int(cfg["eval_settings"].get("reps", 3)))
        effective_reps = (reps * 0.75) if (args.adaptive and reps >= 3) else reps
        static_sys = build_static_sut_system(cfg)
        sys_tok = len(static_sys) // 4
        avg_case_tok = 0
        for c in selected:
            b = store.get_or_build_bundle(suite_dir, cfg, c)
            avg_case_tok += (len(json.dumps(b)) // 4) if b else 1200
        avg_case_tok = (avg_case_tok // len(selected)) if selected else 2000
        model = args.model or cfg["eval_settings"].get("model", "claude-sonnet-4-5")
        judge_model = args.judge_model or "claude-haiku-4-5"
        n_trials = int(round(len(selected) * effective_reps))
        n_pos_trials = int(round(sum(1 for c in selected if c["kind"] == "positive") * effective_reps))
        sut_cost = n_trials * estimate_cost_usd(model, sys_tok + avg_case_tok, 700, cached_in_tok=sys_tok)
        judge_cost = n_pos_trials * estimate_cost_usd(judge_model, 1800, 350, cached_in_tok=0)
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "suite": cfg["name"],
                    "screen_from": args.screen_from,
                    "cases": len(selected),
                    "reps": reps,
                    "adaptive": bool(args.adaptive and reps >= 3),
                    "estimated_sut_trials": n_trials,
                    "estimated_judge_calls": n_pos_trials,
                    "avg_input_tokens_per_trial": sys_tok + avg_case_tok,
                    "model": model,
                    "judge_model": judge_model,
                    "estimated_cost_usd": round(sut_cost + judge_cost, 3),
                    "max_cost_usd": args.max_cost,
                },
                indent=2,
            )
        )
        return

    backend = detect_backend(args.backend, args.cmd_str)
    def_model, def_judge = DEFAULT_MODELS[backend]
    model = args.model or (cfg["eval_settings"].get("model") if cfg["eval_settings"].get("model") != "session-default" else def_model)
    judge_model = args.judge_model or def_judge

    run_id = args.run_id or store.default_run_id()
    # Plan run via eval_store
    plan_ns = argparse.Namespace(
        suite_dir=str(suite_dir),
        run_id=run_id,
        reps=args.reps,
        split=args.split,
        sample=args.sample,
        screen_from=args.screen_from,
        guards=args.guards,
        controls=args.controls,
        adaptive=args.adaptive,
        use_cache=args.use_cache,
        path_scope=args.path_scope,
        seed=args.seed,
        model=model,
        baseline=args.baseline,
        note=args.note,
        force=args.force,
    )
    # Capture plan-run stdout JSON cleanly
    import io
    buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = buf
    try:
        store.cmd_plan_run(plan_ns)
    finally:
        sys.stdout = old_stdout
    plan = json.loads(buf.getvalue())

    static_system = build_static_sut_system(cfg)
    tracker = BudgetTracker(args.max_cost)
    jcache = JudgeCache(suite_dir / "cache" / "judge_cache.json")

    sys.stderr.write(
        f"Running {run_id}: {plan['total_cases']} cases, {plan['initial_trials_to_run']} initial trials "
        f"(cached={plan['cached_hits']}, deferred_tiebreakers={plan['deferred_tiebreakers']}) "
        f"via {backend} ({model} / judge={judge_model})\n"
    )

    # Wave 1: initial SUT trials
    run_trial_batch(
        suite_dir, cfg, run_id, plan["tasks"], backend, model, static_system,
        args.base_url, args.cmd_str, args.workers, tracker, "blind reviews"
    )
    # Grade initial trials
    judge_remaining_trials(
        suite_dir, cfg, run_id, backend, judge_model,
        args.base_url, args.cmd_str, args.workers, tracker, jcache
    )

    # Wave 2: adaptive 2-of-3 tiebreakers (only on cases where reps 1 & 2 disagreed)
    if plan.get("adaptive") and not tracker.over_budget():
        buf2 = io.StringIO()
        sys.stdout = buf2
        try:
            store.cmd_next_tiebreakers(argparse.Namespace(suite_dir=str(suite_dir), run_id=run_id))
        finally:
            sys.stdout = old_stdout
        tb = json.loads(buf2.getvalue())
        sys.stderr.write(
            f"Adaptive 2-of-3: skipped {tb['skipped_early_stop']} unanimous trials, "
            f"running {tb['tiebreakers_needed']} tiebreakers\n"
        )
        if tb["tasks"]:
            run_trial_batch(
                suite_dir, cfg, run_id, tb["tasks"], backend, model, static_system,
                args.base_url, args.cmd_str, args.workers, tracker, "tiebreakers"
            )
            judge_remaining_trials(
                suite_dir, cfg, run_id, backend, judge_model,
                args.base_url, args.cmd_str, args.workers, tracker, jcache
            )

    # Final summary + optional comparison
    store.cmd_summarize(argparse.Namespace(suite_dir=str(suite_dir), run_id=run_id, json=False))
    elapsed = time.time() - tracker.start
    print(
        f"Cost        ~${tracker.spend_usd:.3f} est ({tracker.in_tokens:,} in / {tracker.cached_tokens:,} cached / "
        f"{tracker.out_tokens:,} out; judge_cache_hits={tracker.judge_cache_hits}; errors={tracker.errors}; {elapsed:.1f}s)"
    )
    if args.compare:
        print("\n=== COMPARISON ===")
        store.cmd_compare(argparse.Namespace(suite_dir=str(suite_dir), run_a=args.compare, run_b=run_id))


if __name__ == "__main__":
    main()
