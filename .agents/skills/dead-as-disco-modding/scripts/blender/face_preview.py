"""Render face close-ups of an avatar with chosen shape-key weights (headless Blender; the input is never saved).

Usage: blender -b --factory-startup --python-exit-code 1 -P face_preview.py -- <input .blend|.glb|.gltf|.vrm|.fbx> <out_dir> <job.json>

job.json (only "variants" is required):
  variants      {"name": {"shape key": weight, ...}, ...}  rendered in name order, on top of the file's own key values
  eye_variants  {"name": weight}   also set the blink shape(s) to this weight in that variant
  section_variants {"name": state}  dadmod builds with blink method "sections": show only the blink copies of this state
                (0 open, 1 half, 2 closed; materials named *__blink<state>)
  eye_keys      ["shape key", ...] blink shape(s); default: the first group of blink_auto found on the meshes
  blink_auto    [[lower-case name, ...], ...]  candidate groups (dadmod.expressions.BLINK_AUTO)
  mouth_auto    the same for an open-mouth shape, used only to frame the face
  only_objects  meshes to render; default: the meshes that carry the blink shape (hides hair and glasses)
  front         -1 when the character faces -Y (dadmod builds), +1 for +Y; default: from the blink vertices' normals
Writes <name>.png per variant, sheet.png (variants side by side, in name order) and face-preview.json.
"""
import json
import os
import re
import sys

import bpy
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
SRC, OUT = argv[0], argv[1]
JOB = json.load(open(argv[2], encoding="utf-8"))
os.makedirs(OUT, exist_ok=True)

ext = os.path.splitext(SRC)[1].lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=SRC)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext in (".glb", ".gltf", ".vrm"):
        bpy.ops.import_scene.gltf(filepath=SRC)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=SRC)
    else:
        raise SystemExit(f"unsupported input: {ext}")

sc = bpy.context.scene
keyed = [o for o in sc.objects if o.type == "MESH" and o.data.shape_keys and len(o.data.shape_keys.key_blocks) > 1]
BLINK_MAT = re.compile(r"__blink([012])$")


def blink_states(o):
    """material index -> blink state for the blink copy slots of a mesh"""
    return {i: int(m.group(1)) for i, s in enumerate(o.material_slots) if s.material for m in [BLINK_MAT.search(s.material.name)] if m}


sectioned = [o for o in sc.objects if o.type == "MESH" and blink_states(o)]
baseline = {(o.name, kb.name): kb.value for o in keyed for kb in o.data.shape_keys.key_blocks[1:]}


def mkey(s):
    return re.sub(r"\W+", "_", s.lower()).strip("_")


by_key = {}
for o in keyed:
    for kb in o.data.shape_keys.key_blocks[1:]:
        by_key.setdefault(mkey(kb.name), kb.name)


def resolve(name):
    if any(name in o.data.shape_keys.key_blocks for o in keyed):
        return name
    return by_key.get(mkey(name))


def pick(groups):
    for g in groups or []:
        if all(x in by_key for x in g):
            return [by_key[x] for x in g]
    return []


eye_keys = [k for k in (resolve(n) for n in JOB["eye_keys"]) if k] if JOB.get("eye_keys") else pick(JOB.get("blink_auto"))
mouth_keys = pick(JOB.get("mouth_auto"))
dg = bpy.context.evaluated_depsgraph_get()


def world_points(o):
    ev = o.evaluated_get(dg)
    em = ev.to_mesh()
    n = len(em.vertices)
    co = np.empty(n * 3)
    em.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    if n != len(o.data.vertices):
        return None
    M = np.array(o.matrix_world)
    return co.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]


