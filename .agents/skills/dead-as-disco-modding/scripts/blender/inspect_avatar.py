"""Inspect a humanoid avatar file and write a machine-readable JSON report.

Usage (headless):
  blender -b --factory-startup --python-exit-code 1 -P inspect_avatar.py -- <input> <report.json>

Supports .glb/.gltf/.vrm/.fbx/.blend (.vrm is glTF binary and goes through the glTF importer). Never modifies the input.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector


def import_file(path: Path) -> None:
    ext = path.suffix.lower()
    if ext == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(path))
    elif ext in (".glb", ".gltf", ".vrm"):  # the VRM add-on is absent under --factory-startup
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif ext == ".fbx":
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.fbx(filepath=str(path))
    else:
        raise ValueError(f"unsupported input format: {ext}")


def r(v, n=5):
    return [round(float(x), n) for x in v]


def armature_report(obj: bpy.types.Object) -> dict:
    arm = obj.data
    mw = obj.matrix_world
    bones = []
    for b in arm.bones:
        head = mw @ b.head_local
        tail = mw @ b.tail_local
        bones.append({
            "name": b.name,
            "parent": b.parent.name if b.parent else None,
            "head": r(head), "tail": r(tail),
            "length": round((tail - head).length, 5),
            "deform": b.use_deform,
            "children": len(b.children),
        })
    return {
        "object": obj.name,
        "data": arm.name,
        "matrix_world": [r(row) for row in mw],
        "bone_count": len(bones),
        "roots": [b.name for b in arm.bones if b.parent is None],
        "bones": bones,
    }


def material_report(mat: bpy.types.Material) -> dict:
    info = {"name": mat.name, "blend_method": getattr(mat, "blend_method", None),
            "use_backface_culling": mat.use_backface_culling, "textures": [], "principled": None}
    if mat.use_nodes and mat.node_tree:
        for node in mat.node_tree.nodes:
            if node.type == "TEX_IMAGE" and node.image:
                links = [f"{l.to_node.name}.{l.to_socket.name}" for out in node.outputs for l in out.links]
                info["textures"].append({
                    "node": node.name, "image": node.image.name,
                    "size": list(node.image.size), "colorspace": node.image.colorspace_settings.name,
                    "packed": node.image.packed_file is not None, "filepath": node.image.filepath,
                    "links": links,
                })
            if node.type == "BSDF_PRINCIPLED":
                p = {}
                for key in ("Base Color", "Metallic", "Roughness", "Alpha", "Emission Strength"):
                    s = node.inputs.get(key)
                    if s is not None:
                        p[key] = {"linked": s.is_linked,
                                  "value": r(s.default_value) if hasattr(s.default_value, "__len__") else round(float(s.default_value), 4)}
                info["principled"] = p
    return info


def mesh_report(obj: bpy.types.Object, depsgraph) -> dict:
    me = obj.data
    ev = obj.evaluated_get(depsgraph)
    em = ev.to_mesh()
    em.calc_loop_triangles()
    tris = len(em.loop_triangles)
    ev.to_mesh_clear()
    mw = obj.matrix_world
    corners = [mw @ Vector(c) for c in obj.bound_box]
    groups = [g.name for g in obj.vertex_groups]
    # vertices with no weights / max influences
    unweighted = 0
    max_inf = 0
    for v in me.vertices:
        n = sum(1 for g in v.groups if g.weight > 1e-4)
        max_inf = max(max_inf, n)
        if n == 0:
            unweighted += 1
    arm_mods = [m.object.name for m in obj.modifiers if m.type == "ARMATURE" and m.object]
    return {
        "object": obj.name, "data": me.name,
        "parent": obj.parent.name if obj.parent else None,
        "parent_bone": obj.parent_bone or None,
        "vertices": len(me.vertices), "triangles": tris,
        "materials": [s.material.name if s.material else None for s in obj.material_slots],
        "uv_layers": [uv.name for uv in me.uv_layers],
        "color_attributes": [c.name for c in me.color_attributes],
        "shape_keys": [k.name for k in me.shape_keys.key_blocks] if me.shape_keys else [],
        "vertex_groups": len(groups),
        "vertex_group_names": groups,
        "unweighted_vertices": unweighted,
        "max_influences": max_inf,
        "armature_modifiers": arm_mods,
        "modifiers": [m.type for m in obj.modifiers],
        "bounds_min": r([min(c[i] for c in corners) for i in range(3)]),
        "bounds_max": r([max(c[i] for c in corners) for i in range(3)]),
        "has_custom_normals": me.has_custom_normals,
    }


def main(argv: list[str]) -> int:
    src, out = Path(argv[0]), Path(argv[1])
    import_file(src)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    scene = bpy.context.scene
    objs = list(scene.objects)
    meshes = [o for o in objs if o.type == "MESH"]
    arms = [o for o in objs if o.type == "ARMATURE"]
    allpts = []
    for o in meshes:
        allpts += [o.matrix_world @ Vector(c) for c in o.bound_box]
    bmin = [min(p[i] for p in allpts) for i in range(3)] if allpts else [0, 0, 0]
    bmax = [max(p[i] for p in allpts) for i in range(3)] if allpts else [0, 0, 0]
    report = {
        "source": str(src), "blender": bpy.app.version_string,
        "unit_system": scene.unit_settings.system, "unit_scale": scene.unit_settings.scale_length,
        "object_counts": {t: sum(1 for o in objs if o.type == t) for t in sorted({o.type for o in objs})},
        "bounds_min": r(bmin), "bounds_max": r(bmax),
        "height_z": round(bmax[2] - bmin[2], 4),
        "objects": [{"name": o.name, "type": o.type, "parent": o.parent.name if o.parent else None,
                     "location": r(o.location), "rotation_euler_deg": r([math.degrees(a) for a in o.rotation_euler], 3),
                     "scale": r(o.scale)} for o in objs],
        "armatures": [armature_report(a) for a in arms],
        "meshes": [mesh_report(m, depsgraph) for m in meshes],
        "materials": [material_report(m) for m in bpy.data.materials if m.users],
        "images": [{"name": i.name, "size": list(i.size), "colorspace": i.colorspace_settings.name,
                    "packed": i.packed_file is not None} for i in bpy.data.images if i.users],
        "actions": [a.name for a in bpy.data.actions],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    print(f"[inspect_avatar] wrote {out}: {len(meshes)} meshes, {len(arms)} armatures, height {report['height_z']}")
    return 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    sys.exit(main(args))
