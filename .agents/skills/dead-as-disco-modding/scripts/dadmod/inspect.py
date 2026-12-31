"""Look up cooked game/mod asset data and the installed engine source instead of recalling them (dadmod inspect).

  inspect find REGEX [--mod NAME] [--limit N]            package paths in the game containers (and the mod's)
  inspect json PACKAGE [--mod NAME] [--refresh]          dump a package to JSON (cached) and list its exports
  inspect get PACKAGE KEY_REGEX [--mod NAME] [--max N]   values of every property whose name matches
  inspect compare PACKAGE_A PACKAGE_B [--keys REGEX] [--mod NAME] [--max N] [--all]
                                                          property differences, export by export of the same class
  inspect names NAME ASSET [--grep REGEX]                strings stored in our cooked package (names, strings)
  inspect engine REGEX [--sub DIR] [--glob GLOB] [-C N] [--max N]
                                                          search the installed Unreal Engine source
  inspect status                                         tool, mappings, cache and engine-source availability

PACKAGE is /Game/... or Pagoda/Content/... (object paths such as /Game/A/B.B are accepted). --mod NAME also mounts
<workspace>/dist/NAME so the mod's own packages resolve. Dumps are cached in <workspace>/cache/inspect/, keyed by the
game build and, for a mounted mod, by its container checksum. They hold game data: never commit them.
"""
import json
import os
import re
import shutil
import struct
import subprocess

from .detect import UE_SERIES
from .util import die, sha256_file

ENGINE = "GAME_UE" + UE_SERIES.replace(".", "_")

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(os.path.dirname(HERE))
CLI_DIR = os.path.join(SKILL, "scripts", "ue-asset-cli")
CLI_EXE = os.path.join(CLI_DIR, "bin", "Release", "net10.0", "ue-asset-cli" + (".exe" if os.name == "nt" else ""))
# identity fields hidden by "compare" unless --all: export-level names/paths, and GUIDs anywhere
IDENT = re.compile(r"^(Name|Outer|Package|Class|Template|Super|SuperStruct|Flags)$|(Guid|LinkID)$", re.I)


def add_arguments(p):
    s = p.add_subparsers(dest="icmd", required=True)
    f = s.add_parser("find", help="list package paths matching a regex")
    f.add_argument("regex")
    f.add_argument("--mod")
    f.add_argument("--limit", type=int, default=200)
    j = s.add_parser("json", help="dump a package (cached) and list its exports")
    j.add_argument("package")
    j.add_argument("--mod")
    j.add_argument("--refresh", action="store_true")
    g = s.add_parser("get", help="print properties whose name matches a regex")
    g.add_argument("package")
    g.add_argument("key")
    g.add_argument("--mod")
    g.add_argument("--max", type=int, default=60)
    g.add_argument("--width", type=int, default=400)
    c = s.add_parser("compare", help="property differences between two packages")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--keys", help="only property paths matching this regex")
    c.add_argument("--mod")
    c.add_argument("--max", type=int, default=150)
    c.add_argument("--all", action="store_true", help="also show identity fields (Name, Outer, Class, Guid ...)")
    n = s.add_parser("names", help="strings in one of our cooked packages")
    n.add_argument("name", help="mod name (folder under ModdedCharacters), or - for any cooked package")
    n.add_argument("asset", help="asset name, e.g. PABP_MyAvatar")
    n.add_argument("--grep")
    e = s.add_parser("engine", help="search the installed Unreal Engine source")
    e.add_argument("regex")
    e.add_argument("--sub", default="Source", help="folder under Engine/ (default Source)")
    e.add_argument("--glob", action="append", help="file glob, repeatable (e.g. *.h)")
    e.add_argument("-C", dest="context", type=int, default=0)
    e.add_argument("--max", type=int, default=80)
    s.add_parser("status", help="what the lookups can reach on this machine")


def _ensure_cli():
    if os.path.exists(CLI_EXE):
        return CLI_EXE
    if not shutil.which("dotnet"):
        die("ue-asset-cli is not built and no .NET SDK was found (needs the .NET 10 SDK)")
    p = subprocess.run(["dotnet", "build", "-c", "Release", os.path.join(CLI_DIR, "UeAssetCli.csproj")], capture_output=True, text=True)
    if p.returncode != 0 or not os.path.exists(CLI_EXE):
        die("building ue-asset-cli failed:\n" + (p.stdout + p.stderr)[-2000:])
    return CLI_EXE


