"""Offline checks of a built character mod, and the list of things only an in-game test can confirm (dadmod qa)."""
import os
import subprocess

from .util import read_json

ORDER = {"FAIL": 0, "WARN": 1, "OK": 2, "INFO": 3}


def _load(p):
    return read_json(p) if os.path.exists(p) else None


def _step(rep, name):
    return next((s for s in (rep or {}).get("steps", []) if s.get("step") == name), None)


def game_running():
    if os.name != "nt":
        return None
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PagodaSteam-Win64-Shipping.exe", "/NH"], capture_output=True, text=True, timeout=30).stdout
        return "PagodaSteam" in out
    except (OSError, subprocess.SubprocessError):
        return None


def _base_material_flags(loc, parent):
    """Walk a material instance's Parent chain in the game's cooked data to the base Material; return its properties."""
    from . import inspect as ins
    seen = 0
    while parent and seen < 8:
        seen += 1
        out, _ = ins.dump(loc, parent)
        ex = [e for e in ins._exports(out) if isinstance(e, dict)]
        mat = next((e for e in ex if e.get("Type") == "Material"), None)
        if mat:
            return mat.get("Name"), mat.get("Properties") or {}
        mic = next((e for e in ex if e.get("Type") == "MaterialInstanceConstant"), None)
        parent = (((mic or {}).get("Properties") or {}).get("Parent") or {}).get("ObjectPath", "").rsplit(".", 1)[0]
    return None, {}


