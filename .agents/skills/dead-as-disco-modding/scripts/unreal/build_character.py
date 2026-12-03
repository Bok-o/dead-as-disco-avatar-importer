"""Unreal stage (run inside UnrealEditor-Cmd -run=pythonscript): build a Dead as Disco character from the Blender stage output.

Environment: DADMOD_UE_JOB = path to ue-job.json with keys
  name, mode ("slot"|"replace"), fbx, materials_json, out_dir (Blender stage dir), report,
  dest (content path, e.g. /Game/Pagoda/Characters/Player/ModdedCharacters/<Name>),
  chunk_id, display_name, description, thumbnail (png, optional), sort_priority,
  skeleton, physics_asset, post_process_anim_bp, template_ppcd, template_label,
  shading ("game_toon"|"custom_pbr"), toon_master, glass_material, glass_slots (regex),
  generate_post_process (bool), physics_json, physics_settings, hide_bones, hide_attached_meshes,
  neutralize_template_labels (bool), opacity_mask_clip (float)
Idempotent: the destination folder is deleted and rebuilt each run. Only assets under 'dest' are labelled for the mod chunk.
"""
import json
import os
import re
import struct
import time
import zlib

import unreal



def _morph_key(s):
    return re.sub(r"\W+", "_", s.lower()).strip("_")


def resolve_blink_morphs(names, want, auto):
    """Map configured blink morphs onto the mesh's morph target names (the FBX import turns '.' into '_').
    auto: candidate groups from dadmod.expressions.BLINK_AUTO, passed in the job."""
    by = {}
    for n in names:
        by.setdefault(_morph_key(n), n)
    if want in (None, "auto"):
        for group in auto:
            if all(g in by for g in group):
                return [by[g] for g in group]
        return []
    missing = [w for w in want if _morph_key(w) not in by]
    if missing:
        raise RuntimeError(f"blink morphs not on the mesh: {missing}")
    return [by[_morph_key(w)] for w in want]

T0 = time.time()
JOB = json.load(open(os.environ["DADMOD_UE_JOB"], encoding="utf-8"))
REPORT = {"schema": "dadmod.ue-build-report/1", "name": JOB["name"], "steps": [], "warnings": []}
eal = unreal.EditorAssetLibrary
tools = unreal.AssetToolsHelpers.get_asset_tools()
mel = unreal.MaterialEditingLibrary
NAME = JOB["name"]
DEST = JOB["dest"].rstrip("/")


def log(m):
    unreal.log(f"[dadmod {time.time() - T0:6.1f}s] {m}")


def step(n, **d):
    REPORT["steps"].append({"step": n, **d})
    log(n + " " + json.dumps(d, default=str)[:400])


def warn(m):
    REPORT["warnings"].append(m)
    unreal.log_warning("[dadmod] " + m)


def write_png(path, w, h, rgba):
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def import_file(src, dest_path, name):
    t = unreal.AssetImportTask()
    t.filename = src
    t.destination_path = dest_path
    t.destination_name = name
    t.automated = True
    t.replace_existing = True
    t.save = False
    tools.import_asset_tasks([t])
    paths = list(t.imported_object_paths)
    if not paths:
        raise RuntimeError(f"import failed: {src}")
    return eal.load_asset(paths[0])


# headless-safe importers: no content-browser sync (asserts without Slate), legacy factories so options apply
for cvar in ("Interchange.FeatureFlags.Import.SyncToBrowser 0", "Interchange.FeatureFlags.Import.PNG 0", "Interchange.FeatureFlags.Import.FBX 0"):
    unreal.SystemLibrary.execute_console_command(None, cvar)

# ----------------------------------------------------------------------------- reset destination (idempotent)
if eal.does_directory_exist(DEST):
    eal.delete_directory(DEST)
eal.make_directory(DEST)
step("reset", dest=DEST)

# ----------------------------------------------------------------------------- neutralize template root labels so stub assets never get our chunk
if JOB.get("neutralize_template_labels", True):
    done = []
    for lp in ["/Game/Animations", "/Game/BlueprintMod", "/Game/CharacterReplacement", "/Game/CharacterSlot", "/Game/Map"]:
        lab = eal.load_asset(lp)
        if not lab:
            continue
        lab.set_editor_property("label_assets_in_my_directory", False)
        lab.set_editor_property("explicit_assets", [])
        rules = lab.get_editor_property("rules")
        rules.set_editor_property("cook_rule", unreal.PrimaryAssetCookRule.UNKNOWN)
        lab.set_editor_property("rules", rules)
        eal.save_loaded_asset(lab, only_if_is_dirty=False)
        done.append(lp)
    step("neutralize_template_labels", labels=done)

