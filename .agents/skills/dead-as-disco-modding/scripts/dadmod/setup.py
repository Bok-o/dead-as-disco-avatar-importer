"""dadmod setup: put the pieces a first build needs in place, one step at a time.

  dadmod setup                    the plan: every step, whether it is done, ready or waiting on you (writes nothing)
  dadmod setup STEP               what the step would do (writes nothing)
  dadmod setup STEP --apply       do it

Each step writes only under workspace/ or scripts/ue-asset-cli/bin, except the three that install into the game folder
(ue4ss, csl, probe): those go through the checksummed, reversible installer and refuse to run while the game is open.
The agent asks the owner before each --apply.
"""
import datetime
import glob
import json
import os
import shutil
import subprocess
import uuid

from . import authoring, checklist, detect
from . import inspect as inspect_mod
from . import skeleton_manifest
from .config import LOCAL_DEFAULTS, load_local, load_local_or_detect
from .install import Installer, archive_files, check_install_id
from .util import read_json, sha256_file, write_json

# what the skeleton manifest is built from: the game's player skeleton and the Charlie meshes dadmod compares against
SKELETON = "Pagoda/Content/Pagoda/Characters/Common/Skeletons/SKEL_Humanoid"
_M = "Pagoda/Content/Pagoda/Characters/Player/Meshes/"
REF_MESHES = [_M + n for n in ("SK_Charlie_Body", "SK_Charlie_Cosmetics_Default", "SK_Fem_Charlie_Body")]
INFO_MESHES = [_M + "SK_Charlie"] + REF_MESHES

STEPS = ["local-config", "template", "ue4ss", "csl", "probe", "usmap", "ue-asset-cli", "manifest"]
ITEM = {"template": "template", "ue4ss": "ue4ss", "csl": "csl", "usmap": "usmap", "ue-asset-cli": "ue_asset_cli", "manifest": "skeleton_manifest"}
WAIT_ON = {"template": ["local-config"], "ue4ss": ["local-config"], "csl": ["ue4ss"], "probe": ["ue4ss"], "usmap": ["probe"], "ue-asset-cli": ["local-config"], "manifest": ["usmap", "ue-asset-cli"]}


class SetupError(Exception):
    pass


def game_running():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq PagodaSteam-Win64-Shipping.exe"], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return False
    return "PagodaSteam-Win64-Shipping.exe" in out


def _rel(path, repo):
    p = os.path.relpath(path, repo).replace(os.sep, "/")
    return path.replace(os.sep, "/") if p.startswith("..") else p


def _need_local(a, repo):
    if not os.path.exists(a.local):
        raise SetupError("workspace/local.json does not exist yet: run 'dadmod setup local-config --apply' first")
    return load_local(a.local, repo)


# ----------------------------------------------------------------------------- steps
def step_local_config(a, repo, skill, apply):
    pre = read_json(os.path.join(skill, "assets", "prerequisites.json"))
    found = detect.detect()
    for key, val in (("game_dir", a.game_dir), ("ue_root", a.ue_root), ("blender", a.blender)):
        if val:
            found[key] = val.replace("\\", "/")
    missing = [k for k in ("game_dir", "ue_root", "blender") if not found.get(k)]
    if missing:
        raise SetupError("not found on this machine: " + ", ".join(missing) + ". Ask the owner for the folder or file and pass --game-dir, --ue-root or --blender")
    checks = {"game_dir": os.path.join(found["game_dir"], "Pagoda", "Binaries", "Win64", "PagodaSteam-Win64-Shipping.exe"),
              "ue_root": os.path.join(found["ue_root"], "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe"), "blender": found["blender"]}
    bad = [f"{k}: {v} does not exist" for k, v in checks.items() if not os.path.exists(v)]
    if bad:
        raise SetupError("; ".join(bad))
    bid, ver = detect.game_build_info(found["game_dir"], pre["game"]["steam_app_id"])
    cfg = {"schema": "dadmod.local/1", "game_dir": found["game_dir"], "ue_root": found["ue_root"], "blender": found["blender"],
           "authoring_project": LOCAL_DEFAULTS["authoring_project"], "template_zip": pre["template"]["save_to"],
           "expected_game_build": {"steam_buildid": bid, "product_version": ver}}
    exists = os.path.exists(a.local)
    info = {"writes": _rel(a.local, repo), "values": cfg, "exists": exists}
    if exists and not a.force:
        return {"state": "done", "detail": "workspace/local.json already exists (use --force to replace it; the old one is kept as a .bak file)", **info}
    if apply:
        if exists:
            shutil.copy2(a.local, a.local + ".bak-" + datetime.datetime.now().strftime("%Y%m%d%H%M%S"))
        write_json(a.local, cfg)
    return {"state": "applied" if apply else "ready", "detail": "write workspace/local.json from what was found", **info}


