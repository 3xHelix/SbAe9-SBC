# SPDX-License-Identifier: GPL-2.0-only
"""Lighting: the AE-5 / AE-5 Plus LEDs (experimental).

Two ways to the card, picked by its driver, behind the same small interface
(caps / read / apply), so the page is plain UI over either:

  OurDriverLighting  our driver (SbAe9-Drv): the card's own 5 LEDs
                     ("Internal") and the LED strip on its header
                     ("External"). The card never animates by itself, as on
                     Windows: the app sends every frame. Motions run in
                     LightingEngine, owned by the app (ctx.lighting), so they
                     keep going when the page is left. The driver's controls
                     are PROVISIONAL (CONTROLS below).
  Ca0132Lighting     the kernel's ca0132 driver (newer kernels: "AE-5 LED
                     Strip" / "AE-5 LED Strip Count"): the strip only, static
                     colours. Each write briefly reprograms the card's audio
                     serializer (about 10 ms), so the page writes only on the
                     user's changes, at most every WRITE_MS, and never
                     animates.

Nothing is written when the page opens or refreshes; the engine writes only
while a motion runs, or after a change by the user."""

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
FPS = 15                # the engine's frames a second (MOTION_FPS: up to 20 for some motions)

# Our driver's LED controls. PROVISIONAL: proposed to the driver, not
# confirmed; every name the app uses is here and only here.
CONTROLS = {
    "master": "LED Lighting Switch",                    # bool: all lighting
    "internal_switch": "LED Internal Switch",           # bool: the card's own LEDs
    "external_switch": "LED External Switch",           # bool: the strip on the header
    "internal_colors": "LED Internal Colors",           # bytes: 5 LEDs x R,G,B
    "internal_brightness": "LED Internal Brightness",   # int: range read from the control
    "external_colors": "LED External Colors",           # bytes: up to 100 LEDs x R,G,B
    "external_brightness": "LED External Brightness",   # int: 0..100 (range read anyway)
    "external_count": "LED External Count",             # int: 1..100, default 10
}

INTERNAL, EXTERNAL = "internal", "external"
ZONES = (INTERNAL, EXTERNAL)
ZONE_LABELS = {INTERNAL: "Internal", EXTERNAL: "External"}
INTERNAL_LEDS = 5
DEFAULT_COUNT = 10


def ctl(zone, what):
    return CONTROLS.get(f"{zone}_{what}")


# --- motions (app side) -----------------------------------------------------------
# How the motions look, at the "Normal" speed:
#   Solo     one colour per LED, sent once.
#   Wave     the colours loop along the LEDs, LED0 -> LED(n-1): 200 ms per
#            LED step, in four 50 ms linear fades (5 colours: a 1.0 s loop).
#            Starts with one all-black frame.
#   Rainbow  the "Wave Rainbow" profile: a fixed hue wheel stepping along the
#            LEDs with hard steps, 5 hues every 200 ms on the card's LEDs,
#            6 hues every 100 ms on the strip (one zone length a second).
#   Pulsate  every LED in its own colour, all scaled together: a triangle
#            0 -> 100 % -> 0 in 21 levels, 1.37 s a pulse. Starts dark.
#   Aurora   its own 7 colours (not the user's): each LED follows a 24-slot
#            script, 1.05 s a slot, fading to the next slot's colour in 20
#            linear steps (a loop of about 25 s).
#   Mood, Cycle   PROVISIONAL: our own looks until their real ones are known.
# Every fade is per channel c = a + trunc((b - a) * j / J) (fade() below).
SOLO, AURORA, MOOD, CYCLE, WAVE, PULSATE = "Solo", "Aurora", "Mood", "Cycle", "Wave", "Pulsate"
GRADIENT = "Gradient"                          # the ca0132 strip's static extra (ours too: no)
CHASE = "Rainbow"                              # the "Wave Rainbow" profile's motion (not listed)
MOTIONS = (SOLO, AURORA, MOOD, CYCLE, WAVE, PULSATE)    # the Motion list, as in Creative's panel
STATIC = (SOLO, GRADIENT)
FIXED_COLORS = (AURORA, CHASE)                 # motions with their own colours: no colour editor
PER_LED = (SOLO, WAVE, PULSATE)                # the card's 5 LEDs: one colour each
# how many colours a motion takes. The card's LEDs: 5 per-LED colours for the
# per-LED motions. The rest (and the strip's counts) are PROVISIONAL guesses.
MAX_COLORS = {SOLO: 1, AURORA: 7, MOOD: 2, CYCLE: 7, WAVE: 7, PULSATE: 2, GRADIENT: 2, CHASE: 7}
MIN_COLORS = {GRADIENT: 2}
SPEEDS = ("Slower", "Slow", "Normal", "Fast", "Faster", "Fastest")
# Each motion's durations times this. Only "Normal" (1.0) is the motions'
# known timing; the other steps are PROVISIONAL, scaled around it.
SPEED_SCALE = {"Slower": 2.4, "Slow": 1.6, "Normal": 1.0, "Fast": 0.6, "Faster": 0.4,
               "Fastest": 0.24}
