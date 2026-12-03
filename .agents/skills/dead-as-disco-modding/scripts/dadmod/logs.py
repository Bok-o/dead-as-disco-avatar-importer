"""Read the game's own logs after a test run (dadmod logs).

  logs [--json] [--lines N]

Answers, from the newest game run: did the run start after the last install, which ~mods containers mounted, what the
game and UE4SS logged about our installed mods, whether the run crashed, which errors are new since the run before,
and what the DadmodProbe saw on the player. Read-only. The game writes Pagoda.log to %LOCALAPPDATA%/Pagoda/Saved/Logs
(override with "game_log_dir" in local.json) and keeps earlier runs as Pagoda-backup-<time>.log.
"""
import glob
import json
import os
import re
from datetime import datetime, timezone

STAMP = re.compile(r"^\[(\d{4})\.(\d\d)\.(\d\d)-(\d\d)\.(\d\d)\.(\d\d):\d+\]\[\s*\d+\]")
LEVEL = re.compile(r"^(?:\[[^\]]*\]\[\s*\d+\])?(\w+): (Error|Warning|Fatal):")
CRASH = re.compile(r"Fatal error|Unhandled Exception|=== Critical error: ===|Assertion failed|LogWindows: Error: begin: stack", re.I)
# slot mods sit in ~mods/<name>/, replace mods directly in ~mods/ as <name>_P.utoc
MOUNT = re.compile(r'Mounted IoStore container ".*?[/\\]~mods[/\\](?:([^/\\"]+)[/\\])?([^/\\"]+)\.utoc"', re.I)


def log_dir(loc):
    if loc.get("game_log_dir"):
        return loc["game_log_dir"]
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "Pagoda", "Saved", "Logs")


def _read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def _start(lines):
    for l in lines[:4000]:
        m = STAMP.match(l)
        if m:  # the game stamps lines in UTC
            return datetime(*map(int, m.groups()), tzinfo=timezone.utc)
    return None


def _sig(line):
    line = STAMP.sub("", line)
    line = re.sub(r"0x[0-9A-Fa-f]+|\b[0-9A-Fa-f]{16,}\b", "#", line)
    return re.sub(r"\d+", "#", line).strip()


def _installed_mods(loc):
    d = os.path.join(loc["workspace"], "state", "installs")
    mods = {}
    for p in glob.glob(os.path.join(d, "mod-*.json")):
        try:
            m = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = (m.get("meta") or {}).get("package") or m.get("id", "")[4:]
        mods[name] = m.get("installed_at")
    return mods


def game_updated_at(loc):
    """When Steam last wrote the game's files (appmanifest LastUpdated), UTC."""
    acf = os.path.normpath(os.path.join(loc["game_dir"], "..", "..", "appmanifest_3404260.acf"))
    try:
        m = re.search(r'"LastUpdated"\s+"(\d+)"', open(acf, encoding="utf-8", errors="replace").read())
        return datetime.fromtimestamp(int(m.group(1)), tz=timezone.utc) if m else None
    except OSError:
        return None