def step_template(a, repo, skill, apply):
    loc = _need_local(a, repo)
    prerequisites = read_json(os.path.join(skill, "assets", "prerequisites.json"))
    pre = prerequisites["template"]
    series = prerequisites["unreal"]["version"].rsplit(".", 1)[0]
    ap = loc["authoring_project"]
    if os.path.exists(ap):
        problem = checklist.project_problem(loc, series)
        if problem:
            raise SetupError(f"{problem} Existing folder left untouched.")
        return {"state": "done", "detail": f"authoring project already set up for UE {series}"}

    dest = loc.get("template_zip") or os.path.join(repo, pre["save_to"])
    src = a.src or dest
    if not os.path.isfile(src):
        if a.src:
            raise SetupError(f"{src} does not exist")
        return {"state": "waiting", "detail": "download the template or pass --from PATH", "link": pre["link"], "saves_to": dest}
    size = os.path.getsize(src)
    if size != pre["size"]:
        raise SetupError(f"size is {size}, expected {pre['size']}: incomplete or a different file")
    if sha256_file(src) != pre["sha256"]:
        raise SetupError("SHA-256 differs from the pinned one: a different version of the file")
    copy_zip = os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dest))
    if apply:
        parent = os.path.dirname(ap)
        os.makedirs(parent, exist_ok=True)
        # Stage beside the destination so a failed extraction never looks like a prepared project.
        temp = os.path.join(parent, ".template-" + uuid.uuid4().hex)
        os.mkdir(temp)
        try:
            pairs = archive_files(src, "", os.path.join(temp, "template"))
            projects = [path for path, _ in pairs if os.path.basename(path) == "Pagoda.uproject"]
            if len(projects) != 1:
                raise SetupError("expected one Pagoda.uproject in the template")
            project = projects[0]
            data = read_json(project)
            data["EngineAssociation"] = series
            write_json(project, data)
            authoring.fix_stubs(os.path.dirname(project))
            if copy_zip:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)
            os.rename(os.path.dirname(project), ap)
        finally:
            shutil.rmtree(temp)
    return {"state": "applied" if apply else "ready", "detail": f"verified template, create UE {series} project",
            "writes": [_rel(ap, repo)] + ([_rel(dest, repo)] if copy_zip else [])}


def _install(loc, repo, inst_id, pairs, meta, apply, allow_replace=False):
    check_install_id(inst_id)
    inst = Installer(loc["game_dir"], os.path.join(loc["workspace"], "state"))
    plan = inst.install(inst_id, pairs, meta=meta, allow_replace=allow_replace, dry_run=True)
    counts = {}
    for x in plan["actions"]:
        counts[x.get("action", "?")] = counts.get(x.get("action", "?"), 0) + 1
    if plan["errors"]:
        raise SetupError("the install would break a rule: " + "; ".join(plan["errors"][:5]))
    res = {"files": counts, "installs_into": "game folder (reversible: dadmod uninstall " + inst_id + ")"}
    if set(counts) <= {"identical"}:
        return {"state": "done", "detail": "already installed", **res}
    if not apply:
        return {"state": "ready", "detail": f"would install {len(plan['actions'])} files", **res}
    if game_running():
        raise SetupError("the game is running and locks its files: close it first")
    done = inst.install(inst_id, pairs, meta=meta, allow_replace=allow_replace)
    ok = inst.verify(inst_id)
    return {"state": "applied" if ok.get("ok") else "error", "detail": f"installed {len(done['actions'])} files; verify ok={ok.get('ok')}", **res}


