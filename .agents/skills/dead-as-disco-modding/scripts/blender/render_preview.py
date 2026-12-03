"""Render QA previews of an adapted avatar .blend (rest + stress pose) and a Locker icon.

Usage: blender -b --factory-startup --python-exit-code 1 -P render_preview.py -- <adapted.blend> <out_dir> [icon_px]
Outputs: preview_rest.png, preview_pose.png, icon.png (square, head-and-shoulders), preview-report.json
"""
import json
import math
import os
import sys

import bpy
from mathutils import Euler, Vector

argv = sys.argv[sys.argv.index("--") + 1:]
blend, out = argv[0], argv[1]
icon_px = int(argv[2]) if len(argv) > 2 else 256
bpy.ops.wm.open_mainfile(filepath=blend)
os.makedirs(out, exist_ok=True)
scene = bpy.context.scene
arm = next(o for o in scene.objects if o.type == "ARMATURE")
meshes = [o for o in scene.objects if o.type == "MESH"]
# blink copies (half / closed eyelids, see adapt_avatar.py) are hidden in game until a blink: drop them from the renders
# (the .blend is never saved)
import re
import bmesh
for o in meshes:
    hide = {i for i, s in enumerate(o.material_slots) if s.material and re.search(r"__blink[12]$", s.material.name)}
    if hide:
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.material_index in hide], context="FACES")
        bm.to_mesh(o.data)
        bm.free()
U = 1.0 / scene.unit_settings.scale_length if scene.unit_settings.scale_length else 1.0

scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE"
scene.render.film_transparent = False
scene.world = scene.world or bpy.data.worlds.new("W")
scene.render.image_settings.file_format = "PNG"
scene.view_settings.view_transform = "Standard"
scene.view_settings.exposure = 0.6


def bounds():
    pts = [o.matrix_world @ Vector(c) for o in meshes for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


cam_data = bpy.data.cameras.new("Cam")
cam_data.type = "ORTHO"
cam = bpy.data.objects.new("Cam", cam_data)
scene.collection.objects.link(cam)
scene.camera = cam
cam_data.clip_end = 100 * U


def shoot(path, center, size, view="front", res=(768, 1024), width=0.0):
    scene.render.resolution_x, scene.render.resolution_y = res
    # ortho_scale spans the longer image side: fit both the height (size) and the width
    cam_data.ortho_scale = max(size * max(res) / res[1], width * max(res) / res[0])
    d = 5 * U
    if view == "front":   # character faces -Y
        cam.location = center + Vector((0, -d, 0))
        cam.rotation_euler = Euler((math.radians(90), 0, 0))
    elif view == "side":
        cam.location = center + Vector((d, 0, 0))
        cam.rotation_euler = Euler((math.radians(90), 0, math.radians(90)))
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)


lo, hi = bounds()
c = (lo + hi) / 2
h = hi.z - lo.z
shoot(os.path.join(out, "preview_rest.png"), c, h * 1.08, "front", width=(hi.x - lo.x) * 1.08)
shoot(os.path.join(out, "preview_rest_side.png"), c, h * 1.08, "side", width=(hi.y - lo.y) * 1.08)

# icon: head and shoulders
head = arm.pose.bones.get("head")
neck = arm.pose.bones.get("neck_01")
hc = arm.matrix_world @ head.head if head else c
isz = max(0.42 * U, (hc - (arm.matrix_world @ neck.head)).length * 5) if neck else h * 0.3
shoot(os.path.join(out, "icon.png"), hc + Vector((0, 0, isz * 0.12)), isz, "front", (icon_px, icon_px))

# stress pose: arms up/forward with forearm twist, knee bend, spine bend, head turn
pose = {
    "upperarm_l": (0, 0, -50), "upperarm_r": (0, 0, 50), "lowerarm_l": (0, 60, 0), "lowerarm_r": (0, -60, 0),
    "hand_l": (40, 0, 0), "hand_r": (-40, 0, 0), "thigh_l": (0, 0, 40), "calf_l": (0, 0, -70), "spine_02": (0, 0, 15),
    "neck_01": (0, 20, 0), "head": (0, 20, 0), "lowerarm_twist_01_l": (60, 0, 0), "lowerarm_twist_01_r": (-60, 0, 0),
}
applied = []
for n, (x, y, z) in pose.items():
    pb = arm.pose.bones.get(n)
    if pb:
        pb.rotation_mode = "XYZ"
        pb.rotation_euler = Euler((math.radians(x), math.radians(y), math.radians(z)))
        applied.append(n)
bpy.context.view_layer.update()
lo2, hi2 = bounds()
c2 = (lo2 + hi2) / 2
shoot(os.path.join(out, "preview_pose.png"), c2, (hi2.z - lo2.z) * 1.1, "front", width=(hi2.x - lo2.x) * 1.1)
json.dump({"height_m": round(h / U, 4), "posed_bones": applied}, open(os.path.join(out, "preview-report.json"), "w"), indent=1)
print("[preview] done", out)
