"""Facial-expression helpers shared by the Unreal stage and the Blender previews."""
import re

# Blink morph names tried in order for expressions.blink.morphs = "auto". Names are compared lower-case with
# punctuation folded to "_" (the FBX import turns "vrc.blink" into "vrc_blink"); a group is used only when all of its
# morphs exist, and its morphs are set together (left/right pairs).
BLINK_AUTO = [["blink"], ["blinking"], ["eyes_closed"], ["eyesclosed"], ["eye_close"], ["fcl_eye_close"], ["vrc_blink"],
              ["まばたき"], ["目_まばたき"], ["blink_l", "blink_r"], ["blink_left", "blink_right"],
              ["eyeblinkleft", "eyeblinkright"], ["eye_blink_l", "eye_blink_r"]]

# Open-mouth shapes, used only to frame face previews.
MOUTH_AUTO = [["vrc_v_aa"], ["あ"], ["mouth_open"], ["mouthopen"], ["jawopen"], ["fcl_mth_a"], ["mth_a"], ["a"]]


def morph_key(name):
    return re.sub(r"\W+", "_", name.lower()).strip("_")


def resolve(names, want, auto=BLINK_AUTO):
    """Map wanted morph names (or "auto") onto existing names; [] when "auto" finds nothing."""
    by = {}
    for n in names:
        by.setdefault(morph_key(n), n)
    if want in (None, "auto"):
        for group in auto:
            if all(g in by for g in group):
                return [by[g] for g in group]
        return []
    missing = [w for w in want if morph_key(w) not in by]
    if missing:
        raise ValueError(f"morphs not on the mesh: {missing}")
    return [by[morph_key(w)] for w in want]
