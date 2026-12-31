"""Headless Blender stage: adapt an arbitrary humanoid avatar onto the Dead as Disco SKEL_Humanoid rig.

Usage:
  blender -b --factory-startup --python-exit-code 1 -P adapt_avatar.py -- <job.json>

job.json (written by dadmod orchestrator) keys:
  source              path to working copy of the avatar (.glb/.gltf/.vrm/.fbx/.blend)
  out_dir             output directory (FBX, textures, reports)
  skeleton_manifest   path to skeleton-manifest.json (dadmod.skeleton_manifest)
  reference_mesh      substring selecting the reference mesh in the manifest (default SK_Charlie_Body)
  extra_target_bones  extra SKEL_Humanoid bones to include in the output rig (ancestors auto-added)
  cleanup             {exclude_objects:[glob], drop_unattached_meshes:bool, drop_hidden:bool}
  rig                 {bone_map:{charlie_bone: source_bone}, extra_bone_map:{source_glob: target_bone},
                       chain_split:bool, max_influences:int, align_spine:bool}
  fit                 {scale: "source"|"match_height"|float, bake_active_shape_keys:bool}
  secondary           {anchors:[target_bone], rest_curve:[{root, profile, dip_deg, lift_deg}], kawaii:{...}}
  morphs              {include:[glob], exclude:[glob]}
  jiggle              {breast|butt: {enabled:bool, bones:{target_bone: source_bone}, weight_scale:float, kawaii:{...}}}: soft-body bones mapped
                       onto def_breast_* / def_buttock_* and simulated as single-bone KawaiiPhysics chains
  output_name         base name for exported files

Design (see references/skeletal-adaptation.md):
  1. import + cleanup, 2. bake the current pose into rest with an exact numpy LBS (shape keys included),
  3. detect humanoid roles, 4. FK-fit the source limbs to the reference A-pose,
  5. build the target armature with the reference's exact component-space rotations and
     avatar-derived joint positions, 6. remap weights (+ optional twist/spine chain split), 7. export FBX.
"""
import bpy
import fnmatch
import hashlib
import json
import math
import os
import re
import sys
import time

import numpy as np
from mathutils import Matrix, Quaternion, Vector

T0 = time.time()
REPORT = {"warnings": [], "steps": []}


def log(msg):
    print(f"[adapt {time.time() - T0:6.1f}s] {msg}", flush=True)


def warn(msg):
    REPORT["warnings"].append(msg)
    log("WARNING " + msg)


def step(name, **data):
    REPORT["steps"].append({"step": name, **data})
    log(name + (" " + json.dumps(data)[:300] if data else ""))


# ----------------------------------------------------------------------------- job
argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if not argv:
    raise SystemExit("usage: adapt_avatar.py -- <job.json>")
with open(argv[0], encoding="utf-8") as f:
    JOB = json.load(f)
OUT = os.path.abspath(JOB["out_dir"])
os.makedirs(OUT, exist_ok=True)
CLEAN = {"exclude_objects": [], "drop_unattached_meshes": True, "drop_hidden": False, **JOB.get("cleanup", {})}
RIG = {"bone_map": {}, "extra_bone_map": {}, "chain_split": True, "max_influences": 8, "align_spine": False, **JOB.get("rig", {})}
FIT = {"scale": "match_pelvis", "bake_active_shape_keys": True, **JOB.get("fit", {})}
MORPHS = {"include": ["*"], "exclude": [], **JOB.get("morphs", {})}
NAME = JOB.get("output_name", "Avatar")

# ----------------------------------------------------------------------------- reference skeleton
with open(JOB["skeleton_manifest"], encoding="utf-8") as f:
    MAN = json.load(f)
ref_key = next(k for k in MAN["meshes"] if JOB.get("reference_mesh", "SK_Charlie_Body") in k)
SKEL = {b["name"]: b for b in MAN["bones"]}
S = Matrix(((1, 0, 0), (0, -1, 0), (0, 0, 1)))  # Unreal <-> Blender handedness mirror (Y)


def ue_rot_to_bl(q):
    x, y, z, w = q
    return (S @ Quaternion((w, x, y, z)).to_matrix() @ S)


def ue_pos_to_bl(t):
    return Vector((t[0] * 0.01, -t[1] * 0.01, t[2] * 0.01))


target_names = [b["name"] for b in MAN["meshes"][ref_key]["bones"]]
# jiggle regions: the avatar's soft-body bones take these skeleton bones (def_breast_* are in SKEL_Humanoid but in none of
# Charlie's meshes; def_buttock_* are in SK_Charlie_Body). Rest rotations stay the skeleton's, so animations that key the
# bones still line up; only the joint positions move to the avatar.
JIGGLE_REGIONS = {"breast": ("def_breast_l", "def_breast_r"), "butt": ("def_buttock_l", "def_buttock_r")}
JIG = {r: {"enabled": False, "bones": {}, "kawaii": {}, **((JOB.get("jiggle") or {}).get(r) or {})} for r in JIGGLE_REGIONS}
for extra in list(JOB.get("extra_target_bones", [])) + [t for r, c in JIG.items() if c["enabled"] for t in JIGGLE_REGIONS[r]]:
    chain = []
    n = extra
    while n and n not in target_names:
        chain.append(n)
        n = SKEL[n]["parent_name"]
    target_names += reversed(chain)
target_names.sort(key=lambda n: SKEL[n]["index"])  # parent-before-child, skeleton order
REF = {n: {"pos": ue_pos_to_bl(SKEL[n]["component"]["translation"]), "rot": ue_rot_to_bl(SKEL[n]["component"]["rotation"]),
           "parent": SKEL[n]["parent_name"]} for n in target_names}
step("reference", mesh=ref_key, target_bones=len(target_names))

# ----------------------------------------------------------------------------- import
src = os.path.abspath(JOB["source"])
ext = os.path.splitext(src)[1].lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=src)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=src)
    elif ext == ".vrm":  # VRM is a glTF binary container; import its glTF content (VRM extensions ignored)
        import shutil
        tmp = os.path.join(OUT, "_vrm_as.glb")
        shutil.copyfile(src, tmp)
        bpy.ops.import_scene.gltf(filepath=tmp)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=src, automatic_bone_orientation=False, ignore_leaf_bones=True)
    else:
        raise SystemExit(f"unsupported source format {ext}")
bpy.context.view_layer.update()
if bpy.context.object and bpy.context.object.mode != "OBJECT":
    bpy.ops.object.mode_set(mode="OBJECT")
step("import", source=os.path.basename(src), objects=len(bpy.data.objects))

# ----------------------------------------------------------------------------- cleanup


def armature_of(obj):
    for m in obj.modifiers:
        if m.type == "ARMATURE" and m.object:
            return m.object
    if obj.parent and obj.parent.type == "ARMATURE" and obj.parent_type == "ARMATURE":
        return obj.parent  # legacy armature parenting deforms through the vertex groups without a modifier
    return None


def has_armature_ancestor(obj):
    p = obj.parent
    while p:
        if p.type == "ARMATURE":
            return True
        p = p.parent
    return False


# a .blend can hold objects outside the active view layer (excluded collections, other scenes): only what the view layer
# shows is the avatar; outside objects stay only as parents or deforming rigs of shown ones
VL = {o.name for o in bpy.context.view_layer.objects}
need = set()
for o in [o for o in bpy.data.objects if o.name in VL]:
    for x in (o, armature_of(o)):
        while x and x.name not in need:
            need.add(x.name)
            x = x.parent
removed = []
for obj in list(bpy.data.objects):
    reason = None
    if obj.name not in VL:
        if obj.name not in need:
            reason = "outside the active view layer"
    elif any(fnmatch.fnmatchcase(obj.name, g) for g in CLEAN["exclude_objects"]):
        reason = "excluded by config"
    elif obj.type == "MESH" and len(obj.data.polygons) == 0:
        reason = "no faces"
    elif obj.type == "MESH" and CLEAN["drop_unattached_meshes"] and not armature_of(obj) and not has_armature_ancestor(obj):
        reason = "not attached to any armature"
    elif CLEAN["drop_hidden"] and obj.type == "MESH" and (obj.hide_render or obj.hide_get()):
        reason = "hidden"
    if reason:
        removed.append({"object": obj.name, "type": obj.type, "reason": reason})
        bpy.data.objects.remove(obj, do_unlink=True)
step("cleanup", removed=removed)
meshes = [o for o in bpy.data.objects if o.type == "MESH" and o.name in VL]
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
if not meshes or not arms:
    raise SystemExit("no skinned meshes / armatures left after cleanup")
# objects sharing one mesh datablock would get every per-object edit (bake, fit, unit scale) once per user
for o in meshes:
    if o.data.users > 1:
        o.data = o.data.copy()

SEC = {"enabled": True, "anchors": ["head"], "min_bones": 2, "max_chains": 10, "min_weight": 1.0,
       "exclude": ["*eye*", "*jaw*", "*tongue*", "*teeth*", "*tooth*", "*lid*", "*brow*", "*mouth*", "*lip*", "*cheek*",
                   "*nose*", "*scalp*", "*_end", "*_end.*", "*root*"],
       **JOB.get("secondary", {})}


def excluded_bone(name):
    return any(fnmatch.fnmatchcase(name.lower(), p.lower()) for p in SEC["exclude"])


