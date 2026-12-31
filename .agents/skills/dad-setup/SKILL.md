---
name: dad-setup
description: First-time setup of the Dead as Disco modding pipeline on a new machine, driven by the agent. Shows the prerequisites checklist (dadmod doctor), asks the owner before each step that writes anything, installs no software itself but gives links, places UE4SS, the Character Slots Loader and the probe reversibly, builds the asset inspector and the skeleton manifest, then takes the owner's avatar through prepare, build and offline QA. Use when the owner says set me up, first time, new clone or get started, when dadmod doctor or dadmod setup reports something missing, or before the first build on a machine. Not for building later avatars (dead-as-disco-modding), checking a build (dad-avatar-qa) or recovering after a game update (dad-game-update).
---

# First-time setup

The owner wants to end up with a built, offline-checked character mod and to do as little as possible by hand. You run
the commands and show the progress; the owner does only what needs a person: installing software, downloading files
behind a login, launching the game once, choosing an avatar.

Run commands from `.agents/skills/dead-as-disco-modding/scripts` as `python -m dadmod ...`. Read the repository
`AGENTS.md` first; its hard rules apply throughout.

## Starting from the README prompt
The owner may have pasted the README's prompt into an agent opened in any folder, so nothing is loaded yet.
- Work in the repository root, the folder that holds `AGENTS.md`. If you cloned it, tell the owner where it is and
  that later sessions should be opened in that folder, so `AGENTS.md` and the skills load by themselves.
- A skill named here is `.agents/skills/<name>/SKILL.md`; read it when a step reaches it.
- Claude Code only: if `.claude/skills` does not exist, create the link given in `AGENTS.md` and say so. Git ignores
  it and it changes nothing else. Codex needs no link.

## Ground rules
- **Install no software.** For anything the owner must install (the game, Unreal Engine, Visual Studio C++ tools,
  Blender, the .NET SDK, Python) give the link and the exact instruction, then wait. Never run an installer or
  `winget`, and never download third-party files yourself.
- **Ask before every `--apply`.** Run the step without `--apply` first (it only says what it would do), tell the
  owner in one line what it will write and where, and apply it only after they agree. Do not batch approvals.
- **Game closed** before `ue4ss`, `csl` and `probe` (they install into the game folder, reversibly). Never launch
  the game; the owner does.
- **Local use only.** Everything built here is for the owner's machine. `new-config` marks it so
  (`redistribution_allowed: false`); do not change that, and do not ask the owner about licenses or sharing.
- Nothing from this machine goes into Git. Do not commit unless asked.

## Show the checklist
Run `dadmod doctor` and show the result in the chat as a short list, one line per item with a mark (done, waiting
on you, you or I can do it next, blocked), and say what is next. Show it again after each step that changes
something. `dadmod setup` shows the same progress as a plan of steps; `--json` on either gives data to format.

## Steps, in order
1. **Software the owner installs.** From the checklist: Dead as Disco (full game, on Steam), Unreal Engine 5.8.4
   exactly (large; Epic Games Launcher), Visual Studio 2022 with the C++ tools (Unreal compiles dadmod's editor
   plugin), Blender, the .NET SDK, Python. Give each missing item's link and note from the checklist. After they
   say they are done, run `dadmod doctor` again; do not assume.
2. **`dadmod setup local-config`**: writes `workspace/local.json` from what was found. If something was not
   found, ask the owner for the folder or file and pass `--game-dir`, `--ue-root` or `--blender`.
3. **Downloads the owner makes**, saved where the checklist says (`workspace/downloads/...`): the template zip
   (`setup template --from PATH` with `--apply` verifies it, copies it and extracts a fresh project), the UE4SS zip (the plain one, not zDEV) and, for
   slot mode, the Character Slots Loader zip from Nexus (needs a free login). Say which are still missing.
4. **Install into the game, game closed:** `setup ue4ss`, `setup csl`, `setup probe`. Each is reversible
   (`dadmod uninstall archive-ue4ss`, `archive-csl`, `archive-probe`). Report any `note` (a zip other than the
   tested build).
5. **The owner starts the game once** and closes it (add `-dx11` to the Steam launch options if D3D12 fails at
   startup). The probe writes the mapping file during that session. Then `setup usmap`.
6. **`setup ue-asset-cli`** (builds the asset inspector; needs the .NET SDK) and **`setup manifest`** (reads the
   player skeleton from the game's own files; the result is game data and stays in `workspace/`).
7. **`dadmod doctor`** must show everything in place. If not, say what is missing and go back to that step.

## The avatar
1. Look in `workspace/avatars/`. One file: ask whether to use it. Several: ask which. None: ask the owner for the
   path. Accepted: `.glb`, `.gltf`, `.vrm`, `.fbx`, `.blend`. A `.resonitepackage` needs extra tools (a Resonite
   install, a .NET build, an extractor); say so and follow `references/resonite-import.md` of
   dead-as-disco-modding only if the owner wants that path.
2. `dadmod new-config AVATAR` writes `workspace/configs/<Name>.json`. The source file is never modified; builds
   work on a snapshot.
3. Follow dead-as-disco-modding: `dadmod prepare CONFIG`, `dadmod build CONFIG` (the first `prepare` compiles the
   editor plugin and the build includes an Unreal cook, so both take a while; say so and wait for them).
4. Run `dadmod qa CONFIG` and look at the preview renders (dad-avatar-qa). Fix what the offline checks catch.
5. **Stop there.** Report what was built, what `qa` found and what you fixed, and tell the owner the next step is
   installing the mod with the game closed and testing it in game. Do not install it unasked.

## When something fails
Do not retry blindly. Read the error and the log it names, check
`dead-as-disco-modding/references/troubleshooting.md` and the research ledger, fix the cause, and say what
happened. The owner can come back to you with any later problem.

## Notes
- `dadmod doctor` is read-only and also works before `workspace/local.json` exists (it shows what it detected).
- Steps are idempotent: running one that is already done says so and changes nothing.
- The only things that cannot be automated, by design: installs of software, logins, downloads of third-party files,
  and launching the game.