def _zip_step(a, repo, skill, apply, key, pattern, inst_id, dest_subdir, expect):
    loc = _need_local(a, repo)
    pre = read_json(os.path.join(skill, "assets", "prerequisites.json"))[key]
    z = a.zip
    if not z:
        cands = sorted(glob.glob(os.path.join(repo, pre["save_to"], pattern)))
        if not cands:
            return {"state": "waiting", "detail": "the owner downloads the zip", "link": pre["link"], "saves_to": pre["save_to"]}
        if len(cands) > 1:
            raise SetupError("several zips in " + pre["save_to"] + "; pass --zip PATH")
        z = cands[0]
    import zipfile
    with zipfile.ZipFile(z) as zf:
        names = {n.replace("\\", "/") for n in zf.namelist()}
    missing = [e for e in expect if not any(n == e or n.startswith(e) for n in names)]
    if missing:
        raise SetupError(f"{os.path.basename(z)} does not look like the expected archive (no {', '.join(missing)})")
    stage = os.path.join(loc["workspace"], "state", "staging", inst_id)
    if os.path.isdir(stage):
        shutil.rmtree(stage)
    pairs = archive_files(z, dest_subdir, stage)
    sha = sha256_file(z)
    res = _install(loc, repo, "archive-" + inst_id, pairs, {"archive": os.path.basename(z), "archive_sha256": sha}, apply)
    if sha != pre.get("tested_sha256"):
        res["note"] = f"not the build this was tested with ({pre.get('tested')}); if the game or the loader misbehaves, try that one"
    shutil.rmtree(stage, ignore_errors=True)
    return res


def step_ue4ss(a, repo, skill, apply):
    return _zip_step(a, repo, skill, apply, "ue4ss", "*.zip", "ue4ss", "Pagoda/Binaries/Win64", ["dwmapi.dll", "ue4ss/"])


def step_csl(a, repo, skill, apply):
    return _zip_step(a, repo, skill, apply, "csl", "Character Slots Loader*.zip", "csl", "", ["Pagoda/Binaries/Win64/ue4ss/Mods/CharacterModLoader/", "Pagoda/Content/Paks/LogicMods/"])


def step_probe(a, repo, skill, apply):
    loc = _need_local(a, repo)
    src = os.path.join(skill, "assets", "ue4ss-probe", "DadmodProbe")
    pairs = []
    for root, _, files in os.walk(src):
        for f in files:
            p = os.path.join(root, f)
            pairs.append((p, "Pagoda/Binaries/Win64/ue4ss/Mods/DadmodProbe/" + os.path.relpath(p, src).replace(os.sep, "/")))
    res = _install(loc, repo, "archive-probe", sorted(pairs), {"dir": "DadmodProbe"}, apply)
    if res["state"] in ("done", "applied") and not any(glob.glob(os.path.join(loc["game_dir"], "Pagoda", "Binaries", "Win64", "ue4ss", "Pagoda-*.usmap")) + glob.glob(os.path.join(loc["workspace"], "extracted", "usmap", "*.usmap"))):
        res["next"] = "the owner starts the game once (-dx11 if D3D12 fails) and closes it; the probe then writes the mapping file"
    return res


def step_usmap(a, repo, skill, apply):
    loc = _need_local(a, repo)
    cur = loc.get("usmap")
    if cur and os.path.exists(cur):
        return {"state": "done", "detail": os.path.basename(cur)}
    cands = checklist._usmap_candidates(checklist.Ctx(loc, repo, skill))
    if not cands:
        return {"state": "waiting", "detail": "no mapping file yet: the owner starts the game once with UE4SS and the probe installed, then closes it"}
    src = cands[0]
    dest = os.path.join(loc["workspace"], "extracted", "usmap", os.path.basename(src))
    if apply:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.abspath(src) != os.path.abspath(dest):
            shutil.copy2(src, dest)
        raw = read_json(a.local)
        raw["usmap"] = _rel(dest, repo)
        write_json(a.local, raw)
    return {"state": "applied" if apply else "ready", "detail": f"use {os.path.basename(src)}", "writes": _rel(dest, repo) + " and the usmap key in workspace/local.json"}