def bend_strand(curve, used):
    """Pose a linear source strand before the ordinary pose, shape key and normal bake."""
    if curve["profile"] != "s_curve":
        raise ValueError(f"unknown rest_curve profile: {curve['profile']}")
    root = curve["root"]
    matches = [arm for arm in arms if root in arm.pose.bones]
    if len(matches) != 1:
        raise ValueError(f"rest_curve {root!r}: expected one source armature, found {len(matches)}")
    arm = matches[0]
    chain = [arm.pose.bones[root]]
    while True:
        children = [b for b in chain[-1].children if not excluded_bone(b.name)]
        if not children:
            break
        if len(children) > 1:
            raise ValueError(f"rest_curve {root!r}: strand branches at {chain[-1].name}")
        chain.append(children[0])
    if len(chain) < 2 or excluded_bone(root):
        raise ValueError(f"rest_curve {root!r}: need at least two non-excluded source bones")
    for bone in chain:
        key = (arm.name, bone.name)
        if key in used:
            raise ValueError(f"rest_curve {root!r}: overlapping strands at {bone.name}")
        used.add(key)

    # Positive rotation around this lateral axis lifts a rearward strand even on a yawed rig.
    world = arm.matrix_world.copy()
    inv = world.inverted()
    original = [world @ b.matrix for b in chain]
    axis = (original[-1].translation - original[0].translation).cross(Vector((0, 0, 1)))
    if axis.length < 1e-6:
        raise ValueError(f"rest_curve {root!r}: no horizontal direction for the bend plane")
    axis.normalize()
    split = max(1, round(len(chain) / 3))
    transform = Matrix.Identity(4)
    angles = {}
    for i, bone in enumerate(chain):
        # Differences of smoothstep partition each total with eased starts and ends.
        if i < split:
            j, count, total = i, split, -curve["dip_deg"]
        else:
            j, count, total = i - split, len(chain) - split, curve["lift_deg"]
        a, b = j / count, (j + 1) / count
        angle = total * (b * b * (3 - 2 * b) - a * a * (3 - 2 * a))
        pivot = original[i].translation
        transform = transform @ Matrix.Translation(pivot) @ Matrix.Rotation(math.radians(angle), 4, axis) @ Matrix.Translation(-pivot)
        target = inv @ transform @ original[i]
        bone.matrix = target
        # Blender converts the next matrix relative to the evaluated parent.
        bpy.context.view_layer.update()
        if abs(bone.matrix.to_quaternion().dot(target.to_quaternion())) < 1 - 1e-6:
            raise ValueError(f"rest_curve {root!r}: could not pose {bone.name}, check constraints")
        angles[bone.name] = round(angle, 6)
    return {**curve, "angles_deg": angles, "root_m": list(world @ chain[0].head),
            "tip_joint_m": list(world @ chain[-1].head), "tip_end_m": list(world @ chain[-1].tail)}


if SEC["enabled"] and SEC.get("rest_curve"):
    curved_bones = set()
    step("rest_curve", strands=[bend_strand(curve, curved_bones) for curve in SEC["rest_curve"]])

# ----------------------------------------------------------------------------- source bones (posed world)
SRC = {}  # bone name -> {arm, parent, head(world Vector), tail, A(world skin matrix 4x4 np)}
for arm in arms:
    mw = arm.matrix_world
    for pb in arm.pose.bones:
        name = pb.name if pb.name not in SRC else f"{arm.name}:{pb.name}"
        if name != pb.name:
            warn(f"duplicate bone name {pb.name} in {arm.name}; renamed {name}")
        SRC[name] = {
            "arm": arm.name, "bone": pb.name,
            "parent": pb.parent.name if pb.parent else None,
            "head": (mw @ pb.matrix).translation.copy(), "tail": mw @ pb.tail,
            "deform": pb.bone.use_deform,
            "A": np.array(mw @ pb.matrix @ pb.bone.matrix_local.inverted() @ mw.inverted()),
        }
def bone_key(arm_name, bone):
    return bone if SRC.get(bone, {}).get("arm") == arm_name else f"{arm_name}:{bone}"


# armature objects parented to a bone of another armature: record that bone (as a SRC key) as their roots' parent
ARM_PARENT_BONE = {}
for arm in arms:
    pk = bone_key(arm.parent.name, arm.parent_bone) if arm.parent and arm.parent_type == "BONE" else None
    ARM_PARENT_BONE[arm.name] = pk if pk in SRC else None


def parent_of(name):
    b = SRC[name]
    if b["parent"]:
        return bone_key(b["arm"], b["parent"])
    return ARM_PARENT_BONE.get(b["arm"])  # may be None (orphan root)


# ----------------------------------------------------------------------------- bake active shape keys + pose into rest
def shape_coords(obj):
    me = obj.data
    n = len(me.vertices)
    keys = {}
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks:
            a = np.empty(n * 3, dtype=np.float64)
            kb.data.foreach_get("co", a)
            keys[kb.name] = a.reshape(n, 3)
    base = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", base)
    return base.reshape(n, 3), keys


def source_weights(obj):
    """Per-vertex list of (source bone key, weight) for deforming groups."""
    arm = armature_of(obj)
    names = {g.index: g.name for g in obj.vertex_groups}
    rows = []
    if arm is None:
        # rigid mesh: weight fully to the parent bone, or to the nearest ancestor bone through empties
        k, o = None, obj
        while o.parent and k is None:
            if o.parent.type == "ARMATURE" and o.parent_type == "BONE" and o.parent_bone:
                k = bone_key(o.parent.name, o.parent_bone)
            o = o.parent
        if k is None:
            warn(f"{obj.name}: rigid mesh without parent bone; weights assigned to nearest joint")
        for _ in obj.data.vertices:
            rows.append([(k, 1.0)] if k else [])
        return rows
    others = [m.type for m in obj.modifiers if m.type != "ARMATURE"]
    if others:
        warn(f"{obj.name}: non-armature modifiers ignored: {others}")
    for v in obj.data.vertices:
        r = []
        for g in v.groups:
            if g.weight <= 0:
                continue
            k = bone_key(arm.name, names[g.group])
            if k in SRC and SRC[k]["deform"]:
                r.append((k, g.weight))
        rows.append(r)
    return rows


def per_vertex_matrix(rows, mats, fallback):
    n = len(rows)
    M = np.empty((n, 4, 4))
    for i, r in enumerate(rows):
        tot = sum(w for _, w in r)
        if tot <= 1e-4:
            M[i] = fallback
        else:
            acc = np.zeros((4, 4))
            for k, w in r:
                acc += (w / tot) * mats[k]
            M[i] = acc
    return M


def apply_h(M, P):
    return np.einsum("nij,nj->ni", M[:, :3, :3], P) + M[:, :3, 3]


def normal_agreement(me, start=0, stop=None):
    """Fraction of corners whose normal points to the same side as its face (source avatars are ~0.99).
    start/stop restrict it to a range of corners (the blink copies are appended after the original corners)."""
    ln = np.empty(len(me.loops) * 3); me.corner_normals.foreach_get("vector", ln)
    fn = np.empty(len(me.polygons) * 3); me.polygons.foreach_get("normal", fn)
    lt = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_total", lt)
    d = (ln.reshape(-1, 3) * np.repeat(fn.reshape(-1, 3), lt, axis=0)).sum(axis=1)[start:stop]
    return float((d > 0).mean()) if len(d) else 1.0


# default expression: chosen shape keys are switched on here and baked into the base mesh below (the game animates
# no face shapes, so this is the resting face; the blink added in Unreal plays on top of it)
EXPR_DEFAULT = {str(k): float(v) for k, v in ((JOB.get("expressions") or {}).get("default") or {}).items()}
expr_applied = {}
for obj in meshes:
    sk = obj.data.shape_keys
    if not sk or not EXPR_DEFAULT:
        continue
    for name, w in EXPR_DEFAULT.items():
        kb = sk.key_blocks.get(name)
        if kb is None or kb == sk.key_blocks[0]:
            continue
        kb.slider_min = min(kb.slider_min, w)
        kb.slider_max = max(kb.slider_max, w)
        kb.mute = False
        kb.value = w
        expr_applied.setdefault(name, []).append(obj.name)
if EXPR_DEFAULT:
    expr_missing = [n for n in EXPR_DEFAULT if n not in expr_applied]
    if expr_missing:
        warn(f"default expression: shape keys not found: {expr_missing}")
    step("default_expression", applied=expr_applied, missing=expr_missing)

NRM, ROT = {}, {}
bake_info = []
for obj in meshes:
    me = obj.data
    base, keys = shape_coords(obj)
    active = {}
    if me.shape_keys and (FIT["bake_active_shape_keys"] or EXPR_DEFAULT):
        basis_name = me.shape_keys.key_blocks[0].name
        rel = me.shape_keys.use_relative
        new_base = keys[basis_name].copy()
        for kb in me.shape_keys.key_blocks[1:]:
            if kb.value != 0 and not kb.mute and rel and (FIT["bake_active_shape_keys"] or kb.name in EXPR_DEFAULT):
                ref = keys[kb.relative_key.name]
                new_base += kb.value * (keys[kb.name] - ref)
                active[kb.name] = kb.value
        if active:
            delta = new_base - keys[basis_name]
            for k in keys:
                if k not in active:
                    keys[k] = keys[k] + delta
            for k in active:
                del keys[k]
            keys[basis_name] = new_base
            base = new_base
    rows = source_weights(obj)
    arm = armature_of(obj)
    mw = np.array(obj.matrix_world)
    mats = {k: SRC[k]["A"] @ mw for k in SRC} if arm else {k: mw for k in SRC}
    if arm is None and obj.parent_type == "BONE":
        # rigidly parented to a bone: matrix_world already includes the bone pose
        mats = {k: mw for k in SRC}
    M = per_vertex_matrix(rows, mats, mw)
    # verify our LBS against Blender's evaluation of the basis (shape keys zeroed)
    saved = {}
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks[1:]:
            saved[kb.name] = kb.value
            kb.value = 0.0
    dg = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(dg)
    em = ev.to_mesh()
    evp = np.array([obj.matrix_world @ v.co for v in em.vertices]) if len(em.vertices) == len(me.vertices) else None
    ev.to_mesh_clear()
    orig_base = shape_coords(obj)[1].get(me.shape_keys.key_blocks[0].name) if me.shape_keys else shape_coords(obj)[0]
    ours = apply_h(M, orig_base)
    err = float(np.abs(ours - evp).max()) if evp is not None else None
    if err is not None and err > 1e-3:
        warn(f"LBS bake mismatch {obj.name}: {err:.5f} m")
    # Normals: Blender stores custom normals relative to the surrounding faces, so moving vertices already drags them
    # along, and rewriting them after every stage compounds the error. Record the source corner normals once, collect
    # every per-vertex transform, and write the transformed normals a single time right before export.
    ln = np.empty(len(me.loops) * 3)
    me.corner_normals.foreach_get("vector", ln)
    NRM[obj.name] = {"corner": ln.reshape(-1, 3).copy(), "custom": bool(me.has_custom_normals), "loops": len(me.loops),
                     "agree_src": normal_agreement(me)}
    ROT[obj.name] = M[:, :3, :3].copy()
    # write baked coordinates
    newkeys = {k: apply_h(M, v) for k, v in keys.items()}
    newbase = apply_h(M, base)
    obj.parent = None
    obj.matrix_world = Matrix.Identity(4)
    for m in list(obj.modifiers):
        if m.type == "ARMATURE":
            obj.modifiers.remove(m)
    if me.shape_keys:
        for kb in list(me.shape_keys.key_blocks):
            if kb.name not in newkeys:
                obj.shape_key_remove(kb)
        for kb in me.shape_keys.key_blocks:
            kb.data.foreach_set("co", newkeys[kb.name].ravel())
            kb.value = 0.0
    me.vertices.foreach_set("co", newbase.ravel())
    me.update()
    obj["dad_src_weights"] = json.dumps(rows)
    NRM[obj.name]["baked_active"] = any(abs(v) >= 0.5 for v in active.values())
    bake_info.append({"mesh": obj.name, "verts": len(me.vertices), "shape_keys": len(newkeys), "baked_active_keys": active, "lbs_max_err_m": err})
