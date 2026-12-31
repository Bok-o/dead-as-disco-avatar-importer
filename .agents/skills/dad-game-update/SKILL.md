---
name: dad-game-update
description: Keep Dead as Disco character mods built with dadmod working across game updates. Detects that the game changed, compares what each mod depends on in the game (referenced game assets, the class layouts its unversioned data was written for, the engine version) with the baseline recorded when it last worked, refreshes the mapping file (.usmap), rebuilds and reinstalls what needs it, and records a new baseline. Use when Dead as Disco has updated; when a mod vanished from the Locker, crashes the game or looks different after an update; when dadmod doctor reports another game build; or when asked whether a mod still fits the installed game. Also says what to do when UE4SS or the Character Slots Loader broke. Not for building a new avatar (dead-as-disco-modding) or checking a fresh build (dad-avatar-qa).
---

# Dead as Disco mods across game updates

A cooked character mod has no code, but it is tied to the game build it was made for in four ways:

1. **Game assets it references.** The toon parent `MI_Charlie_Head`, `MI_Charlie_Glasses`, `SKEL_Humanoid`,
   `PHYS_Charlie`; `dadmod deps show NAME` lists them.
2. **Class layouts.** Its property data is unversioned: it was written for the exact class layouts of the game build
   (described by the mapping file, `.usmap`), including the game's own cosmetic classes
   (`PagodaPlayerCosmeticDefinition`, `PlayerCosmeticModifier_BodyTypeMeshSwap`, ...).
3. **Engine version.** Winter Lights requires a fresh cook with Unreal 5.8.4.
4. **Third-party runtime.** Slot mode needs UE4SS and the Character Slots Loader, which have their own releases and
   can break with a game update.

## Tools
Run from `.agents/skills/dead-as-disco-modding/scripts` as `python -m dadmod ...`. All are read-only towards the game.

| Command | Answers |
|---|---|
| `doctor` | installed game build and version against `expected_game_build` in `workspace/local.json` |
| `status` | every install and whether its files are intact |
| `logs` | the newest game run: did it start after the update, did our containers mount, errors about our packages, crash lines, errors new since the run before, UE4SS mods started, DadmodProbe output |
| `deps check NAME` | each referenced game asset (resolves? content changed?), each class layout (changed?), engine version, against the baseline; exit 2 BROKEN, 1 REVIEW, 0 unchanged |
| `deps record NAME --note "..."` | a new baseline; the old one moves to `workspace/state/deps/previous/` |
| `inspect ...` | details for one asset (dad-asset-inspect) |

`deps check` compares content through dumps cached per game build in `workspace/cache/inspect/<buildid>/`; the
baseline points at the old build's dumps, so do not clear that cache across an update.

## Workflow
1. **Facts.** `dadmod doctor` and `dadmod status`. Note the build before (baseline, `expected_game_build`) and after.
   `dadmod logs`: if the newest run started before the update, the game has not run on the new build and its log says
   nothing about it.
2. **Mapping file.** Without a mapping file for the new build, class layouts cannot be compared and dumps of the
   game's own classes may be wrong (`deps check` reports REVIEW "mapping file"). The owner starts the game once with
   UE4SS; the DadmodProbe writes `Pagoda/Binaries/Win64/ue4ss/Pagoda-<engine version>.usmap`. Copy it into
   `workspace/extracted/usmap/` and point `usmap` in `local.json` at it. If UE4SS itself no longer starts, go to
   step 3 with the old mapping and say that layouts are unchecked.
3. **Check every installed mod:** `dadmod deps check NAME`. Then classify:

   | Evidence | Meaning | What to do |
   |---|---|---|
   | Every mod's slot is gone; `logs` shows UE4SS not starting, or the slot loader's lines missing | UE4SS or the Character Slots Loader does not work on the new build | the owner checks those projects for updates and downloads them; install with `dadmod install-archive`; our mods are not the cause |
   | BROKEN engine version | the game moved to another Unreal version | stop and report: needs that engine installed (owner approval), `ue_root`, a new authoring project, rebuilt plugins |
   | BROKEN layout | a class the mod's data uses changed | update the authoring project's class to the new layout (an updated template, or by hand from the mapping), then rebuild |
   | BROKEN package | a referenced game asset moved or was removed | find it with `inspect find`, update the config target or default, rebuild |
   | REVIEW package | a referenced asset changed content | read the listed differences (`deps check NAME --max 40`; the baseline names the old build's dump file, the new one is in the current build's cache) and decide whether the mod's assumption still holds: parent material parameters and switches, bone names, physics bodies |
   | Nothing changed, but the owner sees a problem | not caused by what the mod references | dad-avatar-qa triage |

   Winter Lights (build 27436973) changed the engine. Set `ue_root` to UE 5.8.4, choose a fresh
   `authoring_project` path, run `dadmod setup template --apply` and `dadmod prepare CONFIG`. Preserve
   the previous project and dependency baseline. Replace Character Slots Loader 1.2 with 1.3 (uninstall 1.2 first:
   its old signature files stop UE4SS). Then rebuild, run `dadmod check-imports NAME` and test in game.
4. **Smallest correct change.** Fix what step 3 found, nothing else. Update `expected_game_build` in `local.json` once
   the checks pass.
5. **Rebuild and check:** `dadmod build CONFIG`, `dadmod qa CONFIG` (dad-avatar-qa). Even with nothing BROKEN, a
   rebuild against the new build is cheap and removes doubt about unversioned data.
6. **Install** with the game closed, then `dadmod verify NAME`.
7. **In-game test** by the owner (numbered list, see dad-avatar-qa), then `dadmod logs`.
8. **Record.** `dadmod deps record NAME --note "owner, in game, <date>"` for each verified mod, and a ledger row for the
   update: builds before and after, what changed, what was done, grade.

## Boundaries
- Do not launch the game or install while it runs. Do not patch or repackage third-party mods (UE4SS, the slot
  loader); report and point the owner at their releases.
- "Resolves", "builds", "installed" and "verified in game" are four separate statements. `deps check` exit 0 means
  nothing the mod references changed, not that the mod works.
- Do not delete the old build's inspect cache or the previous baseline until the new one is recorded.

## Report
Lead with whether the mods work on the new build and what the owner still has to do. Then: the build before and
after; the cause in one sentence per mod; checks by layer (static, build, install, in game); what changed; what is
still unverified.
