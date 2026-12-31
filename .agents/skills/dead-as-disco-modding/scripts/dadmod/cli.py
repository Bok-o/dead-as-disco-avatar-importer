"""dadmod command line.

  python -m dadmod new-config AVATAR [--name N]   write workspace/configs/N.json for an avatar file
  python -m dadmod setup [STEP] [--apply]   put the prerequisites in place, one step at a time; no STEP shows the plan
  python -m dadmod doctor [--json]   --local L.json   setup checklist: what is in place, what is missing, who does what
  python -m dadmod build CONFIG.json --local L.json [--stages blender,unreal,cook,package] [--skip-build]
  python -m dadmod install CONFIG.json --local L.json [--dry-run]
  python -m dadmod uninstall NAME    --local L.json [--dry-run] [--force]
  python -m dadmod verify NAME       --local L.json
  python -m dadmod status            --local L.json
  python -m dadmod install-archive ID ZIP --dest-subdir REL --local L.json [--strip-prefix P] [--allow-replace] [--dry-run]
  python -m dadmod qa CONFIG.json                 offline checks of the last build + the in-game test list
  python -m dadmod preview CONFIG.json [--faces auto|VARIANTS.json] [--source]   face close-ups (Blender)
  python -m dadmod check-imports NAME            verify packaged script imports against the game
  python -m dadmod inspect find|json|get|compare|names|engine|status ...      look up game/mod assets, engine source
  python -m dadmod logs [--json]                  what the newest game run logged about our mods
  python -m dadmod deps record|check|show NAME    game assets and class layouts a mod depends on, across game updates
  python -m dadmod publish-check [--strict] [--history]  scan the repository (and its history) for unpublishable content

All outputs go to <workspace>/build/<name>/ and <workspace>/dist/<name>/; the game dir is only touched by
install/uninstall/install-archive, which are manifest-driven and reversible.
"""
import argparse
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from . import __version__
from . import inspect as inspect_mod
from . import authoring, checklist, deps, logs, publish_check, qa, script_imports, setup as setup_mod
from .config import load_avatar, load_local, load_local_or_detect
from .expressions import BLINK_AUTO, MOUTH_AUTO
from .install import Installer, archive_files, check_install_id
from .util import copy_if_changed, die, read_json, run, sha256_file, tree_hash, write_json

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SKILL = os.path.dirname(SCRIPTS)
REPO = os.path.abspath(os.path.join(SCRIPTS, "..", "..", "..", ".."))


def _local(a):
    return load_local(a.local, REPO)


def _paths(loc, name):
    ws = loc["workspace"]
    return {"build": os.path.join(ws, "build", name), "dist": os.path.join(ws, "dist", name), "logs": os.path.join(ws, "logs"),
            "state": os.path.join(ws, "state"), "source": os.path.join(ws, "source", name)}


# ----------------------------------------------------------------------------- doctor
def cmd_doctor(a):
    loc, source = load_local_or_detect(a.local, REPO)
    items = checklist.run(loc, REPO, SKILL)
    ap = loc.get("authoring_project") or ""
    rep = {"dadmod": __version__, "local_config": source, "items": items,
           "ready": checklist.required_ok(items),
           "next": (checklist.next_item(items) or {}).get("id"),
           "prepared": {"authoring_project": os.path.exists(os.path.join(ap, "Pagoda.uproject")),
                        "editor_module_built": os.path.exists(os.path.join(ap, "Binaries/Win64/UnrealEditor-Pagoda.dll"))}}
    ws = loc.get("workspace") or os.path.join(REPO, "workspace")
    inst = os.path.join(ws, "state", "installs")
    rep["installs"] = sorted(f[:-5] for f in os.listdir(inst) if f.endswith(".json")) if os.path.isdir(inst) else []
    if a.json:
        print(json.dumps(rep, indent=1))
    else:
        print(checklist.render(items, detected_only=(source == "detected")))
    if source == "file":
        write_json(os.path.join(ws, "reports", "doctor.json"), rep)
    return 0 if rep["ready"] else 1


