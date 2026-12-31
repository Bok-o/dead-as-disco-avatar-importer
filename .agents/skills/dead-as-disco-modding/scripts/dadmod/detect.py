"""Find the tools dadmod needs on this machine (Windows). Read-only: nothing is written or installed."""
import glob
import json
import os
import re
import shutil
import subprocess

from .util import read_json

UE_VERSION = read_json(os.path.join(os.path.dirname(__file__), "../../assets/prerequisites.json"))["unreal"]["version"]
UE_SERIES = UE_VERSION.rsplit(".", 1)[0]


def _norm(p):
    return os.path.normpath(p).replace("\\", "/")


def steam_libraries():
    roots = []
    if os.name == "nt":
        try:
            out = subprocess.run(["reg", "query", r"HKCU\Software\Valve\Steam", "/v", "SteamPath"], capture_output=True, text=True, timeout=15).stdout
            m = re.search(r"SteamPath\s+REG_SZ\s+(.+)", out)
            if m:
                roots.append(m.group(1).strip())
        except Exception:
            pass
        roots += [p for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam") if os.path.isdir(p)]
    libs = []
    for root in roots:
        libs.append(root)
        vdf = os.path.join(root, "steamapps", "libraryfolders.vdf")
        if os.path.exists(vdf):
            txt = open(vdf, encoding="utf-8", errors="replace").read()
            libs += [m.group(1).replace("\\\\", "\\") for m in re.finditer(r'"path"\s+"([^"]+)"', txt)]
    seen, out = set(), []
    for l in libs:
        k = os.path.normcase(os.path.normpath(l))
        if k not in seen and os.path.isdir(l):
            seen.add(k)
            out.append(l)
    return out


def find_game():
    for lib in steam_libraries():
        d = os.path.join(lib, "steamapps", "common", "Dead as Disco")
        if os.path.exists(os.path.join(d, "Pagoda", "Binaries", "Win64", "PagodaSteam-Win64-Shipping.exe")):
            return _norm(d)
    return None


def find_unreal():
    """Find the required Unreal series via the Epic Games Launcher or its default location."""
    app = "UE_" + UE_SERIES
    dat = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Epic", "UnrealEngineLauncher", "LauncherInstalled.dat")
    cands = []
    try:
        for e in json.load(open(dat, encoding="utf-8")).get("InstallationList", []):
            if e.get("AppName") == app:
                cands.append(e.get("InstallLocation", ""))
    except Exception:
        pass
    cands.append(os.path.join(r"C:\Program Files\Epic Games", app))
    for c in cands:
        if c and os.path.exists(os.path.join(c, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe")):
            return _norm(c)
    return None


def find_blender():
    cands = []
    w = shutil.which("blender")
    if w:
        cands.append(w)
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")):
        cands += sorted(glob.glob(os.path.join(base, "Blender Foundation", "Blender *", "blender.exe")), reverse=True)
    for lib in steam_libraries():
        cands.append(os.path.join(lib, "steamapps", "common", "Blender", "blender.exe"))
    for c in cands:
        if os.path.exists(c):
            return _norm(c)
    return None


def game_build_info(game_dir, app_id="3404260"):
    """(steam build id, product version) of the installed game; None for what cannot be read."""
    exe = os.path.join(game_dir, "Pagoda", "Binaries", "Win64", "PagodaSteam-Win64-Shipping.exe")
    ver = None
    if os.path.exists(exe):
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Item '{exe}').VersionInfo.ProductVersion"], capture_output=True, text=True, timeout=60).stdout.strip()
            ver = out or None
        except Exception:
            pass
    bid = None
    acf = os.path.normpath(os.path.join(game_dir, "..", "..", f"appmanifest_{app_id}.acf"))
    if os.path.exists(acf):
        m = re.search(r'"buildid"\s+"(\d+)"', open(acf, encoding="utf-8", errors="replace").read())
        bid = m.group(1) if m else None
    return bid, ver


def detect():
    found = {"game_dir": find_game(), "ue_root": find_unreal(), "blender": find_blender()}
    return {k: v for k, v in found.items() if v}
