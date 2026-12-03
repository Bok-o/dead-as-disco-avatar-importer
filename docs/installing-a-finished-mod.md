# Installing a finished character mod (no build tools)

For someone who was handed a ready-made character mod (a folder or zip with `<Name>_P.pak`, `<Name>_P.ucas`,
`<Name>_P.utoc` and `info.json`) and only wants it working in Dead as Disco on Windows (Steam). You do not need
Unreal Engine, Blender, Python or this repository.

## What you need
| Item | Why | Where |
|---|---|---|
| Dead as Disco (the full game, not "Dead as Disco Demo"), **on the build the mod was made for** | the mod is cooked against one game build; after a game update it can vanish or misbehave | the sender tells you the build; `dadmod-package.json` lists `steam_buildid` and `product_version`. Your build id is the `buildid` line in `<Steam library>\steamapps\appmanifest_3404260.acf` (open with Notepad) |
| UE4SS | the script loader that the slot loader runs in | GitHub: UE4SS-RE/RE-UE4SS, Releases. Download the plain `UE4SS_v...zip`, **not** the `zDEV-UE4SS_v...` one (that is for mod developers and turns on the console windows) |
| Character Slots Loader (CSL) by DHedge | adds the new character slot to the Locker | Nexus Mods, Dead as Disco, mod 965 (a free Nexus login is needed to download) |
| The character mod | the character | from whoever built it |

Close the game before every step below. A running game locks its files.

## 0. Find the game folder
Steam > right-click Dead as Disco > Manage > Browse local files. This is the folder with `Pagoda.exe` and a
`Pagoda` folder. Below it is called `GAME`. Typical:
`C:\Program Files (x86)\Steam\steamapps\common\Dead as Disco`.

## 1. Install UE4SS
UE4SS v4.0.0 changed its layout: only the small proxy `dwmapi.dll` sits beside the game's executable, and everything
else lives in a `ue4ss` folder next to it.
1. Open the zip. It holds `dwmapi.dll` and a `ue4ss` folder.
2. Copy **both** into `GAME\Pagoda\Binaries\Win64\`, the folder that holds `PagodaSteam-Win64-Shipping.exe`
   (not the top folder with `Pagoda.exe`). Result:
   - `GAME\Pagoda\Binaries\Win64\dwmapi.dll`
   - `GAME\Pagoda\Binaries\Win64\ue4ss\UE4SS.dll`
   - `GAME\Pagoda\Binaries\Win64\ue4ss\Mods\mods.txt`

Which UE4SS build: the mod was tested in game with an experimental build, `UE4SS_v4.0.0-23-gf277aab8` (23 commits
after v4.0.0). Release v4.0.0 itself adds Unreal 5.7 support (this game is 5.7) but has not been tested with this
mod. Try v4.0.0 first; if UE4SS loads but the character never appears, or the game crashes at startup, use the
`experimental-latest` release on the same GitHub page, or ask the sender for the exact zip (UE4SS is MIT licensed).

## 2. Install the Character Slots Loader
1. Download the CSL zip from Nexus. It holds a `Pagoda` folder.
2. Copy that `Pagoda` folder onto `GAME\` and accept merging folders. It adds:
   - `Pagoda\Binaries\Win64\ue4ss\Mods\CharacterModLoader\` (`Scripts\main.lua` and an empty `enabled.txt`; the
     `enabled.txt` is what switches the Lua mod on, you do not edit `mods.txt`)
   - `Pagoda\Binaries\Win64\ue4ss\UE4SS_Signatures\` (two `.lua` files)
   - `Pagoda\Content\Paks\LogicMods\CharacterLoader.pak / .ucas / .utoc`
   Do step 1 first, so the `ue4ss` folder it merges into already exists.

## 3. Install the character
1. Create `GAME\Pagoda\Content\Paks\~mods\<Name>\` (the `~` is part of the name; create `~mods` first if it
   does not exist: make a folder and rename it to `~mods`).
2. Copy the character's four files into it: `<Name>_P.pak`, `<Name>_P.ucas`, `<Name>_P.utoc`, `info.json`.
   Result: `GAME\Pagoda\Content\Paks\~mods\<Name>\<Name>_P.utoc` and so on.
   (`dadmod-package.json` is for the sender's records; you can leave it out.)
3. Keep each character in its own subfolder, keep the three `_P` files together and unrenamed, and keep
   `info.json` beside them. The `CharacterName` in `info.json` must stay as it is.

## 4. Check, then start the game
1. Optional integrity check in PowerShell: `Get-FileHash '<file>' -Algorithm SHA256`, compared with the sizes and
   hashes in `dadmod-package.json`.
2. Start the game from Steam. No extra window should open (a console window means you installed the zDEV zip). If it
   crashes at startup with a D3D12 error (this happens on some PCs even without mods), add `-dx11` to Steam > Dead
   as Disco > Properties > General > Launch Options.
3. Open the Locker. The character should appear as an extra character slot.
4. UE4SS started if `GAME\Pagoda\Binaries\Win64\ue4ss\UE4SS.log` now exists with a fresh timestamp.

## If something is wrong
| What you see | Likely cause | Try |
|---|---|---|
| No `UE4SS.log` after a run | `dwmapi.dll` or the `ue4ss` folder is in the wrong place | redo step 1; both go beside `PagodaSteam-Win64-Shipping.exe` |
| `UE4SS.log` exists but the character is not in the Locker | loader files missing, character in the wrong folder, or the game build differs | check steps 2 and 3, `CharacterModLoader\enabled.txt` exists, build id matches |
| Game crashes at startup | D3D12 problem, or a UE4SS build that does not suit the game | `-dx11`; switch between UE4SS v4.0.0 and `experimental-latest` |
| Worked, then stopped after a game update | the game changed | wait for a rebuild for the new build, or remove the mod (below) |
| Skin and clothes black, parts missing | a bug in the build | send the sender a screenshot and the logs |

To disable UE4SS without uninstalling it, rename `dwmapi.dll`. When asking for help send `ue4ss\UE4SS.log` and
`%LOCALAPPDATA%\Pagoda\Saved\Logs\Pagoda.log`, plus your Steam build id. Logs can contain your Windows user name
in paths; remove it before sharing.

## Removing it
- Character only: delete `GAME\Pagoda\Content\Paks\~mods\<Name>`.
- Everything: also delete `dwmapi.dll`, the `ue4ss` folder and `Pagoda\Content\Paks\LogicMods\CharacterLoader.*`.
  Leave the game's own `PhotoMode.*` in `LogicMods`. Steam's "Verify integrity of game files" does not remove
  these extra files.

## A note on sharing
Only share avatars whose license lets you redistribute them. The mod's `dadmod-package.json` records the avatar's
license; `redistribution_allowed: false` means it is for local testing only.

## What was verified
- Checked against UE4SS's own docs and the v4.0.0 release notes (online): the `dwmapi.dll` plus `ue4ss` folder
  layout beside the game's executable, the plain zip for players versus `zDEV` for developers, Unreal 5.7 support in
  v4.0.0.
- Checked against a working install on the author's machine: every path above, the contents of the CSL zip, the
  build id location and the log locations.
- Not verified: the Nexus pages (they refuse automated access, so the loader's own instructions were not read
  there), UE4SS v4.0.0 itself with this mod, and anything on a machine other than the author's.
