# SPDX-License-Identifier: MIT
"""Headless Blender stage: assemble a decoded Resonite package into a rigged .blend source for adapt_avatar.py.

usage: blender -b --factory-startup --python-exit-code 1 -P resonite_to_blend.py -- job.json

job.json:
  datatree     decoded DataTree JSON (resonitepackage-extract "decode")
  unpacked     unpacked package dir (Assets/<hash>)
  meshdump     MeshxDump output dir (<hash>.json + <hash>.bin)
  out_blend    .blend to write
  report       report JSON to write
  textures     dir for re-extensioned texture copies (inside the workspace)

Only renderers that are enabled and whose slot chain is active are imported (the outfit the avatar was saved
wearing). Meshes are baked to the saved slot pose, so every renderer agrees with one armature whose rest pose is
that same pose; Resonite blendshape weights become shape-key values (adapt_avatar bakes the active ones).
Coordinates: Resonite is left-handed Y-up; Blender (x, y, z) = (-x_r, -z_r, y_r), which keeps +Z_r forward as -Y.
"""
import bpy, json, os, re, sys, shutil
import numpy as np
from mathutils import Matrix, Quaternion, Vector

JOB = json.load(open(sys.argv[sys.argv.index("--") + 1:][0], encoding="utf-8"))
bpy.ops.wm.read_factory_settings(use_empty=True)
WARN = []
REPORT = {"schema": "dadmod.resonite-import/1", "warnings": WARN}


def warn(msg):
    WARN.append(msg)
    print("WARN", msg)


# ----------------------------------------------------------------------------- datatree
DT = json.load(open(JOB["datatree"], encoding="utf-8"))
TYPES = DT["Types"]


def val(f):
    return f.get("Data") if isinstance(f, dict) and "Data" in f and "ID" in f else f


def lst(f):
    v = val(f)
    return v if isinstance(v, list) else []


def short_type(t):
    return re.sub(r"^\[[^\]]*\]", "", TYPES[t] if isinstance(t, int) else t).split("<")[0].split(".")[-1]


SLOTS, COMPS = {}, {}      # id -> record


def walk(s, parent):
    sid = s["ID"]
    rec = {"id": sid, "name": val(s.get("Name")) or "", "parent": parent, "active": bool(val(s.get("Active"))),
           "pos": val(s.get("Position")) or [0, 0, 0], "rot": val(s.get("Rotation")) or [0, 0, 0, 1],
           "scl": val(s.get("Scale")) or [1, 1, 1], "children": [], "comps": []}
    SLOTS[sid] = rec
    for c in lst(s.get("Components")):
        d = c["Data"]
        COMPS[d["ID"]] = {"type": short_type(c["Type"]), "d": d, "slot": sid}
        rec["comps"].append(d["ID"])
    for ch in lst(s.get("Children")):
        rec["children"].append(ch["ID"])
        walk(ch, sid)


walk(DT["Object"], None)
for c in lst(DT.get("Assets")):
    d = c["Data"]
    COMPS[d["ID"]] = {"type": short_type(c["Type"]), "d": d, "slot": None}

C3 = Matrix(((-1, 0, 0), (0, 0, -1), (0, 1, 0)))
C4 = C3.to_4x4()
C4i = C4.inverted()
C3np = np.array(C3)

WORLD = {}


def world(sid):
    if sid in WORLD:
        return WORLD[sid]
    s = SLOTS[sid]
    if s["parent"] is None:  # the package root carries where the avatar was saved in the world; drop it
        WORLD[sid] = Matrix.Identity(4)
        return WORLD[sid]
    x, y, z, w = s["rot"]
    loc = Matrix.Translation(Vector(s["pos"])) @ Quaternion((w, x, y, z)).to_matrix().to_4x4() @ Matrix.Diagonal((*s["scl"], 1))
    m = world(s["parent"]) @ loc if s["parent"] else loc
    WORLD[sid] = m
    return m


def active_chain(sid):
    while sid:
        if not SLOTS[sid]["active"]:
            return False
        sid = SLOTS[sid]["parent"]
    return True


def path(sid):
    p = []
    while sid:
        p.append(SLOTS[sid]["name"])
        sid = SLOTS[sid]["parent"]
    return "/".join(reversed(p))


def asset_file(ref):
    c = COMPS.get(ref)
    if not c:
        return None, None
    url = val(c["d"].get("URL")) or ""
    h = url.rsplit("/", 1)[-1]
    p = os.path.join(JOB["unpacked"], "Assets", h)
    return (p if h and os.path.exists(p) else None), c