# ----------------------------------------------------------------------------- textures
mats_doc = json.load(open(JOB["materials_json"], encoding="utf-8"))
tex_dir = DEST + "/Textures"
textures = {}
tmp = os.path.join(unreal.Paths.project_intermediate_dir(), "dadmod")
os.makedirs(tmp, exist_ok=True)
# game_toon instances reuse MI_Charlie_Head's compiled permutation, whose Base Color / Normal samplers are virtual-texture
# samplers (the game's T_Charlie_Body_* are VirtualTextureStreaming); a regular texture bound to a VT sampler renders
# wrong (dark), so every texture fed to that permutation is imported as VT. Defaults are 256 px to be valid VT sources.
TOON_VT = JOB.get("shading", "game_toon") == "game_toon" and bool(JOB.get("toon_virtual_textures", True))
SMALL = 256 if TOON_VT else 4


def set_vt(tx):
    if TOON_VT:
        tx.set_editor_property("virtual_texture_streaming", True)


write_png(os.path.join(tmp, "white.png"), SMALL, SMALL, (255, 255, 255, 255))
write_png(os.path.join(tmp, "flatnormal.png"), SMALL, SMALL, (128, 128, 255, 255))
write_png(os.path.join(tmp, "black.png"), SMALL, SMALL, (0, 0, 0, 255))
defaults = {}
for key, fn, normal in (("white", "white.png", False), ("normal", "flatnormal.png", True), ("black", "black.png", False)):
    tx = import_file(os.path.join(tmp, fn), tex_dir, f"T_{NAME}_Default_{key.capitalize()}")
    if normal:
        tx.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
        tx.set_editor_property("srgb", False)
    set_vt(tx)
    defaults[key] = tx
needed = {}
for m in mats_doc["materials"]:
    for k, kind in (("base_color_texture", "color"), ("normal_texture", "normal"), ("emissive_texture", "color")):
        if k in m and not (k == "emissive_texture" and JOB.get("shading", "game_toon") == "game_toon"):
            needed[m[k]["file"]] = kind  # game_toon has no emissive input in the inherited permutation
for rel, kind in sorted(needed.items()):
    src = os.path.join(JOB["out_dir"], rel)
    nm = os.path.splitext(os.path.basename(rel))[0]
    tx = import_file(src, tex_dir, nm)
    tx.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_CHARACTER)
    if kind == "normal":
        tx.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
        tx.set_editor_property("srgb", False)
        tx.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_CHARACTER_NORMAL_MAP)
    set_vt(tx)
    textures[rel] = tx
step("textures", imported=len(textures), virtual_textures=TOON_VT)

