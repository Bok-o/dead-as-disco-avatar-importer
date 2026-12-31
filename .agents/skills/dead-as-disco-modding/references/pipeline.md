# Pipeline reference

## Workspace layout (gitignored)
| Path | Content |
|---|---|
| `local.json` | machine paths (template: `assets/local.example.json`) |
| `configs/<name>.json` | avatar configs (any location works; `source.path` is relative to the config) |
| `source/<Name>/` | snapshot of the source avatar; Resonite decode output and generated .blend |
| `build/<Name>/blender/` | `adapt-report.json`, `physics.json`, `materials.json`, `textures/`, `SK_<Name>.fbx`, `SK_<Name>_adapted.blend`, `preview/` (rest, side, stress pose, Locker icon) |
| `build/<Name>/` | job files, `ue-build-report.json`, `build-summary.json`, `container-listing.json`, `qa.json`, `preview/faces*/`, `stage/` (UAT staging) |
| `dist/<Name>/` | `<Name>_P.pak/.utoc/.ucas`, `info.json` (slot mode), `dadmod-package.json` (checksums, license, target game build, container check) |
| `state/installs/<id>.json`, `state/backups/` | install manifests and backups of replaced files |
| `state/deps/<Name>.json`, `state/deps/previous/` | dependency baselines (`dadmod deps record`) and the ones they replaced |
| `cache/inspect/` | `dadmod inspect` dumps (game data) |
| `logs/` | one log per external command (Blender, editor, UAT) |
| `authoring/Pagoda-5.8/` | the Unreal authoring project made from the sample template |

## Authoring project

For Winter Lights use UE 5.8.4 and set `authoring_project` in `workspace/local.json` to an unused folder path
such as `workspace/authoring/Pagoda-5.8`. Relative paths start at the repository root. Keep the previous
project in its own folder. Run `dadmod setup template --apply` to extract the pinned zip, adding `--from PATH`
if it is outside `template_zip`. Setup sets `Pagoda.uproject`'s `EngineAssociation` to the major.minor in
`assets/prerequisites.json`. An existing project for another series is left alone. Run `dadmod prepare CONFIG`
to build the editor with DadmodEditor and KawaiiPhysics. Refresh the mapping file, regenerate the manifest
(`dadmod setup manifest --force --apply`) and rebuild all stages before testing an updated mod.

### Cosmetic stubs and script imports

For CL-37485, template extraction and `prepare` both apply `assets/authoring-stubs.json` using the pinned UE
version. The original header is retained under the project's `.dadmod/`. Keep it when reusing that project.
An unrecognised template header or edited generated source stops preparation. Use a fresh copy of the pinned
template for a new layout. Pagoda depends on PagodaCore and GameplayProgression. PagodaCore uses
GameplayProgression for the unlock definition and GameplayAbilities for the full tag requirements struct.
Core redirects in `Config/DefaultEngine.ini` let the editor read the template's old script paths.
Prepare rebuilds PagodaEditor when project source changes or a module DLL is missing. Regenerate the Unreal
assets and recook after migration. A package-only rerun reuses old imports.

After packaging run `python -m dadmod check-imports NAME` from `scripts/`. This check needs retoc on PATH or
a `retoc` executable path in local.json (absolute or relative to the repository root). It reads the unversioned
Zen import maps from every export bundle in `dist/NAME/NAME_P.utoc` and lists each distinct script index.
The installed game's `Pagoda/Content/Paks/global.utoc` is the authority. Missing indices return exit 1 and
list affected packages. Keep the staged cook's `global.utoc` for names of missing objects, otherwise only
their IDs are available. Tool and parse errors also exit nonzero. A pass checks resolution only. Compare
unversioned layouts with the current mapping and run QA before an in-game test.

## Stages
**snapshot**: copies the source into `source/<Name>/` and hashes it; a config `source.sha256` that does not match stops the build.

