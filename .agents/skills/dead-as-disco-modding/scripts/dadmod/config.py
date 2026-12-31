"""Avatar config (dadmod.avatar/1) and machine-local config (dadmod.local/1) loading + validation.

The avatar config is portable (no machine paths except source.path, which may be relative to the config file).
The local config holds machine paths and is never committed (lives in the gitignored workspace).
"""
import copy
import math
import os
import re

from . import detect
from .util import read_json

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,31}$")
SOURCE_EXT = {".glb", ".gltf", ".vrm", ".fbx", ".blend"}

AVATAR_DEFAULTS = {
    "schema": "dadmod.avatar/1",
    "mode": "slot",
    "display_name": None,
    "description": "",
    "sort_priority": 10,
    "chunk_id": None,
    "thumbnail": None,
    "license": {"author": None, "license": None, "redistribution_allowed": False, "notes": ""},
    "target": {"reference_mesh": "SK_Charlie_Body", "extra_target_bones": [],
               "skeleton": "/Game/Pagoda/Characters/Common/Skeletons/SKEL_Humanoid",
               "physics_asset": "/Game/Pagoda/Characters/Player/Meshes/PHYS_Charlie",
               "post_process_anim_bp": None, "generate_post_process": True, "hide_bones": ["head_prop_01"],
               # tags of the meshes the game attaches to the body (Charlie's cosmetics); the generated post-process
               # AnimBlueprint empties them while the avatar is worn. "Hair" is Charlie's hair, which a body swap keeps
               "hide_attached_meshes": ["Hair"]},
    "cleanup": {"exclude_objects": [], "drop_unattached_meshes": True, "drop_hidden": False},
    "rig": {"bone_map": {}, "extra_bone_map": {}, "chain_split": True, "max_influences": 8, "align_spine": False},
    "fit": {"scale": "match_pelvis", "bake_active_shape_keys": True},
    "morphs": {"include": ["*"], "exclude": []},
    # the game animates no face shapes: "default" (shape key -> weight) is baked into the mesh as the resting face,
    # "blink" adds a timed driver to the generated post-process AnimBlueprint. method "sections" (default) splits the
    # region the blink shape moves into open / half / closed copies and shows one at a time; "morph" drives the shape as a
    # morph target, which the game's toon material does not support (it lacks bUsedWithMorphTargets)
    "expressions": {"default": {},
                    "blink": {"enabled": True, "method": "sections", "morphs": "auto", "intervals_s": [5.0, 7.3], "duration_s": 0.15,
                              "ramp_s": 0.04, "weight": 1.0}},
    "materials": {"opacity_mask_clip": 0.3333, "shading": "game_toon",
                  "toon_master": "/Game/Pagoda/Characters/Materials/MM_DiscoCharacterBase",
                  "toon_parent": "/Game/Pagoda/Characters/Player/Materials/MI_Charlie_Head",
                  "glass_material": "/Game/Pagoda/Characters/Player/Materials/MI_Charlie_Glasses", "glass_slots": "(?i)(lens|glass)",
                  # the inherited toon permutation samples Base Color/Normal as virtual textures (Charlie's are VT)
                  "toon_virtual_textures": True},
    # secondary.kawaii: per-anchor KawaiiPhysics overrides for the chains found under that anchor, e.g. {"pelvis": {"gravity": [0, 0, -400]}}
    "secondary": {"enabled": True, "anchors": ["head"], "min_bones": 2, "max_chains": 10, "exclude": None, "rest_curve": [], "kawaii": {}},
    # soft-body jiggle (opt-in): the avatar's breast / butt bones are mapped onto def_breast_* / def_buttock_* and each is
    # simulated as a single-bone KawaiiPhysics chain with a dummy tip. kawaii overrides physics.kawaii for those chains:
    # lower damping = more bounces, stiffness = how hard it springs back, world_damping_* = how much body movement it
    # lags behind (1 = full lag), limit_angle = largest swing in degrees
    # weight_scale multiplies the jiggle bone's share of each vertex's skin weight (capped at 1), for avatars whose soft-body
    # bone carries little weight and so barely shows the swing
    "jiggle": {"breast": {"enabled": False, "bones": {}, "weight_scale": 1.0,
                          "kawaii": {"damping": 0.06, "stiffness": 0.1, "world_damping_location": 0.6, "world_damping_rotation": 0.6,
                                     "radius": 2.0, "limit_angle": 30.0, "gravity": [0.0, 0.0, 0.0]}},
               "butt": {"enabled": False, "bones": {}, "weight_scale": 1.0,
                        "kawaii": {"damping": 0.05, "stiffness": 0.08, "world_damping_location": 0.7, "world_damping_rotation": 0.7,
                                   "radius": 2.0, "limit_angle": 35.0, "gravity": [0.0, 0.0, 0.0]}}},
    "physics": {"solver": "kawaii",
                "kawaii": {"damping": 0.15, "stiffness": 0.025, "world_damping_location": 0.4, "world_damping_rotation": 0.6,
                           "radius": 4.0, "limit_angle": 15.0, "gravity": [0.0, 0.0, 0.0]},
                "gravity_scale": 1.0, "linear_damping": 0.9, "angular_damping": 0.9, "max_chain_bend_deg": 100.0,
                "min_joint_limit_deg": 8.0, "max_joint_limit_deg": 30.0, "twist_limit_deg": 10.0, "stiffness": 0.0,
                "body_radius": 1.5, "component_linear_acc_scale": 0.3, "linear_acc_clamp": 2000.0, "sim_space_angular_alpha": 1.0,
                "max_angular_velocity": 6.0, "max_angular_acceleration": 100.0, "head_collision": True},
}

