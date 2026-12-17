# Game Builder Skills

Build playable homage games (original takes on well-known games, with original names and art) whose in-game captures hold up side by side against locked real reference screenshots.

## Install

Install both skills:

```bash
npx skills add https://github.com/ericzakariasson/skills/tree/main/skills/game-builder
```

Or install individually:

```bash
npx skills add ericzakariasson/skills --skill game-builder
npx skills add ericzakariasson/skills --skill game-builder-blender-assets
```

## Skills

- `game-builder`: orchestrates separate planner, builder, and critic subagents through a brief with locked reference shots, a playable loop, a staged art pipeline, and live captures, running fresh-critic rounds against a per-game Visual Bar until WIN.
- `game-builder-blender-assets`: companion for 3D games that authors camera-critical meshes (hero characters, weapon viewmodels, hero vehicles, set pieces) in Blender and exports GLB, one asset per specialist subagent with an orchestrator-owned turnaround gate.