**blender** (`scripts/blender/adapt_avatar.py`, then `render_preview.py`). Each step is an entry in `adapt-report.json`:
reference (target bones from the skeleton manifest), import, cleanup, rest_curve (optional), default_expression, bake_pose_to_rest (active
shape keys and the posed armature baked into the rest mesh; our skinning is checked against Blender's), humanoid_map,
orient (yaw and scale), fk_fit, target_joints, secondary_chains, jiggle_chains (with `jiggle_bones` earlier, when `jiggle` is on), armature (rebuilt on the game skeleton; maximum
rotation and position error), weight_map, weights, blink_sections (open, half and closed copies of the faces the blink shape moves, in their own
material slots; the blink shape itself is removed), morphs (include/exclude globs), materials (textures re-encoded as
real PNG), normals (corner normals written once; agreement before and after), export (FBX and adapted .blend).

**unreal** (`scripts/unreal/build_character.py` in UnrealEditor-Cmd, with the `DadmodEditor` plugin from
`assets/ue-plugin`). Report steps: reset, neutralize_template_labels, textures, import_fbx (onto `SKEL_Humanoid`),
materials (blink copy slots reuse their base slot's instance), blink (ShowMaterialSection driver; SetMorphTarget in
morph mode), post_process_abp, mesh_settings (`PHYS_Charlie`, post-process AnimBlueprint), ppcd, label.

**cook**: `RunUAT BuildCookRun -cook -stage -pak -iostore`, unversioned; output `pakchunk<chunk_id>-*`.

**package**: renames the chunk to `<Name>_P.*`, writes `info.json` in slot mode, lists the container with `ue-asset-cli` and
refuses it if anything lies outside `ModdedCharacters/<Name>/` (plus the explicit targets of replace mode), then writes
`dadmod-package.json`.

**install**: plans every file (create, identical, update, replace-with-backup), refuses protected game paths and files
owned by another install, writes a pending manifest first and the final one after every copy is verified. A rerun after
an interruption (for example files locked by the running game) resumes. Uninstall removes only files whose checksum
still matches, restores backups and removes directories the install created.

## Config sections
The schema (`assets/avatar-config.schema.json`) documents every key and default.

| Section | Purpose |
|---|---|
| `name`, `display_name`, `description`, `sort_priority`, `chunk_id`, `thumbnail` | identity; `name` names the folder, tag, PPCD and pak |
| `mode` | `slot`: new Locker slot through the Character Slots Loader; `replace`: overrides Charlie's meshes |
| `source`, `license` | source path and SHA-256; license notes travel into the package manifest |
| `target` | game skeleton, physics asset, reference mesh, post-process AnimBlueprint generation, bones to hide |
| `cleanup` | objects to drop before fitting |
| `rig` | bone-name mapping overrides, chain splitting, maximum influences |
| `fit` | scale mode; baking of active shape keys |
| `morphs` | shape keys kept as morph targets (globs) |
| `expressions` | `default`: resting face baked into the mesh; `blink`: blink driver settings, `method` "sections" (default) or "morph" |
| `materials` | `game_toon` or `custom_pbr`, toon parent, virtual textures, glass slots, opacity clip |
| `secondary` | strand rest curves, chain detection and per-anchor KawaiiPhysics overrides |
| `jiggle` | opt-in breast and butt jiggle: the avatar's soft-body bones (found by name or set in `bones`) take `def_breast_l/_r` and `def_buttock_l/_r`, each simulated as a single-bone KawaiiPhysics chain with a dummy tip; `kawaii` sets the bounce per region, `weight_scale` strengthens a lightly weighted bone |
| `physics` | solver (`kawaii` or `animdynamics`) and its settings, head collision |

### Secondary strand rest shape

Set `secondary.rest_curve` to a list of source strands. This example curves a tail and simulates it under the pelvis.

```json
{
  "secondary": {
    "anchors": ["head", "pelvis"],
    "rest_curve": [
      {"root": "Tail_01", "profile": "s_curve", "dip_deg": 6, "lift_deg": 48}
    ]
  }
}
```

Name each source root exactly once. Each strand must be linear with at least two bones after applying
`secondary.exclude`. The root-to-last-joint direction and world up define the bend plane. A rearward tail turns
around the character's left-right axis. A vertical strand has no horizontal direction and is rejected.
With secondary motion enabled, Blender distributes the total downward angle over the first third of the bones
and the total upward angle over the rest. Both values are nonnegative degrees added to the source pose.
Each bend eases in and out. The pose bake moves the mesh and shape keys with their existing skin weights
before fitting and chain resampling. Omitting the list preserves the source pose.
`adapt-report.json` records each strand's signed increments in `rest_curve.strands[].angles_deg` (positive lifts),
plus the source root, last joint and bone endpoint in metres. A pointed mesh can extend past the last joint.

## Commands
| Command | Does |
|---|---|
| `setup [STEP] [--apply]` | puts the first-build prerequisites in place one step at a time. No step: the plan (done, ready, waiting on you, blocked). A step without `--apply` only says what it would do. Steps: `local-config` (writes `workspace/local.json` from detection; `--game-dir`, `--ue-root`, `--blender` for what is not found), `template` (verifies and extracts the zip into a fresh project, optionally copying it from `--from PATH`), `ue4ss`, `csl` (reversible installs from the downloaded zips, `--zip` if several), `probe` (installs the DadmodProbe), `usmap` (takes the mapping file the probe wrote), `ue-asset-cli` (builds it), `manifest` (generates the skeleton manifest from the game's own files). Installs into the game folder refuse to run while the game is open and are undone with `dadmod uninstall archive-<id>` (`archive-ue4ss`, `archive-csl`, `archive-probe`) |
| `doctor [--json]` | setup checklist of 12 items (game and build, Unreal 5.8.4, Visual Studio 2022 C++ build tools, Blender, .NET SDK, Python, template zip, UE4SS, slot loader, mapping file, ue-asset-cli, skeleton manifest): what is in place, what is missing, who acts (you or the agent after asking) and a link. Works without `workspace/local.json` by detecting what it can; read-only. Exit 0 when everything except the slot-mode items is in place. Pinned downloads and links: `assets/prerequisites.json` |
| `prepare CONFIG` | patches the authoring project (plugins, cook folders, gameplay tag) and rebuilds the editor when needed |
| `build CONFIG [--stages ...] [--skip-build]` | runs the stages |
| `qa CONFIG` | offline checks of the last build and the in-game test list (`build/<Name>/qa.json`) |
| `preview CONFIG [--faces auto/FILE] [--source]` | face close-ups; body renders come from the blender stage |
| `install CONFIG [--dry-run]`, `verify NAME`, `status`, `uninstall NAME [--dry-run] [--force]` | reversible installs |
| `install-archive ID ZIP --dest-subdir REL`, `install-dir ID DIR --dest-subdir REL` | reversible installs of third-party files the owner downloaded |
| `logs [--json]` | the newest game run: mods mounted, warnings and errors about our packages, crash, errors new since the run before, DadmodProbe output |
| `deps show/record/check NAME` | game assets and class layouts a mod depends on; baseline and comparison after a game update (dad-game-update) |
| `inspect ...` | game, mod and engine lookups (see the dad-asset-inspect skill) |
| `publish-check [--strict] [--history]` | scans the repository for content that must not be published, including the names of the avatars in `workspace/configs/` and `workspace/source/`; `--history` also scans every commit |
