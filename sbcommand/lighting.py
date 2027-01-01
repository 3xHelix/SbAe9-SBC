# SPDX-License-Identifier: GPL-2.0-only
"""Lighting: the AE-5 / AE-5 Plus LEDs (experimental).

Two ways to the card, picked by its driver, behind the same small interface
(caps / read / apply), so the page is plain UI over either:

  OurDriverLighting  our driver (SbAe9-Drv): the card's own 5 LEDs
                     ("Internal") and the LED strip on its header
                     ("External"). The card never animates by itself, as on
                     Windows: the app sends every frame. Motions run in
                     LightingEngine, owned by the app (ctx.lighting), so they
                     keep going when the page is left. Driver 0.15.1 has the
                     card's 5 LEDs, opt-in (CONTROLS below); no strip yet.
  Ca0132Lighting     the kernel's ca0132 driver (newer kernels: "AE-5 LED
                     Strip" / "AE-5 LED Strip Count"): the strip only, static
                     colours. Each write briefly reprograms the card's audio
                     serializer (about 10 ms), so the page writes only on the
                     user's changes, at most every WRITE_MS, and never
                     animates.

Nothing is written when the page opens or refreshes; the engine writes only
while a motion runs, or after a change by the user.

Brightness (and a colour's own alpha) is put in the R, G, B values before
they're sent, except for the card's LEDs on a driver with LED Brightness,
where the page's brightness is that control."""

import copy
import math
import time

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QConicalGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QSizePolicy, QSlider, QSpinBox,
                               QVBoxLayout, QWidget)

from . import card as C
from .pages import Page
from .widgets import Segmented, Throttle, ToggleSwitch, label

WRITE_MS = 100          # the page's writes, at most this often (both drivers)
# The engine's frames: at most 20 a second. A motion whose tick is shorter
# (a fast Wave or Cycle on a long strip) skips frames instead: each frame is
# computed from the wall clock, so it still runs at its speed.
MIN_FRAME_MS = 50

# Our driver's LED controls; every name the app uses is here and only here.
# Driver 0.15.1 (opt-in, ae5_led=1; on by default from 0.15.3): LED Switch,
# AE-5 On-Card LEDs and LED Brightness. The colours are R, G, B per LED, LED0
# first; LED0 is the card LED farthest from the bracket, LED4 the one next to
# it. The others (a zone switch, the strip) are PROPOSED, not in a driver yet:
# the strip's colours as R, G, B too (the driver reorders them for the strip,
# whose LEDs take G, R, B).
CONTROLS = {
    "master": "LED Switch",                             # bool: all lighting (0.15.1)
    "internal_colors": "AE-5 On-Card LEDs",             # bytes: 5 LEDs x R,G,B (0.15.1)
    "brightness": "LED Brightness",                     # int: 0..100 % (0.15.1)
    "internal_switch": "LED Internal Switch",           # proposed: the card's own LEDs
    "external_switch": "LED External Switch",           # proposed: the strip on the header
    "external_colors": "LED External Colors",           # proposed: up to 100 LEDs x R,G,B
    "external_count": "LED External Count",             # proposed: int 1..100, default 10
}

INTERNAL, EXTERNAL = "internal", "external"
ZONES = (INTERNAL, EXTERNAL)
ZONE_LABELS = {INTERNAL: "Internal", EXTERNAL: "External"}
INTERNAL_LEDS = 5
DEFAULT_COUNT = 10
COUNT_RANGE = (10, 100)     # the strip's LED count on our driver (ca0132: its control's own)


def ctl(zone, what):
    return CONTROLS.get(f"{zone}_{what}")


# --- motions (app side) -----------------------------------------------------------
# P is a motion's period in ms: 60000 / bpm, or 1000 for a motion with no
# speed set. LED0 is at the start of each zone. Every fade is per channel
# c = a + trunc((b - a) * j / J) (fade() below).
#   Solo     every LED one colour, sent once.
#   Mood     one colour per group, sent once: the card's 5 LEDs one each; the
#            strip's n LEDs in 7 groups of n // 7, the last taking the rest.
#   Cycle    a rainbow of H hues (H = n, or n down to a multiple of 6 from 6
#            LEDs up) shifted one LED per step, LED0 onward, hard steps:
#            a step every P / n ms (one zone length per P).
#   Wave     the colours laid out over the n LEDs, fed in one LED per step
#            (P / n ms) with 1, 3 or 9 in-between fades for the slower
#            steps. Left: enters at LED0 (the default); Right: at LED n-1;
#            Bounce: the laid-out colours rock up and back (ping-pong).
#            Left and Right start dark and fill up.
#   Pulsate  every LED in its own colour (the groups as Mood), all fading
#            0 -> full -> 0 together; a tick of (P mod 15) + 15 ms, a pulse
#            of about P. Starts dark.
#   Aurora   its own colours (not the user's): a 24-slot x 5-column table,
#            fading from slot to slot on 50 ms ticks, one slot per P (+ one
#            tick). On more than 5 LEDs the columns cover groups of LEDs.
SOLO, AURORA, MOOD, CYCLE, WAVE, PULSATE = "Solo", "Aurora", "Mood", "Cycle", "Wave", "Pulsate"
GRADIENT = "Gradient"                          # the ca0132 strip's static extra (ours: no)
MOTIONS = (SOLO, AURORA, MOOD, CYCLE, WAVE, PULSATE)    # the Motion list, as in Creative's panel
STATIC = (SOLO, MOOD, GRADIENT)                # one frame, sent once
CA0132_MOTIONS = STATIC                        # the ca0132 strip: static looks only
FIXED_COLORS = (CYCLE, AURORA)                 # motions with their own colours: no colour editor
FACTORY_MOTION = CYCLE                         # a fresh zone's motion

GROUPS = {INTERNAL: 5, EXTERNAL: 7}            # Mood / Wave / Pulsate colours per zone
GROUP_COLORS = {INTERNAL: ["#ff0000", "#ffff00", "#00ff00", "#0000ff", "#8b00ff"],
                EXTERNAL: ["#ff0000", "#ff7f00", "#ffff00", "#00ff00", "#0000ff", "#4b0082",
                           "#9400d3"]}
SOLO_COLOR = "#0000ff"
GRADIENT_COLORS = ["#ff0000", "#0040ff"]

# Speeds, in beats a minute. "Slowest" is kept here but not offered: whether
# Creative's panel shows it is unsettled.
SPEED_BPM = {"Slowest": 10, "Slower": 50, "Slow": 90, "Normal": 125, "Fast": 160,
             "Faster": 200, "Fastest": 240}
SPEEDS = ("Slower", "Slow", "Normal", "Fast", "Faster", "Fastest")
DEFAULT_PERIOD = 1000       # ms: a motion with no speed set
MAX_BPM = 600

LEFT, RIGHT, BOUNCE = "Left", "Right", "Bounce"
DIRECTIONS = (LEFT, RIGHT, BOUNCE)             # Wave only
MOVING = (WAVE,)                               # motions a direction changes
OLD_DIRECTIONS = {"Forward": LEFT, "Reverse": RIGHT}    # the 0.30 app's

AURORA_TICK = 50            # ms
# Aurora's colours: 24 slots, each 5 columns (RRGGBB).
AURORA_TABLE = [[tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) for h in row.split()] for row in (
    "010692 010692 060662 010692 010692", "010692 06b392 06b392 06b392 06b392",
    "010692 06b392 06b392 06b392 06b392", "06b392 ad18b3 06b392 06b392 06b392",
    "06b392 ad18b3 ad18b3 06b392 06b392", "060662 06b392 06b392 ad18b3 06b392",
    "060662 06b392 06b392 06b392 ad18b3", "010692 06b392 06b392 06b392 06b392",
    "06b392 06b392 06b392 09b841 09b841", "06b392 06b392 85058a 85058a 09b841",
    "09b841 06b392 06b392 85058a 85058a", "06b392 09b841 85058a 85058a 06b392",
    "85058a 85058a 06b392 06b392 06b392", "09b841 09b841 85058a 85058a 09b841",
    "09b841 06b392 06b392 09b841 09b841", "09b841 06b392 06b392 06b392 09b841",
    "09b841 85058a 09b841 09b841 06b392", "85058a 09b841 09b841 09b841 06b392",
    "09b841 85058a 09b841 09b841 079150", "09b841 09b841 85058a 09b841 09b841",
    "06b392 09b841 09b841 85058a 85058a", "06b392 06b392 06b392 85058a 06b392",
    "010692 010692 85058a 09b841 09b841", "010692 85058a 079150 079150 010692",
)]
AURORA_SLOTS = len(AURORA_TABLE)

