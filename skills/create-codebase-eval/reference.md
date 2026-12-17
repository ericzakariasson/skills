# Create Codebase Eval Reference

## 1. Case JSON Format (`cases/<id>.json`)

> Use **neutral IDs** (`pr-142`, `commit-a1b2c3`, `issue-29`) and raw unedited `pr_title` strings so nothing hints at positive/control status or the bug.

```json
{
  "id": "pr-142",
  "kind": "positive",
  "occurred_at": "2026-10-14",
  "provenance": { "pr": 142, "fix_pr": 158, "sources": ["git_fix_trace"] },
  "input": {
    "type": "git_diff",
    "ref": { "base": "<base-sha>", "head": "<head-sha>" },
    "files": ["src/server/session.ts"],
    "pr_title": "Add SSR session context helper"
  },
  "expected": {
    "findings": [
      {
        "id": "shared-ssr-state",
        "min_severity": "important",
        "location_hint": "src/server/session.ts",
        "description": "Module-level session state is shared across concurrent SSR requests."
      }
    ]
  }
}
```

### Input Types
- `git_diff` — local repo diff (`ref: { base, head }`, optional `files`, `pr_title`); lockfiles stripped automatically.
- `github_pr` — remote GitHub PR with zero local clone (`pr`, optional `ref: { base, head }`, `pr_title`).
- `git_task` — coding/bug-fix task inside a detached worktree (`ref: { base }`, `prompt`, optional `files`).
- `artifact` — inline text/JSON snippet (`prompt`, `payload`).

### Expected Payloads by Archetype
- **Detection**: `{"findings": [{"id", "min_severity": "important"|"any", "location_hint", "description"}]}` (clean controls use `{"findings": []}`).
- **Classification**: `{"label": "high"}` and/or `{"criteria": {"touches_auth": "yes"}}` (100% auto-graded).
- **Generation**:
  ```json
  {
    "checks": [
      { "id": "unit-tests", "type": "command", "cmd": "npm test -- --run test/auth.test.ts", "expect_exit_code": 0 },
      { "id": "no-raw-sql", "type": "file_regex", "path": "src/db.ts", "pattern": "db\\.raw\\(", "expect_match": false }
    ],
    "rubric": [
      { "id": "uses-helper", "criterion": "Uses the repository's scopedQuery helper for all DB lookups." }
    ]
  }
  ```

---

## 2. The 4 Admission Gates

Verify every case before saving with `eval.py add`:
1. **Clean attribution**: bug exists in `head` and NOT in `base` (never trust `git blame` without reading both).
2. **Observable from inputs**: an engineer seeing only what the reviewer/agent sees could succeed.
3. **Real impact**: users or maintainers care; avoid massive >1,500-line refactors that inflate cost and blur signal.
4. **Recency & neutral naming**: record `occurred_at`; keep `id` and `pr_title` spoiler-free.

---

## 3. Isolated Subagent Templates

Because `eval.py prep` writes self-contained `blind/tXX.md` files (with lockfiles stripped and rules inlined), subagents don't need to find `<SKILL_DIR>` or invoke Python:

### Reviewer / Classifier Subagent (`detection` or `classification`)
```text
Blind evaluation trial `<tid>`.
Do NOT inspect `.evals/<suite>/cases/` or git commits newer than the diff's `<head>`.
1. Read `<blind_path>` completely.
2. Perform the review/classification strictly according to its instructions and active rules.
3. Write valid JSON to `<output_path>` matching the format at the bottom of `<blind_path>`.
4. Reply ONLY: DONE <tid>
```

### Coding Agent Subagent (`generation` with `git_task`)
Pre-create detached worktrees sequentially before launching parallel waves (`git worktree add --detach /tmp/eval-wt-<run>-<tid> <base>` and symlink `node_modules`/venv if present).
```text
Blind coding trial `<tid>` inside isolated worktree `/tmp/eval-wt-<run>-<tid>`.
Perform ALL edits and commands strictly inside that worktree; do NOT inspect commits newer than its `HEAD`.
1. Read `<blind_path>` and the repo's `CONTRIBUTING.md` / rules inside the worktree.
2. Implement the requested change and run tests/typecheck/lint inside the worktree.
3. Write JSON (`{"trial_id":"<tid>","response":"...","diff":"<git diff>","changed_files":[...]}`) to `<output_path>`.
4. Do NOT remove the worktree (hidden checks run next). Reply ONLY: DONE <tid>
```
After subagents finish, run `python3 <SKILL_DIR>/scripts/eval.py check .evals/<suite> <run_id> <tid> /tmp/eval-wt-<run>-<tid>` for each trial, then `git worktree remove --force /tmp/eval-wt-<run>-<tid>`.

### Batched Judge Subagent (only when `eval.py score` emits `judge/batch_*.md`)
```text
Impartial evaluation judge.
1. Read `<judge_batch_path>` completely.
2. Grade each trial independently following the strict root-cause / rubric rules in the file,
   writing one valid JSON file to each trial's `grade_path`.
3. Do NOT reveal individual trial contents or verdicts in chat. Reply ONLY: GRADED BATCH
```