FORWARD, REVERSE = "Forward", "Reverse"        # PROVISIONAL: Creative's values aren't known
DIRECTIONS = (FORWARD, REVERSE)
MOVING = (AURORA, WAVE, CHASE)                 # motions a direction changes

WAVE_STEP = 0.200           # s per LED step
WAVE_FADES = 4              # linear fades per LED step (50 ms each)
CHASE_STEP = {INTERNAL: 0.200, EXTERNAL: 0.100}             # s per hue step
CHASE_HUES = {INTERNAL: ["#ff0000", "#ccff00", "#00ff66", "#0066ff", "#cc00ff"],
              EXTERNAL: ["#ff0000", "#ffff00", "#00ff00", "#00ffff", "#0000ff", "#ff00ff"]}
PULSE = 1.37                # s per pulse, 0 -> 100 % -> 0
PULSE_LEVELS = 20           # 21 levels, 0..20
AURORA_SLOT = 1.05          # s per slot
AURORA_FADES = 20           # linear fades per slot
CYCLE_PERIOD = 5.0          # PROVISIONAL: Cycle's loop, Mood's half breath
AURORA_COLORS = {"DB": "#010692", "dB": "#060662", "TL": "#06b392", "GR": "#09b841",
                 "Mg": "#079150", "MG": "#85058a", "PU": "#ad18b3"}
# Aurora's script: each LED's colour at the start of each of its 24 slots. On a
# longer strip LED k follows row k % 5 (PROVISIONAL: the strip's own is unknown).
AURORA_SCRIPT = [s.split() for s in (
    "DB DB DB TL TL dB dB DB TL TL GR TL MG GR GR GR GR MG GR GR TL TL DB DB",
    "DB TL TL PU PU TL TL TL TL TL TL GR MG GR TL TL MG GR MG GR GR TL DB MG",
    "dB TL TL TL PU TL TL TL TL MG TL MG TL MG TL TL GR GR GR MG GR TL MG Mg",
    "DB TL TL TL TL PU TL TL GR MG MG MG TL MG GR TL GR GR GR GR MG MG GR Mg",
    "DB TL TL TL TL TL PU TL GR GR MG TL TL GR GR GR TL TL Mg GR MG TL GR DB",
)]
AURORA_SLOTS = 24

# The engine's frames a second: 15, and 20 for the motions whose steps want
# it (Wave's 50 ms fades; the strip's 100 ms Rainbow steps land on ticks).
MOTION_FPS = {WAVE: 20, CHASE: 20}

