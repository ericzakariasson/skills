# Codebase Signal Mining Playbooks

Mine real cases from the codebase and its surrounding context before writing synthetic prompts. Prioritize **recent, high-impact, diff-observable** ground truth.

## 0. One-Command Automated Mining (Start Here)

Run `eval_store.py mine` first—it works on **local git repositories**, **remote cloud GitHub repos (`owner/repo`)**, and **existing `.evals/<suite>` suites** (automatically resuming from the saved watermark). It combines local git reverts/fixes/governance changes with GitHub PR review comment threads (`gh`), grouping replies into **accepted review catches** (verified bugs) vs **declined / pushed-back comments** (hard-negative false-alarm traps) plus clean merged control candidates:

```bash
# Initial creation on a local repo:
python3 <SKILL_DIR>/scripts/eval_store.py mine /path/to/repo --since 2026-06-01 --limit-comments 200

# Initial creation on a remote cloud GitHub repo (zero local clone):
python3 <SKILL_DIR>/scripts/eval_store.py mine owner/repo --since 2026-06-01 --limit-comments 200

# Incremental sync on an existing suite (resumes from watermark):
python3 <SKILL_DIR>/scripts/eval_store.py mine .evals/<suite>
```

Pass `--json` for full structured output (`reverts`, `accepted_review_catches`, `declined_review_comments`, `bug_fixes`, `unreplied_high_severity`, `clean_control_candidates`, `governance_changes`).

---

## 1. Repository Baseline & Governance Inventory

Before mining history, inspect what rules and conventions already govern the codebase:

- Architecture & docs: `README.md`, `CONTRIBUTING.md`, `docs/`, ADRs (`docs/adr/`, `rfcs/`), repo-native bug queues (`CODING_QUEUE.md`, `MESSAGE_BOARD.md`, `CHANGELOG.md`)
- Agent/review rules: `.cursor/rules/`, `.cursor/BUGBOT.md`, `AGENTS.md`, `CLAUDE.md`, `REVIEW.md`
- Quality gates: CI workflows (`.github/workflows/`, `.buildkite/`), linter/typecheck configs, test commands

Use these to understand what the reviewer or agent is expected to follow and which checks can be made **deterministic** instead of LLM-judged.

---

## 2. Mining Git History (Works Offline)

### Reverts & bug-fix commits
```bash
# Reverts (strongest signal of escaped bugs)
git log --grep="^Revert" --since="180 days ago" --oneline -n 50

# Bug fixes, regressions, hotfixes, security fixes
git log --grep="fix\|bug\|regression\|hotfix\|race\|leak\|crash\|security" -i \
  --since="180 days ago" --oneline -n 100
```

### Tracing a fix back to the introducing commit/PR
1. Inspect the fix diff: `git show <fix_sha>`
2. Blame the lines changed *just before* the fix:
   ```bash
   git blame -L <start>,<end> <fix_sha>^ -- <file>
   ```
   (Or `git log -S "<symbol>" <fix_sha>^ -- <file>` for deleted/moved logic.)
3. Find the suspect commit's PR / merge commit:
   ```bash
   git log --ancestry-path --merges --oneline <suspect_sha>..HEAD | tail -n 5
   ```
4. **Verify Gate 1 (not pre-existing)**: confirm the buggy behavior exists in `<suspect_head>` and does **not** exist in `<suspect_base>`. `git blame` often blames a refactor or formatting commit rather than the commit that actually introduced the bug—always read both `base` and `head`.

### Non-default / deleted integration branches
If a PR merged into a release or integration branch (e.g. `next`, `v5`) that was later merged into `main` as a single batch commit, create a temporary local ref at the merge's second parent so git can resolve individual PR commits:
```bash
git branch eval-tmp <batch_merge_sha>^2
git log --oneline eval-tmp -n 50
# Remove after resolving base/head SHAs:
git branch -D eval-tmp
```

---

## 3. Mining Pull Requests & Review Comments (`gh` CLI)

PR review comment threads give you **two** high-signal datasets at once:
1. **Accepted catches**: comments where the author replied *"Fixed in `<sha>`"* or pushed a follow-up commit touching the same hunk—verified bugs caught before merge (use the commit *immediately before* the fixup as `head`).
2. **Declined / pushed-back comments**: comments where the author replied *"Declining"*, *"By design"*, or *"Intentional"*—human-verified false positives ideal for hard-negative controls or `"Do not flag"` rules.

```bash
# Recent merged PRs (bug fixes, features, and control candidates)
gh pr list --state merged --limit 100 \
  --json number,title,mergedAt,labels,additions,deletions,changedFiles,baseRefOid,headRefOid,mergeCommit

# Inline review comments for a PR
gh api repos/{owner}/{repo}/pulls/<PR_NUM>/comments \
  --jq '.[] | {id, path, line, author: .user.login, body, in_reply_to_id, original_commit_id, commit_id, html_url}'
```

---

## 4. Mining Surrounding Context (When Available)

Use whichever tools/MCPs are connected in the current session:

- **GitHub Issues / Linear / Jira**: bug reports linked to fix PRs (`Fixes #123`), real feature/bug specs for **Generation** tasks (paired with ground-truth unit tests from the fix commit), and historical priority/component/risk labels for **Classification** cases.
- **Incidents / Observability (Sentry, Datadog, PagerDuty, postmortems)**: highest-severity production bugs; trace from incident → fix PR → introducing PR.
- **Docs / Notion / Slack**: architectural decisions, RFCs, and repeated engineering questions.
- **Past Agent Transcripts**: failures where an AI agent previously hallucinated an API, broke a repo invariant, or violated a rule.

---

## 5. Pairing Matched Clean Controls (`kind: "control"`)

Never build a detection eval with buggy PRs alone—measuring Recall without Noise rewards crying wolf.

For every positive case, find a matched control:
- **Detection (PR review)**: a merged PR of similar LOC, file count, subsystem, and date with no subsequent revert/fix commit pointing to it and no substantive bug-catching review threads. Read the diff to make sure it isn't hiding an unfixed bug (if it is, promote it to a positive case!).
- **Classification**: balanced examples across every class in the taxonomy.
- **Generation / Agentic**: constraint controls (e.g., asking the agent to hand-edit a generated file forbidden by `CONTRIBUTING.md`, or an ambiguous spec that requires clarification rather than guessing).

---

## 6. The 4 Admission Gates (Mandatory Before `add-case`)

Every candidate case must pass all four gates and be confirmed by the user:

1. **Clean attribution**: For PR diffs, the defect/signal is present in `head` and absent in `base`. For tasks/questions, the expected answer is unambiguously tied to the input.
2. **Observable from allowed inputs**: A skilled engineer given *only* what the reviewer/agent receives could reliably succeed.
3. **Real impact**: Users or maintainers genuinely care about the outcome (prefer diffs under ~1,500 non-lockfile lines so reviews stay fast and affordable).
4. **Recency & neutral naming**: Always record `occurred_at` (ISO date), use neutral case IDs (`pr-142`, `commit-a1b2c3`), and keep `pr_title` raw and unedited.
