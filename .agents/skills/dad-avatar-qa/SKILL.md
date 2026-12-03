---
name: dad-avatar-qa
description: Quality loop for Dead as Disco character mods. After a dadmod build, run the offline checks (dadmod qa) and look at body and face renders (dadmod preview), hand the owner a short numbered in-game test list, triage the owner's numbered replies to causes and fixes, and record results with the right evidence grade. Use after every build or config change, before asking the owner to test, and whenever the owner reports how a character looks or behaves in game (dark, stiff hair, no blink, wrong face, missing slot, crash). Not for building (dead-as-disco-modding) or reading game assets (dad-asset-inspect).
---

# Avatar QA and the in-game test loop

The owner tests in game, and every round costs them a restart. Catch everything an offline check can catch first, ask
precise questions, and when the cause is uncertain change one thing per round.

Run commands from `.agents/skills/dead-as-disco-modding/scripts` as `python -m dadmod ...`.

## Loop
1. Build with dead-as-disco-modding.
2. `dadmod qa CONFIG`. Fix every FAIL and rebuild; understand every WARN. The output also says whether the installed
   files are the current build and whether the game is running, and ends with the in-game checks that offline tests
   cannot settle. The full result is in `build/<Name>/qa.json`.
3. Look at the renders (open the images; listing file names is not looking):
   - Body: `build/<Name>/blender/preview/` (`preview_rest.png`, `preview_rest_side.png`, `preview_pose.png`, `icon.png`).
     Check proportions, the stress pose for weight problems, missing or exploded parts and textures.
   - Face: `dadmod preview CONFIG` writes `build/<Name>/preview/faces/sheet.png` (resting face, half blink, full
     blink; for a section blink, the open, half and closed copies). `--source` renders the unbaked source with the configured default face, for choosing
     `expressions.default` and `expressions.blink.weight`. `--faces variants.json` renders your own variants (format
     at the top of `scripts/blender/face_preview.py`).
   - These are Blender Workbench renders: they show geometry, UVs and base textures, not the game's toon lighting.
     Brightness and shading questions need the in-game test or a comparison with Charlie's assets (dad-asset-inspect).
4. Install with the game closed (`dadmod install CONFIG`), then `dadmod verify NAME`.
5. Ask for the test.

## Asking for an in-game test
- Send a short numbered list, one line per item: what changed, plus anything the change puts at risk. `qa` prints a
  starting list.
- Say what good looks like ("the eyes close fully every few seconds"), so a short reply is enough.
- Ask for a screenshot when the question is visual and the answer is no.
- Do not launch the game. Batch questions so one restart answers as much as possible.

The owner answers by number ("1. looks good 2. still dark"). Keep the numbering in follow-ups.

## After the test
Run `dadmod logs` before triage. It reads the game's own log of the newest run and UE4SS's log, and reports:
- whether the run started after the last install and after the last game update (an older run is not evidence about
  this build);
- whether each installed mod's container mounted;
- warnings and errors that name our packages, crash lines, and errors that the previous run did not have;
- what the DadmodProbe saw on the player (mesh, AnimBlueprints, materials).
The game's log often names a problem the owner cannot see or describe. The first run with the morph blink logged
that the toon base material lacks `bUsedWithMorphTargets`, although the blink looked fine to the owner; that led to
the section blink.

When the owner confirms a mod works, record its dependency baseline: `dadmod deps record NAME --note "..."`
(dad-game-update uses it after the next game update).

## Triage
1. Read `dadmod logs`, then find the symptom in `dead-as-disco-modding/references/troubleshooting.md`.
2. Check the research ledger for what was already tried; do not repeat an approach that failed.
3. Confirm the cause offline before changing the build: compare our cooked asset with Charlie's
   (`dadmod inspect compare`), read the build reports, render. Prefer matching what the game does for Charlie over
   inventing settings.
4. When the cause is uncertain, test one hypothesis per round and say which one the next test checks.

## Reporting to the owner
Lead with what they need to do or decide. Then keep the layers apart:
- offline: `qa` results and what the renders showed;
- installed: `dadmod verify`, game closed;
- in game: what the owner reported and what `dadmod logs` adds;
- not verified yet, and what the next test round would settle.

## Recording
- Add a ledger row per finding: the fact, the evidence (command, report, the owner's reply and date) and the grade:
  hypothesis, verified offline, or verified in game (owner, date).
- A build that packages, a QA run without FAIL, or a game that starts is not an in-game result.
- Add a troubleshooting row when a new symptom and cause pair is confirmed.
