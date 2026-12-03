"""What a built character mod depends on in the game, recorded while it works and compared after a game update (dadmod deps).

  deps show NAME                   game packages and class layouts the mod's cooked packages use
  deps record NAME [--note TEXT]   save them as the baseline; do this after the owner has verified the mod in game
  deps check NAME [--json]         compare the installed game with the baseline: exit 2 BROKEN, 1 REVIEW, 0 unchanged

A cooked mod has no code, but its packages point at game assets (MI_Charlie_Head, SKEL_Humanoid, PHYS_Charlie, ...)
and store unversioned property data whose meaning depends on the game's class layouts (the .usmap). After a game update:
  - a referenced game package that no longer resolves is BROKEN;
  - a class or struct whose layout changed is BROKEN: the mod's unversioned data was written for the old layout, so the
    authoring project must match the new layout and the mod must be rebuilt;
  - a referenced game package whose content changed is REVIEW: read the difference and decide whether the mod's
    assumption (parent material parameters, bone names, physics bodies) still holds;
  - a different engine major/minor version is BROKEN: cooking needs the matching Unreal Engine.
The comparison of game packages uses dumps cached per game build in <workspace>/cache/inspect/<buildid>/, so the old
build's dumps must still be there; the baseline lives in <workspace>/state/deps/. Both hold game data: never commit them.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone

from . import inspect as ins
from . import usmap
from .util import die, sha256_file

GAME_REF = re.compile(r"^/Game/([^.:']+)")
TYPED_REF = re.compile(r"^(?:Class|ScriptStruct|Enum|BlueprintGeneratedClass)'([^']+)'$")


def add_arguments(p):
    s = p.add_subparsers(dest="deps_cmd", required=True)
    for n in ("show", "record", "check"):
        x = s.add_parser(n)
        x.add_argument("name")
        if n == "record":
            x.add_argument("--note", default="", help="how the mod was verified, e.g. 'owner, in game, 2026-12-02'")
        if n == "check":
            x.add_argument("--json", action="store_true")
            x.add_argument("--max", type=int, default=8, help="differences shown per changed package")


def _baseline_path(loc, name):
    return os.path.join(loc["workspace"], "state", "deps", f"{name}.json")


def _mod_packages(loc, name):
    listing = os.path.join(loc["workspace"], "build", name, "container-listing.json")
    if not os.path.exists(listing):
        die(f"no container listing for {name} ({listing}); run dadmod build first")
    pk = set()
    for line in json.load(open(listing, encoding="utf-8")).get("listing", []):
        m = re.search(r"(Pagoda/Content/\S+)\.(uasset|umap)$", line)
        if m and "ExportBundleData" in line:
            pk.add(m.group(1))
    return sorted(pk)


def _strings(o):
    if isinstance(o, dict):
        for v in o.values():
            yield from _strings(v)
    elif isinstance(o, list):
        for v in o:
            yield from _strings(v)
    elif isinstance(o, str):
        yield o


def _closure(structs, roots):
    seen, stack = {}, [r for r in roots if r in structs]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        s = seen[n] = structs[n]
        if s["super"] in structs:
            stack.append(s["super"])
        for pr in s["props"]:
            stack += [t for t in re.findall(r"Struct<([^>]+)>", pr[2]) if t in structs]
    return seen


def _hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _exe_version(loc):
    exe = os.path.join(loc["game_dir"], "Pagoda", "Binaries", "Win64", "PagodaSteam-Win64-Shipping.exe")
    try:
        return subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Item '{exe}').VersionInfo.ProductVersion"],
                              capture_output=True, text=True, timeout=60).stdout.strip() or None
    except Exception:
        return None


def environment(loc, name):
    um = loc.get("usmap")
    utoc = os.path.join(loc["workspace"], "dist", name, f"{name}_P.utoc")
    return {"steam_buildid": ins.game_build(loc), "game_version": _exe_version(loc),
            "usmap": os.path.basename(um) if um else None,
            "usmap_sha256": sha256_file(um) if um and os.path.exists(um) else None,
            "dump_tool_sha256": sha256_file(ins.CLI_EXE) if os.path.exists(ins.CLI_EXE) else None,
            "mod_utoc_sha256": sha256_file(utoc) if os.path.exists(utoc) else None}


def collect(loc, name):
    own = _mod_packages(loc, name)
    refs, roots = set(), set()
    for p in own:
        out, _ = ins.dump(loc, p, mod=name)
        for e in ins._exports(out):
            if isinstance(e, dict) and e.get("Type"):
                roots.add(e["Type"])
            for s in _strings(e):
                m = GAME_REF.match(s)
                if m:
                    refs.add("Pagoda/Content/" + m.group(1))
                m = TYPED_REF.match(s)
                if m and ":" not in m.group(1) and not m.group(1).startswith("/Game/"):
                    roots.add(m.group(1).rsplit(".", 1)[-1])  # /Script/Module.Name -> Name
    refs -= set(own)
    structs = usmap.read(loc["usmap"]) if loc.get("usmap") and os.path.exists(loc["usmap"]) else {}
    layouts = _closure(structs, roots)
    game = {}
    for r in sorted(refs):
        try:
            out, _ = ins.dump(loc, r)
            game[r] = {"sha256": _hash(json.load(open(out, encoding="utf-8"))), "dump": out}
        except SystemExit:
            game[r] = {"sha256": None, "dump": None}
    return {"mod_packages": own, "game_packages": game, "layouts": layouts, "direct": sorted(t for t in roots if t in structs),
            "unmapped_types": sorted(t for t in roots if t not in structs)}


def cmd_show(loc, a):
    c = collect(loc, a.name)
    print(f"# {a.name}: {len(c['mod_packages'])} packages of its own")
    print(f"game packages it references ({len(c['game_packages'])}):")
    for p, v in c["game_packages"].items():
        print(f"  {p}" + ("" if v["sha256"] else "   (does not resolve in the installed game)"))
    print(f"classes and structs its exports use directly ({len(c['direct'])}): " + ", ".join(c["direct"]))
    print(f"layouts checked, with their parents and nested structs: {len(c['layouts'])}")
    if c["unmapped_types"]:
        print("types not in the mapping file (the mod's own Blueprint classes, or a stale mapping): " + ", ".join(c["unmapped_types"]))
    return 0


def cmd_record(loc, a):
    c = collect(loc, a.name)
    path = _baseline_path(loc, a.name)
    if os.path.exists(path):
        old = json.load(open(path, encoding="utf-8"))
        prev = os.path.join(os.path.dirname(path), "previous")
        os.makedirs(prev, exist_ok=True)
        stamp = re.sub(r"[^0-9]", "", old.get("recorded_at", ""))[:14] or "old"
        shutil.move(path, os.path.join(prev, f"{a.name}-{stamp}.json"))
    rec = {"schema": "dadmod.deps/1", "name": a.name, "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "note": a.note, "environment": environment(loc, a.name), **c}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(rec, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    missing = [p for p, v in c["game_packages"].items() if not v["sha256"]]
    print(f"recorded {path}: {len(c['game_packages'])} game packages, {len(c['layouts'])} layouts, game build {rec['environment']['steam_buildid']}")
    if missing:
        print("WARNING: these references do not resolve now, so the baseline cannot vouch for them: " + ", ".join(missing))
    return 0


def _diff(old_path, new_path, n):
    try:
        a = dict(ins._leaves(json.load(open(old_path, encoding="utf-8"))))
        b = dict(ins._leaves(json.load(open(new_path, encoding="utf-8"))))
    except (OSError, ValueError, TypeError):
        return None, []
    keys = sorted(set(a) | set(b))
    ch = [k for k in keys if a.get(k, "<missing>") != b.get(k, "<missing>")]
    return len(ch), [f"{k}: {ins._short(a.get(k, '<missing>'), 80)} -> {ins._short(b.get(k, '<missing>'), 80)}" for k in ch[:n]]


def check(loc, name, n=8):
    path = _baseline_path(loc, name)
    if not os.path.exists(path):
        die(f"no baseline for {name}: run 'dadmod deps record {name}' once the mod is verified in game")
    base = json.load(open(path, encoding="utf-8"))
    env0, env1 = base["environment"], environment(loc, name)
    items = []

    def add(level, what, detail, more=None):
        items.append({"level": level, "item": what, "detail": detail, "more": more or []})

    changed_build = env0["steam_buildid"] != env1["steam_buildid"]
    add("INFO", "game build", f"{env0['steam_buildid']} -> {env1['steam_buildid']}" if changed_build else f"unchanged ({env1['steam_buildid']})")
    v0, v1 = env0.get("game_version") or "", env1.get("game_version") or ""
    mm = lambda v: ".".join(re.findall(r"\d+", v)[:2])
    if v0 and v1 and mm(v0) != mm(v1):
        add("BROKEN", "engine version", f"{v0} -> {v1}: cooking needs the matching Unreal Engine; ue_root in local.json and the authoring project must move with it")
    elif v0 != v1:
        add("INFO", "game version", f"{v0} -> {v1}")
    if env0.get("dump_tool_sha256") != env1.get("dump_tool_sha256"):
        add("INFO", "dump tool", "ue-asset-cli was rebuilt since the baseline; package differences may come from the tool, not the game")
    stale = changed_build and env0.get("usmap_sha256") == env1.get("usmap_sha256")
    if stale:
        add("REVIEW", "mapping file", f"{env1['usmap']} is the same file as at the baseline although the game changed, so class layouts were not "
            "checked, and game dumps of game-module classes may be wrong. Have the owner start the game once with UE4SS (the "
            "DadmodProbe dumps a fresh .usmap), point 'usmap' in local.json at it, then check again.")
    else:
        structs = usmap.read(loc["usmap"]) if loc.get("usmap") and os.path.exists(loc["usmap"]) else {}
        bad = [k for k in base["layouts"] if k not in structs]
        diff = [k for k in base["layouts"] if k in structs and structs[k] != base["layouts"][k]]
        for k in bad:
            add("BROKEN", f"layout {k}", "no longer in the mapping file (renamed or removed)")
        for k in diff:
            o, c = base["layouts"][k], structs[k]
            po, pc = {p[1]: p for p in o["props"]}, {p[1]: p for p in c["props"]}
            more = [f"- {p}" for p in po if p not in pc] + [f"+ {p}" for p in pc if p not in po] + \
                   [f"~ {p}: {po[p][2]} -> {pc[p][2]}" for p in po if p in pc and po[p][2] != pc[p][2]]
            if o["super"] != c["super"]:
                more.insert(0, f"super {o['super']} -> {c['super']}")
            add("BROKEN", f"layout {k}", "changed; the mod's unversioned data was written for the old layout: update the authoring project's class, rebuild", more[:n])
        if not bad and not diff:
            add("OK", "layouts", f"{len(base['layouts'])} class/struct layouts unchanged")
    same = 0
    for p, v in base["game_packages"].items():
        try:
            out, _ = ins.dump(loc, p)
        except SystemExit:
            add("BROKEN", p, "no longer resolves in the installed game (moved, renamed or removed)")
            continue
        h = _hash(json.load(open(out, encoding="utf-8")))
        if v["sha256"] and h != v["sha256"]:
            cnt, lines = _diff(v["dump"], out, n) if v.get("dump") and os.path.exists(v["dump"]) else (None, [])
            add("REVIEW", p, f"content changed ({cnt} values differ)" if cnt is not None else
                "content changed (the baseline's dump is gone; compare by hand)", lines)
        else:
            same += 1
    add("OK", "game packages", f"{same} of {len(base['game_packages'])} unchanged")
    level = 2 if any(i["level"] == "BROKEN" for i in items) else 1 if any(i["level"] == "REVIEW" for i in items) else 0
    return {"name": name, "baseline": path, "recorded_at": base["recorded_at"], "note": base.get("note"), "items": items, "exit": level}


def render(rep):
    out = [f"# {rep['name']}: baseline {rep['recorded_at']}" + (f" ({rep['note']})" if rep.get("note") else "")]
    for i in rep["items"]:
        out.append(f"[{i['level']}] {i['item']}: {i['detail']}")
        out += ["    " + m for m in i["more"]]
    out.append({2: "BROKEN: rebuild needed", 1: "REVIEW: read the changes before deciding", 0: "nothing the mod depends on changed"}[rep["exit"]])
    return "\n".join(out)


def run(loc, a):
    if a.deps_cmd == "show":
        return cmd_show(loc, a)
    if a.deps_cmd == "record":
        return cmd_record(loc, a)
    rep = check(loc, a.name, a.max)
    print(json.dumps(rep, indent=1, ensure_ascii=False) if a.json else render(rep))
    return rep["exit"]
