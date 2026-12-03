"""Reversible, checksummed installs into the game directory.

Every install writes a manifest (workspace/state/installs/<id>.json) listing each file it created (sha256),
every pre-existing file it replaced (backed up first, only when allow_replace=True) and directories it created.
Uninstall removes only files whose current hash still matches the manifest, restores backups, and removes
created directories that are empty. Original game containers are never written.
"""
import datetime
import fnmatch
import os
import re
import shutil
import zipfile

from .util import read_json, sha256_file, write_json

# never write these (relative to game dir, case-insensitive glob)
PROTECTED = [
    "Pagoda/Content/Paks/*.pak", "Pagoda/Content/Paks/*.utoc", "Pagoda/Content/Paks/*.ucas", "Pagoda/Content/Paks/*.sig",
    "Pagoda/Binaries/Win64/PagodaSteam-Win64-Shipping.exe", "Engine/*",
]


INSTALL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _norm_rel(rel):
    rel = rel.replace("\\", "/").lstrip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    # ':' would make os.path.join drop the root on Windows (C:/x, C:x) or name an NTFS stream (file:stream)
    if not parts or any(p == ".." or ":" in p for p in parts):
        raise ValueError(f"path escapes game dir: {rel}")
    return "/".join(parts)


def _inside(root, rel):
    """Absolute path of rel under root; raises if it resolves anywhere else."""
    root = os.path.abspath(root)
    p = os.path.abspath(os.path.join(root, rel))
    if os.path.commonpath([root, p]) != root or p == root:
        raise ValueError(f"path escapes {root}: {rel}")
    return p


def check_install_id(inst_id):
    if not INSTALL_ID.match(inst_id or "") or ".." in inst_id:
        raise ValueError(f"invalid install id {inst_id!r}: letters, digits, '.', '_' and '-' only")
    return inst_id


def _protected(rel):
    """Segment-aware match: '*' never crosses '/' (so ~mods/ and LogicMods/ subfolders stay writable)."""
    r = rel.lower().split("/")
    for g in PROTECTED:
        gs = g.lower().split("/")
        if gs[-1] == "*" and len(r) >= len(gs) and all(fnmatch.fnmatch(a, b) for a, b in zip(r, gs[:-1])):
            return True
        if len(r) == len(gs) and all(fnmatch.fnmatch(a, b) for a, b in zip(r, gs)):
            return True
    return False