PERSONAL = "Personal"
# Creative's built-in profiles, per zone: motion, speed (bpm; None: none
# set), direction and colours (#rrggbb, or #aarrggbb with the colour's own
# alpha). The card's LEDs take 5 colours, the strip 7.
_RAINBOW7 = ["#ff0000", "#ff7f00", "#ffff00", "#00ff00", "#0000ff", "#4b0082", "#8b00ff"]
_FIRE7 = ["#fa3300", "#fa3300", "#ff0000", "#fa7e0c", "#fa330c", "#ff0000", "#f57a14"]
_MOOD_YELLOW7 = ["#c8f5d014", "#c8f5d014", "#c8f57a14", "#c8f57a14", "#c8f57a14", "#c8f5d014",
                 "#c8f5d014"]


def _both(motion, speed, direction, colors7):
    """A profile half for each zone: the card's LEDs take the first 5 colours."""
    return {INTERNAL: {"motion": motion, "speed": speed, "direction": direction,
                       "colors": list(colors7[:GROUPS[INTERNAL]] if len(colors7) > 1 else colors7)},
            EXTERNAL: {"motion": motion, "speed": speed, "direction": direction,
                       "colors": list(colors7)}}


def _dot7(color):
    return [color] + ["#000000"] * 6


BUILTIN = [
    dict(name="Wave Rainbow", **_both(WAVE, 24, LEFT, _RAINBOW7)),
    # #fc5e00 as Creative's current panel shows it (an older release had #f29500)
    dict(name="Solo Orange", **_both(SOLO, None, None, ["#fc5e00"])),
    dict(name="Wave Ice Blue", **_both(WAVE, 60, BOUNCE, _dot7("#3091ad"))),
    dict(name="Pulsate Red", **_both(PULSATE, 30, None, ["#f70904"] * 7)),
    dict(name="Wave Fire", **_both(WAVE, 120, LEFT, _FIRE7)),
    dict(name="Wave Green", **_both(WAVE, 24, LEFT, ["#7f09f207"] * 3 + ["#000000"] * 4)),
    dict(name="Wave Blue", **_both(WAVE, 84, LEFT, _dot7("#23ccf6"))),
    dict(name="Mood Yellow", **_both(MOOD, None, None, _MOOD_YELLOW7)),
]
PRESETS = ("#ff0000", "#ff6a00", "#ffd000", "#00ff40", "#00c8ff", "#2040ff", "#b000ff", "#ffffff")
MAX_USER_PRESETS = 8

NO_CONTROLS = ("This kernel's ca0132 driver doesn't have the AE-5's LED strip controls yet; "
               "newer kernels add them.")
NO_BYTES = ("The kernel has the AE-5's LED strip controls, but this version of the app "
            "can't write them yet.")
NO_DRIVER_CONTROLS = ("Lighting needs SbAe9-Drv 0.15.3 or newer (on 0.15.1 and 0.15.2, with "
                      "its ae5_led=1 option); without it the driver leaves the LEDs alone.")
HINT_OURS = ("Lighting on SbAe9-Drv (experimental). The app sends the motions to the card, "
             "so they run while the app runs.")
HINT_CA0132 = ("Lighting for the AE-5's LED strip, through the kernel's ca0132 driver "
               "(experimental). Static colours only: each change briefly reprograms the card's "
               "audio path, so the strip changes only when you change it here.")


# --- colours ------------------------------------------------------------------------
def rgb(hex_color):
    c = QColor(hex_color)
    return (c.red(), c.green(), c.blue())


def rgba(hex_color):
    c = QColor(hex_color)
    return (c.red(), c.green(), c.blue(), c.alpha())


def color_name(hex_color):
    """A colour as kept: #rrggbb, or #aarrggbb when it has its own alpha."""
    c = QColor(hex_color)
    return c.name(QColor.HexArgb) if c.alpha() < 255 else c.name()


def hex_of(color):
    return "#%02x%02x%02x" % tuple(color)


def muldiv(v, num, den):
    """v * num / den rounded to the nearest, halves up (v, num >= 0)."""
    return (2 * v * num + den) // (2 * den)


def with_alpha(hex_color):
    """A colour's (r, g, b) with its alpha put in: each channel * alpha / 255."""
    r, g, b, a = rgba(hex_color)
    return tuple(muldiv(v, a, 255) for v in (r, g, b))


def shown(hex_color):
    """A colour as the LEDs show it at full brightness, #rrggbb."""
    return hex_of(with_alpha(hex_color))


def scaled(color, brightness):
    """A colour at `brightness` percent: each channel * brightness / 100, rounded."""
    return tuple(muldiv(v, brightness, 100) for v in color)


def _trunc_div(a, b):
    """a / b truncated toward zero (b > 0)."""
    return a // b if a >= 0 else -(-a // b)


def fade(a, b, j, steps):
    """Step j of `steps` from colour a to b: c = a + trunc((b - a) * j / steps)."""
    return tuple(x + _trunc_div((y - x) * j, steps) for x, y in zip(a, b))


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


# --- speeds -------------------------------------------------------------------------
def period(bpm):
    """A speed's period in ms: 60000 / bpm; DEFAULT_PERIOD for none set."""
    return 60000 // bpm if bpm else DEFAULT_PERIOD


def speed_label(bpm):
    """A speed as the Speed box shows it."""
    name = next((s for s, b in SPEED_BPM.items() if b == bpm and s in SPEEDS), None)
    if name:
        return name
    return "Default" if not bpm else f"{bpm} bpm"


def _clean_speed(v):
    """A stored speed as bpm (None: none set); the 0.30 app kept names."""
    if isinstance(v, str):
        return SPEED_BPM.get(v, False)
    if v is None or (isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_BPM):
        return v
    return False        # not a speed


# --- the motions' frames ------------------------------------------------------------
def n_colors(motion, zone=EXTERNAL):
    """How many colours a motion takes on a zone."""
    if motion in FIXED_COLORS:
        return 0
    if motion == SOLO:
        return 1
    if motion == GRADIENT:
        return 2
    return GROUPS[zone if zone in ZONES else EXTERNAL]


def default_colors(motion, zone=EXTERNAL):
    if motion in FIXED_COLORS:
        return []
    if motion == SOLO:
        return [SOLO_COLOR]
    if motion == GRADIENT:
        return list(GRADIENT_COLORS)
    return list(GROUP_COLORS[zone if zone in ZONES else EXTERNAL])


def in_use(motion, colors, zone=EXTERNAL):
    """The colours a motion uses: the first n_colors() of the list, the
    motion's defaults for any missing."""
    k = n_colors(motion, zone)
    cols = list(colors[:k])
    return cols + default_colors(motion, zone)[len(cols):k]


