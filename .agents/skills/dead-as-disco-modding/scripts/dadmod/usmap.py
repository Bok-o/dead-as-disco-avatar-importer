"""Minimal reader for uncompressed .usmap mapping files (versions 0-4): dump struct property layouts.

usage: python usmap.py <file.usmap> <StructName> [...]   ->  JSON {struct: {"super": ..., "props": [[index, name, type], ...]}}
Used to compare a game's runtime property layout against an authoring plugin before cooking unversioned packages.
"""
import json
import struct
import sys

TYPES = ["ByteProperty", "BoolProperty", "IntProperty", "FloatProperty", "ObjectProperty", "NameProperty", "DelegateProperty",
         "DoubleProperty", "ArrayProperty", "StructProperty", "StrProperty", "TextProperty", "InterfaceProperty",
         "MulticastDelegateProperty", "WeakObjectProperty", "LazyObjectProperty", "AssetObjectProperty", "SoftObjectProperty",
         "UInt64Property", "UInt32Property", "UInt16Property", "Int64Property", "Int16Property", "Int8Property", "MapProperty",
         "SetProperty", "EnumProperty", "FieldPathProperty", "OptionalProperty", "Utf8StrProperty", "AnsiStrProperty"]


class R:
    def __init__(self, b):
        self.b, self.o = b, 0

    def u(self, fmt):
        v = struct.unpack_from("<" + fmt, self.b, self.o)
        self.o += struct.calcsize("<" + fmt)
        return v[0]


def read(path, enums=None):
    """Optionally fill enums with ordered (value, name) pairs for layout comparisons."""
    with open(path, "rb") as stream:
        r = R(stream.read())
    if r.u("H") != 0x30C4:
        raise SystemExit("not a usmap")
    ver = r.u("B")
    if ver >= 1 and r.u("i"):  # package versioning block
        r.u("i"); r.u("i")
        n = r.u("i"); r.o += n * 20
        r.u("i")
    comp = r.u("B"); csize = r.u("I"); dsize = r.u("I")
    if comp != 0:
        raise SystemExit("compressed usmap not supported (dump it uncompressed)")
    d = R(r.b[r.o:r.o + dsize])
    names = []
    for _ in range(d.u("I")):
        ln = d.u("H") if ver >= 2 else d.u("B")
        names.append(d.b[d.o:d.o + ln].decode("utf-8", "replace")); d.o += ln
    for _ in range(d.u("I")):  # enums
        key = d.u("I")
        cnt = d.u("H") if ver >= 3 else d.u("B")
        if enums is None:
            d.o += cnt * (12 if ver >= 4 else 4)
        else:
            enums[names[key]] = [(d.u("q") if ver >= 4 else i, names[d.u("I")]) for i in range(cnt)]

    def ptype():
        t = TYPES[d.u("B")] if True else None
        if t == "EnumProperty":
            inner = ptype(); return f"Enum<{names[d.u('I')]}:{inner}>"
        if t == "StructProperty":
            return f"Struct<{names[d.u('I')]}>"
        if t in ("ArrayProperty", "SetProperty", "OptionalProperty"):
            return f"{t[:-8]}<{ptype()}>"
        if t == "MapProperty":
            k = ptype(); v = ptype(); return f"Map<{k},{v}>"
        return t

    structs = {}
    for _ in range(d.u("I")):
        name = names[d.u("I")]
        sup = d.u("I")
        d.u("H")
        props = []
        for _ in range(d.u("H")):
            idx = d.u("H"); arr = d.u("B"); pn = names[d.u("I")]
            props.append([idx, pn, ptype()] + ([arr] if arr > 1 else []))
        structs[name] = {"super": None if sup == 0xFFFFFFFF else names[sup], "props": props}
    return structs


if __name__ == "__main__":
    s = read(sys.argv[1])
    print(json.dumps({k: s.get(k) for k in sys.argv[2:]}, indent=1))