def moved_normals(name):
    """Mean world-space normal of the vertices a shape key moves (eyelids face forward)."""
    acc = np.zeros(3)
    for o in keyed:
        kbs = o.data.shape_keys.key_blocks
        if name not in kbs:
            continue
        kb = kbs[name]
        n = len(o.data.vertices)
        a = np.empty(n * 3)
        b = np.empty(n * 3)
        kb.data.foreach_get("co", a)
        kb.relative_key.data.foreach_get("co", b)
        m = np.linalg.norm((a - b).reshape(-1, 3), axis=1) > 1e-6
        if m.any():
            nr = np.empty(n * 3)
            o.data.vertices.foreach_get("normal", nr)
            acc += (nr.reshape(-1, 3)[m] @ np.array(o.matrix_world)[:3, :3].T).sum(0)
    return acc


def moved(name):
    pts = []
    for o in keyed:
        kbs = o.data.shape_keys.key_blocks
        if name not in kbs:
            continue
        kb = kbs[name]
        n = len(o.data.vertices)
        a = np.empty(n * 3)
        b = np.empty(n * 3)
        kb.data.foreach_get("co", a)
        kb.relative_key.data.foreach_get("co", b)
        m = np.linalg.norm((a - b).reshape(-1, 3), axis=1) > 1e-6
        P = world_points(o) if m.any() else None
        if P is not None:
            pts.append(P[m])
    return np.concatenate(pts) if pts else None


only = JOB.get("only_objects") or sorted({o.name for o in keyed for k in eye_keys if k in o.data.shape_keys.key_blocks} | {o.name for o in sectioned})
render_objs = [o for o in sc.objects if o.type == "MESH" and o.visible_get() and (not only or o.name in only)]
for o in sc.objects:
    if o.type == "MESH":
        o.hide_render = o not in render_objs
clouds = [p for p in (world_points(o) for o in render_objs) if p is not None and len(p)]
if not clouds:
    raise SystemExit("no visible mesh to render")
allp = np.concatenate(clouds)

eyes = [p for p in (moved(k) for k in eye_keys) if p is not None]


def section_points(state):
    pts = []
    for o in sectioned:
        st = blink_states(o)
        P = world_points(o)
        if P is None:
            continue
        idx = sorted({v for p in o.data.polygons if st.get(p.material_index) == state for v in p.vertices})
        if idx:
            pts.append(P[idx])
    return pts


if not eyes and sectioned:
    eyes = section_points(2)  # the closed copies sit where the eyelids are
eyes = np.concatenate(eyes) if eyes else None
mouth = moved(mouth_keys[0]) if mouth_keys else None
if eyes is not None and len(eyes):
    ec = eyes.mean(0)
    width = float(np.ptp(eyes[:, 0])) or 0.1 * float(np.ptp(allp[:, 2]))
    if mouth is not None and len(mouth):
        mc = mouth.mean(0)
        c = (ec + mc) / 2
        span = max(width, 2.2 * abs(float(ec[2] - mc[2]))) * 1.7
    else:
        c = ec - np.array([0.0, 0.0, width * 0.25])
        span = width * 1.9
    nsum = sum((moved_normals(k) for k in eye_keys), np.zeros(3)) if eye_keys else np.zeros(3)
    if JOB.get("front") in (-1, 1):
        front = float(JOB["front"])
    elif abs(nsum[1]) > 1e-9:
        front = -1.0 if nsum[1] < 0 else 1.0
    else:
        band = allp[np.abs(allp[:, 2] - ec[2]) < span / 2]
        front = -1.0 if len(band) and ec[1] < float(np.median(band[:, 1])) else 1.0
    framing = "eyes+mouth" if mouth is not None else "eyes"
else:
    lo, hi = allp.min(0), allp.max(0)
    span = float(hi[2] - lo[2]) * 0.16
    c = np.array([(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2] - span * 0.55])
    front = float(JOB.get("front", -1))  # pipeline convention: the character faces -Y
    framing = "top of bounds (no blink shape found)"

