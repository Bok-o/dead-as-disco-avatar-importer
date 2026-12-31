# Troubleshooting

Symptoms as the owner reports them, the causes found so far, how to confirm, and the fix. Confirm the cause before
changing the build (dad-asset-inspect, build reports, renders), and check the research ledger for approaches that
already failed. Add a row when a new symptom and cause pair is confirmed.

## In game
| Symptom | Cause found before | Check | Fix |
|---|---|---|---|
| Skin and clothes near-black, hair fine | the toon permutation inherited from `MI_Charlie_Head` samples virtual textures; plain textures read as black | `dadmod qa` (FAIL "toon textures are virtual textures"); `inspect compare` Charlie's `T_Charlie_Body_BaseColor` with ours `--mod NAME --keys Properties` | `materials.toon_virtual_textures: true` (default), rebuild |
| Shading blotchy or darker than expected on some meshes | custom normals transformed twice | qa WARN "normals preserved"; adapt-report `normals` agree_src vs agree_out | normals are written once before export; if it recurs, check the normals step |
| Hair flies around, jitters or looks like broken bones | AnimDynamics chains with loose limits | ue report `post_process_abp.solver` | `physics.solver: kawaii` (default) with Charlie's settings |
| Hair too heavy, too stiff or too loose | settings differ from the game's | `inspect get /Game/Pagoda/Characters/Player/Meshes/PABP_Charlie "^(Damping\|Stiffness\|Gravity\|LimitAngle)$"` | tune `physics.kawaii`; Charlie's hair uses gravity 0, stiffness 0.025, damping 0.15 |
| Breasts or butt do not move, move too much, or clip | jiggle is off, no source bone was found, the source bone carries little skin weight (the swing barely shows), or the bounce settings do not suit the avatar | `dadmod qa` line "jiggle bones" (which bones, which sources); Blender warnings `jiggle ...`; vertex-group weights of the jiggle bone in `SK_<Name>_adapted.blend` | `jiggle.<region>.enabled: true`; name the source in `jiggle.<region>.bones`; raise `jiggle.<region>.weight_scale` for light weights; tune `jiggle.<region>.kawaii`: lower `damping` = more bounces, higher `stiffness` = firmer, `limit_angle` caps the swing, `world_damping_*` = how much it lags the body's movement |
| Hair passes through the head | no head collision | ue report `post_process_abp.collision` | `physics.head_collision: true` |
| One strand never moves | no spare skeleton chain was left for it | Blender warning "left rigid: no spare skeleton chain" | expected when the avatar has more strands than the skeleton has spare chains |
| No facial expressions | the game animates no face shapes (Charlie has none) | research ledger | `expressions.default` and `expressions.blink` |
| No blinking | no blink shape found, or blink disabled | qa "blink driver"; Blender report step `blink_sections`; ue report step `blink` | set `expressions.blink.morphs` to the avatar's blink shape(s) |
| Open and closed lids show at once, or the eyelids are missing | the blink copies are not being hidden: the AnimBlueprint's blink driver is missing or not running | qa "blink driver"; `inspect names NAME PABP_NAME --grep "ShowMaterialSection\|DadmodBlinkState"`; `dadmod preview` (the three states) | rebuild; if the driver is in the cooked AnimBlueprint, record the case in the ledger |
| Dark strands on the forehead or in the hair that stay put when the bangs swing | Charlie's hair cosmetic is still attached and copies the avatar's pose (ledger) | `inspect get /Game/Pagoda/Characters/Player/Meshes/PABP_Charlie_ATTACH_Head "CopyPose"` | `target.hide_attached_meshes` includes `Hair` (default; qa "game's attached meshes emptied"), rebuild; verified in game, Charlie keeps his hair after a Locker switch; renderer settings make no difference |
| After switching characters in the Locker, parts of the next character are missing (not yet reported) | hidden-section flags stay on the mesh component when the LOD count does not change; the blink driver clears them on its first update, a mod without the driver does not | which character was shown before; research ledger (hidden sections) | select another character and back, or restart; report it |
| Lids close too far or poke through when blinking | the resting face already narrows the eyes and the blink adds on top | `dadmod preview CONFIG` (sheet.png) | lower `expressions.blink.weight` (0.7 for a 0.3 eye-smile) |
| Charlie's glasses float on the avatar | the game's glasses prop bone | ue report `hide_bones` | `target.hide_bones` includes `head_prop_01` (default) |
| Avatar's own lenses opaque | lens material not routed to the game's glass material | `materials.json` slot names | `materials.glass_slots` regex |
| Cut-out parts (lace, hair cards) opaque | the toon permutation has no opacity source | Unreal warning "uses alpha" | fully transparent triangles are removed in Blender; partial alpha is not supported yet (see the ledger) |
| Face or body flashes grey or checkered while blinking; the game log says "missing bUsedWithMorphTargets" | blink method `morph`: the toon base material `MM_DiscoCharacterBase` lacks `bUsedWithMorphTargets`, and Unreal swaps sections deformed by an active morph to the default material | `dadmod qa` WARN "toon material allows morph targets"; `dadmod logs` | `expressions.blink.method` "sections" (the default) and rebuild |
| Mod gone from the Locker, crashes or looks different after a game update | the game changed something the mod depends on, or UE4SS / the slot loader broke | `dadmod doctor`, `dadmod deps check NAME`, `dadmod logs` | follow dad-game-update |
| No modded slot appears or the game hangs while loading after the Winter Lights update; `UE4SS.log` repeats "Was unable to find AOB for 'StaticConstructObject'" | Character Slots Loader 1.2 ships byte patterns for the older executable in `ue4ss/UE4SS_Signatures`; extracting 1.3 over it leaves them behind | that folder holds `StaticConstructObject.lua` or `FName_Constructor.lua` | uninstall 1.2 (`dadmod uninstall archive-csl`, or delete those two files), then install 1.3 |
| Character mounts and the slot loader finds it, but it never appears in the Locker | cooked from the unpatched template: the game's cosmetic classes moved to other script modules in Winter Lights | `dadmod check-imports NAME` lists missing imports | fresh `dadmod setup template --apply`, `dadmod prepare CONFIG`, full rebuild |
| Game hangs or crashes at startup with a D3D12 or PSO error | driver problem on some machines; happens without mods too | reproduce with mods uninstalled | launch with `-dx11` |