step("bake_pose_to_rest", meshes=bake_info)

# ----------------------------------------------------------------------------- humanoid role detection
SIDE_L, SIDE_R = {"left", "l"}, {"right", "r"}
SKIP = {"end", "tip", "twist", "roll", "ik", "pole", "target", "ctrl", "helper", "nub", "breast", "hair", "skirt", "jacket", "eye", "collider", "bust"}
FINGERS = {"thumb": "thumb", "index": "index", "middle": "middle", "ring": "ring", "little": "pinky", "pinky": "pinky"}
CORE = {
    "hips": {"hips", "hip", "pelvis"},
    "neck": {"neck"}, "head": {"head"},
    "shoulder": {"shoulder", "clavicle", "collar", "collarbone"},
    "upperArm": {"arm", "upper arm", "upperarm", "up arm"},
    "lowerArm": {"elbow", "forearm", "fore arm", "lower arm", "lowerarm"},
    "hand": {"wrist", "hand"},
    "upperLeg": {"leg", "up leg", "upper leg", "upperleg", "thigh"},
    "lowerLeg": {"knee", "lower leg", "lowerleg", "calf", "shin"},
    "foot": {"ankle", "foot"},
    "toes": {"toe", "toes", "toe base", "ball"},
}
SPINEISH = re.compile(r"^(spine|chest|upper chest|torso)( ?\d+)?$")


def tokens(name):
    s = re.sub(r"\.\d{3}$", "", name.split(":")[-1])
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    s = re.sub(r"([A-Za-z])(\d)", r"\1 \2", s)
    s = s.lower()
    s = re.sub(r"^(mixamorig\d*|j bip|j_bip|bip\d*|def|valvebiped)[ _:.-]?", "", s)
    t = [x for x in re.split(r"[^a-z0-9]+", s) if x]
    t = [x for x in t if x not in ("j", "bip", "c")]
    return t


def classify(name):
    t = tokens(name)
    if not t or any(x in SKIP for x in t):
        return None
    side = "L" if any(x in SIDE_L for x in t) else "R" if any(x in SIDE_R for x in t) else None
    core_t = [x for x in t if x not in SIDE_L and x not in SIDE_R]
    for x in core_t:
        if x in FINGERS:
            return ("finger", side, FINGERS[x]) if side else None
    core = " ".join(core_t)
    core_nd = re.sub(r" ?\d+$", "", core)
    if side is None:
        if core_nd in CORE["hips"]:
            return ("hips", None, None)
        if core_nd in CORE["neck"]:
            return ("neck", None, None)
        if core_nd in CORE["head"]:
            return ("head", None, None)
        if SPINEISH.match(core):
            return ("spine", None, None)
        return None
    for role in ("shoulder", "upperArm", "lowerArm", "hand", "upperLeg", "lowerLeg", "foot", "toes"):
        if core in CORE[role] or core_nd in CORE[role]:
            return (role, side, core)
    return None


def depth(k):
    d = 0
    while k:
        k = parent_of(k)
        d += 1
    return d


def is_ancestor(a, b):
    k = parent_of(b)
    while k:
        if k == a:
            return True
        k = parent_of(k)
    return False


weight_count = {}
for o in meshes:
    for r in json.loads(o["dad_src_weights"]):
        for k, w in r:
            weight_count[k] = weight_count.get(k, 0) + 1

cands = {}
for k in SRC:
    c = classify(SRC[k]["bone"])
    if c:
        cands.setdefault(c, []).append(k)
# mixamo-style "Leg" = lower leg when an "UpLeg" exists on the same side
for side in ("L", "R"):
    ups = [c for c in cands if c[0] == "upperLeg" and c[1] == side]
    if any(c[2] in ("up leg", "upleg", "upper leg", "upperleg", "thigh") for c in ups):
        for c in [c for c in ups if c[2] == "leg"]:
            cands.setdefault(("lowerLeg", side, "leg"), []).extend(cands.pop(c))


def pick(keys):
    """primary = unsuffixed name, then most weighted vertices; aliases = co-located duplicates."""
    keys = sorted(keys, key=lambda k: (bool(re.search(r"\.\d{3}$", k)), -weight_count.get(k, 0), depth(k)))
    prim = keys[0]
    aliases = keys[1:]
    for k in aliases:
        dist = (SRC[k]["head"] - SRC[prim]["head"]).length
        if dist > 0.03:
            warn(f"alias {k} of {prim} is {dist:.3f} m away; weights still follow {prim}")
    return prim, aliases


ROLE = {}     # role id -> primary source bone key
ALIAS = {}    # source key -> role id
roles_by_kind = {}
for c, keys in cands.items():
    roles_by_kind.setdefault((c[0], c[1]), []).append((c, keys))
for (kind, side), lst in roles_by_kind.items():
    if kind in ("spine", "finger"):
        continue
    allk = [k for _, ks in lst for k in ks]
    prim, aliases = pick(allk)
    rid = kind if side is None else f"{kind}_{side}"
    ROLE[rid] = prim
    for a in [prim] + aliases:
        ALIAS[a] = rid
# fingers: order each (side, finger) chain by depth, dropping metacarpals for non-thumb if 4 bones
for (kind, side), lst in roles_by_kind.items():
    if kind != "finger":
        continue
    for c, keys in lst:
        finger = c[2]
        prims = {}
        for kk in keys:
            base = re.sub(r"\.\d{3}$", "", SRC[kk]["bone"])
            prims.setdefault(base, []).append(kk)
        chain = []
        for base, ks in prims.items():
            p, al = pick(ks)
            chain.append((depth(p), p, al))
        chain.sort()
        if len(chain) >= 4:
            chain = chain[-3:] if finger != "thumb" else chain[:3]
        for i, (_, p, al) in enumerate(chain[:3]):
            rid = f"{finger}{i + 1}_{side}"
            ROLE[rid] = p
            for a in [p] + al:
                ALIAS[a] = rid

# role -> target bone
T_OF = {
    "hips": "pelvis", "neck": "neck_01", "head": "head",
    **{f"{r}_{s}": f"{t}_{s.lower()}" for s in "LR" for r, t in (("shoulder", "clavicle"), ("upperArm", "upperarm"), ("lowerArm", "lowerarm"), ("hand", "hand"),
                                                                  ("upperLeg", "thigh"), ("lowerLeg", "calf"), ("foot", "foot"), ("toes", "ball"))},
    **{f"{f}{i}_{s}": f"{f}_0{i}_{s.lower()}" for s in "LR" for f in ("thumb", "index", "middle", "ring", "pinky") for i in (1, 2, 3)},
}
T_ROLE = {t: r for r, t in T_OF.items()}
# jiggle: source bone per jiggle target, from jiggle.<region>.bones, rig.bone_map, or by name (Boob_L, Breast.R, Butt_L ...)
JIGGLE_TOKENS = {"breast": {"breast", "breasts", "boob", "boobs", "bust", "oppai", "mune", "tit", "tits"},
                 "butt": {"butt", "butts", "buttock", "buttocks", "glute", "glutes", "gluteus", "ass", "bum", "oshiri"}}


def jiggle_source(region, side):
    found = []
    for k in SRC:
        t = tokens(SRC[k]["bone"])
        if not JIGGLE_TOKENS[region].intersection(t) or {"end", "tip", "nub"}.intersection(t) or k in ALIAS:
            continue
        sd = "l" if SIDE_L.intersection(t) else "r" if SIDE_R.intersection(t) else None
        if sd == side and weight_count.get(k, 0) > 0:
            found.append(k)
    return min(found, key=lambda k: (depth(k), -weight_count.get(k, 0))) if found else None


JIGGLE = []
for region, (t_l, t_r) in JIGGLE_REGIONS.items():
    if not JIG[region]["enabled"]:
        continue
    for tgt, side in ((t_l, "l"), (t_r, "r")):
        srcb = JIG[region]["bones"].get(tgt) or RIG["bone_map"].get(tgt) or jiggle_source(region, side)
        if srcb is None:
            warn(f"jiggle {region}: no source bone found for {tgt} (name it in jiggle.{region}.bones); no physics there")
            continue
        if srcb not in SRC:
            raise SystemExit(f"jiggle.{region}.bones: source bone {srcb} not found")
        RIG["bone_map"][tgt] = srcb
        JIGGLE.append({"region": region, "target": tgt, "source": srcb})
if JIGGLE:
    step("jiggle_bones", bones=[{"region": j["region"], "target": j["target"], "source": SRC[j["source"]]["bone"]} for j in JIGGLE])
# config overrides: bone_map {target_bone: source_bone}. A target that belongs to a role (thigh_l -> upperLeg_L) takes that
# role before the completeness check, so the map can rescue a failed detection; other targets become "user:<target>"
# roles, applied after the spine below.
for tgt, srcb in RIG["bone_map"].items():
    if srcb not in SRC:
        raise SystemExit(f"bone_map source bone {srcb} not found")
    rid = T_ROLE.get(tgt)
    if rid:
        for a in [a for a, r in ALIAS.items() if r == rid]:  # the detected bone and its aliases lose the role
            del ALIAS[a]
        ROLE[rid] = srcb
        ALIAS[srcb] = rid
missing = [r for r in ("hips", "neck", "head", "upperArm_L", "lowerArm_L", "hand_L", "upperArm_R", "lowerArm_R", "hand_R",
                       "upperLeg_L", "lowerLeg_L", "foot_L", "upperLeg_R", "lowerLeg_R", "foot_R") if r not in ROLE]
