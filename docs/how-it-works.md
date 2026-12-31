# How the pipeline works

dadmod builds one character mod from one avatar and one JSON config. Everything it generates goes into the ignored
`workspace/` folder. The game folder changes only through the reversible install step, into
`Pagoda/Content/Paks/~mods/` (and, for UE4SS and the slot loader, `Pagoda/Binaries/Win64` and `LogicMods`).

Three tools do the work: **Blender** refits the avatar to the game's skeleton, **Unreal Editor 5.8.4** imports it and
builds materials and physics, and **Unreal's cook** produces the game's container format.

```
avatar -> snapshot -> blender -> unreal -> cook -> package -> qa -> install -> in-game test
```

## Before the first build
`dadmod doctor` lists what a first build needs; `dadmod setup` puts it in place (see the README). The pieces:
- **Game, Unreal 5.8.4, Visual Studio C++ tools, Blender, .NET SDK, Python** are installed by you.
- **The template** (`PagodaTemplate.zip`) is a starter Unreal project from the community modding tutorial. It supplies
  the project layout, cosmetic class stubs and the KawaiiPhysics plugin. `setup template --apply` extracts a fresh
  project under `authoring_project` and sets its engine association to 5.8.
- **UE4SS and the probe** let the game write a **mapping file** (`.usmap`) when you start it once. Unreal's unversioned
  asset data cannot be read without it.
- **The asset inspector** (`ue-asset-cli`, built from this repository) reads the game's cooked assets, and builds the
  **skeleton manifest** (bone names and transforms) that the Blender stage fits your avatar to. The manifest is derived
  from your own game files, so it stays in `workspace/`.
- **Character Slots Loader** adds a new slot to the Locker (slot mode); replace mode overrides Charlie's meshes instead.

## Stages
**Snapshot.** The avatar is copied to `workspace/source/<Name>/` and hashed. If `source.sha256` in the config does
not match, the build stops. The original is never touched.

**Blender** (`scripts/blender/adapt_avatar.py`). Each step is recorded in `adapt-report.json`:
- reads the target bones, imports the avatar and drops the objects named in `cleanup.exclude_objects`;
- optionally poses linear strands with `secondary.rest_curve` before fitting the avatar;
- bakes the resting face and any active shape keys and pose into the rest mesh, and checks its skinning against Blender's;
- maps the humanoid bones, orients and scales the avatar, and fits it to Charlie's proportions (`fit.scale`);
- finds hair and cloth chains under the head, and, if enabled, breast, butt and tail bones;
- rebuilds the armature on the game skeleton (`SKEL_Humanoid`) and remaps the skin weights;
- makes open, half-closed and closed copies of the faces the blink shape moves, each in its own material slot;
- re-encodes textures as PNG, writes corner normals once, and exports an FBX and the adapted `.blend`;
- `render_preview.py` renders rest, side, stress-pose and Locker-icon previews.

**Unreal** (`scripts/unreal/build_character.py`, run inside `UnrealEditor-Cmd` with the `DadmodEditor` plugin). It
imports textures as virtual textures (the game's toon material only renders correctly with them), imports the FBX onto
`SKEL_Humanoid`, builds materials as children of the game's own toon material, and generates a post-process
AnimBlueprint that runs KawaiiPhysics for hair, cloth and jiggle, drives the automatic blink by showing one eye version
at a time, and hides Charlie's glasses and hair. It then creates the `PPCD_<Name>` cosmetic data and a chunk label.
`dadmod prepare` compiles the plugin, which is why the C++ tools are needed.

**Cook.** `RunUAT BuildCookRun` with IoStore, unversioned, matching how the game's own packages are made.

**Package.** Renames the chunk to `<Name>_P.pak/.utoc/.ucas`, writes `info.json` for the slot loader, lists the
container with `ue-asset-cli` and **refuses it if anything lies outside the mod's own folder**, then writes
`dadmod-package.json` with checksums, license and the target game build.

**QA** (`dadmod qa`). Offline checks of the build and a numbered list of in-game checks that offline tests cannot
settle. Look at the preview renders too: they show geometry and textures, not the game's lighting.

**Install** (`dadmod install`, game closed). Plans each file as create, identical, update or replace-with-backup,
refuses protected game paths and files owned by another install, writes a pending manifest first and the final one after
every copy is verified, and resumes after an interruption. `dadmod uninstall` removes only files whose checksum still
matches, restores backups and removes directories the install created.

## After the build
You test in game and report what you see. `dadmod logs` reads what the game logged. Once a mod works,
`dadmod deps record` saves what it depends on in the game, so `dadmod deps check` can tell you after a game update
whether it still fits.

## Safety rules
- Nothing writes to the game's own containers or executables.
- Source avatars are never modified; builds work on a snapshot.
- Installs are checksummed and reversible, and refuse to run while the game is open.
- Nothing proprietary or personal goes into Git; `dadmod publish-check` scans for it before a commit.

## Reference
[pipeline reference](../.agents/skills/dead-as-disco-modding/references/pipeline.md) (stage inputs and outputs, config
sections, commands), [troubleshooting](../.agents/skills/dead-as-disco-modding/references/troubleshooting.md) and the
[research ledger](../.agents/skills/dead-as-disco-modding/references/research-ledger.md).