# ----------------------------------------------------------------------------- materials
# shading "game_toon": instances of the game's own toon master (MM_DiscoCharacterBase, shipped by the game). Only plain
#   texture/vector parameters are overridden (no static switches, no base-property overrides), so the instance carries no
#   shaders of its own and renders with the game's compiled toon shaders. Glass-like slots use the game's glasses MI.
# shading "custom_pbr": a self-contained masked PBR master cooked into the mod (independent of game materials).
SHADING = JOB.get("shading", "game_toon")
TOON_MASTER = JOB.get("toon_master", "/Game/Pagoda/Characters/Materials/MM_DiscoCharacterBase")
# Inheriting from a shipped game MI reuses its compiled static permutation (Charlie's head: normal-map path on), which a
# mod cannot compile itself against the stub master. The authoring project only needs a stand-in at the same path.
TOON_PARENT = JOB.get("toon_parent")
GLASS_MI = JOB.get("glass_material", "/Game/Pagoda/Characters/Player/Materials/MI_Charlie_Glasses")
GLASS_RE = JOB.get("glass_slots", r"(?i)(lens|glass)")
mm = None
if SHADING == "custom_pbr":
    mm_name = f"M_{NAME}_Master"
    mm = tools.create_asset(mm_name, DEST + "/Materials", unreal.Material, unreal.MaterialFactoryNew())
    mm.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
    mm.set_editor_property("opacity_mask_clip_value", float(JOB.get("opacity_mask_clip", 0.3333)))
    mm.set_editor_property("used_with_skeletal_mesh", True)
    mm.set_editor_property("used_with_morph_targets", True)
    MP = unreal.MaterialProperty


    def expr(cls, x, y):
        return mel.create_material_expression(mm, cls, x, y)


    bc = expr(unreal.MaterialExpressionTextureSampleParameter2D, -900, -300)
    bc.set_editor_property("parameter_name", "BaseColorMap")
    bc.set_editor_property("texture", defaults["white"])
    tint = expr(unreal.MaterialExpressionVectorParameter, -900, -60)
    tint.set_editor_property("parameter_name", "BaseColorTint")
    tint.set_editor_property("default_value", unreal.LinearColor(1, 1, 1, 1))
    mul = expr(unreal.MaterialExpressionMultiply, -500, -250)
    mel.connect_material_expressions(bc, "RGB", mul, "A")
    mel.connect_material_expressions(tint, "RGB", mul, "B")
    mel.connect_material_property(mul, "", MP.MP_BASE_COLOR)
    amul = expr(unreal.MaterialExpressionMultiply, -500, -100)
    mel.connect_material_expressions(bc, "A", amul, "A")
    mel.connect_material_expressions(tint, "A", amul, "B")
    mel.connect_material_property(amul, "", MP.MP_OPACITY_MASK)
    for pname, dv, prop, y in (("Roughness", 0.8, MP.MP_ROUGHNESS, 100), ("Metallic", 0.0, MP.MP_METALLIC, 180), ("Specular", 0.3, MP.MP_SPECULAR, 260)):
        s = expr(unreal.MaterialExpressionScalarParameter, -500, y)
        s.set_editor_property("parameter_name", pname)
        s.set_editor_property("default_value", dv)
        mel.connect_material_property(s, "", prop)
    nm_tex = expr(unreal.MaterialExpressionTextureSampleParameter2D, -900, 380)
    nm_tex.set_editor_property("parameter_name", "NormalMap")
    nm_tex.set_editor_property("texture", defaults["normal"])
    nm_tex.set_editor_property("sampler_type", unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
    flat = expr(unreal.MaterialExpressionConstant3Vector, -700, 560)
    flat.set_editor_property("constant", unreal.LinearColor(0, 0, 1, 1))
    sw = expr(unreal.MaterialExpressionStaticSwitchParameter, -400, 420)
    sw.set_editor_property("parameter_name", "UseNormalMap")
    sw.set_editor_property("default_value", False)
    mel.connect_material_expressions(nm_tex, "RGB", sw, "True")
    mel.connect_material_expressions(flat, "", sw, "False")
    mel.connect_material_property(sw, "", MP.MP_NORMAL)
    em_tex = expr(unreal.MaterialExpressionTextureSampleParameter2D, -900, 700)
    em_tex.set_editor_property("parameter_name", "EmissiveMap")
    em_tex.set_editor_property("texture", defaults["white"])
    em_col = expr(unreal.MaterialExpressionVectorParameter, -900, 950)
    em_col.set_editor_property("parameter_name", "EmissiveColor")
    em_col.set_editor_property("default_value", unreal.LinearColor(1, 1, 1, 1))
    em_str = expr(unreal.MaterialExpressionScalarParameter, -700, 1050)
    em_str.set_editor_property("parameter_name", "EmissiveStrength")
    em_str.set_editor_property("default_value", 0.0)
    em1 = expr(unreal.MaterialExpressionMultiply, -500, 750)
    mel.connect_material_expressions(em_tex, "RGB", em1, "A")
    mel.connect_material_expressions(em_col, "RGB", em1, "B")
    em2 = expr(unreal.MaterialExpressionMultiply, -300, 800)
    mel.connect_material_expressions(em1, "", em2, "A")
    mel.connect_material_expressions(em_str, "", em2, "B")
    mel.connect_material_property(em2, "", MP.MP_EMISSIVE_COLOR)
    mel.recompile_material(mm)
    step("master_material", path=mm.get_path_name())

# ----------------------------------------------------------------------------- skeletal mesh import (legacy FBX importer so FbxImportUI options apply)
unreal.SystemLibrary.execute_console_command(None, "Interchange.FeatureFlags.Import.FBX 0")
skeleton = eal.load_asset(JOB["skeleton"])
ui = unreal.FbxImportUI()
ui.set_editor_property("import_mesh", True)
ui.set_editor_property("import_as_skeletal", True)
ui.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_SKELETAL_MESH)
ui.set_editor_property("skeleton", skeleton)
ui.set_editor_property("import_materials", False)
ui.set_editor_property("import_textures", False)
ui.set_editor_property("import_animations", False)
ui.set_editor_property("create_physics_asset", False)
sk_data = ui.get_editor_property("skeletal_mesh_import_data")
for k, v in (("import_morph_targets", True), ("update_skeleton_reference_pose", False), ("use_t0_as_ref_pose", False),
             ("convert_scene", True), ("force_front_x_axis", False), ("convert_scene_unit", False),
             ("import_meshes_in_bone_hierarchy", True), ("normal_import_method", unreal.FBXNormalImportMethod.FBXNIM_IMPORT_NORMALS),
             ("compute_weighted_normals", True)):
    try:
        sk_data.set_editor_property(k, v)
    except Exception as e:
        warn(f"FBX option {k}: {e}")