if missing:
    REPORT["candidates"] = {f"{c}": v for c, v in cands.items()}
    raise SystemExit(f"humanoid detection failed, missing roles {missing}; map them in rig.bone_map as "
                     f"{{target bone: source bone}} for targets {[T_OF[r] for r in missing]}")
# spine chain: bones strictly between hips and neck on the primary ancestry path
path = []
k = parent_of(ROLE["neck"])
while k and k != ROLE["hips"]:
    path.append(k)
    k = parent_of(k)
if k != ROLE["hips"]:
    raise SystemExit("neck is not a descendant of hips")
path.reverse()  # spine_lowest ... chest_top
spine_aliases = {}
for (kind, side), lst in roles_by_kind.items():
    if kind == "spine":
        for _, ks in lst:
            for kk in ks:
                for p in path:
                    if kk != p and (SRC[kk]["head"] - SRC[p]["head"]).length < 0.02 and tokens(SRC[kk]["bone"]) == tokens(SRC[p]["bone"]):
                        spine_aliases[kk] = p
# spine path -> spine_01..spine_04 (top of path always spine_04 = clavicle parent)
SPINE_T = ["spine_01", "spine_02", "spine_03", "spine_04"]
if len(path) == 0:
    raise SystemExit("no spine bones between hips and neck")
spine_assign = {}
if len(path) == 1:
    spine_assign[path[0]] = "spine_04"
else:
    spine_assign[path[0]] = "spine_01"
    spine_assign[path[-1]] = "spine_04"
    mid = path[1:-1]
    if len(mid) == 1:  # a single middle bone takes spine_02 or spine_03, whichever is nearer in relative height
        z0, z1 = SRC[path[0]]["head"].z, SRC[path[-1]]["head"].z
        rz = [REF[n]["pos"].z for n in SPINE_T]
        zz = rz[0] + (SRC[mid[0]]["head"].z - z0) / max(1e-6, z1 - z0) * (rz[3] - rz[0])
        spine_assign[mid[0]] = min(("spine_02", "spine_03"), key=lambda n: abs(REF[n]["pos"].z - zz))
    for i, p in enumerate(mid if len(mid) > 1 else []):  # bottom to top keeps the order monotonic
        if i < 2:
            spine_assign[p] = ("spine_02", "spine_03")[i]
        else:  # merged into the bone below
            spine_assign[p] = spine_assign[mid[i - 1]]
            warn(f"extra spine bone {p} merged into {spine_assign[p]}")
for i, p in enumerate(path):
    rid = f"spine{i}"
    ROLE[rid] = p
    ALIAS[p] = rid
    T_OF[rid] = spine_assign[p]
for a, p in spine_aliases.items():
    ALIAS[a] = ALIAS[p]
for tgt, srcb in RIG["bone_map"].items():
    if tgt not in T_ROLE:
        rid = f"user:{tgt}"
        ROLE[rid] = srcb
        ALIAS[srcb] = rid
        T_OF[rid] = tgt
ROLE = {r: k for r, k in ROLE.items() if T_OF.get(r) in REF}
# one source bone per target: the first, i.e. the lowest of merged spine bones; user bone_map entries (last) override
TGT_SRC = {}
for r, k in ROLE.items():
    if r.startswith("user:"):
        TGT_SRC[T_OF[r]] = k
    else:
        TGT_SRC.setdefault(T_OF[r], k)
step("humanoid_map", roles={r: ROLE[r] for r in sorted(ROLE)}, aliases={k: v for k, v in ALIAS.items() if ROLE.get(v) != k})

# ----------------------------------------------------------------------------- global orientation, scale, placement
J = {k: v["head"].copy() for k, v in SRC.items()}  # source joints (world, rest == baked pose)
up = (J[ROLE["head"]] - J[ROLE["hips"]]).normalized()
left = (J[ROLE["upperLeg_L"]] - J[ROLE["upperLeg_R"]])
fwd = left.cross(Vector((0, 0, 1))).normalized()   # F = L x U  with U = +Z
fwd_ref = Vector((0, -1, 0))  # reference faces Blender -Y (Unreal +Y)
yaw = math.atan2(fwd.x * fwd_ref.y - fwd.y * fwd_ref.x, fwd.x * fwd_ref.x + fwd.y * fwd_ref.y)
src_height = J[ROLE["head"]].z - min(J[ROLE["foot_L"]].z, J[ROLE["foot_R"]].z)
ref_height = REF["head"]["pos"].z - REF["foot_l"]["pos"].z
src_pelvis = J[ROLE["hips"]].z - min(J[ROLE["foot_L"]].z, J[ROLE["foot_R"]].z)
ref_pelvis = REF["pelvis"]["pos"].z - REF["foot_l"]["pos"].z
if FIT["scale"] == "match_height":
    scl = ref_height / src_height
elif FIT["scale"] == "match_pelvis":
    scl = ref_pelvis / src_pelvis
elif FIT["scale"] == "source":
    scl = 1.0
else:
    scl = float(FIT["scale"])
G = Matrix.Rotation(yaw, 4, "Z") @ Matrix.Diagonal((scl, scl, scl, 1.0))
hp = G @ J[ROLE["hips"]]
G = Matrix.Translation(Vector((REF["pelvis"]["pos"].x - hp.x, REF["pelvis"]["pos"].y - hp.y, 0))) @ G
step("orient", yaw_deg=round(math.degrees(yaw), 2), scale=round(scl, 5), mode=FIT["scale"], src_pelvis_m=round(src_pelvis, 4), ref_pelvis_m=round(ref_pelvis, 4), src_head_height_m=round(src_height, 4), ref_head_height_m=round(ref_height, 4))

# ----------------------------------------------------------------------------- FK pose fit to reference A-pose
ALIGN = {}  # role -> (child role or callable for source dir, ref bone, ref child)
for s in "LR":
    sl = s.lower()
    ALIGN.update({
        f"shoulder_{s}": (f"upperArm_{s}", f"clavicle_{sl}", f"upperarm_{sl}"),
        f"upperArm_{s}": (f"lowerArm_{s}", f"upperarm_{sl}", f"lowerarm_{sl}"),
        f"lowerArm_{s}": (f"hand_{s}", f"lowerarm_{sl}", f"hand_{sl}"),
        f"hand_{s}": (f"middle1_{s}", f"hand_{sl}", f"middle_01_{sl}"),
        f"upperLeg_{s}": (f"lowerLeg_{s}", f"thigh_{sl}", f"calf_{sl}"),
        f"lowerLeg_{s}": (f"foot_{s}", f"calf_{sl}", f"foot_{sl}"),
        f"foot_{s}": (f"toes_{s}", f"foot_{sl}", f"ball_{sl}"),
    })
    for f in ("thumb", "index", "middle", "ring", "pinky"):
        ALIGN[f"{f}1_{s}"] = (f"{f}2_{s}", f"{f}_01_{sl}", f"{f}_02_{sl}")
        ALIGN[f"{f}2_{s}"] = (f"{f}3_{s}", f"{f}_02_{sl}", f"{f}_03_{sl}")
if RIG["align_spine"]:
    ALIGN["neck"] = ("head", "neck_01", "head")

order = sorted(SRC, key=depth)
F = {}  # source key -> 4x4 fit matrix (world rest -> fitted)
fit_log = {}


def palm_lateral(side, Fm):
    a, b = ROLE.get(f"index1_{side}"), ROLE.get(f"pinky1_{side}")
    if not a or not b:
        return None
    return (Fm(a) @ J[a]) - (Fm(b) @ J[b])


for k in order:
    pk = parent_of(k)
    Fp = F[pk] if pk else G
    rid = ALIAS.get(k)
    if rid is None or ROLE.get(rid) != k or rid not in ALIGN or ALIGN[rid][0] not in ROLE:
        F[k] = F[ROLE[rid]] if (rid and ROLE.get(rid) in F and ROLE[rid] != k) else Fp
        continue
    child_r, rb, rc = ALIGN[rid]
    if rb not in REF or rc not in REF:
        F[k] = Fp
        continue
    p_old = J[k]
    p_new = Fp @ p_old
    c_new = Fp @ J[ROLE[child_r]]
    d = c_new - p_new
    t = REF[rc]["pos"] - REF[rb]["pos"]
    if d.length < 0.005 or t.length < 0.005:
        F[k] = Fp
        continue
    R_align = d.normalized().rotation_difference(t.normalized()).to_matrix()
    Fk = Matrix.Translation(p_new) @ R_align.to_4x4() @ Matrix.Translation(-p_new) @ Fp
    # roll correction for hands: palm lateral axis (index->pinky) to reference
    if rid.startswith("hand_"):
        side = rid[-1]
        lat = palm_lateral(side, lambda b: Fk)
        if lat is not None:
            ax = t.normalized()
            ref_lat = REF[f"index_01_{side.lower()}"]["pos"] - REF[f"pinky_01_{side.lower()}"]["pos"]
            a1 = (lat - ax * lat.dot(ax)).normalized()
            a2 = (ref_lat - ax * ref_lat.dot(ax)).normalized()
            ang = math.atan2(a1.cross(a2).dot(ax), a1.dot(a2))
            Fk = Matrix.Translation(p_new) @ Matrix.Rotation(ang, 4, ax) @ Matrix.Translation(-p_new) @ Fk
            fit_log[rid + ":roll_deg"] = round(math.degrees(ang), 2)
    F[k] = Fk
    fit_log[rid] = round(math.degrees(d.normalized().angle(t.normalized())), 2)
# aliases follow their role primaries (second pass for bones processed before their primary)
for k in order:
    rid = ALIAS.get(k)
    if rid and ROLE.get(rid) in F and ROLE[rid] != k:
        F[k] = F[ROLE[rid]]
# non-role descendants of re-mapped aliases must follow their (fixed) parents: recompute in order
for k in order:
    rid = ALIAS.get(k)
    if rid is None:
        pk = parent_of(k)
        F[k] = F[pk] if pk else G
step("fk_fit", align_angle_deg=fit_log)

JF = {k: F[k] @ J[k] for k in SRC}  # fitted joints

# apply fit to meshes (all shape keys)
for obj in meshes:
    rows = json.loads(obj["dad_src_weights"])
    mats = {k: np.array(F[k]) for k in SRC}
    M = per_vertex_matrix(rows, mats, np.array(G))
    me = obj.data
    base, keys = shape_coords(obj)
    if keys:
        for kb in me.shape_keys.key_blocks:
            kb.data.foreach_set("co", apply_h(M, keys[kb.name]).ravel())
    me.vertices.foreach_set("co", apply_h(M, base).ravel())
    me.update()
    ROT[obj.name] = np.einsum("nij,njk->nik", M[:, :3, :3], ROT[obj.name])