def analyse(loc, keep=12):
    d = log_dir(loc)
    cur = os.path.join(d, "Pagoda.log")
    if not os.path.exists(cur):
        return {"error": f"no game log at {cur}; has the game run on this machine?"}
    backups = sorted(glob.glob(os.path.join(d, "Pagoda-backup-*.log")))
    lines = _read(cur)
    prev = _read(backups[-1]) if backups else []
    mods = _installed_mods(loc)
    started = _start(lines)
    ended = any("LogExit: Exiting" in l for l in lines[-400:])
    rep = {"log": cur, "previous_log": backups[-1] if backups else None, "started_utc": started.isoformat() if started else None,
           "lines": len(lines), "exited_cleanly": ended, "still_running_or_crashed": not ended,
           "game_updated_utc": (lambda u: u.isoformat() if u else None)(game_updated_at(loc)),
           "engine_version": next((l.split(": ", 2)[2] for l in lines[:2000] if l.startswith("LogInit: Engine Version:")), None)}
    upd = game_updated_at(loc)
    rep["run_predates_game_update"] = bool(started and upd and started < upd)
    mounted = sorted({m.group(1) or re.sub(r"_P$", "", m.group(2)) for l in lines for m in [MOUNT.search(l)] if m})
    rep["mounted_mods"] = mounted
    rep["crash_lines"] = [l for l in lines if CRASH.search(l)][:keep]

    names = sorted(mods, key=len, reverse=True)
    mod_re = re.compile("|".join(re.escape(n) for n in names) + r"|~mods|ModdedCharacters") if names else re.compile(r"~mods|ModdedCharacters")
    rep["installed"] = {}
    for n, at in sorted(mods.items()):
        when = datetime.fromisoformat(at) if at else None
        rep["installed"][n] = {"installed_at": at, "mounted": n in mounted,
                               "run_predates_install": bool(started and when and started < when)}
    issues = [l for l in lines if LEVEL.match(l) and mod_re.search(l)]
    rep["mod_issues"] = issues[:keep]
    rep["mod_issue_count"] = len(issues)

    old = {_sig(l) for l in prev if LEVEL.match(l)}
    errs = [l for l in lines if LEVEL.match(l)]
    seen, new = set(), []
    for l in errs:
        s = _sig(l)
        if s not in old and s not in seen:
            seen.add(s)
            new.append(l)
    rep["errors_warnings"] = len(errs)
    rep["new_since_previous_run"] = new[:keep]
    rep["new_count"] = len(new)

    u4 = os.path.join(loc["game_dir"], "Pagoda", "Binaries", "Win64", "ue4ss", "UE4SS.log")
    if os.path.exists(u4):
        ul = _read(u4)
        rep["ue4ss"] = {"log": u4,
                        "mods_started": [m.group(1) for l in ul for m in [re.search(r"(?:Starting Lua mod|Mod) '([^']+)'(?: has enabled.txt, starting mod)?", l)] if m and ("Starting" in l or "starting" in l)],
                        "probe": [re.sub(r"^\[[^\]]*\]\s*", "", l) for l in ul if "[DadmodProbe]" in l][-keep:],
                        "mod_errors": [l for l in ul if re.search(r"\berror\b|failed", l, re.I) and "[Lua]" in l][:keep]}
    else:
        rep["ue4ss"] = None
    return rep


def render(rep):
    if "error" in rep:
        return rep["error"]
    out = [f"# {rep['log']}", f"run started {rep['started_utc']} UTC, {rep['lines']} lines, "
           + ("exited cleanly" if rep["exited_cleanly"] else "no clean exit: still running, killed or crashed"),
           f"engine {rep['engine_version']}"]
    if rep["run_predates_game_update"]:
        out.append(f"this run started before Steam last updated the game ({rep['game_updated_utc']}): it says nothing about the installed game build")
    for n, s in rep["installed"].items():
        flag = "mounted" if s["mounted"] else "NOT MOUNTED"
        if s["run_predates_install"]:
            flag += "; this run started before the install, so it says nothing about the installed build"
        out.append(f"mod {n}: {flag}")
    others = [m for m in rep["mounted_mods"] if m not in rep["installed"]]
    if others:
        out.append("other ~mods containers mounted: " + ", ".join(others))
    if rep["crash_lines"]:
        out.append("CRASH lines:")
        out += ["  " + l for l in rep["crash_lines"]]
    out.append(f"warnings/errors that mention our mods: {rep['mod_issue_count']}")
    out += ["  " + l for l in rep["mod_issues"]]
    out.append(f"warnings/errors: {rep['errors_warnings']} in total, {rep['new_count']} not seen in the previous run")
    out += ["  " + l for l in rep["new_since_previous_run"]]
    u = rep.get("ue4ss")
    if u:
        out.append("UE4SS mods started: " + ", ".join(u["mods_started"]))
        if u["mod_errors"]:
            out.append("UE4SS Lua errors:")
            out += ["  " + l for l in u["mod_errors"]]
        if u["probe"]:
            out.append("DadmodProbe (last lines):")
            out += ["  " + l for l in u["probe"]]
    else:
        out.append("no UE4SS log (UE4SS not installed, or the game has not run with it)")
    return "\n".join(out)


def status_code(rep):
    if "error" in rep:
        return 2
    if rep["crash_lines"] or rep["mod_issue_count"] or any(not s["mounted"] for s in rep["installed"].values()):
        return 1
    return 0
