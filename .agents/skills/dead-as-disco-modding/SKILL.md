---
name: dead-as-disco-modding
description: Turn a humanoid avatar (FBX, BLEND, GLB/GLTF, VRM or a Resonite package) into a Dead as Disco character mod with the dadmod pipeline, and install, update or remove it. Covers the avatar config, the Blender fit to the game skeleton, Unreal 5.8 import with the game's toon materials, KawaiiPhysics hair, a baked resting face and an automatic blink, the unversioned IoStore cook, Character Slots Loader slots or Charlie replacement, and reversible checksummed installs. Use for any request to put an avatar into Dead as Disco or to change how an imported character looks, moves or is installed. Use dad-avatar-qa for checks and in-game test hand-offs, dad-asset-inspect to read game assets, and dad-game-update after a game update. Not for other games or general Unreal/Blender work.
---

# Dead as Disco character modding

`dadmod` builds one character mod from one avatar config. Everything it writes goes to the gitignored `workspace/`; the
game folder changes only through manifest-driven, reversible installs into `Pagoda/Content/Paks/~mods/`.

## Before you start
On a new machine or a fresh clone, use the `dad-setup` skill: it walks through everything below.

1. Read the repository `AGENTS.md`: rules for game files, source avatars, publishing and in-game testing.
2. Machine config: copy `assets/local.example.json` to `workspace/local.json` and set the game, Unreal Engine 5.8.4,
   Blender, authoring template, and mappings (`.usmap`) paths. Then `python -m dadmod doctor`.
3. Slot mode needs UE4SS and the Character Slots Loader in the game. The owner downloads them (Nexus needs a browser
   login); `python -m dadmod install-archive` installs an archive reversibly.

Run every command from `scripts/` as `python -m dadmod ...`. Do not add `-I`: isolated mode drops `scripts/` from the path.

## Workflow
1. **Source.** Set `source.path` (relative to the config) and `source.sha256`. The build snapshots the file into
   `workspace/source/<Name>/`; never edit the original. Resonite packages are first converted to a .blend:
   [references/resonite-import.md](references/resonite-import.md).
2. **Config.** Start from `assets/avatar-config.example.json`; `assets/avatar-config.schema.json` documents every key.
   Most avatars need only `name`, `display_name`, `source`, `license` and `cleanup.exclude_objects`. To choose a
   resting face, render candidates with `dadmod preview CONFIG --source --faces variants.json` before setting
   `expressions.default`.
3. **Prepare** on the first build and after the editor plugin changes: `dadmod prepare CONFIG` (patches the authoring
   project, rebuilds the editor when the plugin source changed).
4. **Build:** `dadmod build CONFIG` runs blender, unreal, cook and package; `--stages blender,unreal` reruns a subset.
5. **Check offline** (dad-avatar-qa): `dadmod qa CONFIG` and the renders. Fix FAIL and understand every WARN before
   involving the owner.
6. **Install** with the game closed: `dadmod install CONFIG --dry-run`, then without `--dry-run`. Afterwards
   `dadmod verify NAME`; `dadmod status` lists all installs; `dadmod uninstall NAME` removes one.
7. **In-game test** by the owner. Read what the game logged with `dadmod logs`, then record the outcome in
   [references/research-ledger.md](references/research-ledger.md).
8. **Baseline.** Once the owner has verified the mod, `dadmod deps record NAME --note "..."` saves what it depends on in
   the game, so a later game update can be checked (dad-game-update).

## Design facts that explain most problems
- The avatar is rebuilt on the game's player skeleton (`SKEL_Humanoid`) and fitted to Charlie's proportions
  (`fit.scale`, default `match_pelvis`); active shape keys and the posed armature are baked into the rest mesh.
- `game_toon` materials are child instances of `MI_Charlie_Head` and reuse its compiled toon permutation. That
  permutation samples Base Color and Normal through virtual-texture samplers, so every texture fed to it must be a
  virtual texture (`materials.toon_virtual_textures`, default true); plain textures render near-black. It has no
  opacity source, so fully transparent cut-out triangles are removed earlier.
- Jiggle (`jiggle.breast`, `jiggle.butt`, opt-in) maps the avatar's breast and butt bones onto `def_breast_l/_r` and
  `def_buttock_l/_r` with the skeleton's rest rotations, and gives each its own single-bone KawaiiPhysics node. A dummy
  tip points at the centre of the region, and KawaiiPhysics turns the bone toward the lagging tip.
- Hair and cloth chains found under the head are mapped onto the skeleton's spare chains and simulated by
  KawaiiPhysics nodes (Charlie's own hair settings) in a generated post-process AnimBlueprint, which also scales
  Charlie's glasses bone (`head_prop_01`) to zero.
- The game animates no face shapes. `expressions.default` bakes a resting face into the mesh. `expressions.blink`
  (method `sections`, the default) copies the faces the blink shape moves into open, half-closed and closed versions
  in their own material slots, each reusing the original slot's material instance; the post-process AnimBlueprint
  shows one version at a time with `ShowMaterialSection`, so no morph target is active at run time. The game's toon
  base material lacks `bUsedWithMorphTargets`, and Unreal draws the sections an active morph deforms with its default
  material; method `morph` (SetMorphTarget) is only for materials that allow morph targets.
- Open the authoring project only with the engine in `ue_root` (5.8.4). Assets saved by a newer editor cannot be
  loaded by an older one.
- Slot mode adds `PPCD_<Name>` with the gameplay tag `Progression.PlayerCosmetics.Charlie.BodyType.<Name>`, a chunk
  label, and `info.json` for the Character Slots Loader. The cook is unversioned IoStore from Unreal 5.8.4 (the game
  is unversioned); the package stage refuses a container that holds anything outside the mod's own folder.

## References
| File | Read when |
|---|---|
| [references/pipeline.md](references/pipeline.md) | stage inputs and outputs, report files, config sections, commands, install semantics |
| [references/troubleshooting.md](references/troubleshooting.md) | the owner reports a problem; symptoms, causes found before, checks, fixes |
| [references/resonite-import.md](references/resonite-import.md) | the source is a .resonitepackage |
| [references/research-ledger.md](references/research-ledger.md) | verified facts and their evidence; add new findings here |