renderers = []
for cid, c in COMPS.items():
    if c["type"] not in ("SkinnedMeshRenderer", "MeshRenderer") or c["slot"] is None:
        continue
    if val(c["d"].get("Enabled")) is False or not active_chain(c["slot"]):
        continue
    renderers.append(cid)
renderers.sort(key=lambda r: path(COMPS[r]["slot"]))

def load_dump(h):
    j = json.load(open(os.path.join(JOB["meshdump"], h + ".json"), encoding="utf-8"))
    raw = np.fromfile(os.path.join(JOB["meshdump"], h + ".bin"), dtype=np.uint8)

    def arr(key):
        a = j["arrays"].get(key)
        if not a:
            return None
        b = raw[a["offset"]:a["offset"] + a["bytes"]]
        if a["dtype"] == "i4x4f4x4":
            rec = b.view(np.int32).reshape(-1, 8)
            return rec[:, :4].copy(), rec[:, 4:].view(np.float32).copy()
        return b.view(np.int32 if a["dtype"] == "i4" else np.float32).reshape(a["count"], a["components"]) if a["components"] > 1 else b.view(np.int32 if a["dtype"] == "i4" else np.float32)
    return j, arr



DUMPS = {}


def dump_for(r):
    if r not in DUMPS:
        mf, _ = asset_file(val(COMPS[r]["d"].get("Mesh")))
        h = os.path.basename(mf) if mf else None
        DUMPS[r] = (h,) + load_dump(h) if h and os.path.exists(os.path.join(JOB["meshdump"], h + ".json")) else None
    return DUMPS[r]


# ----------------------------------------------------------------------------- armature (union of referenced bone slots)
bone_slots = []
for r in renderers:
    for b in lst(COMPS[r]["d"].get("Bones")):
        sid = val(b)
        if sid and sid in SLOTS and sid not in bone_slots:
            bone_slots.append(sid)
BSET = set(bone_slots)


def anchor_chain_has(sid, anc):
    while sid:
        if sid == anc:
            return True
        sid = SLOTS[sid]["parent"]
    return False


def bone_parent(sid):
    p = SLOTS[sid]["parent"]
    while p and p not in BSET:
        p = SLOTS[p]["parent"]
    return p


def nearest_bone(sid):
    while sid and sid not in BSET:
        sid = SLOTS[sid]["parent"]
    return sid


BNAME, used = {}, set()
for sid in bone_slots:
    n = SLOTS[sid]["name"] or "bone"
    base, k = n, 1
    while n in used:
        k += 1
        n = f"{base}.{k:03d}"
    used.add(n)
    BNAME[sid] = n


# Rest pose: the saved slot transforms hold whatever pose the avatar was in when packaged, so the rest pose comes
# from bind poses. Skinning ignores the renderer transform (bone world @ bind pose), so each mesh has its own mesh
# space and absolute bind poses of different meshes are not comparable; parent-relative ones are:
# local_rest(bone) = bind(parent) @ inverse(bind(bone)) from a mesh that binds both. Root bones are placed by the
# main body mesh (renderer world @ inverse(bind)); pairs no mesh binds keep their saved local offset.
REST, REST_SRC, RW_REST, CONFLICTS = {}, {}, {}, []


def anchor_of(sid):
    p = SLOTS[sid]["parent"]
    while p and p not in BSET:
        p = SLOTS[p]["parent"]
    return p


skinned_rs = [r for r in renderers if COMPS[r]["type"] == "SkinnedMeshRenderer" and dump_for(r)]
BPS = {}   # bone slot -> [(renderer, bind pose, weighted)]
nweighted = {}
for r in skinned_rs:
    h, j, arr = dump_for(r)
    bref = [val(b) for b in lst(COMPS[r]["d"].get("Bones"))]
    used_idx = set()
    if "bone_bindings" in j["arrays"]:
        bi, bwt = arr("bone_bindings")
        used_idx = set(np.unique(bi[bwt > 0]).tolist())
    nweighted[r] = len(used_idx)
    for i, b in enumerate(j["bones"]):
        ref = bref[i] if i < len(bref) else None
        if ref in BSET:
            BPS.setdefault(ref, []).append((r, np.array(b["bind_pose_row_major"], dtype=np.float64).reshape(4, 4), i in used_idx))
ORDER = sorted(skinned_rs, key=lambda r: (anchor_of(COMPS[r]["slot"]) is not None, -nweighted[r]))
RANK = {r: k for k, r in enumerate(ORDER)}
for v in BPS.values():
    v.sort(key=lambda e: (not e[2], RANK[e[0]]))


def rname(r):
    return SLOTS[COMPS[r]["slot"]]["name"]