task = unreal.AssetImportTask()
task.filename = JOB["fbx"]
task.destination_path = DEST
task.destination_name = f"SK_{NAME}"
task.automated = True
task.replace_existing = True
task.options = ui
tools.import_asset_tasks([task])
sk = None
for p in task.imported_object_paths:
    a = eal.load_asset(p)
    if isinstance(a, unreal.SkeletalMesh):
        sk = a
if sk is None:
    raise RuntimeError("skeletal mesh import failed (see log: skeleton compatibility / FBX errors)")
if sk.get_editor_property("skeleton") != skeleton:
    raise RuntimeError("imported mesh is not bound to " + JOB["skeleton"])
step("import_fbx", mesh=sk.get_path_name())

# ----------------------------------------------------------------------------- material instances
by_slot = {m["slot"]: m for m in mats_doc["materials"]}
norm = lambda s: "".join(ch if ch.isalnum() else "_" for ch in s).lower()
by_norm = {norm(k): v for k, v in by_slot.items()}
skm = list(sk.get_editor_property("materials"))
assigned = []
toon_parent = eal.load_asset(TOON_MASTER) if SHADING == "game_toon" else None
glass_mi = eal.load_asset(GLASS_MI) if (SHADING == "game_toon" and GLASS_MI) else None
if SHADING == "game_toon" and toon_parent is None:
    raise RuntimeError(f"toon master {TOON_MASTER} not found in the authoring project (template stub missing)")
if SHADING == "game_toon" and TOON_PARENT:
    if not eal.does_asset_exist(TOON_PARENT):
        pkg, nm = TOON_PARENT.rsplit("/", 1)
        stub = tools.create_asset(nm, pkg, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        mel.set_material_instance_parent(stub, toon_parent)
        eal.save_loaded_asset(stub, only_if_is_dirty=False)
        warn(f"created authoring stand-in {TOON_PARENT} (not shipped; the game provides the real asset)")
    toon_parent = eal.load_asset(TOON_PARENT)
solid_cache = {}


def to_srgb8(c):
    c = max(0.0, min(1.0, float(c)))
    s = c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
    return int(round(s * 255))


def solid_texture(rgba):
    key = tuple(to_srgb8(c) for c in rgba[:3])
    if key not in solid_cache:
        fn = "solid_%02x%02x%02x.png" % key
        write_png(os.path.join(tmp, fn), SMALL, SMALL, key + (255,))
        tx = import_file(os.path.join(tmp, fn), tex_dir, f"T_{NAME}_Solid_%02X%02X%02X" % key)
        tx.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_CHARACTER)
        set_vt(tx)
        solid_cache[key] = tx
    return solid_cache[key]


# blink copies (open / half / closed eyelid faces, see adapt_avatar.py) are separate slots that reuse their base slot's
# material: map each copy slot to (base material name, state)
blink_doc = mats_doc.get("blink_sections") or {}
blink_by_norm = {norm(k): v for k, v in blink_doc.items()}
BLINK_SLOTS = {}  # slot index -> state
made = {}  # manifest slot name -> (material interface, assigned entry)


