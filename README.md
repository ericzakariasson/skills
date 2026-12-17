# skills

A personal collection of agent skills, grouped into installable bundles under `skills/`. Each skill has a `SKILL.md` entry point and the reference files and scripts it loads on demand.

## Install

Install every skill in this repo:

```bash
npx skills add ericzakariasson/skills
```

Install a bundle:

```bash
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/delight-ui
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/codebase-eval
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/game-builder
```

Install a single skill:

```bash
npx skills add ericzakariasson/skills --skill create-codebase-eval
```

List the available skills without installing anything:

```bash
npx skills add ericzakariasson/skills --list
```

## Bundles & Skills

- **[Delight UI](skills/delight-ui/README.md)** (`skills/delight-ui/`) — `polish-edge-states`, `keyboard-first-ui`, `tactile-ui-polish`, `signature-ui-details`, `declutter-ui` (web + SwiftUI/AppKit; companion install notes and credits inside).
- **[Codebase Evals](skills/codebase-eval/README.md)** (`skills/codebase-eval/`) — `create-codebase-eval`, `maintain-codebase-eval` (turn any local or cloud GitHub repo's real PRs, review comments, reverts, and issues into a living eval suite with a 5-Second Scorecard).
- **[Game Builder](skills/game-builder/README.md)** (`skills/game-builder/`) — `game-builder`, `game-builder-blender-assets` (planner, builder, and fresh-critic loop targeting visual parity against locked reference screenshots).
- **`grok-bot-story`** (`skills/grok-bot-story/`) — lets any Grok Bot build its user a personal story Page from their own activity data, ending on a share card they can save or copy.

## License

MIT. See the `LICENSE` file.
