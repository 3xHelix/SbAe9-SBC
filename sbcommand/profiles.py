# SPDX-License-Identifier: GPL-2.0-only
"""SBX profiles: a full set of effect and EQ settings, applied in one go.

"Default" is what the driver (and Windows) start with. Gaming, Movie and
Music are starting points in the spirit of the Creative app's stock
profiles. Concert to Adventure and Action have the effect levels of
Creative's stock profiles of those names (the EQ left off: theirs carry
none). Users can save their own on top.
"""

import copy

from . import card as C

FLAT = [0] * 11


def _p(name, art, author, fx, sv_mode="Normal", eq_on=False, eq_preset="Flat", eq=None):
    return {"name": name, "art": art, "author": author, "builtin": True,
            "fx": {k: list(v) for k, v in fx.items()}, "sv_mode": sv_mode,
            "eq_on": eq_on, "eq_preset": eq_preset, "eq": list(eq or FLAT)}


# Driver's preset tables (0.1 dB -> dB), used to label/draw presets exactly.
# Same order as the driver's "EQ Preset" control (newer drivers): music A-Z,
# then the game presets A-Z. The app lists whatever order the driver reports
# and keeps presets by name, so older drivers' order works too.
HW_EQ_PRESETS = {
    "Acoustic": [0, 0, 0, 2, 0, 0, 2.5, 2, 2, 2, 3],
    "Cinema": [0, 0, 0, 0, 0, 2, 3, 0, 0, 1, 1],
    "Classical": [0, 0, 0, 1.5, 2, 1, 3, 1, 0, 3, 3],
    "Concert": [0, 0, 0, 0, 0, 0, 0, 0, -1, 3, -5],
    "Country": [0, 0, 0, 0, 0, 2, 2.5, 2.5, 2, 3, 3],
    "Dance": [0, 0, 0, 1, 1.5, 0.5, 1.5, 2, 1, 2.5, 2.5],
    "Flat": FLAT,
    "Gaming": [0, 0, 0, 3, -2, 0, 3, 0, 0, 3, 2],
    "Hip Hop": [0, 0, 0, 2, 2.5, 1.5, 2.5, 0, -2.5, -1, -1.5],
    "Jazz": [0, 0, 0, 0, 2.5, 2.5, 3, 1, 1, 3, 3],
    "Night": [0, 0, 0, 0, 0, 0, 0, 0, -1, 3, -5],
    "Pop": [-1, 1.7, 2.6, 2.1, 2.7, 0.7, 3.4, 1.2, 5.6, 6, 5.2],
    "R&B": [0, 0, 0, 0, -1.5, 2.5, 1.5, 2, 0, 2, 1],
    "Rock": [0, 0, 0, 2, 1, 0, 3, 1, -1, 3, 3],
    "Stadium": [0, 3.9, 5.7, 4.3, 3, 3.6, 3.5, 3.3, 4, 6, 6.8],
    "Vocal": [0, 0, 0, -1.5, -0.5, 3, 3, 3, 0, 0, 1],
    "Project CARS": FLAT, "Racing": FLAT, "Rocket League": FLAT, "RPG": FLAT,
}
# Presets made for particular games: shown under a "Games" heading.
GAME_EQ_PRESETS = ("Project CARS", "Racing", "Rocket League", "RPG")

