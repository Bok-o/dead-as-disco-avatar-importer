"""Check Zen package script imports against the installed game's global.utoc, without mounting mods."""
from collections import defaultdict
from pathlib import Path
import re
import struct
import subprocess

from .config import NAME_RE


def _retoc(exe, *args):
    try:
        proc = subprocess.run([exe, *args], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"cannot run retoc ({exe}), check local.json: {exc}") from exc
    if proc.returncode:
        raise ValueError(f"retoc {args[0]} failed: {proc.stderr.decode('utf-8', 'replace').strip()}")
    return proc.stdout


def _table(exe, utoc):
    lines = _retoc(exe, "print-script-objects", utoc).decode("utf-8").splitlines()
    objects = {}
    for i in range(0, len(lines), 4):
        record = "\n".join(lines[i:i + 4])
        m = re.fullmatch(r"(.+):\n +global_index: +Some\((\d+)\)\n +outer_index: +(?:Some\((\d+)\)|None)"
                         r"\n +cdo_class_index: +(?:Some\(\d+\)|None)", record)
        if not m:
            raise ValueError(f"unexpected retoc script object at line {i + 1} in {utoc}")
        objects[int(m[2])] = (m[1], int(m[3] or 0))
    if not objects:
        raise ValueError(f"empty script object table in {utoc}")
    return objects


def _path(table, index):
    parts = []
    seen = set()
    while index:
        if index in seen or index not in table:
            return "<unknown>"
        seen.add(index)
        name, index = table[index]
        parts.append(name)
    return ".".join(reversed(parts))


def _imports(data, package):
    # UE 5.8 unversioned FZenPackageSummary followed by FZenPackageCellOffsets.
    # Use byte offsets, not a scan of payload bytes or strings from the name map.
    if len(data) < 60:
        raise ValueError(f"short Zen header: {package}")
    versioned, size = struct.unpack_from("<II", data)
    start, end, bundles = struct.unpack_from("<III", data, 28)
    cells, cell_end = struct.unpack_from("<II", data, 52)
    if versioned or not 60 <= start <= end <= cells <= cell_end <= bundles <= size <= len(data):
        raise ValueError(f"expected an unversioned UE 5.8 Zen header: {package}")
    for first, last in ((start, end), (cells, cell_end)):
        if (last - first) % 8:
            raise ValueError(f"invalid import map size: {package}")
        for (index,) in struct.iter_unpack("<Q", data[first:last]):
            if index >> 62 == 1:  # FPackageObjectIndex::ScriptImport, retain the type bits
                yield index


def check(loc, name):
    if not NAME_RE.fullmatch(name):
        raise ValueError("expected an avatar name")
    exe = loc.get("retoc") or "retoc"
    workspace = Path(loc["workspace"])
    mod = workspace / "dist" / name / f"{name}_P.utoc"
    game = _table(exe, Path(loc["game_dir"]) / "Pagoda/Content/Paks/global.utoc")
    packages = 0
    used = defaultdict(set)
    listing = _retoc(exe, "list", "--path", mod).decode("utf-8")
    for line in listing.splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) < 3 or not re.fullmatch("[0-9a-fA-F]{24}", fields[1]):
            raise ValueError(f"unexpected retoc list output: {line}")
        if fields[2] != "ExportBundleData":
            continue
        package = fields[3] if len(fields) == 4 else fields[1]
        packages += 1
        for index in _imports(_retoc(exe, "get", mod, fields[1]), package):
            used[index].add(package)
    if not used:
        raise ValueError(f"no script imports in {packages} packages in {mod}")

    missing = used.keys() - game.keys()
    # Only the game's table decides the verdict. The cook's global table can name missing IDs.
    stage = workspace / "build" / name / "stage/Windows/Pagoda/Content/Paks/global.utoc"
    cooked = {}
    if missing and stage.is_file():
        try:
            cooked = _table(exe, stage)
        except ValueError as exc:
            print(f"WARN unable to name missing imports: {exc}")
    for index in sorted(used):
        if index in missing:
            print(f"FAIL {index} {_path(cooked, index)} in {', '.join(sorted(used[index]))}")
        else:
            print(f"OK   {index} {_path(game, index)}")
    print(f"{packages} packages, {len(used)} distinct script imports, {len(missing)} missing")
    return int(bool(missing))