# ----------------------------------------------------------------------------- target joint positions
POS = {}
for tname, k in TGT_SRC.items():
    POS[tname] = JF[k].copy()
POS["root"] = REF["root"]["pos"].copy()
SEG = {"pelvis": "neck_01", "spine_01": "neck_01", "spine_04": "neck_01", "neck_01": "head",
       **{f"{a}_{s}": f"{b}_{s}" for s in "lr" for a, b in (("upperarm", "lowerarm"), ("lowerarm", "hand"), ("hand", "middle_01"),
                                                            ("thigh", "calf"), ("calf", "foot"), ("foot", "ball"), ("clavicle", "upperarm"))}}
glob_ratio = (POS["head"].z - POS["foot_l"].z) / ref_height


def ratio(n):
    while n:
        if n in SEG and n in POS and SEG[n] in POS:
            rl = (REF[SEG[n]]["pos"] - REF[n]["pos"]).length
            if rl > 1e-4:
                return (POS[SEG[n]] - POS[n]).length / rl
        n = REF[n]["parent"] if n in REF else None
    return glob_ratio


CHAIN = {"spine_02": ("spine_01", "spine_04"), "spine_03": ("spine_01", "spine_04"), "neck_02": ("neck_01", "head")}
for s in "lr":
    for i in (1, 2):
        CHAIN[f"upperarm_twist_0{i}_{s}"] = (f"upperarm_{s}", f"lowerarm_{s}")
        CHAIN[f"lowerarm_twist_0{i}_{s}"] = (f"lowerarm_{s}", f"hand_{s}")
        CHAIN[f"calf_twist_0{i}_{s}"] = (f"calf_{s}", f"foot_{s}")
    for i in (1, 2, 3):
        CHAIN[f"thigh_twist_0{i}_{s}"] = (f"thigh_{s}", f"calf_{s}")
COPY = {"ik_hand_l": "hand_l", "ik_hand_r": "hand_r", "ik_foot_l": "foot_l", "ik_foot_r": "foot_r", "ik_pelvis": "pelvis"}
how = {}
for n in target_names:
    if n in POS:
        how[n] = "mapped" if n != "root" else "reference"
        continue
    if n in COPY and COPY[n] in POS:
        POS[n] = POS[COPY[n]].copy()
        how[n] = f"copy:{COPY[n]}"
        continue
    if n in CHAIN and all(c in POS for c in CHAIN[n]) and n not in TGT_SRC:
        a, b = CHAIN[n]
        ra, rb = REF[a]["pos"], REF[b]["pos"]
        ax = rb - ra
        tt = (REF[n]["pos"] - ra).dot(ax) / ax.length_squared
        perp = (REF[n]["pos"] - ra) - ax * tt
        sa = (POS[b] - POS[a]).length / ax.length
        POS[n] = POS[a] + (POS[b] - POS[a]) * tt + perp * sa
        how[n] = f"chain:{a}->{b}@{tt:.3f}"
        continue
    # offset from nearest positioned ancestor, scaled by that ancestor's segment ratio
    a = REF[n]["parent"]
    while a and a not in POS:
        a = REF[a]["parent"]
    if a is None or a == "root" and n.startswith(("ik_anchor", "root_")):
        POS[n] = REF[n]["pos"].copy()
        how[n] = "reference"
        continue
    POS[n] = POS[a] + (REF[n]["pos"] - REF[a]["pos"]) * ratio(a)
    how[n] = f"offset:{a}x{ratio(a):.3f}"
step("target_joints", rules={n: how[n] for n in target_names})

# ----------------------------------------------------------------------------- secondary (physics) chains
# Non-humanoid source chains (hair strands, braids, skirts...) are mapped onto spare chains that already exist in the
# game skeleton under the same anchor bone (e.g. head -> hair_01_b_l ...), so the mesh stays compatible with the shipped
# skeleton. Their joints take the avatar's positions; rotations are the skeleton's, swung to follow the avatar strand.
SEC_MAP = {}   # source key -> target bone
PHYS = {"chains": [], "collision": None}
if SEC["enabled"]:
    wsum = {}
    for obj in meshes:
        for r in json.loads(obj["dad_src_weights"]):
            tot = sum(w for _, w in r) or 1.0
            for k, w in r:
                wsum[k] = wsum.get(k, 0.0) + w / tot

    def follow_target(k):
        # same rule as the weight fallback: nearest mapped ancestor, else the joint nearest to the rig's top bone
        top = k
        while True:
            q = parent_of(top)
            if q is None:
                break
            if q in ALIAS and T_OF.get(ALIAS[q]) in POS:
                return T_OF[ALIAS[q]]
            top = q
        return min(TGT_SRC, key=lambda t: (POS[t] - JF[top]).length)

    def skel_kids(n):
        return sorted((b["name"] for b in MAN["bones"] if b["parent_name"] == n), key=lambda x: SKEL[x]["index"])

    def subtree(n):
        return 1 + sum(subtree(c) for c in skel_kids(n))

    for anchor in SEC["anchors"]:
        if anchor not in POS:
            continue
        group = [k for k in SRC if k not in ALIAS and not excluded_bone(SRC[k]["bone"]) and follow_target(k) == anchor]
        gset = set(group)
        kidsG = {k: [c for c in group if parent_of(c) == k] for k in group}
        starts = [k for k in group if parent_of(k) not in gset or len(kidsG.get(parent_of(k), [])) > 1]
        src_chains = []
        for s in starts:
            ch = [s]
            while len(kidsG[ch[-1]]) == 1:
                ch.append(kidsG[ch[-1]][0])
            while ch and wsum.get(ch[-1], 0.0) <= 1e-6:
                ch.pop()
            if len(ch) >= SEC["min_bones"] and sum(wsum.get(k, 0.0) for k in ch) >= SEC["min_weight"]:
                src_chains.append(ch)
        # spare skeleton chains under the anchor, as linear paths (follow the larger subtree at branches)
        pool = []
        for root in skel_kids(anchor):
            if root in target_names or not re.match(r"^(hair|cloth)_", root):
                continue
            path = [root]
            while skel_kids(path[-1]):
                path.append(max(skel_kids(path[-1]), key=subtree))
            if len(path) >= 2:  # a single body cannot swing as a chain
                pool.append(path)
        src_chains.sort(key=lambda c: (-len(c), -sum(wsum.get(k, 0.0) for k in c)))
        used = 0
        for ch in src_chains:
            if not pool or used >= SEC["max_chains"]:
                warn(f"secondary chain {SRC[ch[0]]['bone']} ({len(ch)} bones) left rigid: no spare skeleton chain under {anchor}")
                continue
            fits = [p for p in pool if len(p) >= len(ch)]
            tgt = min(fits, key=len) if fits else max(pool, key=len)
            pool.remove(tgt)
            used += 1
            n = min(len(ch), len(tgt))
            tb = tgt[:n]
            # a source strand longer than the skeleton chain is resampled along its whole length (not cut off), so its far end
            # still bends instead of riding rigidly on the last joint; equal lengths map one to one
            span = max(1, len(ch) - 1)
            pick = [round(i * span / max(1, n - 1)) for i in range(n)]
            for j, k in enumerate(ch):
                SEC_MAP[k] = tb[round(j * (n - 1) / span)] if n > 1 else tb[0]
            for i, t in enumerate(tb):
                POS[t] = JF[ch[pick[i]]].copy()
                how[t] = f"secondary:{SRC[ch[pick[i]]]['bone']}"
            # rotations: the root keeps the skeleton's orientation swung onto the strand; every further bone is the previous
            # one parallel-transported along the strand (pure swing, no twist), so each joint's rest rotation is just the
            # strand's bend there. AnimDynamics measures its joint limits from that relative rotation.
            dirs = []
            for i in range(n):
                if i + 1 < n:
                    d = POS[tb[i + 1]] - POS[tb[i]]
                elif i > 0:
                    d = POS[tb[i]] - POS[tb[i - 1]]
                else:
                    d = None
                dirs.append(d.normalized() if d is not None and d.length > 1e-6 else (dirs[-1] if dirs else None))
            for i, t in enumerate(tb):
                sk = SKEL[t]
                ref_rot = ue_rot_to_bl(sk["component"]["rotation"])
                ref_here = ue_pos_to_bl(sk["component"]["translation"])
                if i == 0:
                    sk_child = tgt[1] if len(tgt) > 1 else None
                    d_ref = (ue_pos_to_bl(SKEL[sk_child]["component"]["translation"]) - ref_here) if sk_child else None
                    if d_ref is not None and dirs[0] is not None and d_ref.length > 1e-6:
                        rot = d_ref.normalized().rotation_difference(dirs[0]).to_matrix() @ ref_rot
                    else:
                        rot = ref_rot
                else:
                    prev_rot = REF[tb[i - 1]]["rot"]
                    rot = dirs[i - 1].rotation_difference(dirs[i]).to_matrix() @ prev_rot if dirs[i] is not None else prev_rot
                REF[t] = {"pos": ref_here, "rot": rot, "parent": sk["parent_name"]}
                if t not in target_names:
                    target_names.append(t)
            length = sum((POS[tb[i + 1]] - POS[tb[i]]).length for i in range(n - 1))
            PHYS["chains"].append({"anchor": anchor, "root": tb[0], "tip": tb[-1], "bones": tb,
                                   "source": [SRC[k]["bone"] for k in ch], "length_cm": round(length * 100, 2),
                                   **({"kawaii": dict(SEC["kawaii"][anchor])} if SEC.get("kawaii", {}).get(anchor) else {})})
    target_names.sort(key=lambda n: SKEL[n]["index"])
    # head collision sphere from vertices dominated by the head bone itself
    if "head" in TGT_SRC and any(c["anchor"] == "head" for c in PHYS["chains"]):
        hk = TGT_SRC["head"]
        pts = []
        for obj in meshes:
            me = obj.data
            co = np.empty(len(me.vertices) * 3)
            me.vertices.foreach_get("co", co)
            co = co.reshape(-1, 3)
            mw = np.array(obj.matrix_world)
            for i, r in enumerate(json.loads(obj["dad_src_weights"])):
                if r and max(r, key=lambda x: x[1])[0] == hk:
                    pts.append(mw[:3, :3] @ co[i] + mw[:3, 3])
        if len(pts) > 50:
            P = np.array(pts)
            lo, hi = P.min(axis=0), P.max(axis=0)
            c = (lo + hi) / 2
            r = 0.5 * min(hi[0] - lo[0], hi[1] - lo[1]) * 0.9
            PHYS["collision"] = {"bone": "head", "center_cm": [round(c[0] * 100, 3), round(-c[1] * 100, 3), round(c[2] * 100, 3)],
                                 "radius_cm": round(r * 100, 3), "from_vertices": len(pts)}
