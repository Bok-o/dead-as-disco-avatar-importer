"""Shared helpers: hashing, subprocess with logs, JSON IO, path policy."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time


def sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(chunk), b""):
            h.update(b)
    return h.hexdigest()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, sort_keys=False, default=str)
    os.replace(tmp, path)


def run(cmd, log_path, env=None, cwd=None, timeout=None, ok_codes=(0,)):
    """Run a command, tee-ing combined output into log_path. Returns exit code; raises on non-ok codes."""
    os.makedirs(os.path.dirname(os.path.abspath(log_path)), exist_ok=True)
    e = dict(os.environ)
    if env:
        e.update(env)
    t0 = time.time()
    print(f"[dadmod] $ {' '.join(str(c) for c in cmd)}\n[dadmod]   log: {log_path}", flush=True)
    with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
        p = subprocess.run([str(c) for c in cmd], stdout=lf, stderr=subprocess.STDOUT, env=e, cwd=cwd, timeout=timeout)
    print(f"[dadmod]   exit {p.returncode} in {time.time() - t0:.0f}s", flush=True)
    if ok_codes is not None and p.returncode not in ok_codes:
        raise RuntimeError(f"command failed with exit {p.returncode}; see {log_path}")
    return p.returncode


def tree_hash(root):
    """Deterministic sha256 over relative paths + contents of every file under root."""
    h = hashlib.sha256()
    for dp, dns, fns in os.walk(root):
        dns.sort()
        for f in sorted(fns):
            p = os.path.join(dp, f)
            h.update(os.path.relpath(p, root).replace("\\", "/").encode())
            h.update(sha256_file(p).encode())
    return h.hexdigest()


def copy_if_changed(src, dst):
    if os.path.exists(dst) and sha256_file(src) == sha256_file(dst):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return True


def die(msg, code=2):
    print(f"[dadmod] ERROR: {msg}", file=sys.stderr, flush=True)
    raise SystemExit(code)
