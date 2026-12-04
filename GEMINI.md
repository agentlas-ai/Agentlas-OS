# Antigravity Adapter

This is a thin Antigravity adapter (Antigravity reads `GEMINI.md`) for the Agentlas Core Engine Meta-Agent Team.
`AGENTS.md` is the canonical source of truth.

## Public Release Boundary

For public GitHub work, stage only end-user install/runtime files and public
README/LICENSE/CHANGELOG material. Never stage internal docs, research,
benchmarks, tests or fixtures, logs/results, signing or credential material,
environment files, private paths/memory, or unrelated local work. Verify the
staged archive, not the dirty working tree.

Google Antigravity keeps its data under `~/.gemini/` and auto-loads this file
and `AGENTS.md`. Its `/agentlas-build`, `/agentlas-cloud`, and
`/agentlas-network` slash commands ship as Antigravity workflows under
`antigravity/workflows/`.

## Startup

1. Read `AGENTS.md`.
2. Read `.agents/agentlas-core-engine-meta-agent/agent.md`.
3. Read `.agentlas/mode-map.json`.
4. Use `runtime-support/skills/mode-classification/SKILL.md` to choose the mode.
5. If missing details would change files, adapters, or public/private boundary,
   use `runtime-support/skills/clarify-question-loop/SKILL.md`.
6. Route to one core team member:
   - `10-single-agent-builder`;
   - `20-multi-agent-team-builder`;
   - `30-agentlas-packager`;
   - `40-session-agent-builder`.
7. Use `runtime-support/skills/agentlas-auto-activation/SKILL.md` when local project
   continuity or `.agentlas` activation is part of the output.
8. Use `.agentlas/memory-map.json` for memory routing.
9. Use `.agentlas/global-commands.json` for generated command routing and final
   user handoff.

## Default Behavior

Create or package portable Markdown-first Agentlas agents and teams with
Codex, Claude Code, Antigravity, Cursor, and AGENTS.md adapters.

## Global Command

This package exposes `/agentlas-build`, `/agentlas-cloud`, and
`/agentlas-network` for Antigravity as workflows at
`antigravity/workflows/agentlas-*.md` (global install target
`~/.gemini/antigravity/global_workflows/`; project fallback
`.agents/workflows/`). Generated agents must receive their own
Antigravity workflow and a matching `.agentlas/global-commands.json` entry.
The Gemini CLI is no longer a supported host (its individual tier ended
2026-06-18; Antigravity is the successor).

The host exposes one Workforce MCP, local `hephaestus-network`. Network
federates registered Local, owner Cloud, and public Hub; an exact single-source
scope never widens. Core performs remote
upstream calls internally, so the host must not also expose a direct
`agentlas` MCP with duplicate `workforce.*` tools.