# ----------------------------------------------------------------------------- project preparation (idempotent edits of the authoring copy only)
def check_authoring_project(loc):
    ctx = checklist.Ctx(loc, REPO, SKILL)
    engine = checklist.check_ue(ctx)
    if engine["state"] != "ok":
        raise ValueError(engine["detail"])
    problem = checklist.project_problem(loc, ctx.p("unreal")["version"].rsplit(".", 1)[0])
    if problem:
        raise ValueError(problem)


def prepare_project(loc, cfg):
    check_authoring_project(loc)
    ap = loc["authoring_project"]
    modules = authoring.fix_stubs(ap)
    up = os.path.join(ap, "Pagoda.uproject")
    u = read_json(up)
    names = {p["Name"] for p in u.get("Plugins", [])}
    changed = False
    for n in ("PythonScriptPlugin", "EditorScriptingUtilities"):
        if n not in names:
            u.setdefault("Plugins", []).append({"Name": n, "Enabled": True, "TargetAllowList": ["Editor"]})
            changed = True
    if changed:
        write_json(up, u)
    gi = os.path.join(ap, "Config/DefaultGame.ini")
    t = Path(gi).read_text(encoding="utf-8")
    t2 = t.replace("bCookAll=True", "bCookAll=False")
    # PrimaryAssetLabels are editor-only by default (they only assign chunks), so the character folder must be
    # pulled into the cook explicitly; template stubs then stay in chunk 0, which is never shipped.
    line = f'+DirectoriesToAlwaysCook=(Path="/Game/Pagoda/Characters/Player/ModdedCharacters/{cfg["name"]}")'
    if line not in t2:
        section = "[/Script/UnrealEd.ProjectPackagingSettings]"
        if section not in t2:  # without the section the character would silently be left out of the cook
            t2 = t2.rstrip("\n") + "\n\n" + section + "\n"
        t2 = t2.replace(section, section + "\n" + line, 1)
    if t2 != t:
        Path(gi).write_text(t2, encoding="utf-8")
    tags = os.path.join(ap, "Config/DefaultGameplayTags.ini")
    t = Path(tags).read_text(encoding="utf-8")
    tag = f"Progression.PlayerCosmetics.Charlie.BodyType.{cfg['name']}"
    if f'Tag="{tag}"' not in t:
        line = f'+GameplayTagList=(Tag="{tag}",DevComment="dadmod")\n'
        anchor = re.search(r'\+GameplayTagList=\(Tag="Progression\.PlayerCosmetics\.Charlie\.BodyType\.Default"[^\n]*\n', t)
        t = t[:anchor.end()] + line + t[anchor.end():] if anchor else t.rstrip("\n") + "\n" + line
        Path(tags).write_text(t, encoding="utf-8")
    # editor-only helper plugin (builds post-process AnimBlueprints); synced from the skill and rebuilt when its source changes
    plug_src = os.path.join(SKILL, "assets", "ue-plugin", "DadmodEditor")
    plug_dst = os.path.join(ap, "Plugins", "DadmodEditor")
    src_hash = tree_hash(plug_src)
    stamp = os.path.join(plug_dst, ".dadmod-src-sha256")
    plugin_stale = not os.path.exists(stamp) or Path(stamp).read_text().strip() != src_hash \
        or not os.path.exists(os.path.join(plug_dst, "Binaries/Win64/UnrealEditor-DadmodEditor.dll"))
    if plugin_stale:
        for root, _, files in os.walk(plug_src):
            for f in files:
                rel = os.path.relpath(os.path.join(root, f), plug_src)
                copy_if_changed(os.path.join(root, f), os.path.join(plug_dst, rel))
    u = read_json(up)
    if "DadmodEditor" not in {p["Name"] for p in u.get("Plugins", [])}:
        u.setdefault("Plugins", []).append({"Name": "DadmodEditor", "Enabled": True, "TargetAllowList": ["Editor"]})
        write_json(up, u)
    # A failed rebuild must remain stale even if old DLLs are still present.
    source_stamp = Path(ap) / ".dadmod/editor-source.sha256"
    source_hash = tree_hash(os.path.join(ap, "Source"))
    stale = not source_stamp.is_file() or source_stamp.read_text() != source_hash
    binaries = Path(ap) / "Binaries/Win64"
    if plugin_stale or stale or any(not (binaries / f"UnrealEditor-{m}.dll").is_file() for m in modules):
        run([os.path.join(loc["ue_root"], "Engine/Build/BatchFiles/Build.bat"), "PagodaEditor", "Win64", "Development", f"-Project={up}", "-WaitMutex", "-NoHotReload"],
            os.path.join(loc["workspace"], "logs", "build-editor.log"))
        with open(stamp, "w") as fh:
            fh.write(src_hash)
        source_stamp.write_text(source_hash)