cam_data = bpy.data.cameras.new("FaceCam")
cam_data.type = "ORTHO"
cam_data.ortho_scale = float(span)
cam_data.clip_start = span * 0.01
cam_data.clip_end = span * 100
cam = bpy.data.objects.new("FaceCam", cam_data)
sc.collection.objects.link(cam)
cam.location = (float(c[0]), float(c[1] + front * span * 10), float(c[2]))
cam.rotation_euler = (np.pi / 2, 0.0, 0.0 if front < 0 else np.pi)
sc.camera = cam
sc.render.engine = "BLENDER_WORKBENCH"
sc.display.shading.light = "FLAT"
sc.display.shading.color_type = "TEXTURE"
sc.view_settings.view_transform = "Standard"
sc.render.resolution_x = sc.render.resolution_y = int(JOB.get("resolution", 512))
sc.render.film_transparent = False
sc.render.image_settings.file_format = "PNG"


def apply(weights):
    missing = []
    for o in keyed:
        for kb in o.data.shape_keys.key_blocks[1:]:
            kb.value = baseline[(o.name, kb.name)]
    for name, w in weights.items():
        r = resolve(name)
        if not r:
            missing.append(name)
            continue
        for o in keyed:
            kb = o.data.shape_keys.key_blocks.get(r)
            if kb is not None:
                kb.slider_min = min(kb.slider_min, w)
                kb.slider_max = max(kb.slider_max, w)
                kb.value = w
    return missing


report = {"input": SRC, "eye_keys": eye_keys, "mouth_keys": mouth_keys, "framing": framing, "rendered_objects": [o.name for o in render_objs],
          "center": [round(float(x), 4) for x in c], "span": round(float(span), 4), "front": front, "variants": {}}
names = sorted(JOB["variants"])
for name in names:
    w = dict(JOB["variants"][name])
    ew = (JOB.get("eye_variants") or {}).get(name)
    if ew is not None:
        for k in eye_keys:
            w[k] = float(ew)
    missing = apply(w)
    state = (JOB.get("section_variants") or {}).get(name)
    temps = []
    if state is not None:
        # render a copy of each sectioned mesh without the blink copies of the other states
        import bmesh
        for o in sectioned:
            if o.hide_render:
                continue
            t = o.copy()
            t.data = o.data.copy()
            sc.collection.objects.link(t)
            st = blink_states(o)
            bm = bmesh.new()
            bm.from_mesh(t.data)
            bmesh.ops.delete(bm, geom=[f for f in bm.faces if st.get(f.material_index, state) != state], context="FACES")
            bm.to_mesh(t.data)
            bm.free()
            o.hide_render = True
            temps.append((o, t))
    if state is not None and not temps:
        missing = list(missing) + ["blink sections (none in this file: nothing to switch)"]
    path = os.path.join(OUT, f"{name}.png")
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)
    for o, t in temps:
        bpy.data.objects.remove(t, do_unlink=True)
        o.hide_render = False
    if state is not None and temps:
        w = {**w, "blink section": ["open", "half", "closed"][state]}
    report["variants"][name] = {"file": path, "weights": w, "missing": missing}

tiles = []
for name in names:
    im = bpy.data.images.load(report["variants"][name]["file"])
    w_, h_ = im.size
    px = np.empty(w_ * h_ * 4, dtype=np.float32)
    im.pixels.foreach_get(px)
    tiles.append(px.reshape(h_, w_, 4))
    bpy.data.images.remove(im)
sheet = np.concatenate(tiles, axis=1)
img = bpy.data.images.new("_face_sheet", sheet.shape[1], sheet.shape[0], alpha=True)
img.pixels.foreach_set(sheet.ravel())
img.filepath_raw = os.path.join(OUT, "sheet.png")
img.file_format = "PNG"
img.save()
report["sheet"] = img.filepath_raw
with open(os.path.join(OUT, "face-preview.json"), "w", encoding="utf-8") as f:
    json.dump(report, f, indent=1, ensure_ascii=False)
print("FACE_PREVIEW_OK", os.path.join(OUT, "face-preview.json"))