def game_build(loc):
    acf = os.path.normpath(os.path.join(loc["game_dir"], "..", "..", "appmanifest_3404260.acf"))
    try:
        m = re.search(r'"buildid"\s+"(\d+)"', open(acf, encoding="utf-8", errors="replace").read())
        return m.group(1) if m else "unknown"
    except OSError:
        return "unknown"


def _base(loc, mod):
    paks = os.path.join(loc["game_dir"], "Pagoda", "Content", "Paks")
    args = ["--game", paks, "--engine", ENGINE]
    if loc.get("oodle") and os.path.exists(loc["oodle"]):
        args += ["--oodle", loc["oodle"]]
    if loc.get("usmap") and os.path.exists(loc["usmap"]):
        args += ["--usmap", loc["usmap"]]
    tag = "game"
    if mod:
        d = os.path.join(loc["workspace"], "dist", mod)
        utoc = os.path.join(d, f"{mod}_P.utoc")
        if not os.path.exists(utoc):
            die(f"no built container for {mod}: {utoc} (run dadmod build)")
        args += ["--extra-dir", d]
        tag = f"mod-{mod}-{sha256_file(utoc)[:12]}"
    return args, tag


def list_container(loc, directory):
    """Every file in the containers found directly in directory (a built mod's dist folder), as virtual paths such as
    Pagoda/Content/.../X.uasset. Reads only the containers' file tables."""
    args = ["--game", directory, "--engine", ENGINE]
    if loc.get("oodle") and os.path.exists(loc["oodle"]):
        args += ["--oodle", loc["oodle"]]
    p = subprocess.run([_ensure_cli(), "list", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if p.returncode != 0:
        raise RuntimeError("ue-asset-cli list failed: " + (p.stdout + p.stderr)[-500:])
    return sorted(l.strip() for l in p.stdout.splitlines() if l.strip() and not l.startswith("[ue-asset-cli]"))


def norm_package(p):
    p = p.replace("\\", "/").strip().strip("'\"")
    # Git Bash (MSYS) rewrites a /Game/... argument into <msys root>/Game/...; take it back
    m = re.match(r"^[A-Za-z]:/.*?(/Game/.*)$", p)
    if m:
        p = m.group(1)
    if p.startswith("/Game/"):
        p = "Pagoda/Content/" + p[len("/Game/"):]
    p = p.lstrip("/")
    head, _, last = p.rpartition("/")
    last = re.sub(r"\.(uasset|uexp|ubulk|umap)$", "", last, flags=re.I).split(".")[0].split(":")[0]
    return f"{head}/{last}" if head else last


def dump(loc, package, mod=None, refresh=False):
    pkg = norm_package(package)
    args, tag = _base(loc, mod)
    out = os.path.join(loc["workspace"], "cache", "inspect", game_build(loc), tag, pkg + ".json")
    if refresh or not os.path.exists(out):
        os.makedirs(os.path.dirname(out), exist_ok=True)
        p = subprocess.run([_ensure_cli(), "json", pkg, *args, "--out", out], capture_output=True, text=True, timeout=900)
        if p.returncode != 0 or not os.path.exists(out):
            die(f"could not dump {pkg} (a mod package needs --mod NAME):\n" + (p.stdout + p.stderr)[-1500:])
    return out, pkg


def _exports(path):
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict) and data and all(isinstance(v, list) for v in data.values()):
        return [e for v in data.values() for e in v]  # {package path: [exports]}
    return data if isinstance(data, list) else [data]


def _label(e, i):
    return f"[{i}]{e.get('Type', '?')}:{e.get('Name', '?')}" if isinstance(e, dict) else f"[{i}]"


def _short(v, width):
    s = json.dumps(v, ensure_ascii=False)
    return s if len(s) <= width else s[:width] + f" ... ({len(s)} chars)"


def _leaves(o, path=""):
    if isinstance(o, dict) and o:
        for k, v in o.items():
            yield from _leaves(v, f"{path}.{k}" if path else k)
    elif isinstance(o, list) and o:
        for i, v in enumerate(o):
            yield from _leaves(v, f"{path}[{i}]")
    else:
        yield path, o


def cmd_find(loc, a):
    args, _ = _base(loc, a.mod)
    p = subprocess.run([_ensure_cli(), "list", *args, "--filter", a.regex, "--limit", str(a.limit)], capture_output=True, text=True, timeout=600)
    lines = [l for l in p.stdout.splitlines() if l.strip() and not l.startswith("[ue-asset-cli]")]
    print("\n".join(lines) if lines else "(no match)")
    return p.returncode


def cmd_json(loc, a):
    out, pkg = dump(loc, a.package, a.mod, a.refresh)
    ex = _exports(out)
    print(f"# {pkg}\n# {out}\n# {len(ex)} exports")
    for i, e in enumerate(ex):
        if isinstance(e, dict):
            props = e.get("Properties")
            print(f"{_label(e, i)}  properties={len(props) if isinstance(props, dict) else '-'}  keys={','.join(k for k in e if k not in ('Type', 'Name'))[:160]}")
    return 0


def cmd_get(loc, a):
    out, pkg = dump(loc, a.package, a.mod)
    rx = re.compile(a.key, re.I)
    hits = []

    def visit(o, path):
        if len(hits) >= a.max:
            return
        if isinstance(o, dict):
            for k, v in o.items():
                p = f"{path}.{k}"
                if rx.search(k):
                    hits.append((p, v))
                else:
                    visit(v, p)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                visit(v, f"{path}[{i}]")

    for i, e in enumerate(_exports(out)):
        visit(e, _label(e, i))
    print(f"# {pkg}\n# {out}")
    for p, v in hits:
        print(f"{p} = {_short(v, a.width)}")
    if not hits:
        print("(no property name matches; list the exports with 'inspect json' and widen the regex)")
    elif len(hits) >= a.max:
        print(f"(stopped at --max {a.max})")
    return 0


def _by_type(ex):
    seen, out = {}, {}
    for e in ex:
        if isinstance(e, dict):
            t = e.get("Type", "?")
            n = seen.get(t, 0)
            seen[t] = n + 1
            out[f"{t}#{n}"] = e
    return out


def cmd_compare(loc, a):
    pa, pb = dump(loc, a.a, a.mod), dump(loc, a.b, a.mod)
    A, B = _by_type(_exports(pa[0])), _by_type(_exports(pb[0]))
    krx = re.compile(a.keys, re.I) if a.keys else None
    lines = []
    for t in list(A) + [t for t in B if t not in A]:
        if t not in A or t not in B:
            lines.append(f"{'+' if t not in A else '-'} export {t} only in {'B' if t not in A else 'A'}")
            continue
        fa, fb = dict(_leaves(A[t])), dict(_leaves(B[t]))
        for k in sorted(set(fa) | set(fb)):
            if (krx and not krx.search(k)) or (not a.all and IDENT.search(k)):
                continue
            va, vb = fa.get(k, "<missing>"), fb.get(k, "<missing>")
            if va != vb:
                lines.append(f"{t}.{k}: {_short(va, 140)}  ->  {_short(vb, 140)}")
    print(f"# A {pa[1]}\n# B {pb[1]}\n# {len(lines)} differences" + (f" (showing {a.max})" if len(lines) > a.max else ""))
    print("\n".join(lines[:a.max]) if lines else "(no differences in the selected properties)")
    return 0


def package_strings(b, max_len=1024):
    """Length-prefixed strings as UE serialises them (int32 length, then ANSI or, for negative lengths, UTF-16 with a
    terminating NUL): the name map and FString properties of a cooked package."""
    out, seen, i, n = [], set(), 0, len(b)
    while i + 4 <= n:
        L = struct.unpack_from("<i", b, i)[0]
        s, step = None, 1
        if 2 <= L <= max_len and i + 4 + L <= n and b[i + 3 + L] == 0 and 32 <= b[i + 4] < 127:
            raw = b[i + 4:i + 3 + L]
            if all(32 <= ch < 127 for ch in raw):
                s, step = raw.decode("ascii"), 4 + L
        elif -max_len <= L <= -2 and i + 4 - 2 * L <= n and b[i + 2 - 2 * L:i + 4 - 2 * L] == b"\0\0":
            try:
                t = b[i + 4:i + 2 - 2 * L].decode("utf-16-le")
                if t and all(ch.isprintable() for ch in t):
                    s, step = t, 4 - 2 * L
            except UnicodeDecodeError:
                pass
        if s is not None:
            if s not in seen:
                seen.add(s)
                out.append(s)
            i += step
        else:
            i += 1
    return out


def cmd_names(loc, a):
    root = os.path.join(loc["authoring_project"], "Saved", "Cooked")
    want = a.asset.lower() + ".uasset"
    folder = f"/moddedcharacters/{a.name.lower()}"
    found = []
    for dp, _, fs in os.walk(root):
        for fn in fs:
            if fn.lower() == want and (a.name == "-" or folder in dp.replace("\\", "/").lower()):
                found.append(os.path.join(dp, fn))
    if not found:
        die(f"no cooked {a.asset}.uasset for {a.name} under {root} (cook it with dadmod build)")
    rx = re.compile(a.grep, re.I) if a.grep else None
    for path in found:
        strs = package_strings(open(path, "rb").read())
        sel = [s for s in strs if not rx or rx.search(s)]
        print(f"# {path}\n# {len(strs)} strings, {len(sel)} shown")
        print("\n".join(sel))
    return 0


def cmd_engine(loc, a):
    base = os.path.join(loc["ue_root"], "Engine", a.sub)
    if not os.path.isdir(base):
        die(f"not found: {base}")
    rg = shutil.which("rg")
    if rg:
        cmd = [rg, "-n", "--no-heading", "--color", "never"]
        if a.context:
            cmd += ["-C", str(a.context)]
        for g in a.glob or []:
            cmd += ["-g", g]
        cmd += ["-e", a.regex, base]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        lines = p.stdout.splitlines()
    else:
        import fnmatch
        rx = re.compile(a.regex)
        globs = a.glob or ["*.h", "*.cpp", "*.inl", "*.cs", "*.usf", "*.ush", "*.ini"]
        lines = []
        for dp, _, fs in os.walk(base):
            for fn in fs:
                if any(fnmatch.fnmatch(fn, g) for g in globs):
                    fp = os.path.join(dp, fn)
                    with open(fp, encoding="utf-8", errors="replace") as fh:
                        for no, line in enumerate(fh, 1):
                            if rx.search(line):
                                lines.append(f"{fp}:{no}:{line.rstrip()}")
    eng = os.path.join(loc["ue_root"], "Engine")

    def rel(l):
        m = re.match(r"^(.*?\.[A-Za-z0-9]+)([:-]\d+[:-].*)$", l)
        if not m:
            return l
        return "Engine/" + os.path.relpath(m.group(1), eng).replace("\\", "/") + m.group(2)

    lines = [rel(l) for l in lines]
    print("\n".join(lines[:a.max]) if lines else "(no match)")
    if len(lines) > a.max:
        print(f"... {len(lines) - a.max} more lines (narrow --sub/--glob or raise --max)")
    return 0


def cmd_status(loc, a):
    cache = os.path.join(loc["workspace"], "cache", "inspect")
    size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(cache) for f in fs) if os.path.isdir(cache) else 0
    rep = {"ue_asset_cli": CLI_EXE if os.path.exists(CLI_EXE) else "not built (built on first use; needs .NET 10 SDK)",
           "game_paks": os.path.isdir(os.path.join(loc["game_dir"], "Pagoda", "Content", "Paks")), "game_build": game_build(loc),
           "usmap": loc.get("usmap") if loc.get("usmap") and os.path.exists(loc["usmap"]) else None,
           "oodle": bool(loc.get("oodle") and os.path.exists(loc["oodle"])),
           "engine_source": os.path.isdir(os.path.join(loc["ue_root"], "Engine", "Source", "Runtime")),
           "ripgrep": bool(shutil.which("rg")), "cache": cache, "cache_mb": round(size / 1e6, 1)}
    print(json.dumps(rep, indent=1))
    return 0


def run(loc, a):
    return {"find": cmd_find, "json": cmd_json, "get": cmd_get, "compare": cmd_compare, "names": cmd_names,
            "engine": cmd_engine, "status": cmd_status}[a.icmd](loc, a)
