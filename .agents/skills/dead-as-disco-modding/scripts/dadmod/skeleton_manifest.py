"""Build a machine-readable skeleton manifest from CUE4Parse dumps.

Inputs (produced by ue-asset-cli, kept local in the gitignored workspace):
  --refskel       refskel.json  (ue-asset-cli refskel: mesh + skeleton reference poses)
  --skeleton-json SKEL_Humanoid.json (ue-asset-cli json: BoneTree retarget modes, virtual bones, sockets)
  --mesh-json     optional SkeletalMesh json(s) for materials/physics/post-process AnimBP
Output: JSON manifest with bones (index, parent, local + component-space TRS), retarget modes,
virtual bones, sockets, retarget source names, per-mesh bone subsets and ref-pose deltas vs the skeleton.
The manifest contains only structural data (names/transforms), no mesh geometry or textures.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from dadmod.ue_math import world_transforms, q_angle_deg  # noqa: E402


def _first_export(doc, type_name):
    for objs in doc.values():
        if isinstance(objs, list):
            for o in objs:
                if o.get("Type") == type_name:
                    return o
    return None


def build(refskel, skel_json, mesh_jsons):
    skel_key = next(k for k, v in refskel.items() if v["type"] == "Skeleton")
    skel_bones = refskel[skel_key]["bones"]
    skel_world = world_transforms(skel_bones)
    skel_exp = _first_export(skel_json, "Skeleton")
    tree = skel_exp["Properties"].get("BoneTree", [])
    modes = [(tree[i].get("TranslationRetargetingMode", "EBoneTranslationRetargetingMode::Animation") if i < len(tree) else "EBoneTranslationRetargetingMode::Animation").split("::")[-1] for i in range(len(skel_bones))]
    bones = []
    for b, w, m in zip(skel_bones, skel_world, modes):
        bones.append({
            "index": b["index"], "name": b["name"], "parent": b["parent"],
            "parent_name": skel_bones[b["parent"]]["name"] if b["parent"] >= 0 else None,
            "local": {"rotation": b["rotation"], "translation": b["translation"], "scale": b["scale"]},
            "component": {"rotation": list(w[0]), "translation": list(w[1])},
            "translation_retargeting": m,
        })
    meshes = {}
    by_name = {b["name"]: b for b in bones}
    for k, v in refskel.items():
        if v["type"] != "SkeletalMesh":
            continue
        mw = world_transforms(v["bones"])
        deltas = []
        for mb, w in zip(v["bones"], mw):
            sb = by_name.get(mb["name"])
            if sb is None:
                deltas.append({"name": mb["name"], "missing_in_skeleton": True})
                continue
            st = sb["component"]["translation"]
            deltas.append({
                "name": mb["name"],
                "pos_delta_cm": round(sum((a - b) ** 2 for a, b in zip(w[1], st)) ** 0.5, 4),
                "rot_delta_deg": round(q_angle_deg(w[0], sb["component"]["rotation"]), 4),
            })
        meshes[k] = {
            "bone_count": v["bone_count"],
            "bones": [{"name": mb["name"], "parent": mb["parent"], "local": {"rotation": mb["rotation"], "translation": mb["translation"], "scale": mb["scale"]},
                       "component": {"rotation": list(w[0]), "translation": list(w[1])}} for mb, w in zip(v["bones"], mw)],
            "ref_pose_vs_skeleton": deltas,
        }
    mesh_info = {}
    for path in mesh_jsons:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        sm = _first_export(d, "SkeletalMesh")
        if not sm:
            continue
        p = sm.get("Properties", {})
        mesh_info[sm["Package"]] = {
            "skeleton": (p.get("Skeleton") or {}).get("ObjectPath"),
            "physics_asset": (p.get("PhysicsAsset") or {}).get("ObjectPath"),
            "post_process_anim_blueprint": (p.get("PostProcessAnimBlueprint") or {}).get("ObjectPath"),
            "material_slots": [{"slot": m.get("MaterialSlotName"), "material": (m.get("Material") or {}).get("ObjectPath")} for m in sm.get("SkeletalMaterials", [])],
        }
    return {
        "schema": "dadmod.skeleton-manifest/1",
        "skeleton": skel_exp["Package"],
        "bone_count": len(bones),
        "units": "Unreal centimetres, left-handed, Z-up; quaternions (x,y,z,w)",
        "bones": bones,
        "virtual_bones": skel_exp["Properties"].get("VirtualBones", []),
        "sockets": skel_exp["Properties"].get("Sockets", []),
        "retarget_sources": sorted(skel_exp.get("AnimRetargetSources", {}).keys()),
        "translation_retargeting_counts": {m: modes.count(m) for m in sorted(set(modes))},
        "meshes": meshes,
        "mesh_assets": mesh_info,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refskel", required=True)
    ap.add_argument("--skeleton-json", required=True)
    ap.add_argument("--mesh-json", action="append", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    with open(a.refskel, encoding="utf-8") as f:
        refskel = json.load(f)
    with open(a.skeleton_json, encoding="utf-8") as f:
        skel_json = json.load(f)
    m = build(refskel, skel_json, a.mesh_json)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=1)
    print(json.dumps({"out": a.out, "bones": m["bone_count"], "meshes": {k: v["bone_count"] for k, v in m["meshes"].items()}}))


if __name__ == "__main__":
    main()