step("secondary_chains", chains=[{k: v for k, v in c.items() if k != "bones"} for c in PHYS["chains"]], collision=PHYS["collision"])

# ----------------------------------------------------------------------------- jiggle chains
# One KawaiiPhysics chain per jiggle bone: the bone alone plus a dummy tip that points from the joint to the centre of the
# vertices the source bone dominates (its end child when it dominates none). The simulated tip lags behind the animated
# pose and KawaiiPhysics turns the bone toward it, so the region swings about the joint and springs back.
JIGGLE_CHAINS = []
for j in JIGGLE:
    t, k = j["target"], j["source"]
    if t not in POS:
        continue
    pts = []
    for obj in meshes:
        me = obj.data
        co = np.empty(len(me.vertices) * 3)
        me.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        mw = np.array(obj.matrix_world)
        for i, r in enumerate(json.loads(obj["dad_src_weights"])):
            if r and max(r, key=lambda x: x[1])[0] == k:
                pts.append(mw[:3, :3] @ co[i] + mw[:3, 3])
    d = Vector(np.mean(pts, axis=0)) - POS[t] if len(pts) >= 10 else None
    if d is None or d.length < 0.01:
        kids = [c for c in SRC if parent_of(c) == k]
        d = (JF[kids[0]] - POS[t]) if kids else None
    if d is None or d.length < 0.005:
        warn(f"jiggle {j['region']}: cannot tell which way {SRC[k]['bone']} points (no dominated vertices, no child); no physics on {t}")
        continue
    d = d.normalized() * min(0.15, max(0.04, d.length))
    tip = POS[t] + d
    ch = {"anchor": REF[t]["parent"], "root": t, "tip": t, "bones": [t], "source": [SRC[k]["bone"]],
          "length_cm": round(d.length * 100, 2), "jiggle": j["region"],
          "dummy_target_cm": [round(tip.x * 100, 3), round(-tip.y * 100, 3), round(tip.z * 100, 3)],
          "dominated_vertices": len(pts), "kawaii": dict(JIG[j["region"]]["kawaii"])}
    PHYS["chains"].append(ch)
    JIGGLE_CHAINS.append(ch)
if JIGGLE:
    step("jiggle_chains", chains=[{k: v for k, v in c.items() if k != "bones"} for c in JIGGLE_CHAINS],
         weight_scale={j["target"]: float(JIG[j["region"]].get("weight_scale", 1.0)) for j in JIGGLE})

# ----------------------------------------------------------------------------- build target armature
# Output is authored in centimetres (1 BU = 1 cm, scene unit scale 0.01) so the FBX is natively cm and the
# root bone keeps unit scale in Unreal (metre FBX + importer unit conversion bakes scale 100 into the root).
UNIT = 100.0
bpy.ops.object.select_all(action="DESELECT")
# source rigs are no longer needed (meshes are baked and unparented); free the "Armature" name for the target rig
for o in list(bpy.data.objects):
    if o.type in ("ARMATURE", "EMPTY"):
        bpy.data.objects.remove(o, do_unlink=True)
for a in list(bpy.data.armatures):
    if a.users == 0:
        bpy.data.armatures.remove(a)
arm_data = bpy.data.armatures.new("Armature")
arm_obj = bpy.data.objects.new("Armature", arm_data)  # "Armature" object name -> UE skips it as a root bone
if arm_obj.name != "Armature":
    raise SystemExit(f"target armature got name {arm_obj.name!r}; UE would import it as an extra root bone")
bpy.context.scene.collection.objects.link(arm_obj)
bpy.context.view_layer.objects.active = arm_obj
bpy.ops.object.mode_set(mode="EDIT")
ebs = {}
for n in target_names:
    eb = arm_data.edit_bones.new(n)
    eb.head = (0, 0, 0)
    eb.tail = (0, 0.05, 0)
    m = REF[n]["rot"].to_4x4()
    m.translation = POS[n] * UNIT
    eb.matrix = m
    kids = [c for c in target_names if REF[c]["parent"] == n]
    L = max(0.01, min(((POS[c] - POS[n]).length for c in kids), default=0.05))
    eb.length = (L if L > 1e-3 else 0.05) * UNIT
    p = REF[n]["parent"]
    if p:
        eb.parent = ebs[p]
    eb.use_deform = True
    ebs[n] = eb
bpy.ops.object.mode_set(mode="OBJECT")
# verify rotations survived edit-bone round trip
rot_err = max(math.degrees((arm_data.bones[n].matrix_local.to_3x3().to_quaternion().rotation_difference(REF[n]["rot"].to_quaternion())).angle) for n in target_names)
pos_err = max((arm_data.bones[n].head_local - POS[n] * UNIT).length for n in target_names) / UNIT
step("armature", bones=len(target_names), max_rot_err_deg=round(rot_err, 5), max_pos_err_m=round(pos_err, 7))
if rot_err > 0.01:
    warn(f"edit bone rotation error {rot_err} deg")

# ----------------------------------------------------------------------------- weights
SRC2T = {}
for k in SRC:
    rid = ALIAS.get(k)
    if rid and rid in T_OF and ROLE.get(rid) in SRC and T_OF[rid] in REF:
        SRC2T[k] = T_OF[rid]
for k in SRC:
    if k in SRC2T:
        continue
    for pat, tgt in RIG["extra_bone_map"].items():
        if fnmatch.fnmatchcase(SRC[k]["bone"], pat):
            if tgt not in REF:
                raise SystemExit(f"extra_bone_map target {tgt} is not in the target rig")
            SRC2T[k] = tgt
            break
for k, t in SEC_MAP.items():
    SRC2T.setdefault(k, t)
fallback_log = {}
for k in order:
    if k in SRC2T:
        continue
    pk = parent_of(k)
    if pk and pk in SRC2T:
        SRC2T[k] = SRC2T[pk]
        fallback_log[k] = f"ancestor->{SRC2T[k]}"
    elif pk is None and any(is_ancestor(k, r) for r in ROLE.values()):
        SRC2T[k] = "pelvis"
        fallback_log[k] = "rig-root->pelvis"
    elif pk is None:
        best = min(TGT_SRC, key=lambda t: (POS[t] - JF[k]).length)
        SRC2T[k] = best
        fallback_log[k] = f"nearest-joint->{best}"
    else:
        SRC2T[k] = SRC2T.get(pk) or "pelvis"
        fallback_log[k] = f"ancestor->{SRC2T[k]}"
step("weight_map", unmapped_fallbacks=fallback_log)

SPLIT = {}
if RIG["chain_split"]:
    for s in "lr":
        SPLIT[f"upperarm_{s}"] = ([f"upperarm_{s}", f"upperarm_twist_01_{s}", f"upperarm_twist_02_{s}"], f"lowerarm_{s}")
        SPLIT[f"lowerarm_{s}"] = ([f"lowerarm_{s}", f"lowerarm_twist_02_{s}", f"lowerarm_twist_01_{s}"], f"hand_{s}")
        SPLIT[f"thigh_{s}"] = ([f"thigh_{s}", f"thigh_twist_01_{s}", f"thigh_twist_02_{s}", f"thigh_twist_03_{s}"], f"calf_{s}")
        SPLIT[f"calf_{s}"] = ([f"calf_{s}", f"calf_twist_02_{s}", f"calf_twist_01_{s}"], f"foot_{s}")
    SPLIT["spine_01"] = (["spine_01", "spine_02", "spine_03"], "spine_04")
    SPLIT["neck_01"] = (["neck_01", "neck_02"], "head")
    SPLIT = {k: ([b for b in v[0] if b in POS], v[1]) for k, v in SPLIT.items() if k in POS and v[1] in POS and k in TGT_SRC}
    # never split into a bone that has its own mapped source (e.g. a real source spine_02)
    SPLIT = {k: ([b for b in v[0] if b == k or b not in TGT_SRC], v[1]) for k, v in SPLIT.items()}


def split_weights(tb, co, w):
    bones, end = SPLIT[tb]
    a, b = POS[bones[0]], POS[end]
    ax = b - a
    bones = sorted(bones, key=lambda x: (POS[x] - a).dot(ax))
    ts = [((POS[x] - a).dot(ax) / ax.length_squared) for x in bones] + [1.0]
    centers = [(ts[i] + ts[i + 1]) * 0.5 for i in range(len(bones))]
    t = (Vector(co) - a).dot(ax) / ax.length_squared
    if t <= centers[0]:
        return [(bones[0], w)]
    if t >= centers[-1]:
        return [(bones[-1], w)]
    for i in range(len(centers) - 1):
        if centers[i] <= t <= centers[i + 1]:
            u = (t - centers[i]) / max(1e-6, centers[i + 1] - centers[i])
            return [(bones[i], w * (1 - u)), (bones[i + 1], w * u)]
    return [(tb, w)]


# jiggle.<region>.weight_scale: a source whose soft-body bone carries little skin weight barely shows its swing; scale that
# bone's share (capped at 1) and take the difference from the vertex's other bones in proportion
JIG_WSCALE = {j["target"]: float(JIG[j["region"]].get("weight_scale", 1.0)) for j in JIGGLE}
JIG_WSCALE = {t: s for t, s in JIG_WSCALE.items() if abs(s - 1.0) > 1e-6}


def scale_jiggle(acc):
    for t, s in JIG_WSCALE.items():
        w = acc.get(t, 0.0)
        tot = sum(acc.values())
        if w <= 0.0 or tot <= 1e-6:
            continue
        nw = min(tot, w * s)
        rest = tot - w
        f = (tot - nw) / rest if rest > 1e-9 else 0.0
        for b in acc:
            acc[b] = nw if b == t else acc[b] * f
    return acc