def run_qa(cfg, P, installer, config_path, loc=None):
    items = []

    def add(status, check, detail=""):
        items.append({"status": status, "check": check, "detail": detail})

    name, bdir = cfg["name"], P["build"]
    adapt = _load(os.path.join(bdir, "blender", "adapt-report.json"))
    ue = _load(os.path.join(bdir, "ue-build-report.json"))
    summ = _load(os.path.join(bdir, "build-summary.json"))
    pkg_path = os.path.join(P["dist"], "dadmod-package.json")
    pkg = _load(pkg_path)
    for label, r in (("Blender report", adapt), ("Unreal report", ue), ("build summary", summ), ("package manifest", pkg)):
        if r is None:
            add("FAIL", f"{label} present", "missing: run dadmod build")
    if pkg and os.path.getmtime(config_path) > os.path.getmtime(pkg_path):
        add("WARN", "build is current", "the config changed after the last package: rebuild before testing")
    want_sha = (cfg.get("source") or {}).get("sha256")
    if summ and want_sha and summ.get("source_sha256") != want_sha:
        add("FAIL", "source unchanged", f"built from {summ.get('source_sha256')}, config expects {want_sha}")

    if adapt:
        for w in adapt.get("warnings", []):
            add("INFO", "Blender warning", w)
        arm = _step(adapt, "armature") or {}
        if arm.get("max_rot_err_deg", 0) > 0.5:
            add("WARN", "armature matches the game skeleton", f"max rotation error {arm['max_rot_err_deg']} deg")
        elif arm:
            add("OK", "armature matches the game skeleton", f"{arm.get('bones')} bones, max rotation error {arm.get('max_rot_err_deg')} deg")
        for m in (_step(adapt, "normals") or {}).get("meshes", []):
            if m.get("agree_src", 1) - m.get("agree_out", 1) > 0.05:
                add("WARN", "normals preserved", f"{m['mesh']}: corner/face agreement {m['agree_src']} -> {m['agree_out']} (shading will look wrong)")
        de = _step(adapt, "default_expression")
        if cfg["expressions"]["default"]:
            if not de:
                add("FAIL", "default expression baked", "no default_expression step: rebuild the Blender stage")
            elif de.get("missing"):
                add("WARN", "default expression baked", f"shape keys not found: {de['missing']}")
            else:
                add("OK", "default expression baked", ", ".join(f"{k} {v}" for k, v in cfg["expressions"]["default"].items()))
        kept = (_step(adapt, "morphs") or {}).get("kept")
        if kept is not None:
            add("INFO", "shape keys kept", ", ".join(f"{k}: {v}" for k, v in kept.items() if v))

    pp = _step(ue, "post_process_abp") if ue else None
    if ue:
        tex = _step(ue, "textures") or {}
        if cfg["materials"]["shading"] == "game_toon":
            if tex.get("virtual_textures"):
                add("OK", "toon textures are virtual textures", f"{tex.get('imported')} textures")
            else:
                add("FAIL", "toon textures are virtual textures", "the inherited toon material samples virtual textures; plain textures render near-black in game")
        if cfg["target"].get("generate_post_process", True):
            if pp:
                add("OK", "post-process AnimBP", f"solver {pp.get('solver')}, {len(pp.get('chains') or [])} chains, hide {pp.get('hide_bones')}, head collision {pp.get('collision')}")
                jig = pp.get("jiggle") or []
                want = [r for r, jc in (cfg.get("jiggle") or {}).items() if jc.get("enabled")]
                if jig or want:
                    got = sorted({j["region"] for j in jig})
                    detail = ", ".join(f"{j['bone']} <- {', '.join(j.get('source') or [])} (tip {j.get('dummy_length_cm')} cm)" for j in jig) or "none"
                    add("OK" if set(want) <= set(got) and len(jig) == 2 * len(want) else "WARN", "jiggle bones", f"enabled {want}: {detail}")
                if pp.get("hide_bones_skipped"):
                    add("WARN", "hidden bones exist on the mesh", f"not hidden, not on the imported mesh: {pp['hide_bones_skipped']}")
            else:
                add("FAIL", "post-process AnimBP", "missing from the Unreal report")
            want = cfg["target"].get("hide_attached_meshes") or []
            ha = _step(ue, "hide_attached_meshes")
            if want and ha and ha.get("tags") == want:
                add("OK", "game's attached meshes emptied", f"tags {want} (Charlie's cosmetics that a body swap keeps)")
            elif want:
                add("FAIL", "game's attached meshes emptied", f"no hide_attached_meshes step for {want} in the Unreal report: rebuild")
        bl = _step(ue, "blink")
        if cfg["expressions"]["blink"].get("enabled", True):
            if bl and bl.get("sections"):
                add("OK", "blink driver", f"sections (open/half/closed eyelid copies, no run-time morph): {len(bl['sections']['open'])} "
                    f"slot(s) per state, weight {bl.get('weight')}, every {bl.get('intervals_s')} s")
            elif bl and bl.get("morphs"):
                add("OK", "blink driver", f"{bl['morphs']} weight {bl.get('weight')} every {bl.get('intervals_s')} s")
            elif bl and bl.get("skipped"):
                add("WARN", "blink driver", f"skipped: {bl['skipped']} (set expressions.blink.morphs)")
            else:
                add("WARN", "blink driver", "no blink step in the Unreal report: rebuild")
        if bl and bl.get("morphs") and not bl.get("sections") and cfg["materials"].get("shading") == "game_toon" and loc:
            try:
                base, props = _base_material_flags(loc, cfg["materials"]["toon_parent"])
                if base and not props.get("bUsedWithMorphTargets"):
                    add("WARN", "toon material allows morph targets",
                        f"{base} lacks bUsedWithMorphTargets: while the blink morph is active, Unreal draws the sections it deforms with "
                        "the engine's default material in SkeletalMeshSceneProxy.cpp UpdateMorphMaterialUsage_GameThread (read for 5.7; re-check for 5.8). "
                        "Use expressions.blink.method 'sections' (the default)")
                elif base:
                    add("OK", "toon material allows morph targets", base)
            except SystemExit as e:
                add("INFO", "toon material allows morph targets", f"not checked: {e}")
        ms = _step(ue, "mesh_settings") or {}
        if ms:
            add("INFO", "mesh", f"{ms.get('morph_targets')} morph targets, {ms.get('materials')} materials")
        for w in ue.get("warnings", []):
            add("INFO", "Unreal warning", w)

    if pkg:
        cc = pkg.get("container_check") or {}
        if cc.get("ok"):
            add("OK", "container holds only this mod's packages", f"{cc.get('entries')} entries")
        elif cc.get("checked"):
            add("FAIL", "container holds only this mod's packages", f"foreign: {cc.get('foreign')[:5]}")
        else:
            add("WARN", "container holds only this mod's packages", f"not checked: {cc.get('reason')}")
    cook_log = os.path.join(P["logs"], f"uat-cook-{name}.log")
    if os.path.exists(cook_log):
        with open(cook_log, encoding="utf-8", errors="replace") as f:
            skipped = sorted({l.split("Skipping load of", 1)[1].strip(" '.\n") for l in f if "Skipping load of" in l})
        if skipped:
            add("FAIL", "cook loaded every plugin", f"skipped {skipped}: a plugin whose .uplugin declares another EngineVersion is "
                "skipped by unattended runs in PluginManager.cpp (read for 5.7; re-check for 5.8), and assets using it cook without it")
        else:
            add("OK", "cook loaded every plugin", os.path.basename(cook_log))
    rs = _load(os.path.join(bdir, "cooked-refskel-compare.json"))
    if rs:
        for v in rs.values():
            add("OK" if v.get("ok") else "FAIL", "cooked skeleton matches the game", f"{v.get('bones')} bones, max rotation delta {v.get('max_rot_delta_deg')} deg, violations {len(v.get('violations', []))}")

    inst = installer.verify(f"mod-{name}")
    if not inst.get("installed"):
        add("INFO", "installed", "not installed")
    elif not inst.get("ok"):
        add("FAIL", "installed files intact", f"missing {inst.get('missing')}, modified {inst.get('modified')}")
    elif pkg:
        man = installer.load(f"mod-{name}") or {}
        inst_sha = {os.path.basename(f["dest"]): f["sha256"] for f in man.get("files", [])}
        stale = [f["file"] for f in pkg["files"] if inst_sha.get(f["file"]) != f["sha256"]]
        if stale:
            add("WARN", "installed build is the current build", f"differs: {stale}; run dadmod install (game closed)")
        else:
            add("OK", "installed build is the current build", f"{len(pkg['files'])} files")
    if game_running():
        add("WARN", "game closed", "the game is running: installs fail on locked .ucas/.utoc until it is closed")

    tests = []
    if cfg["mode"] == "slot":
        tests.append(f"Locker: the '{cfg['display_name']}' slot is listed and can be selected")
    else:
        tests.append("Charlie is replaced by the avatar")
    if cfg["materials"]["shading"] == "game_toon":
        tests.append("Skin, clothes and hair are lit like Charlie (not dark, not washed out)")
    chains = (pp or {}).get("chains") or []
    if chains:
        tests.append(f"Hair and cloth ({len(chains)} chains) swing and settle without jitter, stretching or passing through the head")
    jig = (pp or {}).get("jiggle") or []
    if jig:
        regions = " and ".join(sorted({j["region"] for j in jig}))
        tests.append(f"Jiggle ({regions}): bounces when running, jumping and landing hits, then settles; no clipping through the clothes, arms or legs, no constant shaking while standing still")
    if (pp.get("hide_bones") if pp else cfg["target"].get("hide_bones")):  # the bones the build really hid
        tests.append("Charlie's own glasses/props do not show on the avatar")
    if cfg["target"].get("generate_post_process", True) and "Hair" in (cfg["target"].get("hide_attached_meshes") or []):
        tests.append("No dark strands of Charlie's hair on the forehead, cheeks or in the hair, also while the bangs swing")
        tests.append("In the Locker, switch from this character to Charlie: Charlie has his hair; switch back: no dark strands")
    if cfg["expressions"]["default"]:
        tests.append("Resting face looks as intended (" + ", ".join(cfg["expressions"]["default"]) + ")")
    blk = (_step(ue, "blink") or {}) if ue else {}
    if blk.get("sections"):
        tests.append("Blinks every few seconds: the lids close and open (open, half, closed), with no doubled lids, gaps, "
                     "or grey/checkered flash on the face")
        tests.append("In the Locker, switch between this character, another modded character and Charlie a few times: "
                     "every character keeps all its parts and this one still blinks")
    elif blk.get("morphs"):
        tests.append("Blinks every few seconds; the eyes close without the lids poking through")
    tests.append("In a fight: limbs follow the animations without stretching, feet stay on the ground")
    items.sort(key=lambda i: ORDER[i["status"]])
    return items, tests


def render(rep):
    out = [f"# QA {rep['name']}", ""]
    for i in rep["items"]:
        out.append(f"- [{i['status']}] {i['check']}" + (f": {i['detail']}" if i["detail"] else ""))
    out += ["", "In-game checks for the owner (offline checks cannot confirm these):"]
    out += [f"{n}. {t}" for n, t in enumerate(rep["in_game_tests"], 1)]
    return "\n".join(out)