def material_for(sname, m):
    if m["slot"] in made:
        return made[m["slot"]]
    f = list(m.get("base_color_factor", [1, 1, 1, 1])) + [1.0]
    if glass_mi is not None and re.search(GLASS_RE, sname):
        made[m["slot"]] = (glass_mi, {"mi": glass_mi.get_path_name(), "kind": "game_glass"})
        return made[m["slot"]]
    mi = tools.create_asset(m["ue_name"], DEST + "/Materials", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    if SHADING == "game_toon":
        mel.set_material_instance_parent(mi, toon_parent)
        if "base_color_texture" in m:
            mel.set_material_instance_texture_parameter_value(mi, "Base Color", textures[m["base_color_texture"]["file"]])
            if any(abs(c - 1.0) > 1e-3 for c in f[:3]):
                mel.set_material_instance_vector_parameter_value(mi, "Color Tint", unreal.LinearColor(f[0], f[1], f[2], 1))
        else:
            # untextured slot: bake the flat colour into a tiny texture instead of relying on tint semantics
            mel.set_material_instance_texture_parameter_value(mi, "Base Color", solid_texture(f))
        if TOON_PARENT:
            # the inherited permutation samples "Normal": give it the avatar's map or a flat one (never Charlie's)
            nt = textures[m["normal_texture"]["file"]] if "normal_texture" in m else defaults["normal"]
            mel.set_material_instance_texture_parameter_value(mi, "Normal", nt)
        if m.get("opacity") == "masked":
            warn(f"slot {sname} uses alpha; the toon master's opacity mask source is unknown, cut-outs may render opaque")
        kind = "game_toon"
    else:
        mel.set_material_instance_parent(mi, mm)
        if "base_color_texture" in m:
            mel.set_material_instance_texture_parameter_value(mi, "BaseColorMap", textures[m["base_color_texture"]["file"]])
        mel.set_material_instance_vector_parameter_value(mi, "BaseColorTint", unreal.LinearColor(f[0], f[1], f[2], f[3]))
        if "normal_texture" in m:
            mel.set_material_instance_texture_parameter_value(mi, "NormalMap", textures[m["normal_texture"]["file"]])
            mel.set_material_instance_static_switch_parameter_value(mi, "UseNormalMap", True)
        if "emissive_texture" in m and m.get("emission_strength", 0) > 0:
            mel.set_material_instance_texture_parameter_value(mi, "EmissiveMap", textures[m["emissive_texture"]["file"]])
            mel.set_material_instance_scalar_parameter_value(mi, "EmissiveStrength", float(m["emission_strength"]))
        mel.set_material_instance_scalar_parameter_value(mi, "Roughness", float(m.get("roughness", 0.8)))
        mel.set_material_instance_scalar_parameter_value(mi, "Metallic", float(m.get("metallic", 0.0)))
        ov = mi.get_editor_property("base_property_overrides")
        ov.set_editor_property("override_blend_mode", True)
        ov.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED if m.get("opacity") == "masked" else unreal.BlendMode.BLEND_OPAQUE)
        ov.set_editor_property("override_two_sided", True)
        ov.set_editor_property("two_sided", bool(m.get("two_sided", False)))
        mi.set_editor_property("base_property_overrides", ov)
        kind = "custom_pbr"
    mel.update_material_instance(mi)
    made[m["slot"]] = (mi, {"mi": mi.get_name(), "kind": kind, "textured": "base_color_texture" in m})
    return made[m["slot"]]


for i, slot in enumerate(skm):
    sname = str(slot.get_editor_property("material_slot_name"))
    alias = blink_doc.get(sname) or blink_by_norm.get(norm(sname))
    if alias:
        BLINK_SLOTS[i] = int(alias["state"])
        sname_m = alias["base"]
    else:
        sname_m = sname
    m = by_slot.get(sname_m) or by_norm.get(norm(sname_m))
    if m is None:
        warn(f"no material info for slot {sname}; using defaults")
        m = {"slot": sname_m, "ue_name": f"MI_{NAME}_{norm(sname_m)}", "opacity": "opaque", "two_sided": False, "base_color_factor": [1, 1, 1, 1]}
    mat, entry = material_for(sname_m, m)
    slot.set_editor_property("material_interface", mat)
    skm[i] = slot
    assigned.append({"slot": sname, **entry, **({"blink_state": BLINK_SLOTS[i]} if alias else {})})
sk.set_editor_property("materials", skm)
step("materials", shading=SHADING, slots=assigned)

# ----------------------------------------------------------------------------- mesh settings
if JOB.get("physics_asset"):
    pa = eal.load_asset(JOB["physics_asset"])
    sk.set_editor_property("physics_asset", pa)
