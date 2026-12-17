# Codebase Eval Schemas

All eval suites live under `.evals/<suite-name>/` inside a repository (or a standalone folder for zero-clone cloud GitHub repos) so cases and results can be version-controlled and shared.

```text
.evals/<suite-name>/
├── config.json          # Suite metadata, target repo/github_repo, model/reps, sync watermark
├── labels.json          # Human adjudication of unexpected clean-PR comments (real vs noise)
├── bundles/             # Lockfile-stripped cached diffs & file snapshots (auto-built)
├── cases/
│   └── <case-id>.json   # One file per case (split: "dev" | "holdout")
└── runs/
    └── <run-id>/
        ├── run.json     # Immutable config, dataset_hash, and opaque trial_id map
        ├── outputs/     # <trial_id>.json written by reviewer/agent under test
        ├── checks/      # <trial_id>.json written by deterministic checks
        ├── grades/      # <trial_id>.json written by Judge or auto-grade
        └── summary.json # Computed by eval_store.py summarize
```

---

## 1. Case File (`cases/<case-id>.json`)

> **Naming rule**: Always use neutral case IDs (`pr-142`, `commit-a1b2c3`, `case-001`) and raw unedited `pr_title` strings. Never encode `pos`/`ctrl` or the bug description into `id` or `input.pr_title`.

Common envelope for all archetypes:

```json
{
  "id": "pr-104",
  "status": "active",
  "split": "dev",
  "kind": "positive",
  "source": "real",
  "occurred_at": "2026-10-14",
  "provenance": {
    "pr": 104,
    "fix_pr": 118,
    "issue": "ENG-419",
    "review_comment_urls": ["https://github.com/org/repo/pull/104#discussion_r123"],
    "sources": ["git_fix_trace", "pr_review_comment"]
  },
  "input": {
    "type": "git_diff",
    "ref": { "base": "<base-sha>", "head": "<head-sha>" },
    "files": ["src/server/session.ts"],
    "pr_title": "Add SSR session context helper",
    "prompt": "Optional task prompt visible to the reviewer or agent"
  },
  "expected": {},
  "notes": "Why this case passes all 4 admission gates."
}
```

### Supported `input.type` values

| `input.type` | When to use | Key fields |
|--------------|-------------|------------|
| `git_diff` | Reviewing, classifying, or analyzing a PR/commit in a local clone | `ref: { base, head }`, `files`, optional `pr_title` |
| `github_pr` | Reviewing or classifying a PR on a remote GitHub repo (zero local clone) | `pr`, optional `ref: { base, head }`, optional `pr_title` |
| `git_task` | Coding/refactoring/bug-fix task executed in an isolated worktree | `ref: { base }`, `prompt` (issue/spec), optional `files` |
| `repo_question` | Codebase Q&A, architecture explanation, root-cause investigation | `ref: { commit }`, `prompt`, optional `context_files` |
| `artifact` | Reviewing/classifying an issue, incident, config, or doc snippet | `prompt`, `payload` (inline text or JSON) |

### Archetype-specific `expected` payloads

#### A. Detection (`archetype: "detection"`)
```json
"expected": {
  "findings": [
    {
      "id": "shared-ssr-state",
      "min_severity": "important",
      "location_hint": "src/server/session.ts",
      "description": "Module-level session state is shared across concurrent SSR requests, leaking user data between requests."
    }
  ]
}
```
Clean control cases (`kind: "control"`) set `"findings": []`.

#### B. Classification (`archetype: "classification"`)
```json
"expected": {
  "label": "high",
  "criteria": {
    "touches_auth": "yes",
    "needs_migration": "no"
  }
}
```
Either `label`, `criteria`, or both may be provided. For ordinal labels (e.g. `low,medium,high`), pass `--ordinal-order low,medium,high` at `init`.

#### C. Generation / Agentic Task (`archetype: "generation"`)
```json
"expected": {
  "checks": [
    {
      "id": "unit-tests",
      "type": "command",
      "cmd": "npm test -- --run src/auth.test.ts",
      "expect_exit_code": 0,
      "timeout_sec": 120
    },
    {
      "id": "no-raw-sql",
      "type": "file_regex",
      "path": "src/db/users.ts",
      "pattern": "db\\.raw\\(",
      "expect_match": false
    }
  ],
  "rubric": [
    {
      "id": "tenant-scope",
      "criterion": "All new DB queries filter by organizationId using the repo's scopedQuery helper."
    }
  ]
}
```
Constraint control cases for Generation (e.g. "refuse to hand-edit a generated file") set `kind: "control"` with `checks` and/or `rubric` verifying safe non-action.

---

## 2. Trial Output File (`runs/<run-id>/outputs/<trial-id>.json`)

- **Detection**:
  ```json
  {
    "trial_id": "t01",
    "findings": [
      {
        "severity": "important",
        "location": "src/server/session.ts:42",
        "summary": "Short one-line title",
        "details": "Concrete explanation and evidence"
      }
    ]
  }
  ```
- **Classification**:
  ```json
  {
    "trial_id": "t01",
    "label": "high",
    "criteria": { "touches_auth": "yes", "needs_migration": "no" },
    "rationale": "Brief justification"
  }
  ```
- **Generation / Agentic**:
  ```json
  {
    "trial_id": "t01",
    "response": "Final answer or summary of changes",
    "diff": "Captured git diff (if code task)",
    "changed_files": ["src/db/users.ts"]
  }
  ```

---

## 3. Grade File (`runs/<run-id>/grades/<trial-id>.json`)

- **Detection** (written by Judge for positives; written automatically by `auto-grade` for clean controls & empty outputs):
  ```json
  {
    "trial_id": "t01",
    "archetype": "detection",
    "finding_matches": [
      {
        "finding_id": "shared-ssr-state",
        "matched": true,
        "severity": "important",
        "matched_output_index": 0,
        "reason": "Quoted finding identifying cross-request SSR state leakage."
      }
    ],
    "extras": [
      {
        "severity": "important",
        "location": "src/server/session.ts:18",
        "summary": "Unmatched claim from reviewer output"
      }
    ]
  }
  ```
- **Classification**: written automatically by `eval_store.py auto-grade`.
- **Generation** (written by Judge when `rubric` is non-empty, or automatically by `auto-grade` when pure deterministic `checks` only):
  ```json
  {
    "trial_id": "t01",
    "archetype": "generation",
    "checks_passed": true,
    "rubric_results": [
      {
        "id": "tenant-scope",
        "passed": true,
        "evidence": "Diff uses scopedQuery(ctx.orgId, ...)",
        "reason": "Meets criterion."
      }
    ],
    "passed": true
  }
  ```
