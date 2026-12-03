# Importing a Resonite package (.resonitepackage)

A `.resonitepackage` is a ZIP: `R-Main.record` points at a FrDT DataTree (the slot/component graph) and the
`Assets/<hash>` blobs (MeshX meshes, PNG/WebP/JPEG/PSD textures). The pipeline turns it into a rigged `.blend`
source, then builds it like any other avatar.

All three steps read Resonite's own libraries from a **local Resonite install** at run time; nothing from Resonite is
copied into this repository or the build outputs. Decoded data, dumps and the `.blend` stay in `workspace/source/<Name>/`.

1. **Decode** the package (DataTree JSON and unpacked assets) with the `resonitepackage-extract` skill:
   `python -I extract_resonitepackage.py decode <pkg> <out>/<Name>.datatree.json --unpacked-dir <out>/unpacked`
2. **Dump meshes** with `scripts/resonite/meshx_dump` (.NET; the target framework must match Resonite's runtime,
   currently net11.0):
   `dotnet build scripts/resonite/meshx_dump/MeshxDump.csproj -c Release -o workspace/tools/meshx_dump`
   `dotnet workspace/tools/meshx_dump/MeshxDump.dll <ResoniteDir> <out>/meshdump <out>/unpacked/Assets/<meshhash>...`
   Each mesh becomes `<hash>.json` (index) + `<hash>.bin`: positions, normals, tangents, UVs, bone bindings, bind
   poses, submeshes, sparse blendshape frames.
3. **Build the .blend**: `blender -b --factory-startup --python-exit-code 1 -P scripts/resonite/resonite_to_blend.py -- job.json`
   (`datatree`, `unpacked`, `meshdump`, `out_blend`, `report`, `textures`, optional `alpha_cull` = 0.5).

## What the builder does (and why)

| Step | Behaviour |
|---|---|
| Renderer selection | Only enabled Skinned/MeshRenderers whose whole slot chain is active: the outfit the avatar was saved in. |
| Rest pose | The saved slot transforms hold the pose at save time (often mid-animation), and skinning ignores the renderer transform, so each mesh has its own mesh space. Bone rest = parent rest @ bind(parent) @ inverse(bind(bone)), taken from a mesh that binds both. Root placement comes from the main body mesh; bones no mesh binds keep their saved local offset. Disagreements > 2 mm are reported. |
| Orientation | Resonite is left-handed Y-up; Blender (x, y, z) = (-x, -z, y). The rig is then squared up from left/right-named bones and root->head, so the avatar faces -Y, root at x = y = 0, lowest vertex at z = 0. Winding is chosen by agreement with the stored normals. |
| Shape keys | All blendshapes, with the renderer's current weights as values; `adapt_avatar.py` bakes the non-zero ones (body sliders, heels...). |
| Materials | XiexeToon / PBS_* / Unlit become Principled BSDF (base texture x colour as a Multiply node, normal map, emission map x colour, culling, blend mode) so the normal material extraction applies. |
| Alpha cull | The game's toon permutation has no texture opacity source, so triangles of Alpha/Cutout materials whose base texture is transparent at every sample (corners, centroid, midpoints) are removed; partially transparent ones remain and render opaque. |
| Topology | Degenerate triangles are dropped and `Mesh.validate()` runs before custom normals (Blender crashes setting custom normals on invalid meshes). |
| Report | `resonite-import-report.json`: meshes, rest-pose provenance, orientation, culled triangles, materials, DynamicBoneChain settings. |

Untested: multi-frame blendshapes (only the strongest frame is imported), MeshRenderer-only props, vertex colours
(ignored), materials other than the three families above (plain white with a warning).