LOCAL_DEFAULTS = {
    "schema": "dadmod.local/1",
    "workspace": "workspace",
    "authoring_project": f"workspace/authoring/Pagoda-{detect.UE_SERIES}",
    "skeleton_manifest": "workspace/manifests/skeleton-manifest.json",
    "template_ppcd": "/Game/Pagoda/Characters/Player/ModdedCharacters/TestCharacter/PPCD_TestCharacter",
    "template_label": "/Game/CharacterSlot",
    "mods_subdir": "Pagoda/Content/Paks/~mods",
}


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load_avatar(path):
    raw = read_json(path)
    cfg = _merge(AVATAR_DEFAULTS, raw)
    errs = []
    if cfg.get("schema") != "dadmod.avatar/1":
        errs.append("schema must be dadmod.avatar/1")
    if not NAME_RE.match(str(cfg.get("name", ""))):
        errs.append("name must match " + NAME_RE.pattern + " (used for folder, tag, PPCD and pak names)")
    if cfg["mode"] not in ("slot", "replace"):
        errs.append("mode must be 'slot' or 'replace'")
    src = cfg.get("source", {})
    if not src.get("path"):
        errs.append("source.path is required")
    else:
        p = src["path"]
        if not os.path.isabs(p):
            p = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(path)), p))
        src["path"] = p
        if os.path.splitext(p)[1].lower() not in SOURCE_EXT:
            errs.append(f"unsupported source extension {p}")
        if not os.path.exists(p):
            errs.append(f"source not found: {p}")
    if src.get("sha256") and not re.fullmatch(r"[0-9a-f]{64}", src["sha256"]):
        errs.append("source.sha256 must be 64 lowercase hex chars")
    fs = cfg["fit"]["scale"]
    if not (fs in ("source", "match_pelvis", "match_height") or isinstance(fs, (int, float))):
        errs.append("fit.scale must be source|match_pelvis|match_height|number")
    if cfg["materials"]["shading"] not in ("game_toon", "custom_pbr"):
        errs.append("materials.shading must be game_toon|custom_pbr")
    ex = cfg["expressions"]
    if not isinstance(ex.get("default"), dict) or not all(isinstance(v, (int, float)) for v in ex["default"].values()):
        errs.append("expressions.default must map shape key names to numbers")
    bl = ex.get("blink") or {}
    num = (int, float)
    if bl.get("method") not in ("sections", "morph"):
        errs.append("expressions.blink.method must be 'sections' or 'morph'")
    if not (bl.get("morphs") == "auto" or (isinstance(bl.get("morphs"), list) and bl["morphs"] and all(isinstance(m, str) for m in bl["morphs"]))):
        errs.append("expressions.blink.morphs must be 'auto' or a non-empty list of morph names")
    if not all(isinstance(bl.get(k), num) and bl[k] > 0 for k in ("duration_s", "ramp_s", "weight")):
        errs.append("expressions.blink.duration_s, ramp_s and weight must be positive numbers")
    else:
        if bl["ramp_s"] > bl["duration_s"] / 2:
            errs.append("expressions.blink.ramp_s must be at most half of duration_s")
        iv = bl.get("intervals_s")
        if not (isinstance(iv, list) and iv and all(isinstance(x, num) and x >= 2 * bl["duration_s"] for x in iv)):
            errs.append("expressions.blink.intervals_s must be a non-empty list of seconds, each at least twice duration_s")
    for region, jc in cfg["jiggle"].items():
        if region not in ("breast", "butt"):
            errs.append(f"jiggle.{region}: unknown region (breast, butt)")
            continue
        if not isinstance(jc.get("enabled"), bool):
            errs.append(f"jiggle.{region}.enabled must be true or false")
        if not (isinstance(jc.get("bones"), dict) and all(isinstance(v, str) for v in jc["bones"].values())):
            errs.append(f"jiggle.{region}.bones must map target bones to source bone names")
        if not (isinstance(jc.get("weight_scale"), num) and 0 < jc["weight_scale"] <= 10):
            errs.append(f"jiggle.{region}.weight_scale must be a number in (0, 10]")
        kk = jc.get("kawaii") or {}
        for k, v in kk.items():
            if k == "gravity":
                if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, num) for x in v)):
                    errs.append(f"jiggle.{region}.kawaii.gravity must be [x, y, z]")
            elif k not in ("damping", "stiffness", "world_damping_location", "world_damping_rotation", "radius", "limit_angle"):
                errs.append(f"jiggle.{region}.kawaii.{k}: unknown setting")
            elif not isinstance(v, num) or v < 0 or (k != "radius" and k != "limit_angle" and v > 1):
                errs.append(f"jiggle.{region}.kawaii.{k} must be a number" + (" in [0, 1]" if k not in ("radius", "limit_angle") else " >= 0"))
    curves = cfg["secondary"].get("rest_curve")
    if not isinstance(curves, list):
        errs.append("secondary.rest_curve must be a list")
    else:
        roots = set()
        for i, curve in enumerate(curves):
            key = f"secondary.rest_curve[{i}]"
            if not isinstance(curve, dict) or set(curve) != {"root", "profile", "dip_deg", "lift_deg"}:
                errs.append(f"{key} must specify root, profile, dip_deg and lift_deg only")
                continue
            root = curve["root"]
            if not isinstance(root, str) or not root.strip() or root in roots:
                errs.append(f"{key}.root must be a unique non-empty source bone name")
            else:
                roots.add(root)
            if curve["profile"] != "s_curve":
                errs.append(f"{key}.profile must be s_curve")
            for angle in ("dip_deg", "lift_deg"):
                v = curve[angle]
                if type(v) not in num or not math.isfinite(v) or v < 0:
                    errs.append(f"{key}.{angle} must be a finite nonnegative number")
    sk = cfg["secondary"].get("kawaii")
    if not isinstance(sk, dict):
        errs.append("secondary.kawaii must map an anchor bone to KawaiiPhysics settings")
    else:
        for anchor, kk in sk.items():
            if not isinstance(kk, dict):
                errs.append(f"secondary.kawaii.{anchor} must be an object")
                continue
            for k, v in kk.items():
                if k == "gravity":
                    if not (isinstance(v, list) and len(v) == 3 and all(isinstance(x, num) for x in v)):
                        errs.append(f"secondary.kawaii.{anchor}.gravity must be [x, y, z]")
                elif k not in ("damping", "stiffness", "world_damping_location", "world_damping_rotation", "radius", "limit_angle"):
                    errs.append(f"secondary.kawaii.{anchor}.{k}: unknown setting")
                elif not isinstance(v, num) or v < 0 or (k not in ("radius", "limit_angle") and v > 1):
                    errs.append(f"secondary.kawaii.{anchor}.{k} must be a number" + (" in [0, 1]" if k not in ("radius", "limit_angle") else " >= 0"))
    if cfg["secondary"].get("exclude") is None:
        cfg["secondary"].pop("exclude")
    if cfg["chunk_id"] is None:
        # deterministic per-name chunk id in a range unlikely to collide with template labels (0-1999)
        cfg["chunk_id"] = 2000 + (sum(ord(c) * (i + 1) for i, c in enumerate(cfg["name"])) % 7000)
    if not (isinstance(cfg["chunk_id"], int) and 1 <= cfg["chunk_id"] < 65535):
        errs.append("chunk_id must be an int in [1, 65535)")
    if cfg.get("thumbnail") and not os.path.isabs(cfg["thumbnail"]):
        cfg["thumbnail"] = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(path)), cfg["thumbnail"]))
    cfg["display_name"] = cfg["display_name"] or cfg.get("name")
    if errs:
        raise ValueError("invalid avatar config:\n  - " + "\n  - ".join(errs))
    return cfg