def spread(cols, n):
    """L colours laid over n LEDs: blocks of n // L LEDs in order, the
    leftover LEDs taking the last colour. (Fewer LEDs than colours, only
    on a short ca0132 strip: the first n colours.)"""
    blk = max(1, n // len(cols))
    out = [c for c in cols for _ in range(blk)][:n]
    return out + [cols[-1]] * (n - len(out))


def hue_table(n):
    """Cycle's rainbow: H evenly spaced hues around a 1536-step colour wheel
    (red, yellow, green, cyan, blue, magenta), H = n, or n rounded down to a
    multiple of 6 from 6 LEDs up."""
    h = (n // 6) * 6 if n >= 6 else n
    out = []
    for i in range(h):
        x = i * 1536 // h
        sec, f = (x >> 8) % 6, x & 255
        out.append([(255, f, 0), (255 - f, 255, 0), (0, 255, f), (0, 255 - f, 255),
                    (f, 0, 255), (255, 0, 255 - f)][sec])
    return out


def wave_timing(n, period_ms, bounce=False, p6=1):
    """Wave's (tick ms, in-between frames per LED step). A step is P / span
    (span = n, or n - p6 for Bounce); slower steps get 1, 3 or 9 fades."""
    span = max(1, n - p6) if bounce else n
    step = period_ms // span
    sub = 0 if step < 50 else 1 if step < 200 else 3 if step < 500 else 9
    return max(1, step // (sub + 1)), sub


def wave_p6(n, zone):
    """Bounce's margin: 1 LED on the card, n // 7 (a group) on the strip."""
    return 1 if zone == INTERNAL else max(1, n // 7)


def aurora_columns(n):
    """Aurora's table column for each LED: groups of g LEDs (the largest
    g <= 5 that still makes 5 groups), group k on column k mod 5, the
    leftover LEDs on the last group's column."""
    g = 5
    while g > 1 and n // g < 5:
        g -= 1
    groups = n // g
    col = [k % 5 for k in range(groups) for _ in range(g)]
    last = 4 if groups % 5 == 0 else groups % 5 - 1
    return col + [last] * (n % g)


def motion_tick(motion, n, speed=None, direction=LEFT, zone=EXTERNAL):
    """A motion's tick in ms (its frames' spacing); None for a static look."""
    p = period(speed)
    n = max(1, int(n))
    if motion == CYCLE:
        return max(1, p // n)
    if motion == WAVE:
        return wave_timing(n, p, direction == BOUNCE, wave_p6(n, zone))[0]
    if motion == PULSATE:
        return p % 15 + 15
    if motion == AURORA:
        return AURORA_TICK
    return None


def _cycle(n, ms, p):
    tab = hue_table(n)
    h = len(tab)
    s = ms // max(1, p // n)        # the frame: s + 1 shifts of the start
    # LED k shows the hue fed in k steps ago; before the first n steps the
    # start's own hues (the table laid from LED n-1 back) are still passing
    return [tab[(s - k) % h] if k <= s else tab[(n - k + s) % h] for k in range(n)]


def _wave(pal, n, ms, p, direction, p6):
    bounce = direction == BOUNCE
    tick, sub = wave_timing(n, p, bounce, p6)
    per = sub + 1                   # ticks per LED step
    q = ms // tick
    black = (0, 0, 0)
    if bounce:
        # the laid-out colours rotate toward LED n-1 for `span` steps, then
        # back; each step: `sub` fades toward the next position, then the move
        span = max(1, n - p6)
        if q == 0:
            return list(pal)
        half, r = divmod(q - 1, span * per)
        unit, ph = divmod(r, per)
        up = half % 2 == 0
        pos = unit if up else span - unit
        if ph == sub:               # the move
            pos += 1 if up else -1
            return [pal[(i - pos) % n] for i in range(n)]
        fr = [pal[(i - pos) % n] for i in range(n)]
        if up:
            return [fade(fr[i], fr[i - 1], ph + 1, per) for i in range(n)]
        return [fade(fr[i], fr[(i + 1) % n], ph + 1, per) for i in range(n)]
    # Left / Right: dark at first, one palette colour fed in per step, then
    # `sub` fades of every LED toward its neighbour on the way in
    if q == 0:
        return [black] * n
    m, ph = divmod(q - 1, per)
    fed = m + 1
    fr = [pal[(fed - 1 - k) % n] if k < fed else black for k in range(n)]
    if direction == RIGHT:
        fr = fr[::-1]
    if ph == 0:
        return fr
    if direction == RIGHT:
        return [fade(fr[i], fr[(i + 1) % n], ph, per) for i in range(n)]
    return [fade(fr[i], fr[i - 1], ph, per) for i in range(n)]


def _pulsate(leds, ms, p):
    tick = p % 15 + 15
    half = max(1, p // (2 * tick))
    c = (ms // tick) % (2 * half)
    level = c if c < half else 2 * half - c
    return [tuple(v * level // half for v in col) for col in leds]


def _aurora(n, ms, p):
    q = ms // AURORA_TICK
    frames = (p - 1) // AURORA_TICK + 2        # per slot: the fade, then the next slot's colour
    s, k = divmod(q, frames)
    slot, nxt = s % AURORA_SLOTS, (s + 1) % AURORA_SLOTS
    x = min(k * AURORA_TICK, p)
    return [fade(AURORA_TABLE[slot][c], AURORA_TABLE[nxt][c], x, p) for c in aurora_columns(n)]


def _ms(t):
    return int(math.floor(max(0.0, t) * 1000 + 1e-6))


def frame(motion, colors, n, t=0.0, speed=None, direction=LEFT, zone=EXTERNAL):
    """The n LEDs (r, g, b) of `motion` at `t` seconds since it began, at
    full brightness (each colour's alpha put in). `speed`: bpm (None: none
    set); `zone`: the card's LEDs or the strip (colours per group, Bounce's
    margin)."""
    zone = zone if zone in ZONES else EXTERNAL
    n = max(1, int(n))
    ms, p = _ms(t), period(speed)
    pal = [with_alpha(c) for c in in_use(motion, colors, zone)]
    if motion == CYCLE:
        return _cycle(n, ms, p)
    if motion == AURORA:
        return _aurora(n, ms, p)
    if motion == GRADIENT:
        a, b = pal[0], pal[1]
        return [_mix(a, b, i / (n - 1) if n > 1 else 0.0) for i in range(n)]
    leds = spread(pal, n)
    if motion == WAVE:
        return _wave(leds, n, ms, p, direction if direction in DIRECTIONS else LEFT,
                     wave_p6(n, zone))
    if motion == PULSATE:
        return _pulsate(leds, ms, p)
    return leds                     # Solo, Mood


# --- state and settings -----------------------------------------------------------
def default_zone(zone):
    """A fresh zone: the factory default, Cycle with no speed set."""
    z = {"on": True, "profile": PERSONAL, "motion": FACTORY_MOTION, "speed": None,
         "direction": LEFT, "colors": default_colors(FACTORY_MOTION, zone), "brightness": 100,
         "memory": {}}
    if zone == EXTERNAL:
        z["count"] = DEFAULT_COUNT
    z["personal"] = look(z)
    return z


def reset_zone(z, zone):
    """Back to the factory default (the strip, on a new LED count): Cycle,
    no speed set, Left, every motion's colours forgotten. Keeps the
    switch, brightness and count."""
    for k in ("motion", "speed", "direction", "colors", "memory"):
        z[k] = copy.deepcopy(default_zone(zone)[k])


def look(z):
    """A zone's look: what a profile holds."""
    return {"motion": z["motion"], "speed": z["speed"], "direction": z["direction"],
            "colors": list(z["colors"])}


def switch_motion(z, motion, zone):
    """Another motion on a zone: each motion keeps its own colours and speed."""
    if motion == z["motion"]:
        return
    z.setdefault("memory", {})[z["motion"]] = {"colors": list(z["colors"]), "speed": z["speed"]}
    kept = z["memory"].get(motion) or {}
    z["motion"] = motion
    z["colors"] = in_use(motion, kept.get("colors") or [], zone)
    z["speed"] = kept.get("speed")


# The original AE-5 (not the Plus) has its five card LEDs the other way
# round: every motion's card frame is sent reversed there, except Aurora's.
# The strip and the AE-5 Plus are never reversed.
AE5_ORIGINAL = 0x0051


def mirrored_card():
    """The managed card is the original AE-5 (PCI subsystem 0x0051)."""
    b = C.board()
    return b is not None and b.key == "ae5" and b.subsystem == AE5_ORIGINAL


def apply_look(z, lk, zone):
    """A profile's look on a zone: its motion, colours, speed and direction."""
    switch_motion(z, lk["motion"], zone)
    if lk.get("colors"):
        z["colors"] = in_use(lk["motion"], lk["colors"], zone)
    z["speed"] = lk.get("speed")
    if lk.get("direction") in DIRECTIONS:
        z["direction"] = lk["direction"]


def _valid_colors(cols):
    return (isinstance(cols, list) and cols
            and all(isinstance(c, str) and QColor(c).isValid() for c in cols))


def _clean_look(d, into):
    if not isinstance(d, dict):
        return into
    if d.get("motion") == "Rainbow":              # the 0.30 app's: the Wave Rainbow profile
        into.update(profile_look(builtin("Wave Rainbow"), EXTERNAL))
        return into
    if d.get("motion") in MOTIONS + (GRADIENT,):
        into["motion"] = d["motion"]
    if "speed" in d and _clean_speed(d["speed"]) is not False:
        into["speed"] = _clean_speed(d["speed"])
    direction = OLD_DIRECTIONS.get(d.get("direction"), d.get("direction"))
    if direction in DIRECTIONS:
        into["direction"] = direction
    if _valid_colors(d.get("colors")):
        into["colors"] = [color_name(c) for c in d["colors"][:7]]
    return into


def _clean_memory(d):
    out = {}
    if not isinstance(d, dict):
        return out
    for motion, m in d.items():
        if motion in MOTIONS + (GRADIENT,) and isinstance(m, dict):
            kept = {"colors": [], "speed": None}
            if _valid_colors(m.get("colors")):
                kept["colors"] = [color_name(c) for c in m["colors"][:7]]
            if _clean_speed(m.get("speed")) is not False:
                kept["speed"] = _clean_speed(m.get("speed"))
            out[motion] = kept
    return out


def load_state(settings):
    """settings["lighting"] as the page's state. Reads the first version's
    {"mode", "colors", "brightness"} (the ca0132 strip) as the External zone."""
    st = {"on": True, "zone": None, "zones": {z: default_zone(z) for z in ZONES},
          "profiles": [], "presets": []}
    saved = settings["lighting"]
    if not isinstance(saved, dict) or not saved:        # nothing kept yet: the factory's
        return st
    ext = st["zones"][EXTERNAL]
    if "zones" not in saved:                      # the first version
        mode = saved.get("mode")
        if mode == "off":
            st["on"] = False
        ext["motion"] = GRADIENT if mode == "gradient" else SOLO
        cols = saved.get("colors")
        if _valid_colors(cols):
            cols = [color_name(c) for c in cols[:7]]
            ext["colors"] = list(cols)
            ext["memory"] = {m: {"colors": list(cols), "speed": None} for m in (SOLO, GRADIENT)}
        else:
            ext["colors"] = default_colors(ext["motion"], EXTERNAL)
        b = saved.get("brightness")
        if isinstance(b, int) and 0 <= b <= 100:
            ext["brightness"] = b
        ext["personal"] = look(ext)
        return st
    st["on"] = bool(saved.get("on", True))
    if saved.get("zone") in ZONES:
        st["zone"] = saved["zone"]
    for zone in ZONES:
        d = (saved.get("zones") or {}).get(zone)
        if not isinstance(d, dict):
            continue
        z = st["zones"][zone]
        _clean_look(d, z)
        z["memory"] = _clean_memory(d.get("memory"))
        z["on"] = bool(d.get("on", True))
        if isinstance(d.get("profile"), str):
            z["profile"] = d["profile"]
        b = d.get("brightness")
        if isinstance(b, int) and 0 <= b <= 100:
            z["brightness"] = b
        n = d.get("count")
        if zone == EXTERNAL and isinstance(n, int) and 1 <= n <= C.LED_STRIP_MAX:
            z["count"] = n
        z["personal"] = _clean_look(d.get("personal"), look(z))
    for p in saved.get("profiles") or []:
        if isinstance(p, dict) and isinstance(p.get("name"), str) and p["name"].strip():
            st["profiles"].append(dict(_clean_look(p, look(default_zone(EXTERNAL))),
                                       name=p["name"].strip()))
    st["presets"] = [QColor(c).name() for c in (saved.get("presets") or [])
                     if isinstance(c, str) and QColor(c).isValid()][:MAX_USER_PRESETS]
    return st


def save_state(settings, st):
    ext = st["zones"][EXTERNAL]
    out = copy.deepcopy({k: st[k] for k in ("on", "zone", "zones", "profiles", "presets")})
    # the first version's keys too (an older app reads the strip from them)
    out["mode"] = ("off" if not st["on"] else "gradient" if ext["motion"] == GRADIENT
                   else "single")
    out["colors"] = [shown(c) for c in in_use(GRADIENT, ext["colors"] or [SOLO_COLOR])]
    out["brightness"] = ext["brightness"]
    settings["lighting"] = out


def builtin(name):
    return next((p for p in BUILTIN if p["name"] == name), None)


def profile_look(p, zone):
    """A profile's look for a zone: a built-in's half for it, or a user's own."""
    lk = p.get(zone) if zone in p else p
    return {"motion": lk["motion"], "speed": lk.get("speed"), "direction": lk.get("direction"),
            "colors": list(lk.get("colors") or [])}


# --- the page's availability --------------------------------------------------------
def offered(card):
    """The Lighting page: on our driver an AE-5 whose driver has the master
    control; on ca0132 the model's "lighting" feature (the AE-5). Never the
    AE-9 or the AE-7."""
    if C.on_our_driver():
        # only once the driver has lighting: the master and a zone's colours
        return (C.board() is not None and C.model().key == "ae5" and card is not None
                and card.has(CONTROLS["master"])
                and (card.has(CONTROLS["internal_colors"]) or card.has(CONTROLS["external_colors"])))
    return bool(C.feature("lighting", True))


# --- the motion engine (our driver) -------------------------------------------------
class LightingEngine(QObject):
    """Sends the motions' frames to our driver's Colors controls, on each
    motion's own ticks (at most one frame every MIN_FRAME_MS), and only
    frames that changed. Owned by the app (ctx.lighting): runs with the page
    closed. Nothing on ca0132. Stops when the card goes, on stop() (app
    close), and for a zone when its switch or the master is off (hide()).

    show(zone, z): a zone's look now (one frame) and, for a motion, on every
    tick. z: {"motion", "speed", "direction", "colors", "n", "scale"}; scale:
    the brightness percent to put in the colours.

    A motion's time is the wall clock since it began (clock(), monotonic),
    not a count of ticks: a late tick shows the right frame, so the motions
    keep their speed when the machine is busy. Tests replace clock."""
    frame_shown = Signal(str, list)
    autorun = True          # tests: False, and tick() by hand
    clock = staticmethod(time.monotonic)

    def __init__(self, card, settings, parent=None):
        super().__init__(parent)
        self.card, self.settings = card, settings
        # its frames come back as events: no page needs to hear of them
        card.quiet.update({CONTROLS["internal_colors"], CONTROLS["external_colors"]})
        self.zones = {}
        self.sent = {}          # zone: the last frame written
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)          # set to the next frame each time
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        card.connection_changed.connect(self._on_connection)
        QTimer.singleShot(0, self.resume)

    def active(self):
        return (C.on_our_driver() and self.card.present and self.card.has(CONTROLS["master"]))

    def animating(self):
        return [zone for zone, z in self.zones.items() if z["motion"] not in STATIC]

    def tick_of(self, zone):
        z = self.zones[zone]
        return motion_tick(z["motion"], z["n"], z["speed"], z["direction"], zone)

    def next_delay(self):
        """ms to the next frame of the running motions (None: none runs):
        the next tick of the soonest, but never under MIN_FRAME_MS for a
        motion that ticks faster (its frames in between are skipped)."""
        delays = []
        for zone in self.animating():
            tick = self.tick_of(zone)
            ms = _ms(self.time_of(zone))
            d = (ms // tick + 1) * tick - ms
            delays.append(max(d, MIN_FRAME_MS) if tick < MIN_FRAME_MS else d)
        return min(delays, default=None)

    def show(self, zone, z):
        if not self.active():
            self.stop()
            return
        z = dict(z)
        old = self.zones.get(zone)
        # a new motion starts from its beginning; other changes (colours,
        # speed, brightness) carry on where it is
        z["t0"] = old["t0"] if old and old["motion"] == z["motion"] else self.clock()
        self.zones[zone] = z
        self._push(zone, force=True)
        self._run()

    def hide(self, zone):
        self.zones.pop(zone, None)
        self.sent.pop(zone, None)
        self._run()

    def stop(self):
        self.zones.clear()
        self.sent.clear()
        self.timer.stop()

    def _run(self):
        delay = self.next_delay()
        if delay is not None and self.autorun:
            self.timer.start(delay + 1)         # just past the tick
        else:
            self.timer.stop()

    def tick(self):
        """One frame of every running motion, where it changed."""
        if not self.active():
            self.stop()
            return
        for zone in self.animating():
            self._push(zone)
        self._run()

    def time_of(self, zone):
        """Seconds since the zone's motion began."""
        return max(0.0, self.clock() - self.zones[zone]["t0"])

    def frame_of(self, zone):
        z = self.zones[zone]
        leds = frame(z["motion"], z["colors"], z["n"], self.time_of(zone), z["speed"],
                     z["direction"], zone)
        if z.get("scale") is not None:
            leds = [scaled(c, z["scale"]) for c in leds]
        return leds

    def _push(self, zone, force=False):
        leds = self.frame_of(zone)
        if not force and self.sent.get(zone) == leds:
            return
        self.sent[zone] = leds
        out = leds
        if zone == INTERNAL and self.zones[zone]["motion"] != AURORA and mirrored_card():
            out = list(reversed(leds))
        self.card.set_led_colors(ctl(zone, "colors"), out)
        self.frame_shown.emit(zone, leds)

    def _on_connection(self, present):
        if present:
            self.resume()
        else:
            self.stop()

    def resume(self):
        """The remembered motions, when the card is (back) on our driver and
        its switches are on: only moving ones, and only a zone the user has
        set (not a fresh zone's factory Cycle), so a static look or a
        default is never written by just starting the app."""
        if not self.active():
            self.stop()
            return
        backend = OurDriverLighting(self.card, self)
        saved = self.settings["lighting"]
        kept = saved.get("zones") if isinstance(saved, dict) else None
        kept = kept if isinstance(kept, dict) else {}
        st = load_state(self.settings)
        backend.read(st)
        if not st["on"]:
            return
        for zone, cap in backend.caps()["zones"].items():
            z = st["zones"][zone]
            if (zone in kept and cap["colors"] and z["on"] and z["motion"] not in STATIC
                    and zone not in self.zones):
                self.show(zone, backend.engine_zone(zone, z))


# --- the two drivers ----------------------------------------------------------------
class OurDriverLighting:
    """Our driver: each zone's switch and (External) count are controls;
    its colours are frames from the engine, brightness put in them."""
    kind = "ours"
    hint = HINT_OURS
    motions = MOTIONS
    count_range = COUNT_RANGE

    def __init__(self, card, engine):
        self.card, self.engine = card, engine

    def has(self, zone, what):
        return self.card.has(ctl(zone, what))

    def caps(self):
        zones = {}
        for zone in ZONES:
            colors = self.card.has_bytes(ctl(zone, "colors"))
            cap = {"switch": self.has(zone, "switch"), "colors": colors,
                   "brightness": colors,
                   "count": zone == EXTERNAL and self.has(zone, "count"),
                   "motions": MOTIONS if colors else (), "gradient": False,
                   "direction": colors,
                   "leds": INTERNAL_LEDS if zone == INTERNAL else C.LED_STRIP_MAX}
            if cap["switch"] or cap["colors"] or cap["count"]:
                zones[zone] = cap
        master = self.card.has(CONTROLS["master"])
        return {"master": master, "zones": zones if master else {}, "missing": NO_DRIVER_CONTROLS}

    def driver_brightness(self, zone):
        """The card's LEDs on a driver with LED Brightness: the page's
        brightness is that control, not put in the colours."""
        return zone == INTERNAL and self.card.has(CONTROLS["brightness"])

    def read(self, st, first=False):
        """The switches, count and brightness from the card. Never writes
        (see fix_count)."""
        st["on"] = bool(self.card.get(CONTROLS["master"], st["on"]))
        if self.driver_brightness(INTERNAL):
            b = self.card.get(CONTROLS["brightness"])
            if isinstance(b, int):
                st["zones"][INTERNAL]["brightness"] = max(0, min(b, 100))
        for zone in ZONES:
            z = st["zones"][zone]
            if self.has(zone, "switch"):
                z["on"] = bool(self.card.get(ctl(zone, "switch"), z["on"]))
            if zone == EXTERNAL and self.has(zone, "count"):
                n = self.card.get(ctl(zone, "count"))
                if isinstance(n, int) and n >= 1:
                    z["count"] = max(COUNT_RANGE[0], min(n, COUNT_RANGE[1]))

    def fix_count(self):
        """A strip count below the page's range on the card (another tool's
        1-9): set it to the lowest, so the card lights as many LEDs as the
        frames are made for. Only from the page, never at the app's start."""
        if not self.has(EXTERNAL, "count"):
            return
        n = self.card.get(ctl(EXTERNAL, "count"))
        if isinstance(n, int) and 1 <= n < COUNT_RANGE[0]:
            self.card.set(ctl(EXTERNAL, "count"), COUNT_RANGE[0])

    def count(self, z, zone):
        return INTERNAL_LEDS if zone == INTERNAL else z.get("count", DEFAULT_COUNT)

    def engine_zone(self, zone, z):
        return {"motion": z["motion"], "speed": z["speed"], "direction": z["direction"],
                "colors": list(z["colors"]), "n": self.count(z, zone),
                "scale": None if self.driver_brightness(zone) else z["brightness"]}

    def apply(self, st, zones):
        """Write the user's change: the master, and each zone's switch,
        count, and colours (through the engine)."""
        self.card.set(CONTROLS["master"], bool(st["on"]))
        for zone in zones:
            z = st["zones"][zone]
            if self.has(zone, "switch"):
                self.card.set(ctl(zone, "switch"), bool(z["on"]))
            if zone == EXTERNAL and self.has(zone, "count"):
                self.card.set(ctl(zone, "count"), int(z["count"]))
            if self.driver_brightness(zone):
                self.card.set(CONTROLS["brightness"], int(z["brightness"]))
            if st["on"] and z["on"] and self.card.has_bytes(ctl(zone, "colors")):
                self.engine.show(zone, self.engine_zone(zone, z))
            else:
                self.engine.hide(zone)


class Ca0132Lighting:
    """The kernel's ca0132 driver: the strip only (External), static frames
    written by the app. The master switch off is a dark frame; brightness is
    in the colours."""
    kind = "ca0132"
    hint = HINT_CA0132
    motions = CA0132_MOTIONS
    count_range = (1, C.LED_STRIP_MAX)

    def __init__(self, card):
        self.card = card

    def caps(self):
        ok = self.card.has_strip()
        missing = NO_BYTES if self.card.has(C.LED_STRIP) and not ok else NO_CONTROLS
        zones = {EXTERNAL: {"switch": False, "colors": True, "brightness": True,
                            "count": self.card.has(C.LED_STRIP_COUNT), "motions": (),
                            "gradient": True, "direction": False,
                            "leds": C.LED_STRIP_MAX}} if ok else {}
        return {"master": ok, "zones": zones, "missing": missing}

    def led_count(self):
        n = self.card.get(C.LED_STRIP_COUNT)
        return n if isinstance(n, int) and 1 <= n <= C.LED_STRIP_MAX else C.LED_STRIP_MAX

    def count(self, z, zone=EXTERNAL):
        return self.led_count()

    def frame_for(self, st, count=None):
        z = st["zones"][EXTERNAL]
        count = max(1, min(C.LED_STRIP_MAX, int(count or self.led_count())))
        if not st["on"]:
            return [(0, 0, 0)] * C.LED_STRIP_MAX
        motion = z["motion"] if z["motion"] in STATIC else SOLO
        lit = [scaled(c, z["brightness"]) for c in frame(motion, z["colors"], count)]
        return lit + [(0, 0, 0)] * (C.LED_STRIP_MAX - count)

    def read(self, st, first=False):
        """The count, and on the first read what the strip shows: the
        remembered look if it's that, else a guess from its colours."""
        z = st["zones"][EXTERNAL]
        if z["motion"] not in STATIC:           # a motion from our driver: a still here
            switch_motion(z, SOLO, EXTERNAL)
        count = self.led_count()
        z["count"] = count
        if not first:
            return
        leds = self.card.strip_colors()
        if leds is None:
            return
        if self.frame_for(st, count)[:count] == leds[:count]:
            return
        lit = leds[:count]
        if not any(any(c) for c in lit):
            st["on"] = False
            return
        st["on"] = True
        z["brightness"] = 100           # the colours read are as bright as they show
        if all(c == lit[0] for c in lit):
            switch_motion(z, SOLO, EXTERNAL)
            z["colors"] = [hex_of(lit[0])]
        else:
            switch_motion(z, GRADIENT, EXTERNAL)
            z["colors"] = [hex_of(lit[0]), hex_of(lit[-1])]
        z["profile"] = PERSONAL
        z["personal"] = look(z)

    def apply(self, st, zones):
        z = st["zones"][EXTERNAL]
        if self.card.has(C.LED_STRIP_COUNT):
            self.card.set(C.LED_STRIP_COUNT, int(z.get("count", DEFAULT_COUNT)))
        self.card.set_strip_colors(self.frame_for(st))




# --- widgets ------------------------------------------------------------------------
def _swatch_style(hex_color, radius, selected=False):
    border = "2px solid palette(highlight)" if selected else "1px solid rgba(128,128,128,0.6)"
    return (f"QPushButton{{background:{hex_color};border:{border};border-radius:{radius}px;"
            "padding:0;}")


class ColorWheel(QWidget):
    """Hue around, saturation out from the middle (full value): click or drag."""
    picked = Signal(str)

    def __init__(self, size=150):
        super().__init__()
        self.setFixedSize(size, size)
        self.setCursor(Qt.CrossCursor)
        self.color = QColor("#ffffff")

    def set_color(self, hex_color):
        self.color = QColor(hex_color)
        self.update()

    def _geom(self):
        r = min(self.width(), self.height()) / 2 - 4
        return QPointF(self.width() / 2, self.height() / 2), r

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c, r = self._geom()
        hue = QConicalGradient(c, 0)
        for i in range(13):
            hue.setColorAt(i / 12, QColor.fromHsvF((i / 12) % 1.0, 1, 1))
        p.setPen(Qt.NoPen)
        p.setBrush(hue)
        p.drawEllipse(c, r, r)
        white = QRadialGradient(c, r)
        white.setColorAt(0, QColor(255, 255, 255, 255))
        white.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(white)
        p.drawEllipse(c, r, r)
        h, s = max(0.0, self.color.hsvHueF()), self.color.hsvSaturationF()
        a = h * 2 * math.pi
        m = QPointF(c.x() + math.cos(a) * s * r, c.y() - math.sin(a) * s * r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#000000"), 3))
        p.drawEllipse(m, 6, 6)
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.drawEllipse(m, 6, 6)

    def color_at(self, x, y):
        c, r = self._geom()
        dx, dy = x - c.x(), c.y() - y
        s = min(1.0, math.hypot(dx, dy) / r)
        h = (math.atan2(dy, dx) / (2 * math.pi)) % 1.0
        return QColor.fromHsvF(h, s, 1.0).name()

    def _pick(self, e):
        pos = e.position()
        hex_color = self.color_at(pos.x(), pos.y())
        self.set_color(hex_color)
        self.picked.emit(hex_color)

    def mousePressEvent(self, e):
        self._pick(e)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.LeftButton:
            self._pick(e)


class StripPreview(QWidget):
    """Rows of round swatches, one per LED: [(caption, [(r, g, b)...])]."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(240)

    def set_rows(self, rows):
        if rows != self.rows:
            self.rows = rows
            self.updateGeometry()
            self.update()

    def _layout(self, width):
        """[(caption y, [(x, y, d)])] and the height."""
        out, y = [], 0
        for _cap, leds in self.rows:
            d = 18 if len(leds) <= 10 else 12
            gap = 6 if d == 18 else 4
            per = max(1, int((width + gap) // (d + gap)))
            cap_y = y
            y += 18
            dots = []
            for i in range(len(leds)):
                row, col = divmod(i, per)
                dots.append((col * (d + gap), y + row * (d + gap), d))
            y += ((len(leds) - 1) // per + 1) * (d + gap) + 10
            out.append((cap_y, dots))
        return out, y

    def sizeHint(self):
        return QSize(300, max(40, self._layout(300)[1]))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return max(40, self._layout(w)[1])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lay, _h = self._layout(self.width())
        for (cap, leds), (cap_y, dots) in zip(self.rows, lay):
            p.setPen(self.palette().color(self.foregroundRole()))
            p.drawText(QRectF(0, cap_y, self.width(), 16), Qt.AlignLeft | Qt.AlignVCenter, cap)
            p.setPen(QPen(QColor(128, 128, 128, 150), 1))
            for (x, y, d), c in zip(dots, leds):
                p.setBrush(QColor(*c))
                p.drawEllipse(QRectF(x + 0.5, y + 0.5, d - 1, d - 1))


def _small_button(text, tip):
    b = QPushButton(text)
    b.setFixedSize(28, 28)
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(tip)
    b.setStyleSheet("QPushButton{padding:0;font-size:16px;font-weight:600;}")
    return b


def _labelled(text, w):
    box = QWidget()
    v = QVBoxLayout(box)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(6)
    v.addWidget(label(text, "muted"))
    v.addWidget(w)
    return box


class LightingPage(Page):
    title = "Lighting"

    def __init__(self, ctx):
        super().__init__(ctx)
        self.engine = ctx.lighting
        self.backend = None
        self.caps = {"master": False, "zones": {}, "missing": ""}
        self._loaded = False
        self.state = load_state(ctx.settings)
        self.sel = 0                      # the palette colour being edited
        self._pending = set()
        self._push = Throttle(self._write, WRITE_MS)
        self._push.timer.setParent(self)        # goes with the page
        # after the last write of a burst (connected after the Throttle's own
        # write): read the card again, now that it holds every change
        self._push.timer.timeout.connect(self.refresh)
        self._shown_chips = None
        self._shown_profiles = None
        self.engine.frame_shown.connect(self._on_frame)

        # title row: the master switch; at the right, the zone's switch and picker
        self.master = ToggleSwitch()
        self.master.setToolTip("All lighting on/off")
        self.master.toggled.connect(self._master_toggled)
        row = self.header("Lighting", switch=self.master)
        self.zone_switch = ToggleSwitch()
        self.zone_switch.setToolTip("This zone's lighting on/off")
        self.zone_switch.toggled.connect(self._zone_toggled)
        row.addWidget(self.zone_switch)
        self.zone_pick = QComboBox()
        for zone in ZONES:
            self.zone_pick.addItem(ZONE_LABELS[zone], zone)
        self.zone_pick.setMinimumWidth(140)
        self.zone_pick.currentIndexChanged.connect(self._zone_picked)
        row.addWidget(self.zone_pick)

        self.missing = label("", "muted", wrap=True)
        self.lay.addWidget(self.missing)

        self.body = QWidget()
        hb = QHBoxLayout(self.body)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(16)
        self.box = QFrame()
        self.box.setObjectName("card")
        left = QVBoxLayout(self.box)
        left.setContentsMargins(22, 18, 22, 18)
        left.setSpacing(16)
        hb.addWidget(self.box, 3)

        # profile
        self.profile = QComboBox()
        self.profile.setMinimumWidth(200)
        self.profile.activated.connect(self._profile_picked)
        self.add_profile = _small_button("+", "Save these settings as a profile")
        self.add_profile.clicked.connect(self._save_profile)
        self.del_profile = _small_button("−", "Delete this profile")
        self.del_profile.clicked.connect(self._delete_profile)
        pr = QWidget()
        prl = QHBoxLayout(pr)
        prl.setContentsMargins(0, 0, 0, 0)
        prl.setSpacing(8)
        prl.addWidget(self.profile)
        prl.addWidget(self.add_profile)
        prl.addWidget(self.del_profile)
        prl.addStretch()
        left.addWidget(_labelled("Profile", pr))

        # motion, speed, direction (our driver); the ca0132 strip's style
        mr = QHBoxLayout()
        mr.setSpacing(14)
        self.motion = QComboBox()
        self.motion.addItems(MOTIONS)
        self.motion.activated.connect(lambda i: self._look_changed(motion=MOTIONS[i]))
        self.speed = QComboBox()
        self._speeds = []                 # the Speed box's bpm, item by item
        self.speed.activated.connect(lambda i: self._look_changed(speed=self._speeds[i]))
        self.direction = QComboBox()
        self.direction.addItems(DIRECTIONS)
        self.direction.activated.connect(lambda i: self._look_changed(direction=DIRECTIONS[i]))
        self.motion_w = _labelled("Motion", self.motion)
        self.speed_w = _labelled("Speed", self.speed)
        self.direction_w = _labelled("Direction", self.direction)
        self.style = Segmented(list(CA0132_MOTIONS),
                               labels={SOLO: "Single colour", MOOD: "Mood", GRADIENT: "Gradient"})
        self.style.selected.connect(lambda m: self._look_changed(motion=m))
        self.style_w = _labelled("Style", self.style)
        for w in (self.motion_w, self.speed_w, self.direction_w, self.style_w):
            mr.addWidget(w)
        mr.addStretch()
        left.addLayout(mr)

        # colours: the motion's palette, then the editor for the picked one
        self.chips_row = QHBoxLayout()
        self.chips_row.setSpacing(8)
        self.chips = []
        chips_box = QWidget()
        cbl = QHBoxLayout(chips_box)
        cbl.setContentsMargins(0, 0, 0, 0)
        cbl.setSpacing(8)
        cbl.addLayout(self.chips_row)
        cbl.addStretch()
        self.colors_w = _labelled("Colours", chips_box)
        left.addWidget(self.colors_w)

        ed = QHBoxLayout()
        ed.setSpacing(20)
        fields = QGridLayout()
        fields.setHorizontalSpacing(10)
        fields.setVerticalSpacing(10)
        self.current = QPushButton()
        self.current.setFixedSize(56, 56)
        self.current.setEnabled(False)
        fields.addWidget(self.current, 0, 0, 2, 1, Qt.AlignBottom)
        self.r, self.g, self.b = (self._channel(n) for n in "RGB")
        for i, (name, sb) in enumerate(zip("RGB", (self.r, self.g, self.b))):
            fields.addWidget(label(name, "muted"), 0, 1 + i, Qt.AlignHCenter | Qt.AlignBottom)
            fields.addWidget(sb, 1, 1 + i)
        fields.addWidget(label("Hex", "muted"), 0, 4, Qt.AlignLeft | Qt.AlignBottom)
        self.hex = QLineEdit()
        self.hex.setFixedWidth(90)
        self.hex.setMaxLength(7)
        self.hex.editingFinished.connect(self._hex_edited)
        fields.addWidget(self.hex, 1, 4)
        self.presets_row = QHBoxLayout()
        self.presets_row.setSpacing(8)
        self.preset_buttons = []
        self.add_preset = _small_button("+", "Keep this colour here")
        self.add_preset.clicked.connect(self._add_preset)
        pv = QHBoxLayout()
        pv.setSpacing(8)
        pv.addLayout(self.presets_row)
        pv.addWidget(self.add_preset)
        pv.addStretch()
        fields.addLayout(pv, 2, 0, 1, 6)
        fields.setColumnStretch(5, 1)
        fv = QVBoxLayout()
        fv.addLayout(fields)
        fv.addStretch()
        ed.addLayout(fv, 1)
        self.wheel = ColorWheel()
        self.wheel.picked.connect(self._color_picked)
        ed.addWidget(self.wheel, 0, Qt.AlignTop)
        self.editor_w = QWidget()
        self.editor_w.setLayout(ed)
        left.addWidget(self.editor_w)

        # brightness: the value in a fixed-width label, clear of the slider's end
        br = QHBoxLayout()
        br.setSpacing(14)
        self.brightness = QSlider(Qt.Horizontal)
        self.brightness.setRange(0, 100)
        self.brightness.setMaximumWidth(320)
        self.brightness.valueChanged.connect(self._brightness_moved)
        br.addWidget(self.brightness, 1)
        self.brightness_lbl = QLabel()
        self.brightness_lbl.setFixedWidth(48)
        self.brightness_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        br.addWidget(self.brightness_lbl)
        br.addStretch()
        bw = QWidget()
        bw.setLayout(br)
        br.setContentsMargins(0, 0, 0, 0)
        self.brightness_w = _labelled("Brightness", bw)
        left.addWidget(self.brightness_w)
        left.addStretch()

        # right: the preview, and the strip's LED count at the bottom right
        side = QFrame()
        side.setObjectName("card")
        sv = QVBoxLayout(side)
        sv.setContentsMargins(22, 18, 22, 18)
        sv.setSpacing(10)
        sv.addWidget(label("Preview", "muted"))
        self.preview = StripPreview()
        sv.addWidget(self.preview)
        self.preview_note = label("", "hint", wrap=True)
        sv.addWidget(self.preview_note)
        sv.addStretch()
        cr = QHBoxLayout()
        cr.setSpacing(6)
        cr.addStretch()
        cr.addWidget(label("LEDs", "muted"))
        self.count_down = _small_button("−", "Fewer LEDs")
        self.count = QSpinBox()
        self.count.setRange(1, C.LED_STRIP_MAX)
        self.count.setButtonSymbols(QSpinBox.NoButtons)   # the theme draws its arrows badly
        self.count.setAlignment(Qt.AlignCenter)
        self.count.setFixedWidth(56)
        self.count.setKeyboardTracking(False)
        self.count.setToolTip("How many LEDs the strip has")
        self.count.valueChanged.connect(self._count_changed)
        self.count_up = _small_button("+", "More LEDs")
        self.count_down.clicked.connect(self.count.stepDown)
        self.count_up.clicked.connect(self.count.stepUp)
        cr.addWidget(self.count_down)
        cr.addWidget(self.count)
        cr.addWidget(self.count_up)
        self.count_w = QWidget()
        self.count_w.setLayout(cr)
        cr.setContentsMargins(0, 0, 0, 0)
        sv.addWidget(self.count_w)
        hb.addWidget(side, 2)
        self.lay.addWidget(self.body)

        self.hint = label("", "hint", wrap=True)
        self.lay.addWidget(self.hint)
        self.lay.addStretch()
        self._show_state()

    def _channel(self, name):
        sb = QSpinBox()
        sb.setRange(0, 255)
        sb.setButtonSymbols(QSpinBox.NoButtons)
        sb.setAlignment(Qt.AlignCenter)
        sb.setFixedWidth(56)
        sb.setKeyboardTracking(False)
        sb.setToolTip(f"{name}, 0-255")
        sb.valueChanged.connect(self._rgb_edited)
        return sb

    # --- what's shown ---------------------------------------------------------------
    def zone(self):
        zones = self.caps["zones"]
        z = self.state["zone"]
        if z in zones:
            return z
        return next(iter(zones), EXTERNAL)

    def z(self):
        return self.state["zones"][self.zone()]

    def cap(self):
        return self.caps["zones"].get(self.zone(), {})

    def colors(self):
        z = self.z()
        return in_use(z["motion"], z["colors"], self.zone())

    def motions(self):
        """The motions this zone can show: on ca0132 only static ones."""
        return self.backend.motions if self.backend else MOTIONS

    def profiles(self):
        """The profiles this zone can show: on ca0132 only static ones."""
        zone, motions = self.zone(), self.motions()
        ok = lambda p: profile_look(p, zone)["motion"] in motions
        return ([p["name"] for p in BUILTIN if ok(p)] + [PERSONAL]
                + [p["name"] for p in self.state["profiles"] if ok(p)])

    def user_profile(self, name):
        return next((p for p in self.state["profiles"] if p["name"] == name), None)

    def _set(self, w, fn, *args):
        w.blockSignals(True)
        fn(*args)
        w.blockSignals(False)

    def _show_state(self):
        st, z, cap = self.state, self.z(), self.cap()
        zone = self.zone()
        self.sel = max(0, min(self.sel, len(self.colors()) - 1))
        moving = z["motion"] not in STATIC
        self.master.setCheckedSilently(st["on"])
        self.zone_switch.setCheckedSilently(z["on"])
        self.zone_switch.setVisible(bool(cap.get("switch")))
        self.zone_pick.setVisible(len(self.caps["zones"]) > 1)
        self._set(self.zone_pick, self.zone_pick.setCurrentIndex, ZONES.index(zone))
        names = self.profiles()
        if names != self._shown_profiles:
            self._shown_profiles = names
            self._set(self.profile, self.profile.clear)
            self._set(self.profile, self.profile.addItems, names)
        name = z["profile"] if z["profile"] in names else PERSONAL
        self._set(self.profile, self.profile.setCurrentIndex, names.index(name))
        self.del_profile.setEnabled(self.user_profile(name) is not None)
        motions = cap.get("motions") or ()
        self.motion_w.setVisible(bool(motions))
        self.speed_w.setVisible(bool(motions))
        self.direction_w.setVisible(bool(cap.get("direction")) and z["motion"] in MOVING)
        self.style_w.setVisible(bool(cap.get("gradient")))
        if z["motion"] in MOTIONS:
            self._set(self.motion, self.motion.setCurrentIndex, MOTIONS.index(z["motion"]))
        self._show_speeds(z["speed"])
        self._set(self.direction, self.direction.setCurrentIndex,
                  DIRECTIONS.index(z["direction"]) if z["direction"] in DIRECTIONS else 0)
        self.style.set_value(z["motion"] if z["motion"] in CA0132_MOTIONS else SOLO)
        # Cycle and Aurora have their own colours: nothing to edit
        cols = self.colors()
        has_colors = bool(cap.get("colors")) and bool(cols)
        self.colors_w.setVisible(has_colors)
        self.editor_w.setVisible(has_colors)
        self._show_chips()
        if cols:
            self._show_color(shown(cols[self.sel]))
        self._show_presets()
        self.brightness_w.setVisible(bool(cap.get("brightness")))
        self._set(self.brightness, self.brightness.setValue, z["brightness"])
        self.brightness_lbl.setText(f"{z['brightness']}%")
        self.count_w.setVisible(bool(cap.get("count")) and zone == EXTERNAL)
        lo, hi = self.backend.count_range if self.backend else COUNT_RANGE
        if (self.count.minimum(), self.count.maximum()) != (lo, hi):
            self._set(self.count, self.count.setRange, lo, hi)
        if not self.count.hasFocus():
            self._set(self.count, self.count.setValue,
                      int(st["zones"][EXTERNAL].get("count", DEFAULT_COUNT)))
        on = st["on"] and z["on"]
        for w in (self.profile, self.add_profile, self.motion, self.direction, self.style,
                  self.colors_w, self.editor_w, self.brightness):
            w.setEnabled(on)
        self.speed.setEnabled(on and moving)
        self._show_preview()

    def _show_speeds(self, bpm):
        """The six speeds, and the zone's own if it's none of them (no speed
        set yet, or a profile's)."""
        values = [SPEED_BPM[s] for s in SPEEDS]
        if bpm not in values:
            values.insert(0, bpm)
        if values != self._speeds:
            self._speeds = values
            self._set(self.speed, self.speed.clear)
            self._set(self.speed, self.speed.addItems, [speed_label(v) for v in values])
        self._set(self.speed, self.speed.setCurrentIndex, values.index(bpm))

    def _show_chips(self):
        cols = self.colors()
        key = (tuple(cols), self.sel)
        if key == self._shown_chips:
            return
        self._shown_chips = key
        for b in self.chips:
            self.chips_row.removeWidget(b)
            b.deleteLater()
        self.chips = []
        for i, c in enumerate(cols):
            b = QPushButton()
            b.setFixedSize(30, 30)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"Colour {i + 1}: {shown(c)}")
            b.setStyleSheet(_swatch_style(shown(c), 6, i == self.sel))
            b.clicked.connect(lambda _=False, i=i: self._chip_picked(i))
            self.chips_row.addWidget(b)
            self.chips.append(b)

    def _show_color(self, hex_color):
        self.current.setStyleSheet(_swatch_style(hex_color, 8))
        r, g, b = rgb(hex_color)
        for sb, v in zip((self.r, self.g, self.b), (r, g, b)):
            self._set(sb, sb.setValue, v)
        if not self.hex.hasFocus():
            self.hex.setText(hex_color)
        self.wheel.set_color(hex_color)

    def _show_presets(self):
        want = list(PRESETS) + [c for c in self.state["presets"] if c not in PRESETS]
        if [b.toolTip() for b in self.preset_buttons] == want:
            return
        for b in self.preset_buttons:
            self.presets_row.removeWidget(b)
            b.deleteLater()
        self.preset_buttons = []
        for p in want:
            b = QPushButton()
            b.setFixedSize(22, 22)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(p)
            b.setStyleSheet(_swatch_style(p, 11))
            b.clicked.connect(lambda _=False, p=p: self._color_picked(p))
            self.presets_row.addWidget(b)
            self.preset_buttons.append(b)
        self.add_preset.setEnabled(len(self.state["presets"]) < MAX_USER_PRESETS)

    def zone_leds(self, zone):
        """What a zone shows (for the preview): the engine's frame when it
        runs the zone, else the look's first frame."""
        st, z = self.state, self.state["zones"][zone]
        n = (self.backend.count(z, zone) if self.backend
             else INTERNAL_LEDS if zone == INTERNAL else z.get("count", DEFAULT_COUNT))
        if not (st["on"] and z["on"]):
            return [(0, 0, 0)] * n
        if self.backend and self.backend.kind == "ours" and zone in self.engine.zones:
            return self.engine.sent.get(zone) or self.engine.frame_of(zone)
        # a still of the look; a moving one a little way in (past Wave's dark start)
        t = 0.0 if z["motion"] in STATIC else 0.5
        leds = frame(z["motion"], z["colors"], n, t, z["speed"], z["direction"], zone)
        return [scaled(c, z["brightness"]) for c in leds]

    def _show_preview(self):
        rows = []
        for zone in ZONES:
            if zone in self.caps["zones"]:
                cap = "Card LEDs" if zone == INTERNAL else "LED strip"
                rows.append((cap, self.zone_leds(zone)))
        self.preview.set_rows(rows)
        z = self.z()
        if not (self.state["on"] and z["on"]):
            note = "Off"
        elif z["motion"] in STATIC:
            note = z["motion"]
        else:
            note = f"{z['motion']}, {speed_label(z['speed']).lower()}"
            if z["motion"] in MOVING and self.cap().get("direction"):
                note += f", {z['direction'].lower()}"
        self.preview_note.setText(f"{ZONE_LABELS[self.zone()]}: {note}")

    def _on_frame(self, zone, _leds):
        if self.isVisible() and self.backend is not None and self.backend.kind == "ours":
            self._show_preview()

    # --- reading the card -------------------------------------------------------------
    def _changed(self, name):
        if name in (CONTROLS["internal_colors"], CONTROLS["external_colors"], C.LED_STRIP):
            return              # our own frames
        super()._changed(name)

    def _on_connection(self, *_):
        self._loaded = False        # another card, or the same one back: read it again
        self.backend = None
        super()._on_connection()

    def refresh(self):
        if not self.card.present:
            return
        kind = "ours" if C.on_our_driver() else "ca0132"
        if self.backend is None or self.backend.kind != kind:
            self.backend = (OurDriverLighting(self.card, self.engine) if kind == "ours"
                            else Ca0132Lighting(self.card))
            self._loaded = False
        self.caps = self.backend.caps()
        ok = bool(self.caps["master"] and self.caps["zones"])
        self.missing.setText(self.caps["missing"])
        self.missing.setVisible(not ok)
        self.body.setVisible(ok)
        self.hint.setText(self.backend.hint)
        self.hint.setVisible(ok)
        for w in (self.master, self.zone_switch, self.zone_pick):
            w.setVisible(ok)
        if not ok:
            return
        if self._loaded and self._push.timer.isActive():
            # a write is still due: the card's echo of the one before it would
            # undo the user's newer change. Read again once the burst is out.
            self._show_state()
            return
        if hasattr(self.backend, "fix_count"):
            self.backend.fix_count()
        self.backend.read(self.state, first=not self._loaded)
        self._loaded = True
        self._show_state()

    # --- the user's changes -----------------------------------------------------------
    def _changed_by_user(self, zones=None):
        self._pending |= set(zones or (self.zone(),))
        self._save()
        self._push()

    def _save(self):
        save_state(self.ctx.settings, self.state)

    def _write(self):
        """The change to the card (Throttle: at most every WRITE_MS)."""
        zones = [z for z in ZONES if z in self._pending and z in self.caps["zones"]]
        self._pending.clear()
        if self.backend is not None and zones:
            self.backend.apply(copy.deepcopy(self.state), zones)

    def _master_toggled(self, on):
        self.state["on"] = on
        self._show_state()
        self._changed_by_user(list(self.caps["zones"]))

    def _zone_toggled(self, on):
        self.z()["on"] = on
        self._show_state()
        self._changed_by_user()

    def _zone_picked(self, i):
        self.state["zone"] = ZONES[i]
        self.sel = 0
        self._save()                 # remembered; nothing to write
        self._show_state()

    def _personal(self):
        """A change by hand: the zone shows its own look ("Personal")."""
        z = self.z()
        z["profile"] = PERSONAL
        z["personal"] = look(z)

    def _look_changed(self, **kw):
        z = self.z()
        if "motion" in kw:          # each motion with its own colours and speed
            switch_motion(z, kw.pop("motion"), self.zone())
            self.sel = 0
        z.update(kw)
        self._personal()
        self._show_state()
        self._changed_by_user()

    def _profile_picked(self, i):
        name = self.profile.itemText(i)
        z = self.z()
        p = builtin(name) or self.user_profile(name)
        if name == PERSONAL:
            apply_look(z, copy.deepcopy(z["personal"]), self.zone())
            if z["motion"] not in self.motions():       # a motion, on ca0132: a still
                switch_motion(z, SOLO, self.zone())
        elif p is not None:
            apply_look(z, profile_look(p, self.zone()), self.zone())
        else:
            return
        z["profile"] = name
        self.sel = 0
        self._show_state()
        self._changed_by_user()

    def _ask_name(self, title, default=""):
        name, ok = QInputDialog.getText(self, title, "Profile name:", text=default)
        name = (name or "").strip()
        if not ok or not name:
            return None
        if builtin(name) or name == PERSONAL:
            QMessageBox.warning(self, title, f"“{name}” is a built-in profile. Pick another name.")
            return None
        return name

    def _save_profile(self):
        n = len(self.state["profiles"]) + 1
        name = self._ask_name("New lighting profile", f"My Lighting {n}")
        if not name:
            return
        z = self.z()
        p = dict(look(z), name=name)
        p["colors"] = in_use(z["motion"], z["colors"], self.zone())
        self.state["profiles"] = [q for q in self.state["profiles"] if q["name"] != name] + [p]
        z["profile"] = name
        self._save()
        self._show_state()

    def _delete_profile(self):
        z = self.z()
        p = self.user_profile(z["profile"])
        if p is None:
            return
        if QMessageBox.question(self, "Delete profile",
                                f"Delete the lighting profile “{p['name']}”?") != QMessageBox.Yes:
            return
        self.state["profiles"] = [q for q in self.state["profiles"] if q is not p]
        for zz in self.state["zones"].values():
            if zz["profile"] == p["name"]:
                zz["profile"] = PERSONAL
                zz["personal"] = look(zz)
        self._save()
        self._show_state()

    def _chip_picked(self, i):
        self.sel = i
        self._show_state()

    def _color_picked(self, hex_color):
        hex_color = QColor(hex_color).name()
        z = self.z()
        cols = in_use(z["motion"], z["colors"], self.zone())
        if not cols or (cols[self.sel] == hex_color
                        and z["colors"][self.sel:self.sel + 1] == [hex_color]):
            return
        full = list(z["colors"]) + cols[len(z["colors"]):]
        full[self.sel] = hex_color
        z["colors"] = full
        self._personal()
        self._show_state()
        self._changed_by_user()

    def _rgb_edited(self, *_):
        self._color_picked(hex_of((self.r.value(), self.g.value(), self.b.value())))

    def _hex_edited(self):
        text = self.hex.text().strip()
        if not text.startswith("#"):
            text = "#" + text
        if QColor.isValidColorName(text) and len(text) == 7:
            self._color_picked(text)
        else:
            cols = self.colors()
            self.hex.setText(shown(cols[self.sel]) if cols else "")

    def _add_preset(self):
        cols = self.colors()
        if not cols:
            return
        c = shown(cols[self.sel])
        if c in PRESETS or c in self.state["presets"]:
            return
        self.state["presets"] = (self.state["presets"] + [c])[-MAX_USER_PRESETS:]
        self._save()
        self._show_state()

    def _brightness_moved(self, v):
        self.z()["brightness"] = v
        self.brightness_lbl.setText(f"{v}%")
        self._show_preview()
        self._changed_by_user()

    def _count_changed(self, n):
        z = self.state["zones"][EXTERNAL]
        z["count"] = n
        if self.backend is not None and self.backend.kind == "ours":
            # a new strip length: the zone back to the factory default, then
            # its profile again (a built-in or the user's), kept as Personal
            reset_zone(z, EXTERNAL)
            p = builtin(z["profile"]) or self.user_profile(z["profile"])
            if p is not None:
                apply_look(z, profile_look(p, EXTERNAL), EXTERNAL)
            else:
                z["profile"] = PERSONAL
            z["personal"] = look(z)
            self._save()
            self._show_state()
        self._show_preview()
        self._changed_by_user([EXTERNAL])