pp_path = JOB.get("post_process_anim_bp")
phys = json.load(open(JOB["physics_json"], encoding="utf-8")) if JOB.get("physics_json") and os.path.exists(JOB["physics_json"]) else {"chains": []}
if JOB.get("generate_post_process", True):
    # own post-process AnimBP (engine nodes only): hide the glasses prop bone + AnimDynamics per secondary chain
    if not hasattr(unreal, "DadmodEditorLibrary"):
        raise RuntimeError("DadmodEditor plugin not loaded (run: dadmod prepare <config>)")
    ps = JOB.get("physics_settings", {})
    st = unreal.DadmodPhysicsSettings()
    for k, v in (("gravity_scale", ps.get("gravity_scale", 1.0)), ("linear_damping", ps.get("linear_damping", 0.9)),
                 ("angular_damping", ps.get("angular_damping", 0.9)), ("body_radius", ps.get("body_radius", 1.5)),
                 ("component_linear_acc_scale", ps.get("component_linear_acc_scale", 0.3)),
                 ("linear_acc_clamp", ps.get("linear_acc_clamp", 2000.0)),
                 ("sim_space_angular_alpha", ps.get("sim_space_angular_alpha", 1.0)), ("max_angular_velocity", ps.get("max_angular_velocity", 6.0)),
                 ("max_angular_acceleration", ps.get("max_angular_acceleration", 100.0))):
        st.set_editor_property(k, float(v))
    # the plugin skips hide bones the mesh lacks; record only the ones that really get a ModifyBone node
    hide_req = [str(b) for b in JOB.get("hide_bones", [])]
    if hide_req and not hasattr(unreal.DadmodEditorLibrary, "find_missing_bones"):
        raise RuntimeError("DadmodEditor plugin is outdated (run: dadmod prepare <config>)")
    missing = {str(b) for b in unreal.DadmodEditorLibrary.find_missing_bones(sk, [unreal.Name(b) for b in hide_req])} if hide_req else set()
    hide_applied, hide_skipped = [b for b in hide_req if b not in missing], [b for b in hide_req if b in missing]
    if hide_skipped:
        warn(f"hide_bones not in the mesh, not hidden: {', '.join(hide_skipped)}")
    st.set_editor_property("hide_bones", [unreal.Name(b) for b in hide_applied])
    st.set_editor_property("solver", ps.get("solver", "kawaii"))
    kw = {"damping": 0.15, "stiffness": 0.025, "world_damping_location": 0.4, "world_damping_rotation": 0.6, "radius": 4.0, "limit_angle": 15.0,
          **ps.get("kawaii", {})}
    for k, v in kw.items():
        if k == "gravity":
            st.set_editor_property("kawaii_gravity", unreal.Vector(*v))
        else:
            st.set_editor_property("kawaii_" + k, float(v))
    coll = phys.get("collision")
    chains = []
    jiggle_applied = []
    kawaii_solver = str(ps.get("solver", "kawaii")).lower() == "kawaii"
    for c in phys.get("chains", []):
        if c.get("jiggle") and not kawaii_solver:
            warn(f"jiggle chain {c['root']} needs physics.solver kawaii; skipped")
            continue
        ch = unreal.DadmodPhysicsChain()
        ch.set_editor_property("root_bone", unreal.Name(c["root"]))
        ch.set_editor_property("tip_bone", unreal.Name(c["tip"]))
        # total bend budget shared by the joints: long strands get small per-joint limits so they cannot whip or knot
        nj = max(1, len(c["bones"]))
        lim = min(float(ps.get("max_joint_limit_deg", 30.0)), max(float(ps.get("min_joint_limit_deg", 8.0)), float(ps.get("max_chain_bend_deg", 100.0)) / nj))
        ch.set_editor_property("angular_limit_deg", lim)
        ch.set_editor_property("twist_limit_deg", float(ps.get("twist_limit_deg", 10.0)))
        ch.set_editor_property("stiffness", float(ps.get("stiffness", 0.0)))
        if c.get("dummy_target_cm"):
            ch.set_editor_property("has_dummy_target", True)
            ch.set_editor_property("dummy_target", unreal.Vector(*c["dummy_target_cm"]))
        if c.get("kawaii"):
            ck = {**kw, **c["kawaii"]}
            ch.set_editor_property("override_kawaii", True)
            for k, v in ck.items():
                if k == "gravity":
                    ch.set_editor_property("kawaii_gravity", unreal.Vector(*v))
                else:
                    ch.set_editor_property("kawaii_" + k, float(v))
        if c.get("jiggle"):
            jiggle_applied.append({"region": c["jiggle"], "bone": c["root"], "source": c.get("source"), "dummy_length_cm": c.get("length_cm"),
                                   "kawaii": {k: v for k, v in {**kw, **(c.get("kawaii") or {})}.items()}})
        elif coll and ps.get("head_collision", True) and c.get("anchor", "head") == "head":
            ch.set_editor_property("collision_bone", unreal.Name(coll["bone"]))
            ch.set_editor_property("collision_center", unreal.Vector(*coll["center_cm"]))
            ch.set_editor_property("collision_radius", float(coll["radius_cm"]))
        chains.append(ch)
    pp_path = f"{DEST}/PABP_{NAME}"
    err = unreal.DadmodEditorLibrary.build_post_process_anim_blueprint(pp_path, sk, chains, st)
    if err:
        raise RuntimeError("post-process AnimBP: " + err)
    blink = {"enabled": True, "method": "sections", "morphs": "auto", "intervals_s": [5.0, 7.3], "duration_s": 0.15, "ramp_s": 0.04,
             "weight": 1.0, **(JOB.get("blink") or {})}
    blink_info = {"enabled": bool(blink["enabled"]), "method": blink["method"]}
    if blink["enabled"] and blink["method"] == "sections":
        groups = [[i for i, s in sorted(BLINK_SLOTS.items()) if s == state] for state in range(3)]
        if all(groups):
            try:
                lods = int(unreal.SkeletalMeshEditorSubsystem.get_lod_count(sk)) if hasattr(unreal, "SkeletalMeshEditorSubsystem") and \
                    hasattr(unreal.SkeletalMeshEditorSubsystem, "get_lod_count") else int(unreal.EditorSkeletalMeshLibrary.get_lod_count(sk))
            except Exception:
                lods = 1
            bs = unreal.DadmodBlinkSettings()
            bs.set_editor_property("sections_open", groups[0])
            bs.set_editor_property("sections_half", groups[1])
            bs.set_editor_property("sections_closed", groups[2])
            bs.set_editor_property("lod_count", max(1, lods))
            bs.set_editor_property("intervals_seconds", [float(x) for x in blink["intervals_s"]])
            bs.set_editor_property("duration_seconds", float(blink["duration_s"]))
            bs.set_editor_property("ramp_seconds", float(blink["ramp_s"]))
            bs.set_editor_property("weight", 1.0)  # how far the lids close is baked into the copies
            err = unreal.DadmodEditorLibrary.add_blink_driver(pp_path, bs)
            if err:
                raise RuntimeError("blink driver: " + err)
            slot_names = [str(s.get_editor_property("material_slot_name")) for s in skm]
            blink_info.update(sections={st: [slot_names[i] for i in g] for st, g in zip(("open", "half", "closed"), groups)},
                              slot_indices=groups, lods=lods, intervals_s=blink["intervals_s"], duration_s=blink["duration_s"],
                              ramp_s=blink["ramp_s"], weight=blink["weight"])
        else:
            warn("blink: the mesh has no open/half/closed blink sections (no blink shape found in Blender); no blink added")
            blink_info["skipped"] = "no blink sections"
    elif blink["enabled"]:
        morph_names = [str(m.get_name()) for m in sk.get_editor_property("morph_targets")]
        if blink["morphs"] in (None, "auto") and not JOB.get("blink_auto"):
            raise RuntimeError("ue job has no blink_auto list (run the stage through dadmod)")
        blink_morphs = resolve_blink_morphs(morph_names, blink["morphs"], JOB.get("blink_auto") or [])
        if blink_morphs:
            bs = unreal.DadmodBlinkSettings()
            bs.set_editor_property("morphs", [unreal.Name(m) for m in blink_morphs])
            bs.set_editor_property("intervals_seconds", [float(x) for x in blink["intervals_s"]])
            bs.set_editor_property("duration_seconds", float(blink["duration_s"]))
            bs.set_editor_property("ramp_seconds", float(blink["ramp_s"]))
            bs.set_editor_property("weight", float(blink["weight"]))
            err = unreal.DadmodEditorLibrary.add_blink_driver(pp_path, bs)
            if err:
                raise RuntimeError("blink driver: " + err)
            blink_info.update(morphs=blink_morphs, intervals_s=blink["intervals_s"], duration_s=blink["duration_s"],
                              ramp_s=blink["ramp_s"], weight=blink["weight"])
        else:
            warn("blink: no blink morph target found on the mesh (set expressions.blink.morphs); no blink added")
            blink_info["skipped"] = "no blink morph target"
    step("blink", **blink_info)
    # Charlie's cosmetics (hair) stay attached to the body after a body swap and copy its pose; empty them while worn
    hide_attached = [str(t) for t in JOB.get("hide_attached_meshes", ["Hair"]) if str(t).strip()]
    if hide_attached:
        if not hasattr(unreal.DadmodEditorLibrary, "add_hide_attached_meshes"):
            raise RuntimeError("DadmodEditor plugin is outdated (run: dadmod prepare <config>)")
        err = unreal.DadmodEditorLibrary.add_hide_attached_meshes(pp_path, [unreal.Name(t) for t in hide_attached])
        if err:
            raise RuntimeError("hide attached meshes: " + err)
    step("hide_attached_meshes", tags=hide_attached)
    eal.save_asset(pp_path, only_if_is_dirty=False)
    step("post_process_abp", path=pp_path, solver=ps.get("solver", "kawaii"),
         chains=[f"{c['root']}..{c['tip']}" for c in phys.get("chains", []) if not c.get("jiggle")], jiggle=jiggle_applied,
         hide_bones=hide_applied, hide_bones_skipped=hide_skipped, hide_attached_meshes=hide_attached, collision=bool(coll and ps.get("head_collision", True)))
