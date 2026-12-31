"""Setup checklist: what a first build needs, whether each item is in place, and who has to do what if not.

Used by `dadmod doctor`. Read-only. Each item reports a state:
  ok       in place
  missing  not found
  wrong    found, but not usable (wrong version, wrong build, damaged)
  blocked  not in place, and something it needs is not either
and, when it is not ok, who acts: "user" (a download, an install or a game launch) or "agent" (a step dadmod or the
agent can do once the owner approves it).
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

from . import detect
from .util import read_json, sha256_file, write_json

ICON = {"ok": "[x]", "missing": "[ ]", "wrong": "[!]", "blocked": "[-]"}
SLOT_MODE_ONLY = ("ue4ss", "csl")  # not needed for replace mode, so they do not fail doctor
NEEDS = {
    "ue4ss": ["game"],
    "csl": ["ue4ss"],
    "usmap": ["ue4ss"],
    "ue_asset_cli": ["dotnet"],
    "skeleton_manifest": ["game", "ue_asset_cli", "usmap"],
}


def _res(state, detail="", who="", action="", link=""):
    return {"state": state, "detail": detail, "who": who, "action": action, "link": link}


class Ctx:
    def __init__(self, loc, repo, skill):
        self.loc, self.repo, self.skill = loc, repo, skill
        self.prereq = read_json(os.path.join(skill, "assets", "prerequisites.json"))
        self.ws = loc.get("workspace") or os.path.join(repo, "workspace")
        self.game = loc.get("game_dir")
        self.win64 = os.path.join(self.game, "Pagoda", "Binaries", "Win64") if self.game else None

    def p(self, key):
        return self.prereq.get(key, {})

    def downloaded(self, pattern):
        return sorted(glob.glob(os.path.join(self.repo, pattern)))


def _run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.stdout.strip()
    except Exception:
        return ""


# ----------------------------------------------------------------------------- items
def check_game(c):
    pr = c.p("game")
    if not c.game:
        return _res("missing", "not found in any Steam library", "user",
                    "Install Dead as Disco (the full game, not the Demo) from Steam and start it once. If it is installed somewhere unusual, set game_dir in workspace/local.json.", pr.get("link", ""))
    exe = os.path.join(c.win64, "PagodaSteam-Win64-Shipping.exe")
    if not os.path.exists(exe):
        return _res("wrong", f"{c.game} has no PagodaSteam-Win64-Shipping.exe", "user", "In Steam: Dead as Disco > Properties > Installed Files > Verify integrity of game files.")
    paks = os.path.join(c.game, "Pagoda", "Content", "Paks")
    if not all(os.path.exists(os.path.join(paks, f)) for f in ("Pagoda-Windows.utoc", "global.utoc")):
        return _res("wrong", "game containers (Pagoda-Windows.utoc, global.utoc) are missing", "user", "In Steam: verify the integrity of the game files.")
    bid, ver = detect.game_build_info(c.game, pr.get("steam_app_id", "3404260"))
    detail = f"build {bid}, {ver}"
    exp = c.loc.get("expected_game_build") or {}
    diffs = [f"{k} is {got}, local.json expects {exp[k]}" for k, got in (("steam_buildid", bid), ("product_version", ver)) if exp.get(k) and exp[k] != got]
    if diffs:
        return _res("wrong", "; ".join(diffs), "agent",
                    "The game is not on the build recorded in workspace/local.json. After a game update follow the dad-game-update skill; otherwise correct expected_game_build.")
    return _res("ok", detail)


def check_ue(c):
    pr = c.p("unreal")
    ue = c.loc.get("ue_root")
    if not ue:
        return _res("missing", f"Unreal Engine {pr['version']} was not found", "user", pr.get("note", "") + " If it is installed somewhere the checklist did not look, set ue_root in workspace/local.json.", pr.get("link", ""))
    exe = os.path.join(ue, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe")
    bv = os.path.join(ue, "Engine", "Build", "Build.version")
    if not os.path.exists(exe) or not os.path.exists(bv):
        return _res("wrong", f"{ue} is not a complete engine install", "user", "Reinstall or verify the engine in the Epic Games Launcher.", pr.get("link", ""))
    v = read_json(bv)
    got = f"{v.get('MajorVersion')}.{v.get('MinorVersion')}.{v.get('PatchVersion')}"
    if got != pr.get("version"):
        return _res("wrong", f"engine is {got}, {pr.get('version')} is needed", "user", pr.get("note", ""), pr.get("link", ""))
    return _res("ok", f"Unreal Engine {got}")


def check_blender(c):
    pr = c.p("blender")
    b = c.loc.get("blender")
    if not b or not os.path.exists(b):
        return _res("missing", "Blender was not found" if not b else f"{b} does not exist", "user", "Install Blender and, if it is not in the default place, set blender in workspace/local.json.", pr.get("link", ""))
    first = (_run([b, "--version"], 60).splitlines() or ["Blender"])[0]
    return _res("ok", first)


def _dotnet_major(c):
    proj = os.path.join(c.skill, "scripts", "ue-asset-cli", "UeAssetCli.csproj")
    m = re.search(r"<TargetFramework>net(\d+)", open(proj, encoding="utf-8").read()) if os.path.exists(proj) else None
    return int(m.group(1)) if m else 10


def check_dotnet(c):
    pr = c.p("dotnet")
    need = _dotnet_major(c)
    if not shutil.which("dotnet"):
        return _res("missing", "dotnet was not found", "user", f"Install the .NET {need} SDK (the SDK, not just the runtime).", pr.get("link", ""))
    sdks = [l.split()[0] for l in _run(["dotnet", "--list-sdks"]).splitlines() if l.strip()]
    if not any(s.split(".")[0] == str(need) for s in sdks):
        return _res("wrong", f"SDKs found: {', '.join(sdks) or 'none'}; .NET {need} is needed", "user", f"Install the .NET {need} SDK alongside the others.", pr.get("link", ""))
    return _res("ok", f".NET SDK {need} ({', '.join(sdks)})")


def _vs_version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:2]) or (0,)


def check_msvc(c):
    """Unreal's build tool compiles dadmod's editor plugin (and the game target when stale), so it needs a C++ toolchain."""
    pr = c.p("msvc")
    min_vs, min_sdk = pr.get("fallback_min_vs", "17.8"), pr.get("fallback_min_sdk", "10.0.19041")
    ue = c.loc.get("ue_root")
    sdkj = os.path.join(ue, "Engine", "Config", "Windows", "Windows_SDK.json") if ue else ""
    if sdkj and os.path.exists(sdkj):
        try:
            txt = open(sdkj, encoding="utf-8", errors="replace").read()
            m1 = re.search(r'"MinimumVisualStudio2022Version"\s*:\s*"([\d.]+)"', txt)
            m2 = re.search(r'"MinVersion"\s*:\s*"([\d.]+)"', txt)
            min_vs = m1.group(1) if m1 else min_vs
            min_sdk = m2.group(1) if m2 else min_sdk
        except OSError:
            pass
    note, link = pr.get("note", ""), pr.get("link", "")
    vsw = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft Visual Studio", "Installer", "vswhere.exe")
    if not os.path.exists(vsw):
        return _res("missing", "Visual Studio is not installed", "user", note, link)

    def query(extra):
        out = _run([vsw, "-all", "-products", "*", "-format", "json", *extra], 60)
        try:
            return json.loads(out) if out else []
        except ValueError:
            return []
    with_cpp = query(["-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"])
    if not with_cpp:
        anyvs = query([])
        why = "Visual Studio is installed without the C++ tools" if anyvs else "Visual Studio 2022 with the C++ tools was not found"
        return _res("missing" if not anyvs else "wrong", why, "user", ("Open the Visual Studio Installer, choose Modify and add the C++ workload. " if anyvs else "") + note, link)
    # any product counts (Community, Professional, Build Tools): Unreal enumerates every installed instance; 2022 is 17.x, 2026 is 18.x
    best = max(with_cpp, key=lambda i: _vs_version_tuple(i["installationVersion"]))
    if _vs_version_tuple(best["installationVersion"]) < _vs_version_tuple(min_vs):
        return _res("wrong", f"Visual Studio {best['installationVersion']}, {min_vs} or newer is needed", "user", "Update Visual Studio in the Visual Studio Installer.", link)
    sdk_root = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Windows Kits", "10", "Include")
    sdks = sorted((d for d in (os.listdir(sdk_root) if os.path.isdir(sdk_root) else []) if re.match(r"10\.\d+\.\d+\.\d+$", d)), key=lambda d: tuple(int(x) for x in d.split(".")))
    if not sdks or tuple(int(x) for x in sdks[-1].split(".")) < tuple(int(x) for x in min_sdk.split(".")):
        return _res("wrong", f"Windows SDK {sdks[-1] if sdks else 'not found'}, {min_sdk} or newer is needed", "user", "In the Visual Studio Installer (Modify), add a Windows 10 or 11 SDK to the C++ workload.", link)
    return _res("ok", f"{best.get('displayName', 'Visual Studio')} {best['installationVersion']} with C++ tools, Windows SDK {sdks[-1]}")


def check_python(c):
    pr = c.p("python")
    need = tuple(int(x) for x in pr.get("min", "3.9").split("."))
    have = sys.version_info[:3]
    if have < need:
        return _res("wrong", f"Python {'.'.join(map(str, have))}, {pr.get('min')} or newer is needed", "user", "Install a newer Python 3.", pr.get("link", ""))
    return _res("ok", "Python " + ".".join(map(str, have)))


def _cached_sha(c, path):
    cache = os.path.join(c.ws, "cache", "doctor-hashes.json")
    key = f"{os.path.abspath(path)}|{os.path.getsize(path)}|{int(os.path.getmtime(path))}"
    try:
        data = read_json(cache)
    except Exception:
        data = {}
    if key not in data:
        data = {key: sha256_file(path)}
        write_json(cache, data)
    return data[key]


def project_problem(loc, series):
    path = os.path.join(loc["authoring_project"], "Pagoda.uproject")
    if not os.path.isfile(path):
        if os.path.exists(loc["authoring_project"]):
            return "Folder has no Pagoda.uproject. Choose an unused authoring_project path in local.json."
        return "Missing Pagoda.uproject. Run dadmod setup template --apply."
    association = read_json(path).get("EngineAssociation")
    if association != series:
        return (f"EngineAssociation is {association!r}, expected {series}. Set authoring_project in local.json "
                "to a new folder and run dadmod setup template --apply.")


def check_template(c):
    pr = c.p("template")
    link = pr.get("link", "")
    zp = c.loc.get("template_zip") or os.path.join(c.repo, pr.get("save_to", ""))
    ap = c.loc.get("authoring_project")
    if ap and os.path.exists(ap):
        problem = project_problem(c.loc, c.p("unreal")["version"].rsplit(".", 1)[0])
        if problem:
            return _res("wrong", problem, "user", "Choose a new authoring_project folder in local.json.")
        return _res("ok", "authoring project already extracted from it")
    how = f"Download {pr.get('file')} from the community modding tutorial's link and save it as {pr.get('save_to')}."
    if not os.path.exists(zp):
        return _res("missing", f"{pr.get('file')} is not at {os.path.relpath(zp, c.repo).replace(os.sep, '/')}", "user", how, link)
    size = os.path.getsize(zp)
    if size != pr.get("size"):
        return _res("wrong", f"size is {size}, expected {pr.get('size')}", "user", "The download is incomplete or a different file. " + how, link)
    if _cached_sha(c, zp) != pr.get("sha256"):
        return _res("wrong", "SHA-256 differs from the pinned one", "user", "A different version of the file. If it is a newer official one, tell the agent; do not use it blindly. " + how, link)
    return _res("missing", f"{pr.get('file')} verified but the project has not been extracted", "agent",
                "Run dadmod setup template --apply to create the authoring project.")


def check_ue4ss(c):
    pr = c.p("ue4ss")
    if not c.win64:
        return _res("blocked", "needs the game folder")
    ok = os.path.exists(os.path.join(c.win64, "dwmapi.dll")) and os.path.exists(os.path.join(c.win64, "ue4ss", "UE4SS.dll"))
    if ok:
        return _res("ok", "dwmapi.dll and ue4ss/ are beside the game executable")
    zips = c.downloaded(os.path.join(pr.get("save_to", ""), "*.zip"))
    if zips:
        return _res("missing", f"not installed; {os.path.basename(zips[0])} is already downloaded", "agent",
                    "Install the downloaded zip reversibly with `dadmod install-archive` (dry run first, game closed).", pr.get("link", ""))
    return _res("missing", "not installed", "user",
                f"Download the plain UE4SS_v...zip (not zDEV) from GitHub Releases and save it in {pr.get('save_to')}; the agent installs it reversibly. Tested with {pr.get('tested')}.", pr.get("link", ""))


def check_csl(c):
    pr = c.p("csl")
    if not c.win64:
        return _res("blocked", "needs the game folder")
    logic = glob.glob(os.path.join(c.game, "Pagoda", "Content", "Paks", "LogicMods", "CharacterLoader*"))
    lua = os.path.exists(os.path.join(c.win64, "ue4ss", "Mods", "CharacterModLoader", "enabled.txt"))
    if logic and lua:
        return _res("ok", "CharacterLoader pak and CharacterModLoader are installed")
    zips = c.downloaded(os.path.join(pr.get("save_to", ""), "Character Slots Loader*.zip"))
    if zips:
        return _res("missing", f"not installed; {os.path.basename(zips[0])} is already downloaded", "agent",
                    "Install the downloaded zip reversibly with `dadmod install-archive` (dry run first, game closed).", pr.get("link", ""))
    return _res("missing", "not installed", "user",
                f"Download Character Slots Loader from Nexus (free login) and save the zip in {pr.get('save_to')}; the agent installs it reversibly. Tested with version {pr.get('tested')}. Needed for slot mode only.", pr.get("link", ""))


def _usmap_candidates(c):
    found = []
    if c.win64:
        found += glob.glob(os.path.join(c.win64, "ue4ss", "Pagoda-*.usmap"))
    found += glob.glob(os.path.join(c.ws, "extracted", "usmap", "*.usmap"))
    return sorted(found, key=os.path.getmtime, reverse=True)


def check_usmap(c):
    u = c.loc.get("usmap")
    if u and os.path.exists(u):
        return _res("ok", os.path.basename(u))
    cands = _usmap_candidates(c)
    if cands:
        return _res("missing", f"found {os.path.basename(cands[0])}, but local.json does not point at it", "agent",
                    "Copy it into workspace/extracted/usmap/ and set usmap in workspace/local.json.")
    probe = c.win64 and os.path.exists(os.path.join(c.win64, "ue4ss", "Mods", "DadmodProbe", "Scripts", "main.lua"))
    if probe:
        return _res("missing", "no mapping file yet; the DadmodProbe is installed", "user",
                    "Start the game once (add -dx11 to the launch options if D3D12 fails), let it load, and close it. The probe writes Pagoda-<engine version>.usmap into the game's ue4ss folder during the session.")
    return _res("missing", "no mapping file yet; the DadmodProbe is not installed", "agent",
                "Install the DadmodProbe (assets/ue4ss-probe) into the game's ue4ss/Mods reversibly with `dadmod install-dir`; then the owner starts the game once and the probe writes the mapping file.")


def _cli_exe(c):
    return os.path.join(c.skill, "scripts", "ue-asset-cli", "bin", "Release", f"net{_dotnet_major(c)}.0", "ue-asset-cli" + (".exe" if os.name == "nt" else ""))


def check_ue_asset_cli(c):
    if os.path.exists(_cli_exe(c)):
        return _res("ok", "built")
    return _res("missing", "not built", "agent", "Build it from the repository source: `dotnet build -c Release scripts/ue-asset-cli/UeAssetCli.csproj` (`dadmod inspect` also does it on first use).")


def check_skeleton_manifest(c):
    m = c.loc.get("skeleton_manifest")
    if m and os.path.exists(m):
        try:
            d = read_json(m)
            if d.get("schema") == "dadmod.skeleton-manifest/1":
                return _res("ok", f"{d.get('bone_count')} bones")
        except Exception:
            pass
        return _res("wrong", "not a valid skeleton manifest", "agent", "Regenerate it from the game with ue-asset-cli.")
    return _res("missing", "not generated", "agent",
                "Generate it from your own game files with ue-asset-cli (scripts/dadmod/skeleton_manifest.py). It is derived from game data, so it stays in workspace/ and never goes into Git.")


ITEMS = [
    ("game", "Dead as Disco (Steam) and its build", check_game),
    ("ue", f"Unreal Engine {detect.UE_VERSION}", check_ue),
    ("msvc", "Visual Studio 2022 C++ build tools", check_msvc),
    ("blender", "Blender", check_blender),
    ("dotnet", ".NET SDK", check_dotnet),
    ("python", "Python 3", check_python),
    ("template", "Authoring project template (PagodaTemplate.zip)", check_template),
    ("ue4ss", "UE4SS in the game folder", check_ue4ss),
    ("csl", "Character Slots Loader", check_csl),
    ("usmap", "Mapping file (.usmap)", check_usmap),
    ("ue_asset_cli", "ue-asset-cli (asset inspector)", check_ue_asset_cli),
    ("skeleton_manifest", "Skeleton manifest", check_skeleton_manifest),
]
TITLES = {i: t for i, t, _ in ITEMS}


def run(loc, repo, skill):
    c = Ctx(loc, repo, skill)
    out = []
    for iid, title, fn in ITEMS:
        try:
            r = fn(c)
        except Exception as e:  # a broken check must not hide the others
            r = _res("wrong", f"the check failed: {e}", "agent", "Report this to the owner; it is a bug in dadmod.")
        out.append(dict(id=iid, title=title, **r))
    state = {i["id"]: i["state"] for i in out}
    for i in out:
        if i["state"] != "ok":
            waiting = [TITLES[n] for n in NEEDS.get(i["id"], []) if state.get(n) != "ok"]
            if waiting and i["state"] == "missing":
                i["state"] = "blocked"
                i["blocked_by"] = waiting
    return out


def required_ok(items):
    return all(i["state"] == "ok" for i in items if i["id"] not in SLOT_MODE_ONLY)


def next_item(items):
    for i in items:
        if i["state"] != "ok" and i["state"] != "blocked":
            return i
    return None


def render(items, detected_only=False):
    n_ok = sum(1 for i in items if i["state"] == "ok")
    lines = [f"Dead as Disco pipeline: setup checklist, {n_ok} of {len(items)} in place", ""]
    if detected_only:
        lines += ["workspace/local.json was not found. This shows what was detected on this machine; nothing was written.", ""]
    for i in items:
        slot = "  (slot mode only)" if i["id"] in SLOT_MODE_ONLY else ""
        lines.append(f"{ICON[i['state']]} {i['title']}{slot}")
        if i["state"] == "blocked":
            lines.append(f"      waiting for: {', '.join(i.get('blocked_by', []))}")
        if i["detail"]:
            lines.append(f"      {i['detail']}")
        if i["state"] != "ok" and i["action"]:
            who = {"user": "You", "agent": "Agent (asks you first)"}.get(i["who"], "")
            lines.append(f"      {who + ': ' if who else ''}{i['action']}")
        if i["state"] != "ok" and i["link"]:
            lines.append(f"      link: {i['link']}")
    nxt = next_item(items)
    lines.append("")
    lines.append(f"Next: {nxt['title']}" if nxt else ("Everything is in place." if required_ok(items) else "Remaining items wait on earlier ones."))
    return "\n".join(lines)