BUILTIN = [
    _p("Default", "default", "Built-in",
       {"Surround": (True, 67), "Crystalizer": (True, 65), "Bass": (False, 50),
        "Smart Volume": (True, 74), "Dialog Plus": (False, 50)}),
    _p("Gaming", "gaming", "Built-in",
       {"Surround": (True, 60), "Crystalizer": (True, 50), "Bass": (True, 30),
        "Smart Volume": (True, 50), "Dialog Plus": (False, 50)},
       eq_on=True, eq_preset="Gaming", eq=HW_EQ_PRESETS["Gaming"]),
    _p("Movie", "movie", "Built-in",
       {"Surround": (True, 70), "Crystalizer": (True, 40), "Bass": (True, 55),
        "Smart Volume": (True, 40), "Dialog Plus": (True, 60)},
       eq_on=True, eq_preset="Cinema", eq=HW_EQ_PRESETS["Cinema"]),
    _p("Music", "music", "Built-in",
       {"Surround": (True, 30), "Crystalizer": (True, 55), "Bass": (True, 45),
        "Smart Volume": (False, 50), "Dialog Plus": (False, 50)}),
    _p("Night", "night", "Built-in",
       {"Surround": (True, 40), "Crystalizer": (False, 50), "Bass": (False, 50),
        "Smart Volume": (True, 80), "Dialog Plus": (True, 50)}, sv_mode="Night"),
    _p("Concert", "concert", "Built-in",
       {"Surround": (True, 67), "Crystalizer": (True, 50), "Bass": (True, 40),
        "Smart Volume": (True, 60), "Dialog Plus": (False, 50)}),
    _p("Stadium", "stadium", "Built-in",
       {"Surround": (True, 40), "Crystalizer": (False, 50), "Bass": (False, 50),
        "Smart Volume": (True, 74), "Dialog Plus": (True, 30)}),
    _p("FPS", "fps", "Built-in",
       {"Surround": (True, 12), "Crystalizer": (True, 65), "Bass": (True, 20),
        "Smart Volume": (True, 20), "Dialog Plus": (False, 50)}),
    # Creative's Racing turns Bass on (20) for headphones only; one set here
    _p("Racing", "racing", "Built-in",
       {"Surround": (True, 30), "Crystalizer": (False, 50), "Bass": (False, 50),
        "Smart Volume": (True, 40), "Dialog Plus": (True, 30)}),
    _p("RPG", "rpg", "Built-in",
       {"Surround": (True, 35), "Crystalizer": (False, 50), "Bass": (True, 20),
        "Smart Volume": (True, 30), "Dialog Plus": (True, 15)}),
    _p("Real Time Strategy", "strategy", "Built-in",
       {"Surround": (False, 67), "Crystalizer": (True, 30), "Bass": (False, 50),
        "Smart Volume": (True, 50), "Dialog Plus": (False, 50)}),
    _p("Adventure and Action", "adventure", "Built-in",
       {"Surround": (True, 30), "Crystalizer": (True, 20), "Bass": (False, 50),
        "Smart Volume": (True, 30), "Dialog Plus": (False, 50)}),
]


def all_profiles(settings):
    return [copy.deepcopy(p) for p in BUILTIN] + [copy.deepcopy(p) for p in settings["profiles"]]


def find(settings, name):
    for p in all_profiles(settings):
        if p["name"] == name:
            return p
    return None


def eq_equal(a, b):
    """Band lists equal within the driver's whole-dB read-back."""
    return len(a) == len(b) and all(abs(x - y) <= 0.55 for x, y in zip(a, b))


def matches(profile, snap):
    """True when the card's current settings equal the profile."""
    if not profile:
        return False
    for e in C.EFFECTS:
        want = profile["fx"].get(e)
        have = snap["fx"].get(e)
        if want and have and (bool(want[0]) != have[0] or int(want[1]) != have[1]):
            return False
    if profile.get("sv_mode") != snap.get("sv_mode"):
        return False
    if bool(profile.get("eq_on")) != snap.get("eq_on"):
        return False
    if not eq_equal(profile["eq"], snap["eq"]):
        return False
    return True


def save_user(settings, name, snap, art="custom"):
    users = [p for p in settings["profiles"] if p["name"] != name]
    p = {"name": name, "art": art, "author": "Personal", "builtin": False}
    p.update(copy.deepcopy(snap))
    users.append(p)
    settings["profiles"] = users
    return p


def delete_user(settings, name):
    settings["profiles"] = [p for p in settings["profiles"] if p["name"] != name]


def rename_user(settings, old, new):
    users = settings["profiles"]
    for p in users:
        if p["name"] == old:
            p["name"] = new
    settings["profiles"] = users


# --- export / import ------------------------------------------------------------
# A profile file: {"kind": FILE_KIND, "version": 1, "profiles": [...]}, each
# profile what the app stores (name, fx, sv_mode, eq_on, eq_preset, eq).
FILE_KIND = "sbae9-sbc-sbx-profiles"
FILE_VERSION = 1
FILE_MAX = 1 << 20          # bytes: a file of profiles is a few kB
NAME_MAX = 64
SV_MODES = ("Normal", "Loud", "Night")
EQ_DB = 12                  # the bands' range, +-


