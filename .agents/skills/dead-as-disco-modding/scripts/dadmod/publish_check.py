"""Scan the repository for content that must not be published (dadmod publish-check).

Checks every tracked file and every untracked file that .gitignore does not exclude: game or avatar binaries, large
files, personal paths, Steam account ids, e-mail addresses, credentials and the names of this machine's avatars (from
workspace/configs/*.json and workspace/source/). FAIL findings block a commit; WARN findings need a look (an example
path in a doc is fine, this machine's layout is not). With history=True it also scans every commit: commit messages,
added lines and the file types of added files.
"""
import json
import os
import re
import subprocess

FORBIDDEN_EXT = {".uasset", ".uexp", ".ubulk", ".umap", ".pak", ".utoc", ".ucas", ".usmap", ".psk", ".psa", ".uemodel",
                 ".fbx", ".blend", ".blend1", ".vrm", ".glb", ".gltf", ".resonitepackage", ".meshx", ".zip", ".7z", ".rar",
                 ".dll", ".exe", ".pdb"}
MAX_BYTES = 2 * 1024 * 1024
SKIP_TEXT_EXT = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".bmp", ".gif", ".ttf", ".otf"}
RULES = [
    ("FAIL", "home directory", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+(?!Public\b|<|\{|%|\$|USER|username|you\b)[^\\/\s\"'\x60<>|]+", re.I)),
    ("FAIL", "Steam account id", re.compile(r"userdata[\\/]+\d{5,}|\b7656119\d{10}\b")),
    ("FAIL", "credential", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bghp_[A-Za-z0-9]{30,}|\bgithub_pat_\w{30,}|\bsk-[A-Za-z0-9_-]{24,}|\bAKIA[0-9A-Z]{16}\b|\bxox[bpa]-[A-Za-z0-9-]{10,}")),
    ("WARN", "absolute drive path", re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?!Program Files|Windows[\\/]|path[\\/]|<)[^\s\"'\x60<>|)]*")),
    ("WARN", "e-mail address", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")),
]
EMAIL_OK = re.compile(r"noreply@|@example\.(com|org|net)\b|@users\.noreply\.github\.com", re.I)
GENERIC_USERS = {"user", "admin", "public", "default", "runner", "root"}
# example and game names that docs use on purpose; an avatar called one of these is not flagged
GENERIC_AVATAR_NAMES = {"myavatar", "my avatar", "avatar", "example", "test", "charlie", "player", "body", "default"}


def local_avatar_names(repo):
    """Names of the avatars set up on this machine: config name, display name, config and source file names, and the
    snapshot folders in workspace/source/. They identify private avatars and must not be published."""
    ws = os.path.join(repo, "workspace")
    found = set()
    cdir = os.path.join(ws, "configs")
    for fn in sorted(os.listdir(cdir)) if os.path.isdir(cdir) else []:
        if not fn.lower().endswith(".json"):
            continue
        found.add(os.path.splitext(fn)[0])
        try:
            with open(os.path.join(cdir, fn), encoding="utf-8") as f:
                cfg = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(cfg, dict):
            continue
        found.update(v for v in (cfg.get("name"), cfg.get("display_name")) if isinstance(v, str))
        src = (cfg.get("source") or {}).get("path") if isinstance(cfg.get("source"), dict) else None
        if isinstance(src, str):
            found.add(os.path.splitext(os.path.basename(src.replace("\\", "/")))[0])
    sdir = os.path.join(ws, "source")
    if os.path.isdir(sdir):
        found.update(d for d in os.listdir(sdir) if os.path.isdir(os.path.join(sdir, d)))
    names = set()
    for n in found:
        n = n.strip()
        short = len(n) < (3 if n.isascii() else 2)
        if n and not short and n.lower() not in GENERIC_AVATAR_NAMES:
            names.add(n)
    return sorted(names)


def avatar_name_rx(names):
    """One pattern for all names. Words of a name may be joined by space, '_', '-' or nothing ("My Avatar" also
    matches "MyAvatar" and "My_Avatar"); a match must not continue a longer word, but "PABP_<Name>" and "<Name>FT" still match."""
    alts = []
    for n in sorted(names, key=len, reverse=True):
        words = re.findall(r"\w+", n) or [n]
        alts.append(r"[\s_-]*".join(re.escape(w) for w in words))
    if not alts:
        return None
    return re.compile(r"(?<![A-Za-z0-9])(?i:" + "|".join(alts) + r")(?![a-z])")


def scan_line(line, user_rx, name_rx):
    hits = []
    for level, rule, rx in RULES:
        for m in rx.finditer(line):
            if rule == "e-mail address" and EMAIL_OK.search(m.group(0)):
                continue
            hits.append((level, rule, m.group(0)[:120]))
    if user_rx and user_rx.search(line):
        hits.append(("FAIL", "this machine's user name", line.strip()[:120]))
    if name_rx:
        for m in name_rx.finditer(line):
            hits.append(("FAIL", "name of a local avatar", m.group(0)[:120] + "  in: " + line.strip()[:100]))
    return hits


def _user_rx():
    user = os.environ.get("USERNAME") or os.environ.get("USER") or ""
    if len(user) >= 3 and user.lower() not in GENERIC_USERS:
        return re.compile(r"(?<![A-Za-z0-9])" + re.escape(user) + r"(?![A-Za-z0-9])", re.I)
    return None


def repo_files(repo):
    p = subprocess.run(["git", "-C", repo, "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("git ls-files failed: " + p.stderr.decode(errors="replace"))
    return sorted({f for f in p.stdout.decode("utf-8", errors="replace").split("\0") if f})


def check(repo, history=False):
    findings = []
    user_rx = _user_rx()
    name_rx = avatar_name_rx(local_avatar_names(repo))
    for must in ("workspace/local.json", "workspace/build/x", "tools/x", ".claude/settings.local.json"):
        r = subprocess.run(["git", "-C", repo, "check-ignore", "-q", must])
        if r.returncode != 0:
            findings.append(("FAIL", ".gitignore", 0, "not ignored", must))
    for rel in repo_files(repo):
        path = os.path.join(repo, rel)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(rel)[1].lower()
        size = os.path.getsize(path)
        if ext in FORBIDDEN_EXT:
            findings.append(("FAIL", rel, 0, "game/avatar/binary file type", ext))
            continue
        if size > MAX_BYTES:
            findings.append(("WARN", rel, 0, "large file", f"{size / 1e6:.1f} MB"))
        if ext in SKIP_TEXT_EXT or size > 8 * MAX_BYTES:
            continue
        try:
            text = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, OSError):
            continue
        for no, line in enumerate(text.splitlines(), 1):
            for level, rule, snip in scan_line(line, user_rx, name_rx):
                findings.append((level, rel, no, rule, snip))
    if history:
        findings += check_history(repo, user_rx, name_rx)
    return findings


def check_history(repo, user_rx, name_rx):
    """Every commit reachable from any ref: its message, the lines it adds and the types of the files it adds. Every
    line of every revision was added by some commit, so this covers all content without checking out each revision.
    Findings are reported once, at the oldest commit that has them, as "history <commit>:<path>"."""
    p = subprocess.run(["git", "-C", repo, "log", "--all", "--reverse", "-m", "-p", "--no-color", "--no-ext-diff",
                        "--no-renames", "--format=%x01%h%n%B%x02"], capture_output=True)
    if p.returncode != 0:
        raise RuntimeError("git log failed: " + p.stderr.decode(errors="replace"))
    findings, seen = [], set()

    def add(level, where, rule, snip):
        key = (rule, snip)
        if key not in seen:
            seen.add(key)
            findings.append((level, "history " + where, 0, rule, snip))

    commit, path, in_msg = "?", "", False
    for raw in p.stdout.decode("utf-8", errors="replace").split("\n"):
        if raw.startswith("\x01"):
            commit, path, in_msg = raw[1:].strip(), "", True
            continue
        if in_msg:
            in_msg = "\x02" not in raw
            for level, rule, snip in scan_line(raw.replace("\x02", ""), user_rx, name_rx):
                add(level, commit + ":(message)", rule, snip)
            continue
        if raw.startswith("diff --git "):
            path = raw.split(" b/", 1)[-1]
            ext = os.path.splitext(path)[1].lower()
            if ext in FORBIDDEN_EXT:
                add("FAIL", commit + ":" + path, "game/avatar/binary file type", ext)
            for level, rule, snip in scan_line(path, None, name_rx):
                add(level, commit + ":" + path, rule + " (file path)", snip)
        elif raw.startswith("+") and not raw.startswith("+++"):
            for level, rule, snip in scan_line(raw[1:], user_rx, name_rx):
                add(level, commit + ":" + path, rule, snip)
    return findings


def render(findings):
    order = {"FAIL": 0, "WARN": 1}
    out = []
    for level, rel, no, rule, snip in sorted(findings, key=lambda f: (order[f[0]], f[1], f[2])):
        out.append(f"[{level}] {rel}{':' + str(no) if no else ''}  {rule}: {snip}")
    fails = sum(1 for f in findings if f[0] == "FAIL")
    out.append(f"{fails} FAIL, {len(findings) - fails} WARN")
    return "\n".join(out)