if pp_path:
    abp = eal.load_asset(pp_path)
    # with generate_post_process off, pp_path is the configured post_process_anim_bp, which may be missing or mistyped
    if not isinstance(abp, unreal.AnimBlueprint):
        raise RuntimeError(f"post-process AnimBlueprint {pp_path} not found or not an AnimBlueprint (check target.post_process_anim_bp)")
    sk.set_editor_property("post_process_anim_blueprint", abp.generated_class())
eal.save_loaded_asset(sk, only_if_is_dirty=False)
ref = sk.get_editor_property("skeleton")
step("mesh_settings", physics_asset=JOB.get("physics_asset"), post_process=pp_path,
     morph_targets=len(sk.get_editor_property("morph_targets")), materials=len(skm))

# ----------------------------------------------------------------------------- mode-specific assets
label_assets = []
if JOB["mode"] == "slot":
    ppcd_path = f"{DEST}/PPCD_{NAME}"
    ppcd = eal.duplicate_asset(JOB["template_ppcd"], ppcd_path)
    tag = unreal.GameplayTag()
    tag_name = f"Progression.PlayerCosmetics.Charlie.BodyType.{NAME}"
    tag.import_text(f'(TagName="{tag_name}")')
    if tag_name not in tag.export_text():
        raise RuntimeError(f"gameplay tag {tag_name} is not registered (add it to Config/DefaultGameplayTags.ini)")
    ppcd.set_editor_property("cosmetic_id_tag", tag)
    ppcd.set_editor_property("display_name", unreal.Text(JOB.get("display_name", NAME)))
    ppcd.set_editor_property("description", unreal.Text(JOB.get("description", "")))
    ppcd.set_editor_property("sort_priority", int(JOB.get("sort_priority", 10)))
    if JOB.get("thumbnail") and os.path.exists(JOB["thumbnail"]):
        icon = import_file(JOB["thumbnail"], DEST + "/Textures", f"T_{NAME}_Icon")
        icon.set_editor_property("lod_group", unreal.TextureGroup.TEXTUREGROUP_UI)
        icon.set_editor_property("never_stream", True)
        ppcd.set_editor_property("thumbnail_image", icon)
    else:
        warn("no thumbnail; the duplicated template icon reference is kept")
    data = ppcd.get_editor_property("per_body_type_data")
    mods = data[0].get_editor_property("cosmetic_modifiers")
    mods[0].set_editor_property("skeletal_mesh_ptr", sk)
    eal.save_loaded_asset(ppcd, only_if_is_dirty=False)
    chk = ppcd.get_editor_property("per_body_type_data")[0].get_editor_property("cosmetic_modifiers")[0].get_editor_property("skeletal_mesh_ptr")
    step("ppcd", path=ppcd.get_path_name(), tag=ppcd.get_editor_property("cosmetic_id_tag").export_text(), mesh_ptr=str(chk))
    label_assets.append(ppcd_path)