def rest(sid):
    if sid in REST:
        return REST[sid]
    p = bone_parent(sid)
    if p is None:
        e = next((e for e in BPS.get(sid, []) if anchor_of(COMPS[e[0]]["slot"]) is None), None)
        REST[sid] = (np.array(world(COMPS[e[0]]["slot"])) @ np.linalg.inv(e[1])) if e else np.array(world(sid))
        REST_SRC[sid] = rname(e[0]) if e else "saved pose"
        return REST[sid]
    cands = []
    for r, bp_b, wb in BPS.get(sid, []):
        bp_p = next((bp for rr, bp, _ in BPS.get(p, []) if rr == r), None)
        if bp_p is not None:
            cands.append((r, bp_p @ np.linalg.inv(bp_b), wb))
    if cands:
        r0, loc, _ = cands[0]
        for r, l2, wb in cands[1:]:
            dev = float(np.abs(loc[:3, 3] - l2[:3, 3]).max())
            if wb and dev > 0.002:
                CONFLICTS.append({"bone": SLOTS[sid]["name"], "renderer": rname(r), "vs": rname(r0), "dev_m": round(dev, 4)})
        REST_SRC[sid] = rname(r0)
    else:
        loc = np.linalg.inv(np.array(world(p))) @ np.array(world(sid))
        REST_SRC[sid] = "saved pose"
    REST[sid] = rest(p) @ loc
    return REST[sid]


for sid in bone_slots:
    rest(sid)
def singular(m):  # zero-scaled slots (a common way to hide things in Resonite) have no inverse
    return abs(float(np.linalg.det(np.asarray(m)[:3, :3]))) < 1e-12


for r in renderers:
    a = anchor_of(COMPS[r]["slot"])
    rw = np.array(world(COMPS[r]["slot"]))
    if singular(rw) or (a is not None and singular(world(a))):
        warn(f"{path(COMPS[r]['slot'])}: renderer or its anchor bone has zero scale; skipped")
        continue
    RW_REST[r] = rw if a is None else REST[a] @ np.linalg.inv(np.array(world(a))) @ rw
REPORT["rest_pose"] = {"from_bind_poses": sum(1 for v in REST_SRC.values() if v != "saved pose"),
                       "from_saved_pose": [SLOTS[s]["name"] for s, v in REST_SRC.items() if v == "saved pose"],
                       "conflicts": CONFLICTS[:50], "conflict_count": len(CONFLICTS)}
if CONFLICTS:
    warn(f"{len(CONFLICTS)} parent-relative bind-pose disagreements > 2 mm (largest {max(c['dev_m'] for c in CONFLICTS):.3f} m); those meshes are skinned into the first mesh's rest")


# Orientation: the root placement above is only as good as the body renderer's transform, so square the rig up:
# left/right-named bones give the side axis, root -> head gives up; the avatar then faces -Y with the root at x=y=0.
def side_of(name):
    t = re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower())
    return 1 if ("left" in t or "l" in t) else -1 if ("right" in t or "r" in t) else 0


PTS = {sid: C3np @ REST[sid][:3, 3] for sid in bone_slots}
GA = Matrix.Identity(4)
_l = [PTS[s] for s in bone_slots if side_of(SLOTS[s]["name"]) == 1]
_r = [PTS[s] for s in bone_slots if side_of(SLOTS[s]["name"]) == -1]
_roots = [s for s in bone_slots if bone_parent(s) is None]
_root = max(_roots, key=lambda s: sum(1 for b in bone_slots if anchor_chain_has(b, s))) if _roots else None
_head = next((s for s in bone_slots if SLOTS[s]["name"].lower() == "head"), None)
if _l and _r and _root:
    up = (PTS[_head] - PTS[_root]) if _head else np.array([0.0, 0.0, 1.0])
    up = up / np.linalg.norm(up)
    side = np.mean(_l, axis=0) - np.mean(_r, axis=0)
    side = side - side.dot(up) * up
    side = side / np.linalg.norm(side)
    G3 = np.array([side, np.cross(up, side), up])
    t = -(G3 @ PTS[_root])
    t[2] = 0.0
    GA = Matrix(((*G3[0], t[0]), (*G3[1], t[1]), (*G3[2], t[2]), (0, 0, 0, 1)))
    REPORT["orientation"] = {"root": SLOTS[_root]["name"], "head": SLOTS[_head]["name"] if _head else None,
                             "yaw_deg": round(float(np.degrees(np.arctan2(side[1], side[0]))), 2),
                             "tilt_deg": round(float(np.degrees(np.arccos(np.clip(up[2], -1, 1)))), 2)}