def export_data(profs):
    """The JSON-ready contents of a file with these profiles."""
    keep = ("name", "fx", "sv_mode", "eq_on", "eq_preset", "eq")
    return {"kind": FILE_KIND, "version": FILE_VERSION,
            "profiles": [{k: copy.deepcopy(p[k]) for k in keep if k in p} for p in profs]}


def _clean(raw):
    """One profile from a file, checked; ValueError with the reason."""
    if not isinstance(raw, dict):
        raise ValueError("a profile isn't an object")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > NAME_MAX:
        raise ValueError("a profile has no usable name")
    name = name.strip()
    fx_in = raw.get("fx")
    if not isinstance(fx_in, dict):
        raise ValueError(f"“{name}” has no effects")
    fx = {}
    for e in C.EFFECTS:
        v = fx_in.get(e)
        if v is None:
            continue
        if (not isinstance(v, (list, tuple)) or len(v) != 2 or not isinstance(v[0], bool)
                or isinstance(v[1], bool) or not isinstance(v[1], (int, float)) or not 0 <= v[1] <= 100):
            raise ValueError(f"“{name}”: {e} isn't [on, 0 to 100]")
        fx[e] = [v[0], int(round(v[1]))]
    if not fx:
        raise ValueError(f"“{name}” has no effects")
    sv = raw.get("sv_mode", "Normal")
    if sv not in SV_MODES:
        raise ValueError(f"“{name}”: unknown Smart Volume mode")
    eq = raw.get("eq", FLAT)
    if (not isinstance(eq, list) or len(eq) != len(FLAT)
            or any(isinstance(x, bool) or not isinstance(x, (int, float)) or abs(x) > EQ_DB for x in eq)):
        raise ValueError(f"“{name}”: the EQ isn't {len(FLAT)} values from -{EQ_DB} to {EQ_DB} dB")
    preset = raw.get("eq_preset")
    if preset is not None and (not isinstance(preset, str) or len(preset) > NAME_MAX):
        raise ValueError(f"“{name}”: bad EQ preset name")
    return {"name": name, "fx": fx, "sv_mode": sv, "eq_on": bool(raw.get("eq_on", False)),
            "eq_preset": preset, "eq": list(eq)}


def parse_file(data):
    """The profiles in a file's parsed JSON; ValueError if it isn't one."""
    if not isinstance(data, dict) or data.get("kind") != FILE_KIND:
        raise ValueError("not an SBX profile file from this app")
    if data.get("version") != FILE_VERSION:
        raise ValueError("made by a newer version of the app")
    profs = data.get("profiles")
    if not isinstance(profs, list) or not profs:
        raise ValueError("no profiles in it")
    return [_clean(p) for p in profs]


def free_name(settings, name):
    """`name`, or "name (2)", "name (3)"… if a profile already has it."""
    taken = {p["name"] for p in all_profiles(settings)}
    if name not in taken:
        return name
    n = 2
    while f"{name} ({n})" in taken:
        n += 1
    return f"{name} ({n})"


def import_profiles(settings, profs):
    """Add checked profiles as the user's own; the names they got."""
    names = []
    for p in profs:
        name = free_name(settings, p["name"])
        snap = {k: v for k, v in p.items() if k != "name"}
        save_user(settings, name, snap)
        names.append(name)
    return names


# --- one profile for both outputs, or one each ----------------------------------
def remember_output(settings, output):
    """With the lock off: the active profile is this output's."""
    if settings["profile_lock"] or not output:
        return
    by = dict(settings["output_profiles"] or {})
    if by.get(output) != settings["active_profile"]:
        by[output] = settings["active_profile"]
        settings["output_profiles"] = by


def profile_for_output(settings, output):
    """With the lock off: the profile to load now that `output` plays, or
    None (locked, nothing kept for it, it's gone, or it's already active)."""
    if settings["profile_lock"] or not output:
        return None
    name = (settings["output_profiles"] or {}).get(output)
    if not name or name == settings["active_profile"] or not find(settings, name):
        return None
    return name