else:
    # replacement mode: duplicate the imported mesh as the two meshes the game loads for Charlie
    for target in JOB.get("replace_targets", ["/Game/Pagoda/Characters/Player/Meshes/SK_Charlie", "/Game/Pagoda/Characters/Player/Meshes/SK_Charlie_Cosmetics_Default"]):
        warn("replacement mode overwrites template stub " + target + " in the authoring project")
        if eal.does_asset_exist(target):
            eal.delete_asset(target)
        eal.duplicate_asset(sk.get_path_name(), target)
        label_assets.append(target)

# ----------------------------------------------------------------------------- chunk label (only our folder + explicit assets)
label = eal.duplicate_asset(JOB["template_label"], f"{DEST}/CharacterSlot_{NAME}")
label.set_editor_property("label_assets_in_my_directory", True)
explicit = [eal.load_asset(p) for p in label_assets]
if pp_path and not pp_path.startswith(DEST + "/"):
    # an external post-process ABP (e.g. a shared template path) must be cooked into this chunk explicitly
    explicit.append(eal.load_asset(pp_path))
label.set_editor_property("explicit_assets", [e for e in explicit if e])
rules = label.get_editor_property("rules")
rules.set_editor_property("chunk_id", int(JOB["chunk_id"]))
rules.set_editor_property("cook_rule", unreal.PrimaryAssetCookRule.ALWAYS_COOK)
rules.set_editor_property("priority", 10)
label.set_editor_property("rules", rules)
eal.save_directory(DEST, only_if_is_dirty=False, recursive=True)
step("label", path=label.get_path_name(), chunk=int(JOB["chunk_id"]), explicit=[e.get_path_name() for e in explicit if e])

REPORT["assets"] = sorted(eal.list_assets(DEST, recursive=True, include_folder=False))
REPORT["duration_s"] = round(time.time() - T0, 1)
with open(JOB["report"], "w", encoding="utf-8") as f:
    json.dump(REPORT, f, indent=1, default=str)
log("done")