class Installer:
    def __init__(self, game_dir, state_dir):
        self.game = os.path.abspath(game_dir)
        self.state = os.path.abspath(state_dir)
        os.makedirs(os.path.join(self.state, "installs"), exist_ok=True)

    def manifest_path(self, inst_id):
        return os.path.join(self.state, "installs", f"{check_install_id(inst_id)}.json")

    def load(self, inst_id):
        p = self.manifest_path(inst_id)
        return read_json(p) if os.path.exists(p) else None

    def owned_files(self, exclude_id=None):
        own = {}
        d = os.path.join(self.state, "installs")
        for fn in os.listdir(d):
            if fn.endswith(".json") and fn[:-5] != exclude_id:
                m = read_json(os.path.join(d, fn))
                for f in m.get("files", []):
                    own[f["dest"].lower()] = fn[:-5]
        return own

    def plan(self, inst_id, files, allow_replace=False):
        """files: list of (src_abs, dest_rel). Returns plan dict; raises on policy violations."""
        prev = self.load(inst_id)
        prev_files = {f["dest"].lower(): f for f in (prev or {}).get("files", [])}
        # an interrupted install leaves both the installed and the pending entry for a path; either checksum is ours
        prev_shas = {}
        for f in (prev or {}).get("files", []):
            prev_shas.setdefault(f["dest"].lower(), set()).add(f["sha256"])
        owned = self.owned_files(exclude_id=inst_id)
        actions, errors = [], []
        for src, rel in files:
            rel = _norm_rel(rel)
            dst = _inside(self.game, rel)
            h = sha256_file(src)
            a = {"dest": rel, "src": src, "sha256": h, "size": os.path.getsize(src)}
            if _protected(rel):
                errors.append(f"protected path: {rel}")
            elif rel.lower() in owned:
                errors.append(f"{rel} is owned by install '{owned[rel.lower()]}'")
            elif not os.path.exists(dst):
                a["action"] = "create"
            elif sha256_file(dst) == h:
                a["action"] = "identical"
            elif rel.lower() in prev_shas and sha256_file(dst) in prev_shas[rel.lower()]:
                a["action"] = "update"
            elif allow_replace:
                a["action"] = "replace-with-backup"
            else:
                errors.append(f"{rel} exists and is not owned by this install (use allow_replace to back it up)")
            actions.append(a)
        stale = [f for k, f in prev_files.items() if k not in {_norm_rel(r).lower() for _, r in files}]
        return {"id": inst_id, "game_dir": self.game, "actions": actions, "remove_stale": [f["dest"] for f in stale], "errors": errors,
                "prev_shas": {k: sorted(v) for k, v in prev_shas.items()}}

    def install(self, inst_id, files, meta=None, allow_replace=False, dry_run=False):
        plan = self.plan(inst_id, files, allow_replace)
        prev_shas = plan.pop("prev_shas")
        if plan["errors"] or dry_run:
            plan["dry_run"] = dry_run
            return plan
        prev = self.load(inst_id) or {}
        man = {"schema": "dadmod.install/1", "id": inst_id, "game_dir": self.game, "meta": meta or {},
               "installed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
               "files": [], "backups": list(prev.get("backups", [])), "created_dirs": list(prev.get("created_dirs", [])), "state": "pending"}
        pending_files = prev.get("files", []) + [{"dest": a["dest"], "sha256": a["sha256"], "pending": True} for a in plan["actions"]]

        def save_pending():
            # written before every change to the game folder, so an interrupted install still knows its backups and dirs
            write_json(self.manifest_path(inst_id), {**man, "files": pending_files})

        save_pending()
        plan["stale_removed"], plan["stale_kept_modified"], plan["displaced"] = [], [], []
        for rel in plan["remove_stale"]:
            p = _inside(self.game, rel)
            if os.path.exists(p) and sha256_file(p) not in prev_shas.get(rel.lower(), []):
                # changed since we wrote it: leave it, keep tracking it so uninstall does not restore over it either
                plan["stale_kept_modified"].append(rel)
                man["files"].append(next(f for f in prev.get("files", []) if f["dest"].lower() == rel.lower()))
                continue
            if os.path.exists(p):
                os.remove(p)
            for b in [b for b in man["backups"] if b["dest"].lower() == rel.lower()]:
                shutil.copy2(b["backup"], p)
                man["backups"].remove(b)
            plan["stale_removed"].append(rel)
            save_pending()
        bdir = os.path.join(self.state, "backups", inst_id)
        for a in plan["actions"]:
            dst = _inside(self.game, a["dest"])
            d = os.path.dirname(dst)
            created = []
            while not os.path.exists(d):
                created.append(d)
                d = os.path.dirname(d)
            for c in reversed(created):
                rel = os.path.relpath(c, self.game).replace("\\", "/")
                if rel not in man["created_dirs"]:
                    man["created_dirs"].append(rel)
                save_pending()
                os.makedirs(c, exist_ok=True)
            if a["action"] == "replace-with-backup":
                cur = sha256_file(dst)
                old = next((b for b in man["backups"] if b["dest"].lower() == a["dest"].lower()), None)
                if old is None:
                    bp = _inside(bdir, a["dest"])
                    os.makedirs(os.path.dirname(bp), exist_ok=True)
                    shutil.copy2(dst, bp)
                    man["backups"].append({"dest": a["dest"], "backup": bp, "sha256": sha256_file(bp)})
                    save_pending()
                elif cur != old["sha256"]:
                    # the original is already backed up (an earlier install replaced it, and the file was changed since):
                    # keep that backup, which uninstall restores, and set the changed file aside instead of overwriting it
                    keep = f"{old['backup']}.displaced-{datetime.datetime.now():%Y%m%d%H%M%S}"
                    shutil.copy2(dst, keep)
                    plan["displaced"].append({"dest": a["dest"], "saved_as": keep})
            if a["action"] != "identical":
                shutil.copy2(a["src"], dst)
            if sha256_file(dst) != a["sha256"]:
                raise RuntimeError(f"checksum mismatch after copy: {a['dest']}")
            man["files"].append({"dest": a["dest"], "sha256": a["sha256"], "size": a["size"], "action": a["action"]})
        man["state"] = "installed"
        write_json(self.manifest_path(inst_id), man)
        plan["manifest"] = self.manifest_path(inst_id)
        return plan

    def uninstall(self, inst_id, dry_run=False, force=False, purge_generated=False):
        man = self.load(inst_id)
        if not man:
            return {"id": inst_id, "error": "not installed (no manifest)"}
        res = {"id": inst_id, "removed": [], "kept_modified": [], "missing": [], "restored": [], "not_restored": [], "removed_dirs": [],
               "dry_run": dry_run}
        for f in man["files"]:
            p = _inside(self.game, f["dest"])
            if not os.path.exists(p):
                res["missing"].append(f["dest"])
            elif force or sha256_file(p) == f["sha256"]:
                res["removed"].append(f["dest"])
                if not dry_run:
                    os.remove(p)
            else:
                res["kept_modified"].append(f["dest"])
        kept = {k.lower() for k in res["kept_modified"]}
        for b in man.get("backups", []):
            if b["dest"].lower() in kept:
                # the file was changed after we installed it: restoring the backup would overwrite that change
                res["not_restored"].append(b["dest"])
                continue
            res["restored"].append(b["dest"])
            if not dry_run:
                p = _inside(self.game, b["dest"])
                os.makedirs(os.path.dirname(p), exist_ok=True)
                shutil.copy2(b["backup"], p)
        # files that appeared at runtime (logs, dumps) inside directories this install created
        tracked = {f["dest"].lower() for f in man["files"]} | set(self.owned_files(exclude_id=inst_id))
        res["untracked"] = []
        for d in man.get("created_dirs", []):
            p = _inside(self.game, d)
            if os.path.isdir(p):
                for fn in os.listdir(p):
                    rel = f"{d}/{fn}"
                    if os.path.isfile(os.path.join(p, fn)) and rel.lower() not in tracked:
                        res["untracked"].append(rel)
                        if purge_generated and not dry_run:
                            os.remove(os.path.join(p, fn))
        for d in sorted(man.get("created_dirs", []), key=lambda x: -x.count("/")):
            p = _inside(self.game, d)
            if os.path.isdir(p) and (dry_run or not os.listdir(p)):
                res["removed_dirs"].append(d)
                if not dry_run:
                    os.rmdir(p)
        if not dry_run and not res["kept_modified"]:
            os.replace(self.manifest_path(inst_id), self.manifest_path(inst_id) + f".uninstalled-{datetime.datetime.now():%Y%m%d%H%M%S}")
        return res

    def verify(self, inst_id):
        man = self.load(inst_id)
        if not man:
            return {"id": inst_id, "installed": False}
        bad, missing = [], []
        for f in man["files"]:
            p = _inside(self.game, f["dest"])
            if not os.path.exists(p):
                missing.append(f["dest"])
            elif sha256_file(p) != f["sha256"]:
                bad.append(f["dest"])
        return {"id": inst_id, "installed": True, "state": man.get("state"), "files": len(man["files"]), "missing": missing, "modified": bad, "ok": not bad and not missing}


def archive_files(zip_path, dest_subdir, extract_dir, strip_prefix=None):
    """Extract an archive into a staging dir (never into the game) and return (src, dest_rel) pairs."""
    os.makedirs(extract_dir, exist_ok=True)
    pairs = []
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            if strip_prefix and name.startswith(strip_prefix):
                name = name[len(strip_prefix):]
            rel = _norm_rel(name)
            out = _inside(extract_dir, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
            pairs.append((out, _norm_rel(f"{dest_subdir}/{rel}")))
    return pairs