else:
    warn("could not find left/right bones to square up the rig; orientation left as packaged")
GA3 = np.array(GA.to_3x3())
GAt = np.array(GA.translation)


def to_b_pt(a):
    return (a @ C3np.T) @ GA3.T + GAt


def to_b_dir(a):
    return (a @ C3np.T) @ GA3.T


def bw(sid):  # Blender-space rest matrix of a bone slot
    return GA @ C4 @ Matrix(REST[sid].tolist()) @ C4i


kids = {sid: [] for sid in bone_slots}
for sid in bone_slots:
    p = bone_parent(sid)
    if p:
        kids[p].append(sid)


def subtree(sid):
    return 1 + sum(subtree(k) for k in kids[sid])


arm_data = bpy.data.armatures.new("Armature")
arm = bpy.data.objects.new("Armature", arm_data)
bpy.context.scene.collection.objects.link(arm)
bpy.context.view_layer.objects.active = arm
bpy.ops.object.mode_set(mode="EDIT")
EB = {}
for sid in bone_slots:
    eb = arm_data.edit_bones.new(BNAME[sid])
    EB[sid] = eb
    eb.head = bw(sid).translation
for sid in bone_slots:
    eb = EB[sid]
    p = bone_parent(sid)
    if p:
        eb.parent = EB[p]
    h = Vector(eb.head)
    ch = [k for k in kids[sid] if (Vector(EB[k].head) - h).length > 1e-4]
    if ch:
        best = max(ch, key=subtree)
        tail = Vector(EB[best].head)
    elif p and (h - Vector(EB[p].head)).length > 1e-4:
        d = h - Vector(EB[p].head)
        tail = h + d.normalized() * max(0.01, min(d.length * 0.5, 0.05))
    else:
        tail = h + Vector((0, 0, 0.05))
    eb.tail = tail
    up = bw(sid).to_3x3() @ Vector((0, 0, 1))
    if up.length > 1e-6:
        eb.align_roll(up.normalized())
bpy.ops.object.mode_set(mode="OBJECT")
REPORT["bones"] = len(bone_slots)

# ----------------------------------------------------------------------------- textures + materials
TEXDIR = JOB["textures"]
os.makedirs(TEXDIR, exist_ok=True)
IMG = {}


def srgb_to_lin(c):
    c = float(c)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def color(f, default=(1, 1, 1, 1)):
    v = val(f)
    if not isinstance(v, list) or len(v) < 4:
        return list(default)
    prof = v[4] if len(v) > 4 else "Linear"
    rgb = [srgb_to_lin(x) for x in v[:3]] if str(prof).startswith("sRGB") else [float(x) for x in v[:3]]
    return rgb + [float(v[3])]


def image(ref, label, non_color=False):
    p, c = asset_file(ref)
    if not p:
        return None
    if ref in IMG:
        return IMG[ref]
    with open(p, "rb") as fh:
        head = fh.read(16)
    ext = ".png" if head.startswith(b"\x89PNG") else ".webp" if head[8:12] == b"WEBP" else ".jpg" if head.startswith(b"\xff\xd8") else ".psd" if head.startswith(b"8BPS") else ".tga" if p.lower().endswith(".tga") else None
    if not ext:
        warn(f"texture {ref}: unknown format {head[:8]!r}; skipped")
        return None
    dst = os.path.join(TEXDIR, re.sub(r"[^A-Za-z0-9_]+", "_", label) + ext)
    shutil.copyfile(p, dst)
    im = bpy.data.images.load(dst)
    im.name = os.path.splitext(os.path.basename(dst))[0]
    if non_color or val(c["d"].get("IsNormalMap")):
        im.colorspace_settings.name = "Non-Color"
    im.pack()
    IMG[ref] = im
    return im


MATS, MATINFO = {}, []
ALPHA_CULL = float(JOB.get("alpha_cull", 0.5))
ALPHA = {}


def base_tex_info(ref):
    c = COMPS.get(ref)
    if not c:
        return None, None, None
    d, t = c["d"], c["type"]
    key = "MainTexture" if t == "XiexeToonMaterial" else "Texture" if t == "UnlitMaterial" else "AlbedoTexture" if t.startswith("PBS_") else None
    clip = val(d.get("AlphaClip")) if t == "XiexeToonMaterial" else val(d.get("AlphaCutoff"))
    return (val(d.get(key)) if key else None), val(d.get("BlendMode")), clip


def alpha_plane(tref, label):
    if tref not in ALPHA:
        im = image(tref, label)
        if im is None:
            ALPHA[tref] = None
        else:
            w, h = im.size
            px = np.empty(w * h * 4, dtype=np.float32)
            im.pixels.foreach_get(px)
            ALPHA[tref] = px.reshape(h, w, 4)[:, :, 3].copy()
    return ALPHA[tref]