## Build and install
| Symptom | Cause found before | Fix |
|---|---|---|
| Install fails with WinError 32 (file in use) | the game is running and locks `.ucas`/`.utoc` | close the game, run install again (it resumes) |
| "Texture import failed" in Unreal | packed images were WebP or JPEG saved under .png | fixed: textures are re-encoded as real PNG |
| Blender crashes in `normals_split_custom_set` | degenerate or duplicate faces | fixed: degenerate triangles are dropped and the mesh validated before normals are set |
| Resonite avatar in an odd pose or away from the origin | slot transforms are the pose at save time; absolute bind poses live in unrelated mesh spaces | handled by the importer (parent-relative bind poses); check `resonite-import-report.json` |
| "could not create AnimBlueprint (does the asset already exist?)" | stale asset in the authoring project | the unreal stage resets the destination folder; rerun `--stages unreal` |
| Editor build fails: "Unable to build while Live Coding is active" | an Unreal editor or game with Live Coding is open; UnrealBuildTool refuses every editor build for that engine as described in `HotReload.cs` (read for 5.7; re-check for 5.8) | close that editor (ask the owner if it is theirs), rerun |
| A plugin's nodes or components are missing from cooked assets although the cook succeeded | a `.uplugin` that declares another `EngineVersion` is skipped by unattended runs: "Skipping load of" in the cook log from `PluginManager.cpp` (read for 5.7; re-check for 5.8) | remove `EngineVersion` from the `.uplugin`; `dadmod qa` checks the cook log |
| Authoring project assets fail to load after opening it in another editor | the assets were saved by a newer engine | restore them from a fresh `dadmod prepare` or rebuild; open the project only with `ue_root` |
| `python -I -m dadmod`: "No module named dadmod" | isolated mode drops the working directory from the path | run `python -m dadmod` from `scripts/` |