def _resolve_local(raw, repo_root):
    cfg = _merge(LOCAL_DEFAULTS, raw)
    for k in ("workspace", "authoring_project", "skeleton_manifest", "template_zip", "usmap", "retoc"):
        if cfg.get(k) and not os.path.isabs(cfg[k]):
            cfg[k] = os.path.normpath(os.path.join(repo_root, cfg[k]))
    return cfg


def load_local(path, repo_root):
    cfg = _resolve_local(read_json(path), repo_root)
    missing = [k for k in ("game_dir", "ue_root", "blender") if not cfg.get(k)]
    if missing:
        raise ValueError(f"local config missing {missing}")
    cfg.setdefault("oodle", os.path.join(cfg["ue_root"], "Engine/Binaries/DotNET/AutomationTool/AutomationScripts/BuildGraph/oo2core_9_win64.dll"))
    return cfg


def load_local_or_detect(path, repo_root):
    """For doctor on a fresh clone: the local config when it exists, otherwise the defaults plus whatever is found on
    this machine. Returns (config, "file" or "detected"). Nothing is written, and the detected config is only for display."""
    if os.path.exists(path):
        raw = read_json(path)
        # a config written by hand may lack paths; fill the gaps from detection so the checklist can still say what is found
        found = detect.detect()
        for k, v in found.items():
            raw.setdefault(k, v)
        return _resolve_local(raw, repo_root), "file"
    return _resolve_local(detect.detect(), repo_root), "detected"