INTERNAL_DEFAULTS = ["#ff0000", "#ffff00", "#00ff00", "#0000ff", "#8b00ff"]   # LED0..LED4
RAINBOW = CHASE_HUES[INTERNAL]
PERSONAL = "Personal"
# Creative's built-in profiles by name. Wave Rainbow and Solo Orange are
# theirs; the other colours and speeds are ours (PROVISIONAL).
BUILTIN = [
    {"name": "Wave Rainbow", "motion": CHASE, "speed": "Normal", "colors": RAINBOW},
    {"name": "Solo Orange", "motion": SOLO, "speed": "Normal", "colors": ["#fc5e00"]},
    {"name": "Wave Ice Blue", "motion": WAVE, "speed": "Slow",
     "colors": ["#00e5ff", "#e8fbff", "#0070ff"]},
    {"name": "Pulsate Red", "motion": PULSATE, "speed": "Normal", "colors": ["#ff0000"]},
    {"name": "Wave Fire", "motion": WAVE, "speed": "Fast",
     "colors": ["#ff0000", "#ff4000", "#ffa000", "#ff2000"]},
    {"name": "Wave Green", "motion": WAVE, "speed": "Normal",
     "colors": ["#00ff40", "#007a20", "#a0ff00"]},
    {"name": "Wave Blue", "motion": WAVE, "speed": "Normal",
     "colors": ["#0030ff", "#00a0ff", "#000090"]},
    {"name": "Mood Yellow", "motion": MOOD, "speed": "Slow", "colors": ["#ffd000"]},
]
PRESETS = ("#ff0000", "#ff6a00", "#ffd000", "#00ff40", "#00c8ff", "#2040ff", "#b000ff", "#ffffff")
MAX_USER_PRESETS = 8

NO_CONTROLS = ("This kernel's ca0132 driver doesn't have the AE-5's LED strip controls yet; "
               "newer kernels add them.")
NO_BYTES = ("The kernel has the AE-5's LED strip controls, but this version of the app "
            "can't write them yet.")
NO_DRIVER_CONTROLS = "Lighting needs a newer SbAe9-Drv; this one has no lighting controls yet."
HINT_OURS = ("Lighting on SbAe9-Drv (experimental). The app sends the motions to the card, "
             "so they run while the app runs.")
HINT_CA0132 = ("Lighting for the AE-5's LED strip, through the kernel's ca0132 driver "
               "(experimental). Static colours only: each change briefly reprograms the card's "
               "audio path, so the strip changes only when you change it here.")


# --- colours ------------------------------------------------------------------------
def rgb(hex_color):
    c = QColor(hex_color)
    return (c.red(), c.green(), c.blue())


def hex_of(color):
    return "#%02x%02x%02x" % tuple(color)


def scaled(color, brightness):
    """A colour at `brightness` percent (linear on each of R, G, B)."""
    return tuple(round(v * brightness / 100) for v in color)


def _trunc_div(a, b):
    """a / b truncated toward zero (b > 0)."""
    return a // b if a >= 0 else -(-a // b)


def fade(a, b, j, steps):
    """Step j of `steps` from colour a to b: c = a + trunc((b - a) * j / steps)."""
    return tuple(x + _trunc_div((y - x) * j, steps) for x, y in zip(a, b))