def step_ue_asset_cli(a, repo, skill, apply):
    loc = _need_local(a, repo)
    item = next(i for i in checklist.run(loc, repo, skill) if i["id"] == "ue_asset_cli")
    if item["state"] == "ok":
        return {"state": "done", "detail": "built"}
    if not apply:
        return {"state": "ready", "detail": "dotnet build -c Release scripts/ue-asset-cli/UeAssetCli.csproj (needs the .NET SDK; downloads NuGet packages)", "writes": "scripts/ue-asset-cli/bin and obj (ignored by Git)"}
    try:
        inspect_mod._ensure_cli()
    except SystemExit as e:
        raise SetupError("building ue-asset-cli failed (see the message above)") from e
    return {"state": "applied", "detail": "built"}


def _cli(loc, *args):
    p = subprocess.run([inspect_mod._ensure_cli(), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if p.returncode != 0:
        raise SetupError("ue-asset-cli failed: " + (p.stdout + p.stderr)[-600:])


def step_manifest(a, repo, skill, apply):
    loc = _need_local(a, repo)
    dest = loc["skeleton_manifest"]
    item = next(i for i in checklist.run(loc, repo, skill) if i["id"] == "skeleton_manifest")
    if item["state"] == "ok" and not a.force:
        return {"state": "done", "detail": item["detail"]}
    if not (loc.get("usmap") and os.path.exists(loc["usmap"])):
        raise SetupError("no mapping file (.usmap) yet: finish the usmap step first")
    if not os.path.exists(inspect_mod.CLI_EXE):
        raise SetupError("ue-asset-cli is not built: run the ue-asset-cli step first")
    info = {"writes": _rel(dest, repo), "detail": "read the player skeleton and four Charlie meshes from your game files with ue-asset-cli and write the manifest (game data; stays in workspace/, never in Git)"}
    if not apply:
        return {"state": "ready", **info}
    work = os.path.join(loc["workspace"], "cache", "setup-manifest")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    base, _ = inspect_mod._base(loc, None), None
    base = base[0]
    _cli(loc, "refskel", SKELETON, *REF_MESHES, *base, "--out", os.path.join(work, "refskel.json"))
    _cli(loc, "json", SKELETON, *base, "--out", os.path.join(work, "skeleton.json"))
    mesh_files = []
    for m in INFO_MESHES:
        f = os.path.join(work, m.rsplit("/", 1)[1] + ".json")
        _cli(loc, "json", m, *base, "--out", f)
        mesh_files.append(f)
    manifest = skeleton_manifest.build(read_json(os.path.join(work, "refskel.json")), read_json(os.path.join(work, "skeleton.json")), mesh_files)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)
    shutil.rmtree(work, ignore_errors=True)
    return {"state": "applied", **info, "detail": f"{manifest['bone_count']} bones, {len(manifest['meshes'])} meshes"}


def new_config(a, repo, skill):
    """Write workspace/configs/<Name>.json for an avatar file, from the example config. Local use only by default."""
    import re
    from .config import NAME_RE, SOURCE_EXT, load_avatar
    src = os.path.abspath(a.avatar)
    ext = os.path.splitext(src)[1].lower()
    if ext == ".resonitepackage":
        raise SetupError("a Resonite package needs the extra import steps first: see references/resonite-import.md")
    if not os.path.isfile(src):
        raise SetupError(f"{src} is not a file")
    if ext not in SOURCE_EXT:
        raise SetupError(f"unsupported avatar format {ext or '(none)'}; use one of {', '.join(sorted(SOURCE_EXT))}")
    stem = os.path.splitext(os.path.basename(src))[0]
    name = a.name or re.sub(r"[^A-Za-z0-9_]", "", stem)[:32]
    if not NAME_RE.match(name):
        raise SetupError(f"cannot make a mod name from {stem!r}: pass --name (a letter, then 1 to 31 letters, digits or underscores)")
    ws = os.path.join(repo, "workspace")
    try:
        ws = load_local(a.local, repo)["workspace"]
    except Exception:
        pass
    cfg_path = os.path.join(ws, "configs", name + ".json")
    if os.path.exists(cfg_path) and not a.force:
        raise SetupError(f"{_rel(cfg_path, repo)} already exists (use --force to replace it, or --name for another name)")
    cfg = read_json(os.path.join(skill, "assets", "avatar-config.example.json"))
    cfg["name"] = name
    cfg["display_name"] = a.display_name or stem
    try:
        spath = os.path.relpath(src, os.path.dirname(cfg_path)).replace(os.sep, "/")
    except ValueError:  # another drive
        spath = src.replace(os.sep, "/")
    cfg["source"] = {"path": spath, "sha256": sha256_file(src)}
    cfg["license"] = {"author": a.author or "UNKNOWN", "license": "NOT CHECKED", "redistribution_allowed": False,
                      "notes": "Local use only: the avatar's license has not been checked, so the built mod must not be shared."}
    write_json(cfg_path, cfg)
    try:
        load_avatar(cfg_path)
    except ValueError as e:
        os.remove(cfg_path)
        raise SetupError(str(e))
    print(f"wrote {_rel(cfg_path, repo)} (name {name}, local use only)")
    print(f"next: python -m dadmod prepare {_rel(cfg_path, repo)}, then build, then qa")
    return 0


FUNCS = {"local-config": step_local_config, "template": step_template, "ue4ss": step_ue4ss, "csl": step_csl, "probe": step_probe,
         "usmap": step_usmap, "ue-asset-cli": step_ue_asset_cli, "manifest": step_manifest}


# ----------------------------------------------------------------------------- plan
def plan(a, repo, skill):
    loc, source = load_local_or_detect(a.local, repo)
    items = {i["id"]: i for i in checklist.run(loc, repo, skill)}
    out = []
    local_done = os.path.exists(a.local)
    probe_done = os.path.exists(os.path.join(loc.get("game_dir") or "", "Pagoda", "Binaries", "Win64", "ue4ss", "Mods", "DadmodProbe", "Scripts", "main.lua"))
    done = {"local-config": local_done, "probe": probe_done}
    for s in STEPS:
        d = done.get(s)
        if d is None:
            d = items[ITEM[s]]["state"] == "ok"
        done[s] = d
    for s in STEPS:
        entry = {"step": s}
        if done[s]:
            entry["state"] = "done"
        else:
            pending = [w for w in WAIT_ON.get(s, []) if not done[w]]
            it = items.get(ITEM.get(s, ""), {})
            if pending:
                entry["state"], entry["after"] = "blocked", pending
            elif it.get("who") == "user":
                entry["state"], entry["detail"] = "waiting on you", it.get("action", "")
                if it.get("link"):
                    entry["link"] = it["link"]
            else:
                entry["state"] = "ready"
        out.append(entry)
    return out


def render_plan(entries):
    lines = ["dadmod setup: plan (nothing is written until a step is run with --apply)", ""]
    for i, e in enumerate(entries, 1):
        extra = f"  after: {', '.join(e['after'])}" if e.get("after") else ""
        lines.append(f"{i}. {e['step']:<13} [{e['state']}]{extra}")
        if e.get("detail"):
            lines.append(f"     {e['detail']}")
        if e.get("link"):
            lines.append(f"     link: {e['link']}")
    nxt = next((e for e in entries if e["state"] in ("ready", "waiting on you")), None)
    lines += ["", f"Next: {nxt['step']} ({nxt['state']})" if nxt else "Every step is done."]
    return "\n".join(lines)


def run(a, repo, skill):
    if not a.step:
        entries = plan(a, repo, skill)
        print(json.dumps(entries, indent=1) if a.json else render_plan(entries))
        return 0
    if a.step not in FUNCS:
        raise SetupError(f"unknown step {a.step!r}; steps: {', '.join(STEPS)}")
    res = FUNCS[a.step](a, repo, skill, a.apply)
    res = {"step": a.step, **res}
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(f"[{a.step}] {res['state']}: {res.get('detail', '')}")
        for k in ("writes", "installs_into", "files", "link", "saves_to", "next", "note"):
            if res.get(k):
                print(f"  {k}: {res[k]}")
        if res["state"] == "ready":
            print("  (dry run: nothing was written; add --apply to do it)")
    return 1 if res["state"] == "error" else 0