wstats = {}
for obj in meshes:
    rows = json.loads(obj["dad_src_weights"])
    me = obj.data
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    for g in list(obj.vertex_groups):
        obj.vertex_groups.remove(g)
    groups = {}
    maxinf, unweighted = 0, 0
    for i, r in enumerate(rows):
        acc = {}
        tot = sum(w for _, w in r)
        if tot <= 1e-4:
            r, tot = [(None, 1.0)], 1.0
            unweighted += 1
        for k, w in r:
            tb = SRC2T.get(k, "pelvis") if k else min(TGT_SRC, key=lambda t: (POS[t] - Vector(co[i])).length)
            parts = split_weights(tb, co[i], w / tot) if tb in SPLIT else [(tb, w / tot)]
            for b, ww in parts:
                acc[b] = acc.get(b, 0) + ww
        if JIG_WSCALE:
            acc = scale_jiggle(acc)
        items = sorted(acc.items(), key=lambda x: -x[1])[: RIG["max_influences"]]
        items = [(b, w) for b, w in items if w >= 1e-3] or items[:1]
        s = sum(w for _, w in items)
        maxinf = max(maxinf, len(items))
        for b, w in items:
            groups.setdefault(b, ([], []))
            groups[b][0].append(i)
            groups[b][1].append(w / s)
    for b in target_names:
        vg = obj.vertex_groups.new(name=b)
        if b in groups:
            idx, ws = groups[b]
            # group vertices by identical weight to reduce API calls
            for vi, ww in zip(idx, ws):
                vg.add([vi], ww, "REPLACE")
    obj.parent = arm_obj
    mod = obj.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj
    del obj["dad_src_weights"]
    wstats[obj.name] = {"max_influences": maxinf, "unweighted_vertices_assigned_nearest": unweighted, "bones_used": sorted(groups)}
step("weights", meshes=wstats)

# ----------------------------------------------------------------------------- blink as open / half / closed sections
# The game's toon base material (MM_DiscoCharacterBase) lacks bUsedWithMorphTargets, and Unreal draws the sections an
# active morph target deforms with its default material in FSkeletalMeshSceneProxy::UpdateMorphMaterialUsage_GameThread
# (read for 5.7; re-check for 5.8). The blink instead splits the affected faces into their own material slots
# three times over (open = the original faces, half closed, closed), and the post-process AnimBlueprint
# shows one copy at a time (ShowMaterialSection). Each copy slot reuses the original slot's material instance in Unreal.
BLINK = JOB.get("blink") or {}
BLINK_SECTIONS = {}  # copy material name -> {"base": material name, "state": 0 open | 1 half | 2 closed}


def _mkey(s):
    return re.sub(r"\W+", "_", s.lower()).strip("_")


def resolve_blink(names, want, auto):
    by = {}
    for n in names:
        by.setdefault(_mkey(n), n)
    if want in (None, "auto"):
        for g in auto:
            if all(x in by for x in g):
                return [by[x] for x in g]
        return []
    return [by[_mkey(w)] for w in want if _mkey(w) in by]


def blink_copy_material(base, state):
    tag = hashlib.md5(base.name.encode("utf-8")).hexdigest()[:6]
    name = f"{re.sub(r'[^A-Za-z0-9_]+', '_', base.name).strip('_')[:32] or 'mat'}_{tag}__blink{state}"
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = base.copy()
        mat.name = name
    BLINK_SECTIONS[mat.name] = {"base": base.name, "state": state}
    return mat


blink_log = []
if BLINK.get("enabled", True) and BLINK.get("method", "sections") == "sections":
    import bmesh
    W = float(BLINK.get("weight", 1.0))
    for obj in meshes:
        me = obj.data
        if not me.shape_keys:
            continue
        keys = resolve_blink([kb.name for kb in me.shape_keys.key_blocks[1:]], BLINK.get("morphs", "auto"), JOB.get("blink_auto") or [])
        if not keys:
            continue
        n = len(me.vertices)
        base_co = np.empty(n * 3); me.vertices.foreach_get("co", base_co); base_co = base_co.reshape(-1, 3)
        delta = np.zeros((n, 3))
        for k in keys:
            kb = me.shape_keys.key_blocks[k]
            a = np.empty(n * 3); b = np.empty(n * 3)
            kb.data.foreach_get("co", a); kb.relative_key.data.foreach_get("co", b)
            delta += (a - b).reshape(-1, 3)
        moved = np.linalg.norm(delta, axis=1) > 1e-6
        if not moved.any():
            continue
        lv = np.empty(len(me.loops), dtype=np.int64); me.loops.foreach_get("vertex_index", lv)
        ls = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_start", ls)
        pm = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("material_index", pm)
        region = np.nonzero(np.add.reduceat(moved[lv].astype(np.int64), ls) > 0)[0]
        slots = {}
        for mi in sorted(set(pm[region].tolist())):
            base = obj.material_slots[mi].material if mi < len(obj.material_slots) else None
            if base is None:
                raise RuntimeError(f"{obj.name}: blink region uses an empty material slot {mi}")
            slots[mi] = []
            for state in range(3):
                me.materials.append(blink_copy_material(base, state))
                slots[mi].append(len(me.materials) - 1)
        obj.active_shape_key_index = 0
        F0, L0, V0 = len(me.polygons), len(me.loops), n
        corner0 = NRM[obj.name]["corner"] if obj.name in NRM else None
        bm = bmesh.new()
        bm.from_mesh(me)
        bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()
        lay_v = bm.verts.layers.int.new("dad_src_vert")
        lay_f = bm.faces.layers.int.new("dad_src_face")
        for v in bm.verts:
            v[lay_v] = v.index
        for f in bm.faces:
            f[lay_f] = f.index
        shapes = list(bm.verts.layers.shape.values())
        rfaces = [bm.faces[i] for i in region]
        for state, frac in ((1, 0.5), (2, 1.0)):
            out = bmesh.ops.duplicate(bm, geom=rfaces)
            for v in (g for g in out["geom"] if isinstance(g, bmesh.types.BMVert)):
                co = tuple(float(x) for x in base_co[v[lay_v]] + frac * W * delta[v[lay_v]])
                v.co = co
                for L in shapes:
                    v[L] = co  # no morph moves the copies
            for f in (g for g in out["geom"] if isinstance(g, bmesh.types.BMFace)):
                f.material_index = slots[f.material_index][state]
        for f in rfaces:
            f.material_index = slots[f.material_index][0]
        bm.to_mesh(me)
        bm.free()
        me.update()
        sv = np.empty(len(me.vertices), dtype=np.int64); me.attributes["dad_src_vert"].data.foreach_get("value", sv)
        sf = np.empty(len(me.polygons), dtype=np.int64); me.attributes["dad_src_face"].data.foreach_get("value", sf)
        me.attributes.remove(me.attributes["dad_src_vert"]); me.attributes.remove(me.attributes["dad_src_face"])
        if not (np.array_equal(sv[:V0], np.arange(V0)) and np.array_equal(sf[:F0], np.arange(F0))):
            raise RuntimeError(f"{obj.name}: splitting the blink region reordered the mesh")
        lv2 = np.empty(len(me.loops), dtype=np.int64); me.loops.foreach_get("vertex_index", lv2)
        ls2 = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_start", ls2)
        lt2 = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("loop_total", lt2)
        src_loops = np.concatenate([ls[sf[p]] + np.arange(lt2[p]) for p in range(F0, len(me.polygons))])
        if not np.array_equal(sv[lv2[L0:]], lv[src_loops]):
            raise RuntimeError(f"{obj.name}: copied blink faces do not keep their corner order")
        # custom normals and per-vertex transforms are applied once at export: give the copies their source's
        if corner0 is not None:
            NRM[obj.name]["corner"] = np.concatenate([corner0, corner0[src_loops]])
            NRM[obj.name]["loops"] = len(me.loops)
            NRM[obj.name]["loops0"] = L0
            # the copies are the lids moved by the blink shape: turn each copied normal with its face
            fn = np.empty(len(me.polygons) * 3); me.polygons.foreach_get("normal", fn); fn = fn.reshape(-1, 3)
            new_p = np.arange(F0, len(me.polygons))
            a_n, b_n = fn[sf[new_p]], fn[new_p]
            v = np.cross(a_n, b_n); c = np.einsum("ij,ij->i", a_n, b_n)
            K = np.zeros((len(new_p), 3, 3))
            K[:, 0, 1], K[:, 0, 2], K[:, 1, 2] = -v[:, 2], v[:, 1], -v[:, 0]
            K[:, 1, 0], K[:, 2, 0], K[:, 2, 1] = v[:, 2], -v[:, 1], v[:, 0]
            ok = (c > -0.999) & (np.linalg.norm(a_n, axis=1) > 0.5) & (np.linalg.norm(b_n, axis=1) > 0.5)
            Rf = np.eye(3)[None].repeat(len(new_p), 0)
            Rf[ok] += K[ok] + (K[ok] @ K[ok]) / (1.0 + c[ok])[:, None, None]
            post = np.eye(3)[None].repeat(len(me.loops), 0)
            post[L0:] = np.repeat(Rf, lt2[new_p], axis=0)
            NRM[obj.name]["post"] = post
        if obj.name in ROT:
            ROT[obj.name] = np.concatenate([ROT[obj.name], ROT[obj.name][sv[V0:]]])
        for k in keys:
            obj.shape_key_remove(me.shape_keys.key_blocks[k])
        blink_log.append({"mesh": obj.name, "keys": keys, "region_faces": int(len(region)), "region_verts": int(moved.sum()),
                          "added_faces": len(me.polygons) - F0, "slots": {obj.material_slots[mi].material.name: [me.materials[i].name for i in s]
                                                                          for mi, s in slots.items()}})
    if not blink_log:
        warn("blink: no blink shape found on any mesh (set expressions.blink.morphs); no blink sections made")
step("blink_sections", method=BLINK.get("method", "sections"), weight=BLINK.get("weight", 1.0), meshes=blink_log)

# ----------------------------------------------------------------------------- morph filtering
morphs = {}
for obj in meshes:
    me = obj.data
    if not me.shape_keys:
        continue
    kept = []
    for kb in list(me.shape_keys.key_blocks[1:]):
        inc = any(fnmatch.fnmatchcase(kb.name, g) for g in MORPHS["include"]) and not any(fnmatch.fnmatchcase(kb.name, g) for g in MORPHS["exclude"])
        if not inc:
            obj.shape_key_remove(kb)
        else:
            kept.append(kb.name)
    morphs[obj.name] = len(kept)
