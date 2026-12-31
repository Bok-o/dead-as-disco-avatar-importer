"""Split the pinned template's reflected types before UHT sees the authoring project."""
import hashlib
import json
from pathlib import Path
import re

from .detect import UE_VERSION
from .util import read_json

RULES = Path(__file__).resolve().parents[2] / "assets/authoring-stubs.json"
DECLARATION = re.compile(
    r"^U(?:CLASS|STRUCT|ENUM)\([^\n]*\)\n"
    r"(?:class PAGODA_API|struct PAGODA_API|enum class) (\w+)\b.*?^};\n*",
    re.MULTILINE | re.DOTALL,
)


def _layout_37485(header):
    # Both gaps in the template's reflected fields affect unversioned indices, even on subclasses.
    header = header.replace(" PerBodyTypeData;", ''' PerBodyTypeData;

	UPROPERTY(BlueprintReadWrite, EditAnywhere, Category = "Cosmetic")
	FGameplayTagContainer TagsToApplyWhileEquipped;''')
    header = header.replace(" StateDefs;", ''' StateDefs;

	UPROPERTY(BlueprintReadWrite, EditAnywhere, Category = "Progression")
	bool bInitializeViewedStateAtDefaultState = false;''')
    # The template's opaque padding stands in for a reflected TagQuery. Use GameplayAbilities.
    return header.replace("FPagodaGameplayTagRequirements ", "FGameplayTagRequirements ")


def _module_files(source, name, spec, blocks):
    root = source / name
    includes = "".join(f'#include "{h}"\n' for h in spec["includes"])
    types = "\n\n".join(blocks[t].replace("PAGODA_API", name.upper() + "_API") for t in spec["types"])
    dependencies = ", ".join(f'"{dep}"' for dep in spec["dependencies"])
    return {
        root / "Public" / f"{name}Types.h":
            f'#pragma once\n\n{includes}#include "{name}Types.generated.h"\n\n{types}\n',
        root / "Private" / f"{name}.cpp":
            f'#include "Modules/ModuleManager.h"\n\nIMPLEMENT_MODULE(FDefaultModuleImpl, {name});\n',
        root / f"{name}.Build.cs": f'''using UnrealBuildTool;

public class {name} : ModuleRules
{{
    public {name}(ReadOnlyTargetRules Target) : base(Target)
    {{
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PublicDependencyModuleNames.AddRange(new string[] {{ {dependencies} }});
    }}
}}
''',
    }


def _redirect(cpp, module, new=None):
    kind = {"U": "Class", "F": "Struct", "E": "Enum"}[cpp[0]]
    name = cpp if kind == "Enum" else cpp[1:]
    return f'+{kind}Redirects=(OldName="/Script/Pagoda.{name}",NewName="/Script/{module}.{new or name}")'


def _read(path):
    return path.read_text(encoding="utf-8-sig") if path.is_file() else ""


def _add_once(text, anchor, addition):
    if addition in text:
        return text
    if text.count(anchor) != 1:
        raise ValueError(f"unexpected Pagoda template, expected one {anchor!r}")
    return text.replace(anchor, addition + anchor)


def fix_stubs(project):
    """Return runtime module names. Validate all edits first, preserving unchanged mtimes on prepare."""
    rule = read_json(RULES).get(UE_VERSION)
    if not rule or rule["changelist"] != 37485:
        raise ValueError(f"no authoring stub layout for UE {UE_VERSION}")
    modules = rule["modules"]
    root = Path(project)
    source = root / "Source"
    up = root / "Pagoda.uproject"
    descriptor = read_json(up)
    if descriptor.get("EngineAssociation") != UE_VERSION.rsplit(".", 1)[0]:
        raise ValueError(f"wrong engine association in {up}")

    header = source / "Pagoda/Public/PagodaCosmeticTypes.h"
    # Retain the exact input outside UHT's search path. A rerun can restore deleted generated files.
    original = root / ".dadmod/PagodaCosmeticTypes.h.in"
    template = _read(original if original.exists() else header)
    if hashlib.sha256(template.encode()).hexdigest() != rule["header_sha256_lf"]:
        raise ValueError(f"unexpected cosmetic header in {root}, use the pinned community template")
    files = {original: template}
    moved = {t for spec in modules.values() for t in spec["types"]}
    moved.add("FPagodaGameplayTagRequirements")
    blocks = {}

    def extract(match):
        name = match[1]
        if name not in moved:
            return match[0]
        blocks[name] = _layout_37485(match[0].rstrip())
        return ""

    # Extract before replacing the surrogate struct name, so it cannot shadow the engine struct.
    remainder = DECLARATION.sub(extract, template)
    if blocks.keys() != moved:
        raise ValueError(f"missing declarations: {sorted(moved - blocks.keys())}")
    includes = '#include "GameplayEffectTypes.h"\n' + "".join(f'#include "{name}Types.h"\n' for name in modules)
    files[header] = _add_once(_layout_37485(remainder), '#include "PagodaCosmeticTypes.generated.h"', includes)
    redirects = [_redirect("FPagodaGameplayTagRequirements", "GameplayAbilities", "GameplayTagRequirements")]
    previous = descriptor["Modules"].copy()
    for name, spec in modules.items():
        files.update(_module_files(source, name, spec, blocks))
        redirects.extend(_redirect(t, name) for t in spec["types"])
        entry = {"Name": name, "Type": "Runtime", "LoadingPhase": "Default"}
        present = [m for m in descriptor["Modules"] if m["Name"] == name]
        if not present:
            descriptor["Modules"].append(entry)
        elif present != [entry]:
            raise ValueError(f"conflicting {name} module in {up}")
    if descriptor["Modules"] != previous:
        files[up] = json.dumps(descriptor, indent=1)

    build = source / "Pagoda/Pagoda.Build.cs"
    files[build] = _add_once(_read(build), '"Core",', "".join(f'"{name}",\n\t\t\t' for name in modules))
    for target in ("Pagoda", "PagodaEditor"):
        path = source / f"{target}.Target.cs"
        additions = "".join(f'ExtraModuleNames.Add("{name}");\n\t\t' for name in modules)
        files[path] = _add_once(_read(path), 'ExtraModuleNames.Add("Pagoda");', additions)

    # Existing .uassets (including the PPCD duplicated by build_character.py) still use the old paths.
    ini = root / "Config/DefaultEngine.ini"
    lines = _read(ini).splitlines()
    if "[CoreRedirects]" not in lines:
        lines.extend(["", "[CoreRedirects]"])
    pos = lines.index("[CoreRedirects]") + 1
    lines[pos:pos] = [line for line in redirects if line not in lines]
    files[ini] = "\n".join(lines) + "\n"

    for path, content in files.items():
        if path == header or any(source / name in path.parents for name in modules):
            if path.exists() and _read(path) not in (template, content):
                raise ValueError(f"refusing to overwrite modified authoring source {path}")
    for path, content in files.items():
        if _read(path) != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(path.suffix + ".tmp")
            temp.write_text(content, encoding="utf-8")
            temp.replace(path)
    return ["Pagoda", *modules]