# ----------------------------------------------------------------------------- build stages
def stage_snapshot(cfg, P):
    src = cfg["source"]["path"]
    h = sha256_file(src)
    if cfg["source"].get("sha256") and h != cfg["source"]["sha256"]:
        die(f"source sha256 mismatch: expected {cfg['source']['sha256']} got {h}")
    dst = os.path.join(P["source"], os.path.basename(src))
    copy_if_changed(src, dst)
    if sha256_file(dst) != h:
        die("snapshot copy verification failed")
    return dst, h


def stage_blender(cfg, loc, P, snap):
    out = os.path.join(P["build"], "blender")
    job = {"source": snap, "out_dir": out, "skeleton_manifest": loc["skeleton_manifest"], "output_name": cfg["name"],
           "reference_mesh": cfg["target"]["reference_mesh"], "extra_target_bones": cfg["target"]["extra_target_bones"],
           "cleanup": cfg["cleanup"], "rig": cfg["rig"], "fit": cfg["fit"], "morphs": cfg["morphs"], "secondary": cfg["secondary"],
           "jiggle": cfg["jiggle"] if cfg["target"].get("generate_post_process", True) else {},
           "expressions": {"default": cfg["expressions"]["default"]},
           "blink": cfg["expressions"]["blink"] if cfg["target"].get("generate_post_process", True) else {"enabled": False},
           "blink_auto": BLINK_AUTO}
    jp = os.path.join(P["build"], "blender-job.json")
    write_json(jp, job)
    if os.path.isdir(out):
        shutil.rmtree(out)
    run([loc["blender"], "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(SCRIPTS, "blender", "adapt_avatar.py"), "--", jp],
        os.path.join(P["logs"], f"blender-{cfg['name']}.log"))
    rep = read_json(os.path.join(out, "adapt-report.json"))
    # QA previews + Locker icon (icon.png is used as the PPCD thumbnail unless the config sets one)
    run([loc["blender"], "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(SCRIPTS, "blender", "render_preview.py"), "--",
         os.path.join(out, f"SK_{cfg['name']}_adapted.blend"), os.path.join(out, "preview"), "256"],
        os.path.join(P["logs"], f"blender-preview-{cfg['name']}.log"))
    return rep


def stage_unreal(cfg, loc, P):
    out = os.path.join(P["build"], "blender")
    name = cfg["name"]
    job = {"name": name, "mode": cfg["mode"], "fbx": os.path.join(out, f"SK_{name}.fbx"), "materials_json": os.path.join(out, "materials.json"),
           "out_dir": out, "report": os.path.join(P["build"], "ue-build-report.json"),
           "dest": f"/Game/Pagoda/Characters/Player/ModdedCharacters/{name}", "chunk_id": cfg["chunk_id"],
           "display_name": cfg["display_name"], "description": cfg["description"], "sort_priority": cfg["sort_priority"],
           "thumbnail": cfg.get("thumbnail") or (os.path.join(out, "preview", "icon.png") if os.path.exists(os.path.join(out, "preview", "icon.png")) else None),
           "skeleton": cfg["target"]["skeleton"], "physics_asset": cfg["target"]["physics_asset"],
           "post_process_anim_bp": cfg["target"]["post_process_anim_bp"], "template_ppcd": loc["template_ppcd"],
           "template_label": loc["template_label"], "neutralize_template_labels": True,
           "opacity_mask_clip": cfg["materials"]["opacity_mask_clip"],
           "shading": cfg["materials"]["shading"], "toon_master": cfg["materials"]["toon_master"], "toon_parent": cfg["materials"]["toon_parent"],
           "glass_material": cfg["materials"]["glass_material"], "glass_slots": cfg["materials"]["glass_slots"],
           "toon_virtual_textures": cfg["materials"].get("toon_virtual_textures", True),
           "generate_post_process": cfg["target"]["generate_post_process"], "hide_bones": cfg["target"]["hide_bones"],
            "hide_attached_meshes": cfg["target"].get("hide_attached_meshes", ["Hair"]),
           "physics_json": os.path.join(out, "physics.json"), "physics_settings": cfg["physics"],
           "blink": cfg["expressions"]["blink"], "blink_auto": BLINK_AUTO}
    jp = os.path.join(P["build"], "ue-job.json")
    write_json(jp, job)
    if os.path.exists(job["report"]):
        os.remove(job["report"])
    run([os.path.join(loc["ue_root"], "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), os.path.join(loc["authoring_project"], "Pagoda.uproject"),
         "-run=pythonscript", f"-script={os.path.join(SCRIPTS, 'unreal', 'build_character.py')}", "-unattended", "-nop4", "-nosplash", "-NullRHI", "-stdout"],
        os.path.join(P["logs"], f"ue-build-{name}.log"), env={"DADMOD_UE_JOB": jp}, ok_codes=None)
    if not os.path.exists(job["report"]):
        die(f"Unreal stage did not produce a report; see {os.path.join(P['logs'], f'ue-build-{name}.log')}")
    return read_json(job["report"])


def stage_cook(cfg, loc, P, skip_build=False):
    check_authoring_project(loc)
    stage_dir = os.path.join(P["build"], "stage")
    if os.path.isdir(stage_dir):
        shutil.rmtree(stage_dir)
    cmd = ["cmd", "/c", os.path.join(loc["ue_root"], "Engine/Build/BatchFiles/RunUAT.bat"), "BuildCookRun",
           f"-project={os.path.join(loc['authoring_project'], 'Pagoda.uproject')}", "-noP4", "-platform=Win64", "-clientconfig=Development",
           "-cook", "-map=/Engine/Maps/Entry", "-stage", "-pak", "-iostore",  # unversioned, matching the shipped game's packages
           f"-stagingdirectory={stage_dir}", "-nocompileeditor", "-unattended", "-utf8output"]
    cmd.insert(8, "-skipbuild" if skip_build else "-build")
    run(cmd, os.path.join(P["logs"], f"uat-cook-{cfg['name']}.log"), timeout=7200)
    paks = glob.glob(os.path.join(stage_dir, "**", f"pakchunk{cfg['chunk_id']}-*.*"), recursive=True)
    if not paks:
        die(f"no pakchunk{cfg['chunk_id']} output found under {stage_dir}")
    return paks


def verify_container(loc, utoc, cfg):
    """List the IoStore container (ue-asset-cli) and require every package to be ours or an allowed explicit asset."""
    try:
        paths = ["/" + p for p in inspect_mod.list_container(loc, os.path.dirname(utoc))]
    except (RuntimeError, SystemExit, OSError, subprocess.SubprocessError) as e:
        print(f"[dadmod] WARNING: could not list the container, so it was not checked for foreign packages: {e}", flush=True)
        return {"checked": False, "reason": str(e)[-500:]}
    mine = f"/Pagoda/Content/Pagoda/Characters/Player/ModdedCharacters/{cfg['name']}/"
    allowed = [mine]
    if cfg["target"].get("post_process_anim_bp"):
        allowed.append(cfg["target"]["post_process_anim_bp"].replace("/Game/", "/Pagoda/Content/"))
    if cfg["mode"] == "replace":
        allowed += ["/Pagoda/Content/Pagoda/Characters/Player/Meshes/SK_Charlie.", "/Pagoda/Content/Pagoda/Characters/Player/Meshes/SK_Charlie_Cosmetics_Default."]
    foreign = [p for p in paths if not any(a in p for a in allowed)]
    return {"checked": True, "entries": len(paths), "foreign": foreign, "ok": not foreign and any(mine in p for p in paths), "listing": paths}


def stage_package(cfg, loc, P, chunk_files):
    name = cfg["name"]
    d = P["dist"]
    if os.path.isdir(d):
        shutil.rmtree(d)
    os.makedirs(d)
    files = []
    for f in sorted(chunk_files):
        ext = os.path.splitext(f)[1]
        if ext not in (".pak", ".utoc", ".ucas"):
            continue
        dst = os.path.join(d, f"{name}_P{ext}")
        shutil.copy2(f, dst)
        files.append(dst)
    if cfg["mode"] == "slot":
        info = os.path.join(d, "info.json")
        with open(info, "w", encoding="utf-8") as fh:
            json.dump({"CharacterName": name}, fh, indent=1)
        files.append(info)
    man = {"schema": "dadmod.package/1", "name": name, "mode": cfg["mode"], "chunk_id": cfg["chunk_id"],
           "install_subdir": f"{loc['mods_subdir']}/{name}" if cfg["mode"] == "slot" else loc["mods_subdir"],
           "files": [{"file": os.path.basename(f), "sha256": sha256_file(f), "size": os.path.getsize(f)} for f in files],
           "source_sha256": cfg["source"].get("sha256_actual"), "license": cfg["license"], "dadmod": __version__,
           "target_game": loc.get("expected_game_build", {})}
    utoc = os.path.join(d, f"{name}_P.utoc")
    vc = verify_container(loc, utoc, cfg) if os.path.exists(utoc) else {"checked": False, "reason": "no utoc"}
    write_json(os.path.join(P["build"], "container-listing.json"), vc)
    man["container_check"] = {k: v for k, v in vc.items() if k != "listing"}
    write_json(os.path.join(d, "dadmod-package.json"), man)
    if vc.get("checked") and not vc.get("ok"):
        die(f"container contains foreign packages or none of ours: {vc.get('foreign')[:10]}")
    return man


def cmd_build(a):
    cfg = load_avatar(a.config)
    loc = _local(a)
    P = _paths(loc, cfg["name"])
    for k in ("build", "logs"):
        os.makedirs(P[k], exist_ok=True)
    stages = a.stages.split(",") if a.stages else ["blender", "unreal", "cook", "package"]
    summary = {"name": cfg["name"], "stages": {}}
    snap, h = stage_snapshot(cfg, P)
    cfg["source"]["sha256_actual"] = h
    summary["source_sha256"] = h
    if "blender" in stages:
        rep = stage_blender(cfg, loc, P, snap)
        summary["stages"]["blender"] = {"warnings": rep["warnings"], "duration_s": rep.get("duration_s")}
    if "unreal" in stages:
        prepare_project(loc, cfg)
        rep = stage_unreal(cfg, loc, P)
        summary["stages"]["unreal"] = {"warnings": rep["warnings"], "assets": len(rep.get("assets", []))}
    chunk = None
    if "cook" in stages:
        chunk = stage_cook(cfg, loc, P, skip_build=a.skip_build)
        summary["stages"]["cook"] = {"chunk_files": [os.path.basename(c) for c in chunk]}
    if "package" in stages:
        if chunk is None:
            chunk = glob.glob(os.path.join(P["build"], "stage", "**", f"pakchunk{cfg['chunk_id']}-*.*"), recursive=True)
        man = stage_package(cfg, loc, P, chunk)
        summary["stages"]["package"] = man
    write_json(os.path.join(P["build"], "build-summary.json"), summary)
    print(json.dumps(summary, indent=1)[:4000])
    return 0


# ----------------------------------------------------------------------------- install / uninstall / verify
def _installer(loc):
    return Installer(loc["game_dir"], os.path.join(loc["workspace"], "state"))


def cmd_install(a):
    cfg = load_avatar(a.config)
    loc = _local(a)
    P = _paths(loc, cfg["name"])
    man = read_json(os.path.join(P["dist"], "dadmod-package.json"))
    for f in man["files"]:
        if sha256_file(os.path.join(P["dist"], f["file"])) != f["sha256"]:
            die(f"dist file changed since packaging: {f['file']}")
    pairs = [(os.path.join(P["dist"], f["file"]), f"{man['install_subdir']}/{f['file']}") for f in man["files"]]
    res = _installer(loc).install(f"mod-{cfg['name']}", pairs, meta={"package": man["name"], "mode": man["mode"]}, dry_run=a.dry_run)
    print(json.dumps(res, indent=1))
    return 1 if res.get("errors") else 0


def cmd_uninstall(a):
    loc = _local(a)
    inst_id = a.name if a.name.startswith(("mod-", "archive-")) else f"mod-{a.name}"
    res = _installer(loc).uninstall(inst_id, dry_run=a.dry_run, force=a.force, purge_generated=a.purge_generated)
    print(json.dumps(res, indent=1))
    return 1 if res.get("error") or res.get("kept_modified") else 0


def cmd_verify(a):
    loc = _local(a)
    inst_id = a.name if a.name.startswith(("mod-", "archive-")) else f"mod-{a.name}"
    res = _installer(loc).verify(inst_id)
    print(json.dumps(res, indent=1))
    return 0 if res.get("ok") else 1


def cmd_status(a):
    loc = _local(a)
    inst = _installer(loc)
    d = os.path.join(inst.state, "installs")
    out = [inst.verify(f[:-5]) for f in sorted(os.listdir(d)) if f.endswith(".json")]
    print(json.dumps(out, indent=1))
    return 0


def cmd_install_archive(a):
    loc = _local(a)
    check_install_id(f"archive-{a.id}")  # a.id names the staging dir that is deleted below
    stage = os.path.join(loc["workspace"], "state", "staging", a.id)
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    pairs = archive_files(a.zip, a.dest_subdir, stage, strip_prefix=a.strip_prefix)
    res = _installer(loc).install(f"archive-{a.id}", pairs, meta={"archive": os.path.basename(a.zip), "archive_sha256": sha256_file(a.zip)},
                                  allow_replace=a.allow_replace, dry_run=a.dry_run)
    print(json.dumps(res, indent=1))
    return 1 if res.get("errors") else 0


def cmd_prepare(a):
    loc = _local(a)
    cfg = load_avatar(a.config)
    prepare_project(loc, cfg)
    print(json.dumps({"prepared": cfg["name"], "authoring_project": loc["authoring_project"]}))
    return 0


def cmd_install_dir(a):
    loc = _local(a)
    check_install_id(f"archive-{a.id}")
    src = os.path.abspath(a.dir)
    pairs = []
    for root, _, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            pairs.append((p, f"{a.dest_subdir}/{os.path.relpath(p, src)}".replace("\\", "/")))
    res = _installer(loc).install(f"archive-{a.id}", sorted(pairs), meta={"dir": os.path.basename(src)}, allow_replace=a.allow_replace, dry_run=a.dry_run)
    print(json.dumps(res, indent=1))
    return 1 if res.get("errors") else 0


# ----------------------------------------------------------------------------- QA, previews, lookups, publish check
def cmd_qa(a):
    cfg = load_avatar(a.config)
    loc = _local(a)
    P = _paths(loc, cfg["name"])
    items, tests = qa.run_qa(cfg, P, _installer(loc), a.config, loc)
    rep = {"name": cfg["name"], "items": items, "in_game_tests": tests}
    write_json(os.path.join(P["build"], "qa.json"), rep)
    print(qa.render(rep))
    return 1 if any(i["status"] == "FAIL" for i in items) else 0


def cmd_preview(a):
    cfg = load_avatar(a.config)
    loc = _local(a)
    P = _paths(loc, cfg["name"])
    src = cfg["source"]["path"] if a.source else os.path.join(P["build"], "blender", f"SK_{cfg['name']}_adapted.blend")
    if not os.path.exists(src):
        die(f"not found: {src} (run dadmod build --stages blender)")
    out = os.path.join(P["build"], "preview", "faces-source" if a.source else "faces")
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    bl = cfg["expressions"]["blink"]
    w = float(bl.get("weight", 1.0))
    job = {"blink_auto": BLINK_AUTO, "mouth_auto": MOUTH_AUTO}
    if not a.source:
        job["front"] = -1  # adapted builds face -Y
    if bl.get("morphs") not in (None, "auto"):
        job["eye_keys"] = bl["morphs"]
    if a.faces in (None, "auto"):
        # the adapted build already has the default expression baked in; the source does not
        base = dict(cfg["expressions"]["default"]) if a.source else {}
        job["variants"] = {"1_face": dict(base), "2_blink_half": dict(base), "3_blink": dict(base)}
        if not a.source and bl.get("method", "sections") == "sections":
            # the build carries the blink as open / half / closed face copies, not as a shape key; without copies
            # (blink disabled, no post-process AnimBP, or no blink shape found) there is no blink to show
            adapt = os.path.join(P["build"], "blender", "adapt-report.json")
            steps = read_json(adapt).get("steps", []) if os.path.exists(adapt) else []
            sec = next((s for s in steps if s.get("step") == "blink_sections"), {})
            if sec.get("meshes"):
                job["section_variants"] = {"1_face": 0, "2_blink_half": 1, "3_blink": 2}
            else:
                job["variants"] = {"1_face": dict(base)}
                print("[dadmod] this build has no blink sections; rendering the resting face only", flush=True)
        else:
            job["eye_variants"] = {"2_blink_half": w / 2, "3_blink": w}
        if a.source and base:
            job["variants"]["0_source_neutral"] = {}
    else:
        job.update(read_json(a.faces))
    jp = os.path.join(out, "face-job.json")
    write_json(jp, job)
    run([loc["blender"], "-b", "--factory-startup", "--python-exit-code", "1", "-P", os.path.join(SCRIPTS, "blender", "face_preview.py"), "--",
         src, out, jp], os.path.join(P["logs"], f"blender-faces-{cfg['name']}.log"))
    rep = read_json(os.path.join(out, "face-preview.json"))
    rep["body_previews"] = sorted(glob.glob(os.path.join(P["build"], "blender", "preview", "*.png")))
    print(json.dumps(rep, indent=1, ensure_ascii=False))
    return 0


def cmd_setup(a):
    try:
        return setup_mod.run(a, REPO, SKILL)
    except setup_mod.SetupError as e:
        die(str(e))


def cmd_new_config(a):
    try:
        return setup_mod.new_config(a, REPO, SKILL)
    except setup_mod.SetupError as e:
        die(str(e))


def cmd_check_imports(a):
    return script_imports.check(_local(a), a.name)


def cmd_inspect(a):
    return inspect_mod.run(_local(a), a)


def cmd_logs(a):
    rep = logs.analyse(_local(a), keep=a.lines)
    print(json.dumps(rep, indent=1, ensure_ascii=False) if a.json else logs.render(rep))
    return logs.status_code(rep)


def cmd_deps(a):
    return deps.run(_local(a), a)


def cmd_publish_check(a):
    findings = publish_check.check(REPO, history=a.history)
    print(publish_check.render(findings))
    return 1 if any(f[0] == "FAIL" for f in findings) or (a.strict and findings) else 0


def main(argv=None):
    # shape-key and asset names are often non-ASCII (Japanese avatars); the Windows console code page cannot print them
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="dadmod", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local", default=os.path.join(REPO, "workspace", "local.json"), help="machine-local config (gitignored)")
    sp = ap.add_subparsers(dest="cmd", required=True)
    dr = sp.add_parser("doctor", help="checklist of what a first build needs and what is still missing")
    dr.add_argument("--json", action="store_true", help="machine-readable output")
    dr.set_defaults(fn=cmd_doctor)
    b = sp.add_parser("build")
    b.add_argument("config")
    b.add_argument("--stages")
    b.add_argument("--skip-build", action="store_true", help="reuse existing game target binaries for staging")
    b.set_defaults(fn=cmd_build)
    i = sp.add_parser("install")
    i.add_argument("config")
    i.add_argument("--dry-run", action="store_true")
    i.set_defaults(fn=cmd_install)
    u = sp.add_parser("uninstall")
    u.add_argument("name")
    u.add_argument("--dry-run", action="store_true")
    u.add_argument("--force", action="store_true")
    u.add_argument("--purge-generated", action="store_true", help="also delete runtime-generated files (logs, dumps) inside directories this install created")
    u.set_defaults(fn=cmd_uninstall)
    v = sp.add_parser("verify")
    v.add_argument("name")
    v.set_defaults(fn=cmd_verify)
    sp.add_parser("status").set_defaults(fn=cmd_status)
    x = sp.add_parser("install-archive")
    x.add_argument("id")
    x.add_argument("zip")
    x.add_argument("--dest-subdir", required=True)
    x.add_argument("--strip-prefix")
    x.add_argument("--allow-replace", action="store_true")
    x.add_argument("--dry-run", action="store_true")
    x.set_defaults(fn=cmd_install_archive)
    pp = sp.add_parser("prepare", help="configure the authoring project for an avatar (plugins, cook dirs, tags) and build the editor if needed")
    pp.add_argument("config")
    pp.set_defaults(fn=cmd_prepare)
    y = sp.add_parser("install-dir")
    y.add_argument("id")
    y.add_argument("dir")
    y.add_argument("--dest-subdir", required=True)
    y.add_argument("--allow-replace", action="store_true")
    y.add_argument("--dry-run", action="store_true")
    y.set_defaults(fn=cmd_install_dir)
    q = sp.add_parser("qa", help="offline checks of the last build and the in-game test list")
    q.add_argument("config")
    q.set_defaults(fn=cmd_qa)
    pv = sp.add_parser("preview", help="render face close-ups (face, half and full blink, or your variants) in Blender")
    pv.add_argument("config")
    pv.add_argument("--faces", help="'auto' (default) or a variants JSON file (see scripts/blender/face_preview.py)")
    pv.add_argument("--source", action="store_true", help="render the source avatar (all shape keys, nothing baked) instead of the build")
    pv.set_defaults(fn=cmd_preview)
    se = sp.add_parser("setup", help="put the first-build prerequisites in place, one step at a time (no step: show the plan)")
    se.add_argument("step", nargs="?", help="local-config, template, ue4ss, csl, probe, usmap, ue-asset-cli or manifest")
    se.add_argument("--apply", action="store_true", help="do the step (without it, only say what it would do)")
    se.add_argument("--force", action="store_true", help="replace what already exists (local-config, manifest)")
    se.add_argument("--json", action="store_true")
    se.add_argument("--zip", help="ue4ss or csl: the downloaded zip, when it is not the only one in its folder")
    se.add_argument("--from", dest="src", help="template: where the downloaded PagodaTemplate.zip is now")
    se.add_argument("--game-dir")
    se.add_argument("--ue-root")
    se.add_argument("--blender")
    se.set_defaults(fn=cmd_setup)
    nc = sp.add_parser("new-config", help="write workspace/configs/NAME.json for an avatar file (local use only)")
    nc.add_argument("avatar", help="path to the .glb, .gltf, .vrm, .fbx or .blend file")
    nc.add_argument("--name", help="mod name (default: the file name without spaces and symbols)")
    nc.add_argument("--display-name")
    nc.add_argument("--author")
    nc.add_argument("--force", action="store_true")
    nc.set_defaults(fn=cmd_new_config)
    ci = sp.add_parser("check-imports", help="verify cooked script imports against the game with retoc")
    ci.add_argument("name")
    ci.set_defaults(fn=cmd_check_imports)
    ins = sp.add_parser("inspect", help="look up cooked game/mod asset data and the installed engine source")
    inspect_mod.add_arguments(ins)
    ins.set_defaults(fn=cmd_inspect)
    lg = sp.add_parser("logs", help="what the newest game run logged about our mods (mounts, errors, crash, probe)")
    lg.add_argument("--json", action="store_true")
    lg.add_argument("--lines", type=int, default=12, help="lines to show per section")
    lg.set_defaults(fn=cmd_logs)
    dp = sp.add_parser("deps", help="record what a mod depends on in the game; compare after a game update")
    deps.add_arguments(dp)
    dp.set_defaults(fn=cmd_deps)
    pc = sp.add_parser("publish-check", help="scan the repository for content that must not be published")
    pc.add_argument("--strict", action="store_true", help="fail on warnings too")
    pc.add_argument("--history", action="store_true", help="also scan every commit (messages, added lines, added file types)")
    pc.set_defaults(fn=cmd_publish_check)
    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except ValueError as e:
        die(str(e))


if __name__ == "__main__":
    sys.exit(main())