step("morphs", kept=morphs)

# ----------------------------------------------------------------------------- materials manifest + textures
TEX = os.path.join(OUT, "textures")
os.makedirs(TEX, exist_ok=True)


def safe(s):
    return re.sub(r"[^A-Za-z0-9_]+", "_", s).strip("_") or "x"


def linked_image(sock, seen=None):
    if sock is None or not sock.is_linked:
        return None
    n = sock.links[0].from_node
    if n.type == "TEX_IMAGE" and n.image:
        return n.image
    for inp in getattr(n, "inputs", []):
        if inp.type in ("RGBA", "VECTOR", "VALUE", "SHADER") and inp.is_linked:
            im = linked_image(inp)
            if im:
                return im
    return None


saved_images = {}
used_files = set()


def save_image(img):
    """Writes img as a PNG and returns its manifest entry, or None when the image has no pixels."""
    if img.name in saved_images:
        return saved_images[img.name]
    w, h = img.size  # 0x0 when the file is missing or unreadable
    if not w or not h:
        warn(f"texture {img.name} has no pixel data (missing or unreadable file); material exported without it")
        saved_images[img.name] = None
        return None
    stem = safe(os.path.splitext(img.name)[0])
    fn = f"T_{safe(NAME)}_{stem}.png"
    if fn.lower() in used_files:  # splitext drops Blender's ".001" and different names can sanitise alike
        fn = f"T_{safe(NAME)}_{stem}_{hashlib.sha1(img.name.encode()).hexdigest()[:8]}.png"
    used_files.add(fn.lower())
    path = os.path.join(TEX, fn)
    # re-encode through a pixel copy: save() on a packed image writes its original bytes (WebP/JPEG/PSD...)
    # whatever file_format says, and Unreal rejects a .png that is not PNG
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    img2 = bpy.data.images.new("_dad_save", w, h, alpha=True, float_buffer=False)
    img2.colorspace_settings.name = img.colorspace_settings.name
    img2.pixels.foreach_set(px)
    img2.filepath_raw = path
    img2.file_format = "PNG"
    img2.save()
    bpy.data.images.remove(img2)
    with open(path, "rb") as fh:
        if fh.read(8) != b"\x89PNG\r\n\x1a\n":
            raise RuntimeError(f"{fn}: texture export did not produce a PNG")
    saved_images[img.name] = {"file": f"textures/{fn}", "size": list(img.size), "colorspace": img.colorspace_settings.name}
    return saved_images[img.name]


mats = []
seen_m = set()
for obj in meshes:
    for slot in obj.material_slots:
        m = slot.material
        if not m or m.name in seen_m or m.name in BLINK_SECTIONS:
            continue  # blink copies reuse their base slot's material instance
        seen_m.add(m.name)
        info = {"slot": m.name, "ue_name": f"MI_{safe(NAME)}_{safe(m.name)}", "two_sided": not m.use_backface_culling,
                "blend": getattr(m, "surface_render_method", "DITHERED"), "base_color_factor": [1, 1, 1, 1]}
        bsdf = next((n for n in (m.node_tree.nodes if m.node_tree else []) if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf:
            bc = bsdf.inputs["Base Color"]
            info["base_color_factor"] = list(bc.default_value)
            im = linked_image(bc)
            if im and (tex := save_image(im)):
                info["base_color_texture"] = tex
            if bc.is_linked:
                # a linked socket ignores default_value; glTF factors arrive as a Multiply mix node in front of the image
                info["base_color_factor"] = [1.0, 1.0, 1.0, 1.0]
                fn = bc.links[0].from_node
                if fn.type in ("MIX", "MIX_RGB") and getattr(fn, "blend_type", "") == "MULTIPLY":
                    for s in fn.inputs:
                        if s.type == "RGBA" and not s.is_linked:
                            info["base_color_factor"] = list(s.default_value)
                            break
            mr_linked = bsdf.inputs["Metallic"].is_linked or bsdf.inputs["Roughness"].is_linked
            info["metallic_roughness_textured"] = mr_linked
            a = bsdf.inputs["Alpha"]
            info["alpha_linked"] = a.is_linked
            info["alpha_value"] = a.default_value
            nrm = bsdf.inputs["Normal"]
            if nrm.is_linked and nrm.links[0].from_node.type == "NORMAL_MAP":
                im = linked_image(nrm.links[0].from_node.inputs["Color"])
                if im and (tex := save_image(im)):
                    info["normal_texture"] = tex
            em = bsdf.inputs.get("Emission Color")
            im = linked_image(em) if em else None
            if im and (tex := save_image(im)):
                info["emissive_texture"] = tex
            info["emission_strength"] = bsdf.inputs["Emission Strength"].default_value if "Emission Strength" in bsdf.inputs else 0
            info["roughness"] = bsdf.inputs["Roughness"].default_value
            info["metallic"] = bsdf.inputs["Metallic"].default_value
            if not mr_linked and info["metallic"] >= 0.999 and info["roughness"] >= 0.999:
                # glTF metallicFactor/roughnessFactor default to 1 when an exporter omits them; full metal + full rough
                # is almost never authored on purpose and renders near-black in PBR
                info["metallic"] = 0.0
                info["metallic_note"] = "glTF default metallic=1/roughness=1 treated as dielectric"
        info["opacity"] = "masked" if (info.get("alpha_linked") or info.get("alpha_value", 1) < 1) else "opaque"
        info["translucent_hint"] = info["blend"] == "BLENDED"
        mats.append(info)
step("materials", count=len(mats), textures=sum(1 for v in saved_images.values() if v))

# ----------------------------------------------------------------------------- export (centimetres)
for obj in meshes:
    me = obj.data
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks:
            a = np.empty(len(me.vertices) * 3)
            kb.data.foreach_get("co", a)
            kb.data.foreach_set("co", a * UNIT)
    a = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", a)
    me.vertices.foreach_set("co", a * UNIT)
    me.update()
# write normals once: source corner normals through the accumulated per-vertex linear part (inverse-transpose keeps
# them perpendicular under non-uniform scale), then verify they still face the same side as their faces
nrm_info = []
for obj in meshes:
    me = obj.data
    rec = NRM.get(obj.name)
    if rec is None or rec["loops"] != len(me.loops):
        warn(f"{obj.name}: topology changed since import; using computed normals")
        continue
    lv = np.empty(len(me.loops), dtype=np.int64); me.loops.foreach_get("vertex_index", lv)
    R = ROT[obj.name][lv]
    Rit = np.linalg.inv(R).transpose(0, 2, 1)
    cn = np.einsum("nij,nj->ni", Rit, rec["corner"])
    cn /= np.linalg.norm(cn, axis=1, keepdims=True) + 1e-12
    if "post" in rec:  # rotations in the fitted space (blink copies)
        cn = np.einsum("nij,nj->ni", rec["post"], cn)
    me.normals_split_custom_set(cn.tolist())
    me.update()
    a = normal_agreement(me, 0, rec.get("loops0"))
    nrm_info.append({"mesh": obj.name, "agree_src": round(rec["agree_src"], 3), "agree_out": round(a, 3),
                     **({"agree_blink_copies": round(normal_agreement(me, rec["loops0"]), 3)} if rec.get("loops0") else {})})
    # a fully baked active shape key (clothing shrink, body slider) moves the surface under the recorded source
    # normals, so a few faces legitimately disagree more; allow a wider margin and rely on the preview renders
    if a < rec["agree_src"] - (0.10 if rec.get("baked_active") else 0.05):
        raise RuntimeError(f"{obj.name}: normals no longer match faces ({rec['agree_src']:.3f} -> {a:.3f}); lighting would be wrong")
step("normals", meshes=nrm_info)
bpy.context.scene.unit_settings.system = "METRIC"
bpy.context.scene.unit_settings.scale_length = 1.0 / UNIT
for o in list(bpy.data.objects):
    if o not in meshes and o is not arm_obj:
        bpy.data.objects.remove(o, do_unlink=True)
for o in bpy.context.view_layer.objects:  # select_set raises for an object outside the view layer
    o.select_set(o in meshes or o == arm_obj)
bpy.context.view_layer.objects.active = arm_obj
fbx = os.path.join(OUT, f"SK_{safe(NAME)}.fbx")
bpy.ops.export_scene.fbx(filepath=fbx, use_selection=True, object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
                         primary_bone_axis="Y", secondary_bone_axis="X", armature_nodetype="NULL", bake_anim=False,
                         use_mesh_modifiers=False, mesh_smooth_type="FACE", use_armature_deform_only=False,
                         apply_scale_options="FBX_SCALE_NONE", axis_forward="-Z", axis_up="Y", use_custom_props=False)
blend_out = os.path.join(OUT, f"SK_{safe(NAME)}_adapted.blend")
bpy.ops.wm.save_as_mainfile(filepath=blend_out, compress=True)
lo = min(min((o.matrix_world @ Vector(c)).z for c in o.bound_box) for o in meshes) / UNIT
hi = max(max((o.matrix_world @ Vector(c)).z for c in o.bound_box) for o in meshes) / UNIT
step("export", fbx=os.path.basename(fbx), blend=os.path.basename(blend_out), bounds_z=[round(lo, 4), round(hi, 4)])

REPORT.update({
    "schema": "dadmod.adapt-report/1", "name": NAME, "source": os.path.basename(src),
    "target_bones": target_names, "joint_rules": how,
    "joints_blender_m": {n: [round(c, 5) for c in POS[n]] for n in target_names},
    "materials": mats, "duration_s": round(time.time() - T0, 1),
})
with open(os.path.join(OUT, "adapt-report.json"), "w", encoding="utf-8") as f:
    json.dump(REPORT, f, indent=1, default=str)
with open(os.path.join(OUT, "physics.json"), "w", encoding="utf-8") as f:
    json.dump({"schema": "dadmod.physics/1", "name": NAME, **PHYS,
               "settings": {k: SEC[k] for k in SEC if k not in ("enabled", "anchors", "min_bones", "max_chains", "min_weight", "exclude")}}, f, indent=1)
with open(os.path.join(OUT, "materials.json"), "w", encoding="utf-8") as f:
    json.dump({"schema": "dadmod.materials/1", "name": NAME, "materials": mats, "blink_sections": BLINK_SECTIONS}, f, indent=1)
log("done")
