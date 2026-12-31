# Dead as Disco character pipeline: agent guidance

This repository holds `dadmod`, a config-driven pipeline that turns a humanoid avatar (FBX, BLEND, GLB/GLTF, VRM or a
Resonite package) into a Dead as Disco character mod, and the agent skills that drive it.

This file is the single instruction source for Claude Code and OpenAI Codex. Do not add a `CLAUDE.md`: Claude Code reads
`AGENTS.md` only while no `CLAUDE.md` exists. Skills live in `.agents/skills/<name>/SKILL.md`; edit them only there.
Codex reads that folder. Claude Code reads skills through `.claude/skills`, a directory link that is not committed;
create it once per clone: `cmd /c "mkdir .claude & mklink /J .claude\skills .agents\skills"`. In a session that has
not loaded the skills, read the `SKILL.md` a task points to.

## Layout
| Path | What |
|---|---|
| `.agents/skills/dad-setup/` | first-time setup: the prerequisites checklist, placing the tools, then a first avatar |
| `.agents/skills/dead-as-disco-modding/` | the pipeline: `scripts/dadmod` CLI, Blender and Unreal stage scripts, editor plugin, config schema, references, research ledger |
| `.agents/skills/dad-asset-inspect/` | looking up the game's cooked assets, our cooked packages and the Unreal source |
| `.agents/skills/dad-avatar-qa/` | offline checks, preview renders, in-game test hand-off, triage of test results |
| `.agents/skills/dad-game-update/` | keeping built mods working after Dead as Disco updates |
| `workspace/` (gitignored) | `local.json` (machine paths), avatar configs, source snapshots, builds, dist, install state, caches, logs, authoring project |
| `tools/` (gitignored) | third-party tools built locally |

## Running
From `.agents/skills/dead-as-disco-modding/scripts`: `python -m dadmod <command>` (not `python -I`, which drops the
package from the import path). `--local` defaults to `workspace/local.json`. Commands: `doctor`, `setup`, `new-config`, `prepare`, `build`,
`qa`, `preview`, `install`, `verify`, `status`, `uninstall`, `logs`, `deps`, `check-imports`, `inspect`, `install-archive`, `install-dir`,
`publish-check`.

## Where to start
| Task | Start with |
|---|---|
| First time on this machine, a fresh clone, "set me up", or `dadmod doctor` reports something missing | `dad-setup` |
| Put an avatar into the game, change how a character looks or moves, install or remove a mod | `dead-as-disco-modding` |
| A build finished; before asking the owner to test; the owner reports what they saw | `dad-avatar-qa` |
| How does the game set something up, what does an engine function do | `dad-asset-inspect` |
| The game updated, or a mod stopped working and an update may be the cause | `dad-game-update` |
| A problem the owner describes | `dead-as-disco-modding/references/troubleshooting.md`, then the research ledger |

## Hard rules
1. Never write to the game's own containers or executables. The game folder changes only through manifest-driven,
   checksummed installs (`dadmod install`, `install-archive`, `install-dir`), which back up anything they replace.
2. Never modify a source avatar. Builds snapshot it into `workspace/source/<Name>/`; work on copies.
3. Do not run scripts that come with community downloads. Read them and ask the owner.
4. No global installs without the owner's approval; keep tools inside `tools/` or `workspace/`.
5. Nothing proprietary or personal in git: game files or dumps of them, `.usmap`, cooked output, avatars and their
   textures, the names of your own avatars, logs, machine paths, user names, Steam ids, credentials. Machine paths
   belong in `workspace/local.json`. Run `python -m dadmod publish-check` before every commit (`--history` before
   going public); docs are written for strangers, not for this machine.
6. Commit only when the owner asks.
7. The owner launches the game and reports results; do not launch it. Install only while the game is closed (running
   games lock `.ucas`/`.utoc`). On some machines D3D12 fails at startup even without mods; `-dx11` avoids it.

## Evidence
- Game data and engine behaviour are looked up, not recalled: use `dad-asset-inspect` before stating how a game asset
  is set up or what an engine function does, and to compare our cooked assets with Charlie's.
- Keep three grades apart: hypothesis, verified offline (reports, cooked-asset dumps, renders) and verified in game
  (the owner's test). A build that packages or a game that starts is not runtime validation.
- Record findings in `.agents/skills/dead-as-disco-modding/references/research-ledger.md` with their evidence and grade.

## Working with the owner
- After every build run `dadmod qa` and look at the preview renders (`dad-avatar-qa`); fix what offline checks catch
  before asking for a test.
- Ask for in-game checks as a short numbered list; the owner answers by number. Batch questions so each test round
  (a game restart) answers as much as possible.
- Ask the owner only for what needs them: credentials, downloads behind a login, choosing a source avatar, approving
  installs of new software, and in-game observation.
