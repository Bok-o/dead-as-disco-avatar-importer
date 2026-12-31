# dadmod: your avatar as a Dead as Disco character

dadmod turns a humanoid avatar (FBX, BLEND, GLB/GLTF or VRM) into a character mod for Dead as Disco: a Blender fit to
the game skeleton, an Unreal Engine 5.8 import with the game's toon materials, physics hair, a resting face and an
automatic blink, an IoStore cook, and checksummed installs that can be undone.

You drive it through a coding agent (Claude Code or OpenAI Codex): paste the prompt below and the agent sets everything
up with you and builds your first avatar. Every step can also be [run by hand](#doing-it-by-hand).

This is a fan-made tool, not affiliated with the game's developers. The repository contains no game files, avatars or
cooked content; you need your own copy of the game and an avatar you are allowed to use. Mods built here are for your
own machine: dadmod marks them local-only and does not help you share them.

## Quick start

You need Windows, Dead as Disco on Steam (the full game, not the Demo), [Git](https://git-scm.com/downloads) and
Claude Code or Codex.

1. Open your agent in the folder where the project should live. An empty folder is fine.
2. Paste this prompt:

   ```text
   Set me up to mod Dead as Disco with dadmod, then build my first avatar.

   1. If this folder is not already a clone of https://github.com/Bok-o/dead-as-disco-avatar-importer,
      clone it here with git and work inside the clone. If git is missing, tell me where to get it and wait.
   2. In the clone, read AGENTS.md and .agents/skills/dad-setup/SKILL.md completely and follow them. When they
      name another skill, it is .agents/skills/<name>/SKILL.md.
   3. Start with the checklist (python -m dadmod doctor) and show it to me. Before each step that writes
      anything, tell me what it will write and wait for my yes. Do not install software, download third-party
      files or launch the game yourself: give me the link or the instruction and wait for me.
   ```

3. Work through the checklist with the agent. It shows what the pipeline needs, what is in place and what is not, and
   tells you what to do next.

### What you will be asked to do
- Install the software that is missing. The agent gives you each link and never installs software itself.

  | Install | Why |
  |---|---|
  | Unreal Engine **5.8.4** through the Epic Games Launcher (a large download) | matches the Winter Lights game build |
  | Visual Studio 2022 with the C++ tools | Unreal compiles dadmod's editor plugin |
  | Blender | fits your avatar to the game skeleton |
  | .NET SDK 10 | builds the asset inspector |
  | Python 3 | runs dadmod (standard library only) |

- Download three files and save them where the agent says: the starter Unreal project from the community modding
  tutorial (`PagodaTemplate.zip`), UE4SS (the plain `UE4SS_v...zip`, not the `zDEV` one) and, for extra character
  slots, the Character Slots Loader **1.3 or newer** from Nexus (a free login is needed).
- Start the game once and close it. UE4SS and a small probe write the mapping file dadmod needs.
- Choose your avatar: a file in `workspace/avatars/`, or a path you give.
- Say yes before each step that writes anything. The agent explains what it will write first.

### What the agent does, after you agree
- Clones this repository and writes `workspace/local.json` from what it finds on your machine.
- Installs UE4SS, the slot loader and the probe into the game folder **reversibly** (every file is checksummed and
  `dadmod uninstall` removes exactly what was installed). It never writes to the game's own files and never installs
  while the game is running.
- Builds the asset inspector and the skeleton manifest from your own game files.
- Writes your avatar's config, then runs `prepare`, `build` and `qa` and tells you what it found.

It stops after the offline checks. Installing the mod and testing it in game is the next step: ask the agent for it.
For later sessions open the agent in the cloned folder, so it finds its instructions and skills by itself.

## Upgrading for Winter Lights

The 15 December 2026 update requires UE 5.8.4. Older cooks can crash the game. Keep your old project separate.
In `workspace/local.json` set `ue_root` to the new engine and `authoring_project` to a new path such as
`workspace/authoring/Pagoda-5.8`. From the scripts directory, run `python -m dadmod setup template --apply`
to reuse the verified template zip. Refresh the game mappings and skeleton manifest, then run `prepare`,
a full `build` and `qa` before testing.

Replace Character Slots Loader 1.2 with 1.3. Remove 1.2 first (`python -m dadmod uninstall archive-csl` if dadmod
installed it): extracting 1.3 over it leaves two old files in `ue4ss/UE4SS_Signatures` (`StaticConstructObject.lua` and
`FName_Constructor.lua`) that stop UE4SS from starting its mods. Also remove character mods and logic mods made for the
older game build.

Tested on this update: one avatar rebuilt this way works in game on the author's machine. Two more load and register
with the slot loader, but how they look in game is not confirmed yet.

## Doing it by hand
Clone the repository and run everything from `.agents/skills/dead-as-disco-modding/scripts` as `python -m dadmod ...`
(not `python -I`).

```
python -m dadmod doctor                    # the checklist: what is in place, what is missing, who acts
python -m dadmod setup                     # the plan; then: setup local-config | template | ue4ss | csl | probe |
                                           #   usmap | ue-asset-cli | manifest   (add --apply to do a step)
python -m dadmod new-config AVATAR.glb     # writes workspace/configs/<Name>.json
python -m dadmod prepare  workspace/configs/<Name>.json
python -m dadmod build    workspace/configs/<Name>.json
python -m dadmod qa       workspace/configs/<Name>.json
python -m dadmod install  workspace/configs/<Name>.json --dry-run     # game closed; then without --dry-run
```
`doctor` and `setup` without `--apply` write nothing. See [how it works](docs/how-it-works.md) for what each stage
does and [the modding skill](.agents/skills/dead-as-disco-modding/SKILL.md) for the full workflow.

## Limits
- Windows only. Unreal Engine 5.8.4 exactly, because that is the game's engine version.
- A mod is cooked for one game build. After a game update it can vanish or misbehave; the
  [dad-game-update](.agents/skills/dad-game-update/SKILL.md) skill covers what to do.
- Avatars from `.glb`, `.gltf`, `.vrm`, `.fbx` and `.blend` build directly. A Resonite package needs extra tools
  (a Resonite install, a .NET build, an extractor) described in
  [the Resonite import notes](.agents/skills/dead-as-disco-modding/references/resonite-import.md).
- Extra character slots need UE4SS and the Character Slots Loader. dadmod installs both from the zips you download.
- What has been tested: builds and installs were verified in game on the author's machine with several avatars before
  Winter Lights and with one avatar since. The
  setup flow was tested offline on a copy of the repository, not yet on a clean machine. The
  [research ledger](.agents/skills/dead-as-disco-modding/references/research-ledger.md) records every finding with its
  evidence grade.

## Where to read next
- [How the pipeline works](docs/how-it-works.md): stages, outputs and design facts.
- [Installing a finished mod](docs/installing-a-finished-mod.md): for someone handed a ready-made mod, no build tools.
- [AGENTS.md](AGENTS.md): the rules agents follow here (never write to the game's own files, never modify a source
  avatar, nothing personal in Git) and which skill to start with.
- Skills: [dad-setup](.agents/skills/dad-setup/SKILL.md), [dead-as-disco-modding](.agents/skills/dead-as-disco-modding/SKILL.md),
  [dad-avatar-qa](.agents/skills/dad-avatar-qa/SKILL.md), [dad-asset-inspect](.agents/skills/dad-asset-inspect/SKILL.md)
  and [dad-game-update](.agents/skills/dad-game-update/SKILL.md).

Your avatars, configs, builds and installs stay in the ignored `workspace/` folder and are never committed.

## License
MIT, see [LICENSE](LICENSE). This covers the code and docs in this repository only. Avatars keep their own licenses;
dadmod records each avatar's license in the mod package it builds.
