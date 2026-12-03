---
name: dad-asset-inspect
description: Look up what Dead as Disco's cooked game assets, our cooked mod packages and the installed Unreal Engine 5.7 source actually contain, instead of recalling or guessing. Covers material instance parents, parameters and static switches; texture settings (virtual texturing, LOD group, compression, sRGB); skeleton bones, sockets and anim curves; morph targets; AnimBlueprint node settings (KawaiiPhysics, ModifyBone); cosmetic and PPCD data; and what an engine function really does. Use before stating how a game or mod asset is set up or how the engine behaves, when an in-game result differs from what the build intended, and to compare a mod asset with Charlie's equivalent. Read-only; not for building or editing assets (dead-as-disco-modding).
---

# Dead as Disco asset and engine lookups

Answer "how does the game set this up" and "what does the engine do" from the installed game and engine, not from
memory, forum posts or guesses. In this project a near-black character was explained by one property: Charlie's
textures are virtual textures and ours were not. Comparing the two assets found it after several rounds of guessing
at shaders had not.

## When to use it
| Situation | First command |
|---|---|
| How does the game set up a material, texture, skeleton, AnimBlueprint or cosmetic? | `find`, then `get` or `json` |
| Our character looks or moves differently from Charlie | `compare` Charlie's asset with ours (`--mod NAME`) |
| Did a setting reach our cooked package? | `get --mod NAME`; `names` for names used by Blueprint code (functions called, morph names) |
| What does an engine function do (order, defaults, thread, side effects)? | `engine` |
| You are about to write "probably", "should" or "I believe" about game data or engine code | one of the above |

## Commands
Run from `.agents/skills/dead-as-disco-modding/scripts`:
```text
python -m dadmod inspect find REGEX [--mod NAME] [--limit N]           package paths
python -m dadmod inspect json PACKAGE [--mod NAME] [--refresh]         dump (cached) and list exports
python -m dadmod inspect get PACKAGE KEY_REGEX [--mod NAME] [--max N]  properties whose name matches
python -m dadmod inspect compare A B [--keys REGEX] [--mod NAME] [--all]   differences, export by export of the same class
python -m dadmod inspect names NAME ASSET [--grep REGEX]               strings in our cooked package
python -m dadmod inspect engine REGEX [--sub Source/Runtime/Engine] [--glob *.cpp] [-C N]   Unreal source search
python -m dadmod inspect status                                        what the lookups can reach
```
PACKAGE is `/Game/...` or `Pagoda/Content/...`. `--mod NAME` mounts `workspace/dist/NAME` next to the game containers,
so our own packages resolve and can be compared with the game's. Examples:
```text
inspect get /Game/Pagoda/Characters/Player/Textures/T_Charlie_Body_BaseColor "VirtualTexture|LODGroup|SRGB"
inspect get /Game/Pagoda/Characters/Player/Meshes/PABP_Charlie "^(Damping|Stiffness|Gravity|LimitAngle)$"
inspect compare /Game/Pagoda/Characters/Player/Materials/MI_Charlie_Head /Game/Pagoda/Characters/Player/ModdedCharacters/MyAvatar/Materials/MI_MyAvatar_Body_Modified --mod MyAvatar --keys "Parameter|Switch|Parent"
inspect names MyAvatar PABP_MyAvatar --grep "Blink|ShowMaterialSection|SetMorph"
inspect engine "void USkinnedMeshComponent::ShowMaterialSection" --sub Source/Runtime/Engine -C 40
```
Mod asset names follow the build's naming; list them with `inspect find ModdedCharacters/NAME --mod NAME`.

## Reading the results
- Unversioned properties need a `.usmap` that matches the game build (`usmap` in `workspace/local.json`). With a stale
  mapping, engine classes still parse but `/Script/Pagoda` classes come out wrong or empty. After a game update,
  regenerate it (the `DadmodProbe` UE4SS mod in `dead-as-disco-modding/assets/ue4ss-probe` dumps one per session) and
  note which mapping a finding used.
- Cooked data has no editor graphs. The class default object keeps AnimGraph node settings (for example
  `AnimGraphNode_KawaiiPhysics_7.PhysicsSettings`), and materials keep parameters and static switch values.
- Blueprint bytecode is not printed; `names` shows the functions and names it uses.
- `engine` searches Epic's 5.7 source. The game runs a fork of 5.7.4, so engine classes match closely, but a
  difference in the fork is possible.
- Dumps are cached in `workspace/cache/inspect/<steam buildid>/` (and for a mod, by its container checksum). After a
  game update the old build's dumps stay, so a game asset can be compared across builds; `dadmod deps check` does that
  for everything a mod references. The cache holds game data: never commit it or paste large parts anywhere public.
- The game's own runtime log is the other half of the evidence: `dadmod logs` (see dad-avatar-qa).

## Recording
Put reusable results in `dead-as-disco-modding/references/research-ledger.md`: the fact, the command or asset that
shows it, and its grade (asset data or source read, verified offline, verified in game). A lookup is not an in-game
observation.