def make_material(ref, label):
    if ref in MATS:
        return MATS[ref]
    c = COMPS.get(ref)
    m = bpy.data.materials.new(label)
    try:
        m.use_nodes = True
    except Exception:
        pass
    nt = m.node_tree
    nodes, links = nt.nodes, nt.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    info = {"material": label, "resonite_id": ref, "type": c["type"] if c else None}
    if not c:
        warn(f"{label}: material {ref} not found")
        MATS[ref] = m
        return m
    d, t = c["d"], c["type"]

    def tex_node(r, lab, non_color=False):
        im = image(val(d.get(r)), f"{label}_{lab}", non_color) if val(d.get(r)) else None
        if not im:
            return None
        n = nodes.new("ShaderNodeTexImage")
        n.image = im
        info[f"tex_{lab}"] = im.name
        return n

    def mul(node_out, rgba):
        if all(abs(x - 1) < 1e-4 for x in rgba[:3]):
            return node_out
        mx = nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        mx.blend_type = "MULTIPLY"
        mx.inputs["Factor"].default_value = 1.0
        links.new(node_out, mx.inputs["A"] if "A" in mx.inputs else mx.inputs[6])
        mx.inputs[7].default_value = rgba
        return mx.outputs[2]

    if t == "XiexeToonMaterial":
        base_t, base_c, blend, cull = "MainTexture", color(d.get("Color")), val(d.get("BlendMode")), val(d.get("Culling"))
        metal, rough = float(val(d.get("Metallic")) or 0), 1 - float(val(d.get("Glossiness")) or 0)
        nrm_t, em_t, em_c = "NormalMap", "EmissionMap", color(d.get("EmissionColor"), (0, 0, 0, 0))
    elif t.startswith("PBS_"):
        base_t, base_c, blend, cull = "AlbedoTexture", color(d.get("AlbedoColor")), val(d.get("BlendMode")), "Off" if "DualSided" in t else val(d.get("Culling")) or "Back"
        metal, rough = float(val(d.get("Metallic")) or 0), 1 - float(val(d.get("Smoothness")) or 0)
        nrm_t, em_t, em_c = "NormalMap", "EmissiveMap", color(d.get("EmissiveColor"), (0, 0, 0, 0))
    elif t == "UnlitMaterial":
        base_t, base_c, blend, cull = "Texture", color(d.get("TintColor")), val(d.get("BlendMode")), val(d.get("Sidedness")) or "Back"
        metal, rough, nrm_t, em_t, em_c = 0.0, 1.0, None, None, (0, 0, 0, 0)
        info["unlit"] = True
    else:
        warn(f"{label}: unsupported material type {t}; plain white")
        base_t, base_c, blend, cull, metal, rough, nrm_t, em_t, em_c = None, [1, 1, 1, 1], "Opaque", "Back", 0.0, 1.0, None, None, (0, 0, 0, 0)
    info.update(blend=blend, culling=cull, color=[round(x, 4) for x in base_c], metallic=metal, roughness=rough)
    bt = tex_node(base_t, "BaseColor") if base_t else None
    if bt:
        links.new(mul(bt.outputs["Color"], base_c), bsdf.inputs["Base Color"])
        if blend in ("Alpha", "Cutout", "Transparent", "Additive", "Multiply"):
            links.new(bt.outputs["Alpha"], bsdf.inputs["Alpha"])
    else:
        bsdf.inputs["Base Color"].default_value = base_c
    if not bt and blend in ("Alpha", "Transparent") and base_c[3] < 1:
        bsdf.inputs["Alpha"].default_value = base_c[3]
    bsdf.inputs["Metallic"].default_value = metal
    bsdf.inputs["Roughness"].default_value = rough
    nm = tex_node(nrm_t, "Normal", True) if nrm_t else None
    if nm:
        nmap = nodes.new("ShaderNodeNormalMap")
        links.new(nm.outputs["Color"], nmap.inputs["Color"])
        links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    em = tex_node(em_t, "Emission") if em_t else None
    if em and max(em_c[:3]) > 0:
        links.new(mul(em.outputs["Color"], em_c), bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = 1.0
    elif max(em_c[:3]) > 0:
        bsdf.inputs["Emission Color"].default_value = em_c
        bsdf.inputs["Emission Strength"].default_value = 1.0
    m.use_backface_culling = cull not in ("Off", "DoubleSided")
    try:
        m.surface_render_method = "BLENDED" if blend in ("Alpha", "Transparent", "Additive") else "DITHERED"
    except Exception:
        pass
    MATS[ref] = m
    MATINFO.append(info)
    return m


# ----------------------------------------------------------------------------- meshes
meshes_info = []
for r in renderers:
    c = COMPS[r]
    sid = c["slot"]
    name = SLOTS[sid]["name"] or "mesh"
    if r not in RW_REST:  # zero scale, warned above
        continue
    if not dump_for(r):
        warn(f"{path(sid)}: mesh asset or MeshxDump output missing")
        continue
    h, j, arr = dump_for(r)
    P = arr("positions").astype(np.float64)
    N = arr("normals")
    nv = len(P)
    rworld = RW_REST[r]
    bones = lst(c["d"].get("Bones"))
    bref = [val(b) for b in bones]
    skinned = c["type"] == "SkinnedMeshRenderer" and j["bones"] and "bone_bindings" in j["arrays"]
    fallback = nearest_bone(sid) or _root  # the renderer's own bone, else the armature root
    if skinned:
        bi, bwt = arr("bone_bindings")
        S = np.zeros((len(j["bones"]), 4, 4))
        for i, b in enumerate(j["bones"]):
            bp = np.array(b["bind_pose_row_major"], dtype=np.float64).reshape(4, 4)
            ref = bref[i] if i < len(bref) else None
            S[i] = (REST[ref] @ bp) if ref in REST else rworld
        bi = np.clip(bi, 0, len(S) - 1)
        wsum = bwt.sum(1)
        bwn = np.where(wsum[:, None] > 1e-8, bwt / np.maximum(wsum[:, None], 1e-8), 0)
        M = np.einsum("vk,vkij->vij", bwn, S[bi])
        M[wsum <= 1e-8] = rworld
        null_w = sum(int(((bi == i) & (bwt > 0)).any(1).sum()) for i in range(len(S)) if not (i < len(bref) and bref[i] in SLOTS))
        if null_w:
            warn(f"{name}: {null_w} vertices weighted to bones with no slot; posed by the renderer transform, skinned to {BNAME[fallback] if fallback else 'nothing'}")
    else:
        M = np.broadcast_to(rworld, (nv, 4, 4))
    Ph = np.c_[P, np.ones(nv)]
    W = np.einsum("vij,vj->vi", M, Ph)[:, :3]
    L = M[:, :3, :3]
    # vertices skinned only to zero-scaled bones have a singular L: leave their normals zero (Blender's default)
    okL = np.abs(np.linalg.det(L)) > 1e-12
    Lit = np.zeros_like(L)
    Lit[okL] = np.linalg.inv(L[okL]).transpose(0, 2, 1)
    if not okL.all():
        warn(f"{name}: {int((~okL).sum())} vertices collapsed by zero-scaled bones")
    VB = to_b_pt(W)
    NB = None
    if N is not None:
        n = np.einsum("vij,vj->vi", Lit, N.astype(np.float64))
        NB = to_b_dir(n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12))
    tris, mat_idx = [], []
    for s in j["submeshes"]:
        if s["topology"] != "Triangles":
            continue
        ix = arr(s["indices"]).reshape(-1, 3)
        tris.append(ix)
        mat_idx.append(np.full(len(ix), s["index"], dtype=np.int32))
    if not tris:
        warn(f"{name}: no triangle submeshes")
        continue
    T = np.concatenate(tris)
    MI = np.concatenate(mat_idx)
    # Alpha cull: the game's toon permutation renders masked materials without a texture opacity source, so
    # triangles whose base texture is transparent at every sample (corners, centroid, midpoints) would show as
    # solid patches. Drop them; partially transparent triangles stay (and render opaque).
    culled = 0
    uv0_all = arr("uv0")
    mats_r = [val(x) for x in lst(c["d"].get("Materials"))]
    if ALPHA_CULL > 0 and uv0_all is not None and mats_r:
        keep = np.ones(len(T), dtype=bool)
        for si in np.unique(MI):
            ref = mats_r[min(int(si), len(mats_r) - 1)]
            tref, blend, clip = base_tex_info(ref)
            if blend not in ("Alpha", "Cutout", "Transparent") or not tref:
                continue
            A = alpha_plane(tref, f"{name}_{int(si)}_BaseColor")
            if A is None:
                continue
            thr = float(clip) if blend == "Cutout" and clip and clip > 0 else ALPHA_CULL
            rows = np.nonzero(MI == si)[0]
            uvt = uv0_all[T[rows]].astype(np.float64)
            cen = uvt.mean(1)
            pts = [uvt[:, 0], uvt[:, 1], uvt[:, 2], cen, (uvt[:, 0] + cen) / 2, (uvt[:, 1] + cen) / 2, (uvt[:, 2] + cen) / 2]
            hh, ww = A.shape
            amax = np.max([A[np.clip(((p[:, 1] % 1.0) * hh).astype(int), 0, hh - 1), np.clip(((p[:, 0] % 1.0) * ww).astype(int), 0, ww - 1)] for p in pts], axis=0)
            keep[rows[amax < thr]] = False
        culled = int((~keep).sum())
        T, MI = T[keep], MI[keep]
    flipped = False
    if NB is not None:
        fn = np.cross(VB[T[:, 1]] - VB[T[:, 0]], VB[T[:, 2]] - VB[T[:, 0]])
        agree = float(np.mean(np.sign(np.einsum("ij,ij->i", fn, NB[T[:, 0]] + NB[T[:, 1]] + NB[T[:, 2]]))))
        if agree < 0:
            T = T[:, ::-1].copy()
            flipped = True
    me = bpy.data.meshes.new(name)
    me.vertices.add(nv)
    me.vertices.foreach_set("co", VB.astype(np.float32).ravel())
    me.loops.add(len(T) * 3)
    me.loops.foreach_set("vertex_index", T.astype(np.int32).ravel())
    me.polygons.add(len(T))
    me.polygons.foreach_set("loop_start", np.arange(0, len(T) * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("material_index", MI)
    me.update(calc_edges=True)
    # Resonite meshes can carry degenerate or duplicate triangles; Blender needs them gone before custom normals
    bad = (T[:, 0] == T[:, 1]) | (T[:, 1] == T[:, 2]) | (T[:, 0] == T[:, 2])
    if bad.any():
        keep = ~bad
        T, MI = T[keep], MI[keep]
        me = None
    if me is None:
        me = bpy.data.meshes.new(name)
        me.vertices.add(nv)
        me.vertices.foreach_set("co", VB.astype(np.float32).ravel())
        me.loops.add(len(T) * 3)
        me.loops.foreach_set("vertex_index", T.astype(np.int32).ravel())
        me.polygons.add(len(T))
        me.polygons.foreach_set("loop_start", np.arange(0, len(T) * 3, 3, dtype=np.int32))
        me.polygons.foreach_set("material_index", MI)
        me.update(calc_edges=True)
    nloops = len(me.loops)
    if me.validate(verbose=False, clean_customdata=False) or len(me.loops) != nloops:
        warn(f"{name}: Blender validate() changed the mesh ({nloops} -> {len(me.loops)} loops)")
    REPORT.setdefault("degenerate_tris_removed", {})[name] = int(bad.sum())
    REPORT.setdefault("alpha_culled_tris", {})[name] = culled
    uv0 = arr("uv0")
    if uv0 is None and j.get("uv_channels"):
        warn(f"{name}: {j['uv_channels']} UV channels but no usable uv0; textures will not map")
    if uv0 is not None:
        uvl = me.uv_layers.new(name="UVMap")
        lv = np.empty(len(me.loops), dtype=np.int32)
        me.loops.foreach_get("vertex_index", lv)
        uvl.data.foreach_set("uv", uv0[lv].astype(np.float32).ravel())
    me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), dtype=bool))
    if NB is not None:
        me.normals_split_custom_set_from_vertices(NB.astype(np.float32).tolist())
    mats = [val(x) for x in lst(c["d"].get("Materials"))]
    for i in range(max(len(j["submeshes"]), 1)):
        ref = mats[min(i, len(mats) - 1)] if mats else None
        me.materials.append(make_material(ref, f"{name}_{i}") if ref else None)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    ob.parent = arm
    mod = ob.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    # weights
    groups = {}
    if skinned:
        for k in range(4):
            idxk, wk = bi[:, k], bwn[:, k]
            for bidx in np.unique(idxk[wk > 0]):
                ref = bref[bidx] if bidx < len(bref) else None
                tgt = ref if ref in BSET else fallback
                if tgt is None:
                    continue
                g = groups.get(tgt) or ob.vertex_groups.new(name=BNAME[tgt])
                groups[tgt] = g
                sel = np.nonzero((idxk == bidx) & (wk > 0))[0]
                for v, w in zip(sel.tolist(), wk[sel].tolist()):
                    g.add([v], w, "ADD")
        unweighted = np.nonzero(wsum <= 1e-8)[0]
    else:
        unweighted = np.arange(nv)
    if len(unweighted) and fallback:
        g = groups.get(fallback) or ob.vertex_groups.new(name=BNAME[fallback])
        g.add(unweighted.tolist(), 1.0, "REPLACE")
    # blendshapes
    weights = [float(val(x) or 0) for x in lst(c["d"].get("BlendShapeWeights"))]
    nkeys = 0
    if j["blendshapes"]:
        ob.shape_key_add(name="Basis", from_mix=False)
        for si, bs in enumerate(j["blendshapes"]):
            fr = max(bs["frames"], key=lambda f: f["weight"]) if bs["frames"] else None
            kb = ob.shape_key_add(name=bs["name"], from_mix=False)
            nkeys += 1
            if fr and fr["count"]:
                ii = arr(fr["key"] + "_idx")
                dp = arr(fr["key"] + "_pos").astype(np.float64)
                dw = to_b_dir(np.einsum("vij,vj->vi", L[ii], dp))
                co = VB.copy()
                co[ii] += dw
                kb.data.foreach_set("co", co.astype(np.float32).ravel())
            # Resonite applies delta * weight / frame weight (frames are not always authored at 1)
            w = weights[si] if si < len(weights) else 0.0
            fw = fr["weight"] if fr and abs(fr["weight"]) > 1e-6 else 1.0
            v = w / fw
            if abs(v) > 1:
                warn(f"{name}: shape {bs['name']} value {v:.3f} is beyond 1 (weight {w:.3f}, frame weight {fw:.3f})")
            kb.slider_min, kb.slider_max = max(-10.0, min(0.0, v)), min(10.0, max(1.0, v))  # value clamps to the slider range
            kb.value = v
    meshes_info.append({"object": name, "slot": path(sid), "mesh": h, "verts": nv, "tris": len(T), "submeshes": len(j["submeshes"]),
                        "skinned": bool(skinned), "winding_reversed": flipped, "shape_keys": nkeys,
                        "active_shapes": {j["blendshapes"][i]["name"]: round(w, 3) for i, w in enumerate(weights) if abs(w) > 1e-4 and i < len(j["blendshapes"])},
                        "materials": [m.name if m else None for m in me.materials]})