def _mix(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _palette_at(pal, p):
    """The palette as a loop: p 0..1 runs through every colour and back."""
    if len(pal) == 1:
        return pal[0]
    x = (p % 1.0) * len(pal)
    i = int(x) % len(pal)
    return _mix(pal[i], pal[(i + 1) % len(pal)], x - int(x))


def _wave(pal, n, t):
    """One palette colour per LED step; LED k lags LED k-1 by one colour."""
    step = WAVE_STEP / WAVE_FADES
    if t < step:
        return [(0, 0, 0)] * n          # the first frame: all black
    q = int((t - step) / step)          # 50 ms fades since the wave began
    out = []
    for k in range(n):
        s, j = divmod(q - WAVE_FADES * k, WAVE_FADES)
        out.append(fade(pal[s % len(pal)], pal[(s + 1) % len(pal)], j, WAVE_FADES))
    return out


def _chase(zone, n, t, scale):
    hues = [rgb(c) for c in CHASE_HUES[zone]]
    s = int(t / (CHASE_STEP[zone] * scale))
    return [hues[(s - k) % len(hues)] for k in range(n)]


def _pulsate(pal, n, t, scale):
    x = (t / (PULSE * scale)) % 1.0
    level = int(PULSE_LEVELS * (1 - abs(2 * x - 1)))
    return [tuple(v * level // PULSE_LEVELS for v in pal[k % len(pal)]) for k in range(n)]


def _aurora(n, t, scale):
    x = t / (AURORA_SLOT * scale)
    i = int(x) % AURORA_SLOTS
    j = int(AURORA_FADES * (x - int(x)))
    out = []
    for k in range(n):
        row = AURORA_SCRIPT[k % len(AURORA_SCRIPT)]
        a, b = rgb(AURORA_COLORS[row[i]]), rgb(AURORA_COLORS[row[(i + 1) % AURORA_SLOTS]])
        out.append(fade(a, b, j, AURORA_FADES))
    return out


def frame(motion, colors, n, t=0.0, speed="Normal", direction=FORWARD, zone=EXTERNAL):
    """The n LEDs (r, g, b) of `motion` at `t` seconds since it began, at
    full brightness. `zone`: the card's LEDs or the strip (Rainbow's hues
    and step differ)."""
    pal = [rgb(c) for c in colors] or [(255, 255, 255)]
    n = max(1, int(n))
    t = max(0.0, t)
    scale = SPEED_SCALE.get(speed, 1.0)
    zone = zone if zone in ZONES else EXTERNAL
    if motion == GRADIENT:
        a, b = pal[0], pal[1] if len(pal) > 1 else pal[0]
        return [_mix(a, b, i / (n - 1) if n > 1 else 0.0) for i in range(n)]
    if motion in MOVING:
        if motion == WAVE:
            leds = _wave(pal, n, t / scale)
        elif motion == CHASE:
            leds = _chase(zone, n, t, scale)
        else:
            leds = _aurora(n, t, scale)
        # PROVISIONAL: Reverse runs the same motion from the far end
        return leds[::-1] if direction == REVERSE else leds
    if motion == PULSATE:
        return _pulsate(pal, n, t, scale)
    phase = t / (CYCLE_PERIOD * scale)
    if motion == CYCLE:         # PROVISIONAL: every LED the same, fading through the palette
        return [_palette_at(pal, phase)] * n
    if motion == MOOD:          # PROVISIONAL: a slow breath, or a fade between two colours
        s = 0.5 - 0.5 * math.cos(math.pi * phase)
        if len(pal) == 1:
            return [scaled(pal[0], 100 * (0.45 + 0.55 * s))] * n
        return [_mix(pal[0], pal[1], s)] * n
    return [pal[k % len(pal)] for k in range(n)]       # Solo


def max_colors(motion, zone=EXTERNAL):
    if zone == INTERNAL and motion in PER_LED:
        return INTERNAL_LEDS
    return MAX_COLORS.get(motion, 7)


def in_use(motion, colors, zone=EXTERNAL):
    """The colours a motion uses: the first max_colors() of the zone's list
    (which keeps the rest for another motion), at least MIN_COLORS."""
    cols = list(colors[:max_colors(motion, zone)]) or ["#ffffff"]
    while len(cols) < MIN_COLORS.get(motion, 1):
        cols.append(colors[len(cols)] if len(colors) > len(cols) else "#0040ff")
    return cols


# --- state and settings -----------------------------------------------------------
def default_zone(zone):
    # the card's LEDs: one colour each (LED0..LED4); the strip: our pair
    colors = INTERNAL_DEFAULTS if zone == INTERNAL else ["#ff0000", "#0040ff"]
    z = {"on": True, "profile": PERSONAL, "motion": SOLO, "speed": "Normal",
         "direction": FORWARD, "colors": list(colors), "brightness": 100}
    if zone == EXTERNAL:
        z["count"] = DEFAULT_COUNT
    z["personal"] = look(z)
    return z


def look(z):
    """A zone's look: what a profile holds."""
    return {"motion": z["motion"], "speed": z["speed"], "direction": z["direction"],
            "colors": list(z["colors"])}


def _valid_colors(cols):
    return (isinstance(cols, list) and cols
            and all(isinstance(c, str) and QColor(c).isValid() for c in cols))


def _clean_look(d, into):
    if not isinstance(d, dict):
        return into
    if d.get("motion") in MOTIONS + (GRADIENT, CHASE):
        into["motion"] = d["motion"]
    if d.get("speed") in SPEEDS:
        into["speed"] = d["speed"]
    if d.get("direction") in DIRECTIONS:
        into["direction"] = d["direction"]
    if _valid_colors(d.get("colors")):
        into["colors"] = [QColor(c).name() for c in d["colors"][:7]]
    return into


def load_state(settings):
    """settings["lighting"] as the page's state. Reads the first version's
    {"mode", "colors", "brightness"} (the ca0132 strip) as the External zone."""
    st = {"on": True, "zone": None, "zones": {z: default_zone(z) for z in ZONES},
          "profiles": [], "presets": []}
    saved = settings["lighting"]
    if not isinstance(saved, dict):
        return st
    ext = st["zones"][EXTERNAL]
    if "zones" not in saved:                      # the first version
        mode = saved.get("mode")
        if mode == "off":
            st["on"] = False
        elif mode == "gradient":
            ext["motion"] = GRADIENT
        cols = saved.get("colors")
        if _valid_colors(cols):
            ext["colors"] = [QColor(c).name() for c in cols[:7]]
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
    out["colors"] = in_use(GRADIENT, ext["colors"])
    out["brightness"] = ext["brightness"]
    settings["lighting"] = out


def builtin(name):
    return next((p for p in BUILTIN if p["name"] == name), None)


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
    """Sends the motions' frames to our driver's Colors controls, FPS a
    second (MOTION_FPS for some), and only frames that changed. Owned by the
    app (ctx.lighting): runs with the page closed. Nothing on ca0132. Stops
    when the card goes, on stop() (app close), and for a zone when its
    switch or the master is off (hide()).

    show(zone, z): a zone's look now (one frame) and, for a motion, on every
    tick. z: {"motion", "speed", "direction", "colors", "n", "scale"}; scale:
    a brightness percent to put in the colours (None: the driver's own
    brightness control does it).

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
        self.timer.setInterval(round(1000 / FPS))
        self.timer.timeout.connect(self.tick)
        card.connection_changed.connect(self._on_connection)
        QTimer.singleShot(0, self.resume)

    def active(self):
        return (C.on_our_driver() and self.card.present and self.card.has(CONTROLS["master"]))

    def animating(self):
        return [zone for zone, z in self.zones.items() if z["motion"] not in STATIC]

    def fps(self):
        return max([MOTION_FPS.get(self.zones[zone]["motion"], FPS) for zone in self.animating()],
                   default=FPS)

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
        self.timer.setInterval(round(1000 / self.fps()))
        if self.animating() and self.autorun:
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()

    def tick(self):
        """One frame of every running motion, where it changed."""
        if not self.active():
            self.stop()
            return
        for zone in self.animating():
            self._push(zone)

    def time_of(self, zone):
        """Seconds since the zone's motion began."""
        return max(0.0, self.clock() - self.zones[zone]["t0"])

    def frame_of(self, zone):
        z = self.zones[zone]
        leds = frame(z["motion"], in_use(z["motion"], z["colors"], zone), z["n"],
                     self.time_of(zone), z["speed"], z["direction"], zone)
        if z.get("scale") is not None:
            leds = [scaled(c, z["scale"]) for c in leds]
        return leds

    def _push(self, zone, force=False):
        leds = self.frame_of(zone)
        if not force and self.sent.get(zone) == leds:
            return
        self.sent[zone] = leds
        self.card.set_led_colors(ctl(zone, "colors"), leds)
        self.frame_shown.emit(zone, leds)

    def _on_connection(self, present):
        if present:
            self.resume()
        else:
            self.stop()

    def resume(self):
        """The remembered motions, when the card is (back) on our driver and
        its switches are on: only moving ones, so a static look is never
        written by just starting the app."""
        if not self.active():
            self.stop()
            return
        backend = OurDriverLighting(self.card, self)
        st = load_state(self.settings)
        backend.read(st)
        if not st["on"]:
            return
        for zone, cap in backend.caps()["zones"].items():
            z = st["zones"][zone]
            if cap["colors"] and z["on"] and z["motion"] not in STATIC and zone not in self.zones:
                self.show(zone, backend.engine_zone(zone, z))


# --- the two drivers ----------------------------------------------------------------
class OurDriverLighting:
    """Our driver: each zone's switch, brightness and (External) count are
    controls; its colours are frames from the engine."""
    kind = "ours"
    hint = HINT_OURS

    def __init__(self, card, engine):
        self.card, self.engine = card, engine

    def has(self, zone, what):
        return self.card.has(ctl(zone, what))

    def caps(self):
        zones = {}
        for zone in ZONES:
            colors = self.card.has_bytes(ctl(zone, "colors"))
            cap = {"switch": self.has(zone, "switch"), "colors": colors,
                   "brightness": self.has(zone, "brightness"),
                   "count": zone == EXTERNAL and self.has(zone, "count"),
                   "motions": MOTIONS if colors else (), "gradient": False,
                   "direction": zone == EXTERNAL and colors,
                   "leds": INTERNAL_LEDS if zone == INTERNAL else C.LED_STRIP_MAX}
            if cap["switch"] or cap["colors"] or cap["brightness"] or cap["count"]:
                zones[zone] = cap
        master = self.card.has(CONTROLS["master"])
        return {"master": master, "zones": zones if master else {}, "missing": NO_DRIVER_CONTROLS}

    def _pct(self, zone, raw):
        lo, hi = self.card.int_range(ctl(zone, "brightness"))
        return 100 if hi <= lo else round(100 * (raw - lo) / (hi - lo))

    def _raw(self, zone, pct):
        lo, hi = self.card.int_range(ctl(zone, "brightness"))
        return lo + round((hi - lo) * pct / 100)

    def read(self, st, first=False):
        """The switches, brightness and count from the card. Never writes."""
        st["on"] = bool(self.card.get(CONTROLS["master"], st["on"]))
        for zone in ZONES:
            z = st["zones"][zone]
            if self.has(zone, "switch"):
                z["on"] = bool(self.card.get(ctl(zone, "switch"), z["on"]))
            if self.has(zone, "brightness"):
                v = self.card.get(ctl(zone, "brightness"))
                if isinstance(v, int):
                    z["brightness"] = max(0, min(100, self._pct(zone, v)))
            if zone == EXTERNAL and self.has(zone, "count"):
                n = self.card.get(ctl(zone, "count"))
                if isinstance(n, int) and n >= 1:
                    z["count"] = min(n, C.LED_STRIP_MAX)

    def count(self, z, zone):
        return INTERNAL_LEDS if zone == INTERNAL else z.get("count", DEFAULT_COUNT)

    def engine_zone(self, zone, z):
        return {"motion": z["motion"], "speed": z["speed"], "direction": z["direction"],
                "colors": list(z["colors"]), "n": self.count(z, zone),
                "scale": None if self.has(zone, "brightness") else z["brightness"]}

    def apply(self, st, zones):
        """Write the user's change: the master, and each zone's switch,
        brightness, count, and colours (through the engine)."""
        self.card.set(CONTROLS["master"], bool(st["on"]))
        for zone in zones:
            z = st["zones"][zone]
            if self.has(zone, "switch"):
                self.card.set(ctl(zone, "switch"), bool(z["on"]))
            if self.has(zone, "brightness"):
                self.card.set(ctl(zone, "brightness"), self._raw(zone, z["brightness"]))
            if zone == EXTERNAL and self.has(zone, "count"):
                self.card.set(ctl(zone, "count"), int(z["count"]))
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
        lit = [scaled(c, z["brightness"]) for c in frame(motion, in_use(motion, z["colors"]), count)]
        return lit + [(0, 0, 0)] * (C.LED_STRIP_MAX - count)

    def read(self, st, first=False):
        """The count, and on the first read what the strip shows: the
        remembered look if it's that, else a guess from its colours."""
        z = st["zones"][EXTERNAL]
        count = self.led_count()
        z["count"] = count
        if not first:
            return
        leds = self.card.strip_colors()
        if leds is None:
            return
        if z["motion"] not in STATIC:
            z["motion"] = SOLO
        if self.frame_for(st, count)[:count] == leds[:count]:
            return
        lit = leds[:count]
        if not any(any(c) for c in lit):
            st["on"] = False
            return
        st["on"] = True
        z["brightness"] = 100           # the colours read are as bright as they show
        z["colors"] = list(z["colors"]) + ["#0040ff"] * (2 - len(z["colors"]))
        z["colors"][0] = hex_of(lit[0])
        if all(c == lit[0] for c in lit):
            z["motion"] = SOLO
        else:
            z["motion"] = GRADIENT
            z["colors"][1] = hex_of(lit[-1])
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
        self.speed.addItems(SPEEDS)
        self.speed.activated.connect(lambda i: self._look_changed(speed=SPEEDS[i]))
        self.direction = QComboBox()
        self.direction.addItems(DIRECTIONS)
        self.direction.activated.connect(lambda i: self._look_changed(direction=DIRECTIONS[i]))
        self.motion_w = _labelled("Motion", self.motion)
        self.speed_w = _labelled("Speed", self.speed)
        self.direction_w = _labelled("Direction", self.direction)
        self.style = Segmented([SOLO, GRADIENT], labels={SOLO: "Single colour", GRADIENT: "Gradient"})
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
        self.add_color = _small_button("+", "Add a colour")
        self.add_color.clicked.connect(self._add_color)
        self.del_color = _small_button("−", "Remove this colour")
        self.del_color.clicked.connect(self._remove_color)
        cbl.addSpacing(6)
        cbl.addWidget(self.add_color)
        cbl.addWidget(self.del_color)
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

    def profiles(self):
        """The profiles this zone can show: on ca0132 only static ones."""
        static = not self.cap().get("motions")
        ok = (lambda p: p["motion"] in STATIC) if static else (lambda p: p["motion"] != GRADIENT)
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
        if z["motion"] in MOTIONS + (CHASE,):        # Wave Rainbow: a Wave
            shown = WAVE if z["motion"] == CHASE else z["motion"]
            self._set(self.motion, self.motion.setCurrentIndex, MOTIONS.index(shown))
        self._set(self.speed, self.speed.setCurrentIndex, SPEEDS.index(z["speed"]))
        self._set(self.direction, self.direction.setCurrentIndex, DIRECTIONS.index(z["direction"]))
        self.style.set_value(z["motion"] if z["motion"] in STATIC else SOLO)
        # Aurora and Wave Rainbow have their own colours: nothing to edit
        has_colors = bool(cap.get("colors")) and z["motion"] not in FIXED_COLORS
        self.colors_w.setVisible(has_colors)
        self.editor_w.setVisible(has_colors)
        self._show_chips()
        cols = self.colors()
        self.add_color.setEnabled(len(cols) < max_colors(z["motion"], zone))
        self.del_color.setEnabled(len(cols) > MIN_COLORS.get(z["motion"], 1))
        self._show_color(cols[self.sel])
        self._show_presets()
        self.brightness_w.setVisible(bool(cap.get("brightness")))
        self._set(self.brightness, self.brightness.setValue, z["brightness"])
        self.brightness_lbl.setText(f"{z['brightness']}%")
        self.count_w.setVisible(bool(cap.get("count")) and zone == EXTERNAL)
        if not self.count.hasFocus():
            self._set(self.count, self.count.setValue,
                      int(st["zones"][EXTERNAL].get("count", DEFAULT_COUNT)))
        on = st["on"] and z["on"]
        for w in (self.profile, self.add_profile, self.motion, self.direction, self.style,
                  self.colors_w, self.editor_w, self.brightness):
            w.setEnabled(on)
        self.speed.setEnabled(on and z["motion"] != SOLO)
        self._show_preview()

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
            b.setToolTip(f"Colour {i + 1}: {c}")
            b.setStyleSheet(_swatch_style(c, 6, i == self.sel))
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
            leds = self.engine.sent.get(zone) or self.engine.frame_of(zone)
            if self.engine.zones[zone].get("scale") is None:
                leds = [scaled(c, z["brightness"]) for c in leds]
            return leds
        # a still of the look; a moving one a little way in (past Wave's black start)
        t = 0.0 if z["motion"] in STATIC else 0.5
        leds = frame(z["motion"], in_use(z["motion"], z["colors"], zone), n, t, z["speed"],
                     z["direction"], zone)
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
            note = "Gradient" if z["motion"] == GRADIENT else "Solo"
        else:
            note = f"{z['motion']}, {z['speed'].lower()}"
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
        z.update(kw)
        if "motion" in kw:          # a Gradient needs two colours
            used = in_use(z["motion"], z["colors"], self.zone())
            z["colors"] = used + z["colors"][len(used):]
        self._personal()
        self._show_state()
        self._changed_by_user()

    def _profile_picked(self, i):
        name = self.profile.itemText(i)
        z = self.z()
        p = builtin(name) or self.user_profile(name)
        if name == PERSONAL:
            z.update(copy.deepcopy(z["personal"]))
        elif p is not None:
            z.update(_clean_look(p, look(z)))
            z["colors"] = list(p["colors"])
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

    def _add_color(self):
        z = self.z()
        cols = self.colors()
        if len(cols) >= max_colors(z["motion"], self.zone()):
            return
        new = z["colors"][len(cols)] if len(z["colors"]) > len(cols) else cols[-1]
        z["colors"] = cols + [new] + z["colors"][len(cols) + 1:]
        self.sel = len(cols)
        self._personal()
        self._show_state()
        self._changed_by_user()

    def _remove_color(self):
        z = self.z()
        cols = self.colors()
        if len(cols) <= MIN_COLORS.get(z["motion"], 1):
            return
        del cols[self.sel]
        z["colors"] = cols          # the colours past the motion's go too
        self.sel = max(0, self.sel - 1)
        self._personal()
        self._show_state()
        self._changed_by_user()

    def _color_picked(self, hex_color):
        hex_color = QColor(hex_color).name()
        z = self.z()
        cols = in_use(z["motion"], z["colors"], self.zone())
        if cols[self.sel] == hex_color and z["colors"][self.sel:self.sel + 1] == [hex_color]:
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
            self.hex.setText(self.colors()[self.sel])

    def _add_preset(self):
        c = self.colors()[self.sel]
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
        self.state["zones"][EXTERNAL]["count"] = n
        self._show_preview()
        self._changed_by_user([EXTERNAL])