mesh_objs = [o for o in bpy.data.objects if o.type == "MESH"]
minz = min(float(np.min(np.array([v.co.z for v in o.data.vertices]))) for o in mesh_objs) if mesh_objs else 0.0
if abs(minz) > 1e-6:
    for o in mesh_objs:
        me = o.data
        blocks = list(me.shape_keys.key_blocks) if me.shape_keys else []
        for kb in blocks:
            a = np.empty(len(me.vertices) * 3, dtype=np.float32)
            kb.data.foreach_get("co", a)
            a[2::3] -= minz
            kb.data.foreach_set("co", a)
        a = np.empty(len(me.vertices) * 3, dtype=np.float32)
        me.vertices.foreach_get("co", a)
        a[2::3] -= minz
        me.vertices.foreach_set("co", a)
        me.update()
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for eb in arm_data.edit_bones:
        eb.head.z -= minz
        eb.tail.z -= minz
    bpy.ops.object.mode_set(mode="OBJECT")
REPORT["ground_shift_m"] = round(-minz, 4)
REPORT["meshes"] = meshes_info
REPORT["materials"] = MATINFO
zs = [v.co.z for o in bpy.data.objects if o.type == "MESH" for v in o.data.vertices]
REPORT["height_m"] = round(max(zs) - min(zs), 4) if zs else 0
REPORT["humanoid_refs"] = {}
for cid, c in COMPS.items():
    if c["type"] == "VRIK":
        REPORT["humanoid_refs"]["vrik_slot"] = path(c["slot"])
dyn = []
for cid, c in COMPS.items():
    if c["type"] == "DynamicBoneChain" and c["slot"] and active_chain(c["slot"]):
        d = c["d"]
        dyn.append({"root": SLOTS[c["slot"]]["name"], "bones": [SLOTS[val(b.get("BoneSlot"))]["name"] for b in lst(d.get("Bones")) if isinstance(b, dict) and val(b.get("BoneSlot")) in SLOTS],
                    "inertia": val(d.get("Inertia")), "damping": val(d.get("Damping")), "elasticity": val(d.get("Elasticity")),
                    "stiffness": val(d.get("Stiffness")), "gravity": val(d.get("Gravity"))})
REPORT["dynamic_bone_chains"] = dyn
os.makedirs(os.path.dirname(os.path.abspath(JOB["out_blend"])), exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(JOB["out_blend"]), compress=True)
with open(JOB["report"], "w", encoding="utf-8") as fh:
    json.dump(REPORT, fh, indent=1)
print("OK", JOB["out_blend"], len(meshes_info), "meshes", len(bone_slots), "bones")
