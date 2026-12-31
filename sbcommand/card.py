# SPDX-License-Identifier: GPL-2.0-only
"""The AE-9 as a Qt object: named hardware features on top of the ALSA controls.

Every change made anywhere (this app, alsamixer, the head-unit knob, the
desktop volume slider) arrives as an ALSA event and is re-emitted as
`changed(name)`, so the UI never has to poll the card.
"""

import errno
import math
import os
import re
import shlex
import shutil
import subprocess
import time

from PySide6.QtCore import QObject, QSocketNotifier, QTimer, Signal

from sbae9kit import ae9
from . import alsa

# Control names (from the snd-hda-codec-creative-ae9 driver)
OUTPUT = "Head Unit Output"            # Speakers / Headphones
MASTER = "Master Playback Volume"      # 0..254, 0.5 dB steps, -127..0 dB
MASTER_SW = "Master Playback Switch"
MIC = "Capture Volume"                 # 0..99, -90 + v dB, 0 = mute
MIC_GAIN = "Mic Gain Capture Volume"   # 0/1/2 = 0/+10/+20 dB, head unit XLR/TRS + 3.5 mm mic jack
DAC_FILTER = "DAC Filter"              # 7 ES9038Q2M filters, Creative's names (driver 0.11.0; older: Default/Fast/Slow)
DIRECT = "Direct Mode Switch"
SBX = "SBX Switch"
HU_AUTO = "Head Unit Auto Switch"              # newer drivers: the 3.5 mm headphone plug switches outputs
HU_PHONES = "Head Unit 3.5mm Phones Plugged"   # read-only: head unit's 3.5 mm headphone jack
HU_MIC = "Head Unit 3.5mm Mic Plugged"         # read-only: head unit's 3.5 mm mic jack
HU_PHANTOM = "Head Unit Phantom Power"         # 48 V on the XLR/TRS jack; writable on newer drivers
# The AE-7 (driver kit 11, PROVISIONAL until 0.13.0): its own controls
HP_GAIN = "Headphone Gain"                       # Low / Normal / High (Windows' "Headphone Load")
CARD_PHONES = "Card Headphone Headset-out Plugged"   # read-only: the card's headphone jack
CARD_MIC = "Card Line-in Mic-in Plugged"             # read-only: the card's line-in / mic-in jack
INPUT_SELECT = "Multipurpose Input Select"    # the AE-7 (driver 0.14): Microphone / Line-In;
                                              # EBUSY while recording
# The AE-7 (driver 0.14.1): Line-In's own level, the same scale as MIC
# (MIC is the mic's level only); written while the mic is picked, it's sent
# at the next switch to Line-In.
LINE_IN = "Line-In Capture Volume"
# The AE-5 (driver 0.15.1): its Multipurpose Input Select has a third item,
# the PC case's front-panel mic on the card's front-panel header, and a
# read-only plug report for the header's headphone jack. Driver 0.15.0 has
# neither (nor the select or LINE_IN): the app shows only what's there.
FRONT_MIC = "Front Microphone"
FP_PHONES = "Front Panel Headphone Plugged"
# Older names of renamed controls: released drivers' (kept for good) and some
# test builds' (until every build in use has the new ones).
ALIASES = {
    MIC_GAIN: ("XLR Gain Capture Volume",),     # its name in drivers up to 0.9.2
    HU_PHONES: ("Head Unit Phones Plugged",),
    HU_MIC: ("Head Unit Line In Plugged",),
    CARD_PHONES: ("Card Headphone Plugged",),   # the AE-5 from driver 0.15.1 (the AE-7 keeps the old)
}
OPTICAL_OUT = "Optical Out Playback Switch"   # newer drivers: optical plays what the main output plays
# Driver 0.12.0: optical out is also its own playback device (hw:AE9,4). Its
# channel status; AES0 bit 1 = non-audio (AC-3 / DTS passthrough), set by
# ae9-optical-passthrough while it plays a file. Left on, PCM is noise.
OPTICAL_IEC958 = "IEC958 Playback Default"
# Driver 0.12.1: mirror the main output to optical while nothing plays to
# hw:AE9,4 (default off: optical plays only its own stream). Older drivers
# always mirror.
OPTICAL_MIRROR = "Optical Out Mirror Switch"
IEC958_NONAUDIO = 0x02
# The AE-5's RGB strip on the kernel's ca0132 (newer kernels only): 100 LEDs
# x R,G,B bytes, each write one frame to the strip; and how many LEDs it has
LED_STRIP = "AE-5 LED Strip"
LED_STRIP_COUNT = "AE-5 LED Strip Count"
LED_STRIP_MAX = 100
OPTICAL_OUT_PCM = 4
BIT_DEPTH = "PCM Bit Depth"
CAP_BIT_DEPTH = "Capture Bit Depth"       # 24-bit / 32-bit recording (newer drivers), next open             # 24-bit / 32-bit (newer drivers), next stream open
SPEAKER_CFG = "Speaker Config"         # 2.0 / 2.1
SV_MODE = "FX Smart Volume Mode"       # Normal / Loud / Night
EQ_ON = "EQ Switch"
EQ_PRESET = "EQ Preset"
SCOUT = "Scout Mode Switch"

EFFECTS = ["Surround", "Crystalizer", "Bass", "Smart Volume", "Dialog Plus"]
EFFECT_LABELS = {"Surround": "Surround", "Crystalizer": "Crystalizer", "Bass": "Bass",
                 "Smart Volume": "Smart Vol", "Dialog Plus": "Dialog +"}
EQ_BANDS = ["31Hz", "62Hz", "125Hz", "250Hz", "500Hz", "1kHz", "2kHz", "4kHz", "8kHz", "16kHz"]
EQ_BAND_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"]
EQ_PREGAIN = "EQ Pre-gain Volume"

# Speaker setup (newer drivers): bass redirect and per-speaker calibration,
# done by the DSP, so inactive in Direct Mode. Raw values are the units.
BASS_REDIRECT = "Bass Redirect Switch"
BASS_XOVER = "Bass Redirect Crossover"            # Hz, 50..200 in 10s
FX_BASS_XOVER = "FX Bass Crossover"               # Hz: X-Bass's own crossover (ca0132 only)
BASS_SUB_BOOST = "Bass Redirect Sub Boost Switch"  # on/off (driver 0.10.1+)
# Driver 0.10.0 had the boost as a -12..+12 dB int by mistake (Creative's
# BassManagement_SubwooferBoost is a bool): 0 = off, SUB_BOOST_OLD_ON = on.
BASS_SUB_GAIN_OLD = "Bass Redirect Sub Gain Volume"
SUB_BOOST_OLD_ON = 6
SPEAKER_CHANNELS = ["Front L", "Front R", "Center", "Sub", "Rear L", "Rear R"]
SPEAKER_TYPES = {"Tower": 80, "Desktop": 120, "Bookshelf": 80}   # the crossover each type sets
CM_DELAY_MS = 0.0293867                           # the driver's delay per cm (sound at 340.29 m/s)


HP_PROFILE = "Headphone Profile"   # Off + SB Command's headphone models (newer drivers)
HP_VIRT = "Headphone Virtualization Switch"     # Virtual 7.1 on headphones (0.12.2)
LINE_VIRT = "Line Out Virtualization Switch"    # the headphone mix on the RCA out (0.12.2)
MIC_MONITOR = "Mic Monitor Playback Switch"     # the mic mixed in the DSP, no delay (0.12.2)
# read-only (0.12.3): the monitor was on since the DSP loaded. After that, a Voice
# Clarity recording made with the monitor off comes out broken until a power cycle.
MIC_MONITOR_USED = "Mic Monitor Used Since Power-up"
# read-only, driver 0.12.9+: off (with a change event) the moment the card
# stops answering or drops off the bus. Missing on older drivers: answering.
CARD_ANSWERING = "Card Answering"
# Voice Clarity (Recording, 0.12.2): the master and its effects
VC = "Voice Clarity Capture Switch"
VC_AEC = "Acoustic Echo Cancellation Capture Switch"
VC_NR = "Noise Reduction Capture Switch"
VC_NR_LEVEL = "Noise Reduction Capture Volume"   # the AE-7 (driver 0.14.1): 0..100, Low..High
VC_SVM = "Mic Smart Volume Capture Switch"
VC_FOCUS = "Voice Focus Capture Switch"   # the kernel's ca0132 (our driver has none)
VC_MICEQ = "Mic EQ Capture Enum"
VC_MORPH = "Voice Morphing Capture Enum"


def vc_needs_listen(card, change=None):
    """Voice Clarity is in use on a driver before 0.12.7, where switching the
    card's mic monitor off breaks Voice Clarity recordings until a power-off:
    the Monitor uses the software Listen then. 0.12.7 fixed it in the driver.
    Our driver's bug: never on the kernel's ca0132."""
    return on_our_driver() and vc_in_use(card, change) and not driver_at_least(0, 12, 7)


def vc_in_use(card, change=None):
    """Voice Clarity is in use: the master, an effect, Mic EQ or a voice is on.
    `change` ({name: value}) asks what it would be after that write."""
    if not card.has(VC):
        return False
    change = change or {}
    return any(bool(change.get(n, card.get(n, 0))) for n in (VC, VC_AEC, VC_NR, VC_SVM, VC_FOCUS, VC_MICEQ, VC_MORPH))
# where ae9-get-firmware puts Creative's headphone curves (it checks the same);
# firmware/updates/ first, as the kernel does (Arch installs there: AE-5/AE-7 clash)
HP_DIRS = ("/etc/firmware", "/lib/firmware/updates", "/usr/lib/firmware/updates",
           "/lib/firmware", "/usr/lib/firmware")


# Headphone Profile items -> the file each loads (driver's hp_profiles[]):
# Creative's models by name; the last four are custom slots, named by the
# driver's hp_custom parameter (0.12.2), "Custom N" (custom<N>.bin) when empty.
HP_KEYS = {
    "AKG M220": "AKGM220", "Apple Earphone": "IP3EP", "Apple Earpod": "IP5EP",
    "audio-technica ATH-M50": "ATHM50", "CORSAIR HS50": "HS50",
    "Creative Aurvana Air": "CTAVNA", "Creative Aurvana Gold": "CTAVNG",
    "Creative Aurvana Live!": "CTAVNL", "Creative Aurvana Live!2": "CTAVNL2",
    "Creative EP-3NC": "CTEP3NC", "Creative Fatal1ty Gaming Headset": "CTFATGHS",
    "Creative Flex": "CTFlex", "Creative Outlier": "OUTLIER",
    "Creative Outlier Black": "OUTLIERB", "Creative SB Inferno Headset": "CTSBINF",
    "Creative SXFI AIR": "SXFIAIR", "Creative SXFI AIR C": "SXFIAIRC",
    "E-MU Teak": "EMUTEAK", "E-MU Walnut": "WALNUT", "HYPERX HX-HSCF": "HXHSCF",
    "Mr Speakers ETHER C": "ETHERC", "Philips Fidelio X2HR": "PFX2HR",
    "Samsung Galaxy Headset": "GS3EP", "SENNHEISER HD 201": "HD201",
    "SENNHEISER HD 280 Pro": "HD280Pro", "SENNHEISER HD 457": "HD457",
    "SONY MDR-1R": "MDR1R", "Sound Blaster Blaze": "SBBLAZE",
    "Sound BlasterX H3": "H3", "Sound BlasterX H5 TE": "H5",
    "Sound BlasterX H7 TE": "H7", "Sound BlasterX P5": "P5",
}
HP_CUSTOM_SLOTS = 4
HP_CUSTOM_PARAM = "hp_custom"


def hp_custom_slots():
    """[(key, name) or None] * 4: the driver's custom headphone slots (0.12.2)."""
    raw = module_param(HP_CUSTOM_PARAM) or ""
    slots = [None] * HP_CUSTOM_SLOTS
    for n, ent in enumerate(raw.split(";")[:HP_CUSTOM_SLOTS]):
        if "=" in ent:
            k, v = ent.split("=", 1)
            if k.strip():
                slots[n] = (k.strip(), v.strip())
    return slots


def hp_file(key):
    """Where the driver would find hp/<key>.bin, or None."""
    for d in HP_DIRS:
        f = os.path.join(d, "creative-ae9", "hp", f"{key}.bin")
        if os.path.exists(f):
            return f
    return None


def hp_item_files(items):
    """For each Headphone Profile item: (key, installed). Off is (None, True);
    an item SBC doesn't know is (None, True) too (shown as is)."""
    out = []
    # Off + Creative's models + the custom slots (driver 0.12.2)
    custom0 = 1 + len(HP_KEYS) if len(items) == 1 + len(HP_KEYS) + HP_CUSTOM_SLOTS else None
    slots = hp_custom_slots() if custom0 is not None else []
    for i, name in enumerate(items):
        if custom0 is not None and i >= custom0:
            n = i - custom0
            key = slots[n][0] if slots[n] else f"custom{n + 1}"
        else:
            key = HP_KEYS.get(name)
        out.append((key, True if key is None else hp_file(key) is not None))
    return out


# a DSP-mode stream bind (the format code follows the stream's rate, bits and channels)
DSP_PATH_LOG = (r"switching the running stream to DSP mode"
                r"|router chip stream format (0x[0-9a-f]{2} ok|now 0x)")
# what undoes it: a DSP (re)load (driver reload, wake) or Direct Mode on
DSP_PATH_RESET_LOG = r"DSP firmware downloaded and running|Direct Mode on"


def dsp_path_ready():
    """True if the DSP's output path is set up: a playback stream ran in DSP
    mode since the DSP last loaded and since Direct Mode was last switched
    on. The driver's mic monitor is silent until then. From the kernel log;
    None when it can't be read."""
    try:
        r = subprocess.run(["journalctl", "-k", "-b", "-q", "--no-pager", "-o", "cat",
                            "-g", f"{DSP_PATH_LOG}|{DSP_PATH_RESET_LOG}"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode not in (0, 1):
        return None
    return dsp_path_from_log(r.stdout)


def dsp_path_from_log(text):
    """The latest of those kernel log lines says whether the path is up."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return bool(lines) and re.search(DSP_PATH_LOG, lines[-1]) is not None


def headphone_curves():
    """How many headphone curves are installed (0: the profiles stay off)."""
    for d in HP_DIRS:
        try:
            n = sum(1 for f in os.listdir(os.path.join(d, "creative-ae9", "hp")) if f.endswith(".bin"))
        except OSError:
            continue
        if n:
            return n
    return 0


def speaker_level(ch):
    return f"Speaker Level {ch} Volume"           # dB, -12..+12


def speaker_distance(ch):
    return f"Speaker Distance {ch}"               # cm, 0..500: delays that speaker


def fx_switch(effect):
    return f"FX {effect} Switch"


def fx_level(effect):
    return f"FX {effect} Volume"


def eq_band(band):
    return f"EQ {band} Volume"


EQ_CONTROLS = [EQ_PREGAIN] + [eq_band(b) for b in EQ_BANDS]


# The kernel's ca0132 driver names the same features its own way (route B).
# The app keeps our names; AE9._name() turns them into these on a ca0132
# card, and events come back under ours. None: our control has no ca0132
# match even though a ca0132 control has its name (it means something else
# there). Names not listed are looked up as they are, so a control only our
# driver has is simply missing. Exact names from the kit's ca0132 fixture
# (sbae9kit.testing.ca0132, from ca0132.c). Values aren't translated here:
# where the ranges differ (Master, Capture, the EQ bands, the crossover) that
# comes next.
CA0132_NAMES = {
    SBX: "Enable OutFX Playback Switch",
    SV_MODE: "FX: Smart Volume Setting",
    EQ_ON: "FX: Equalizer Playback Switch",
    EQ_PRESET: "FX: Equalizer Preset Switch",
    OUTPUT: "Output Select",
    SPEAKER_CFG: "Surround Channel Config",
    HP_GAIN: "AE-5: Headphone Gain",
    DAC_FILTER: "AE-5: Sound Filter",
    INPUT_SELECT: "Input Source",
    BASS_REDIRECT: "Bass Redirection",
    BASS_XOVER: "Bass Redirection Crossover",
    VC: "Enable InFX Capture Switch",
    VC_AEC: "FX: Echo Cancellation Capture Switch",
    VC_NR: "FX: Noise Reduction Capture Switch",
    VC_SVM: "FX: Mic SVM Capture Switch",
    VC_FOCUS: "FX: Voice Focus Capture Switch",
    FX_BASS_XOVER: "FX: X-Bass Crossover Playback Volume",
    VC_MORPH: "VoiceFX Capture Switch",
    # 0 / 10 / 20 / 30 dB as an enum: its index is our 0..3 (MIC_GAIN_LABELS)
    MIC_GAIN: "Mic Boost Capture Switch",
    # ca0132's is the S/PDIF PCM's channel status (device 1), not our
    # separate optical PCM 4's: the passthrough repair isn't for it
    OPTICAL_IEC958: None,
}
for _e, _theirs in (("Surround", "Surround"), ("Crystalizer", "Crystalizer"),
                    ("Bass", "X-Bass"), ("Smart Volume", "Smart Volume"),
                    ("Dialog Plus", "Dialog Plus")):
    CA0132_NAMES[fx_switch(_e)] = f"FX: {_theirs} Playback Switch"
    CA0132_NAMES[fx_level(_e)] = f"FX: {_theirs} Playback Volume"
for _i, _b in enumerate(EQ_BANDS):
    CA0132_NAMES[eq_band(_b)] = f"EQ Band{_i} Playback Volume"

# Values on another scale there: (ours -> ca0132's, ca0132's -> ours), each
# f(card, value). From ca0132.c (read 2026-12-16):
#   - EQ bands: 0..48 = -24..+24 dB in 1 dB steps (equalizer_vals_lookup);
#     ours are 0..24 = -12..+12 dB, so ca0132's beyond +-12 read as our ends;
#   - Bass Redirection Crossover: float_xbass_xover_lookup[value], 10 Hz
#     steps from 10 Hz, so value v is (v + 1) * 10 Hz (X-Bass's own
#     crossover indexes value - 1; this one doesn't); ours is in Hz;
#   - X-Bass Crossover: the same table at value - 1, so value v is v * 10 Hz;
#   - Capture Volume: ca0132's HD-audio amp (0..90 in the kit's fixture, a
#     guess there), ours 0..99: scaled by the control's own top. Its dB
#     comes from the codec's amp caps, not known without a card.
# Master isn't here: the app already scales it by the control's top
# (master_max()). Its 0.5 dB-step curve is the AE-9's; ca0132's step size
# needs a card's dump.
def _mic_top(card):
    c = card.control(MIC)
    return c.max if c and c.max > 0 else 99


CA0132_VALUES = {
    BASS_XOVER: (lambda card, hz: max(1, min(100, int(round(hz / 10)) - 1)),
                 lambda card, v: (v + 1) * 10),
    FX_BASS_XOVER: (lambda card, hz: max(1, min(100, int(round(hz / 10)))),
                    lambda card, v: v * 10),
    MIC: (lambda card, v: int(round(v * _mic_top(card) / 99)),
          lambda card, v: int(round(v * 99 / _mic_top(card)))),
}
for _b in EQ_BANDS:
    CA0132_VALUES[eq_band(_b)] = (lambda card, v: v + 12,
                                  lambda card, v: max(0, min(24, v - 12)))
# ca0132's name -> ours, for events
CA0132_OURS = {v: k for k, v in CA0132_NAMES.items() if v}
# enum items worded differently, ca0132's -> ours (same order)
CA0132_ITEMS = {
    OUTPUT: {"Headphone": "Headphones"},
    INPUT_SELECT: {"Line In": "Line-In"},
}

MODULE_PARAMS = ae9.MODULE_PARAMS


# --- volume curves ------------------------------------------------------------
# The desktop (PipeWire) maps its slider cubically: amplitude = pct^3. Using the
# same curve keeps our slider at the same spot as the KDE/GNOME one.
MASTER_MAX = 254   # the AE-9's Master: 0..254 = -127..0 dB (the AE-7's: 0..180, -90..0 dB)


# On the kernel's ca0132 driver Master's dB step comes from the card's codec
# (not known without a card): its slider is linear in steps there, and
# levels read as a percentage instead of dB.
def master_raw_to_pct(raw, top=MASTER_MAX):
    if raw <= 0:
        return 0.0
    if not on_our_driver():
        return min(1.0, raw / top)
    db = (raw - top) / 2.0
    return min(1.0, 10 ** (db / 60.0))


def master_pct_to_raw(pct, top=MASTER_MAX):
    if pct <= 0.0005:
        return 0
    if not on_our_driver():
        return max(0, min(top, int(round(pct * top))))
    db = 60.0 * math.log10(pct)
    return max(0, min(top, int(round(top + db * 2))))


def master_raw_to_db(raw, top=MASTER_MAX):
    """Master's 0.5 dB steps, 0 dB at the control's own maximum."""
    return (raw - top) / 2.0


def mic_raw_to_db(raw):
    return raw - 90  # 99 -> +9 dB


def _ca0132_db(name, theirs_raw):
    """dB of a ca0132 control's raw value, from the control's own dB scale
    (its TLV, read by the kit, 0.8.0): (dB, muted) or None when the card
    gives none. `name` is ours; the control is ca0132's (CA0132_NAMES)."""
    if _LIVE is None or on_our_driver() or not hasattr(_LIVE, "db_scale"):
        return None
    theirs = CA0132_NAMES.get(name, name)
    try:
        scale = _LIVE.db_scale(theirs)
        c = _LIVE.controls.get(theirs)
    except (OSError, KeyError, TypeError):
        return None
    if not scale or c is None:
        return None
    muted = bool(scale.mute) and theirs_raw <= c.min
    return scale.min_db + (theirs_raw - c.min) * scale.step_db, muted


def _ca0132_top(name):
    c = _LIVE.controls.get(CA0132_NAMES.get(name, name)) if _LIVE is not None else None
    return c.max if c is not None and c.max > 0 else 99


def master_db(raw, top):
    """Master's dB at `raw` (None: not known): our curve, or a ca0132
    card's own scale. -inf at 0 on ours."""
    if on_our_driver():
        return master_raw_to_db(raw, top) if raw else float("-inf")
    got = _ca0132_db(MASTER, raw)
    if got is None:
        return None
    return float("-inf") if got[1] else got[0]


def master_text(raw, top):
    """Master's level for a label: dB, or a percentage on a ca0132 card
    whose control gives no dB scale."""
    db = master_db(raw, top)
    if db is None:
        return f"{round(100 * raw / top)}%" if top > 0 else "?"
    return "−∞ dB" if db == float("-inf") else f"{db:.1f} dB"


def mic_text(raw):
    """The mic level (our 0..99) for a label: dB, or a percentage on a
    ca0132 card whose control gives no dB scale."""
    if raw == 0:
        return "muted"
    if not on_our_driver():
        got = _ca0132_db(MIC, int(round(raw * _ca0132_top(MIC) / 99)))
        if got is None:
            return f"{round(100 * raw / 99)}%"
        return "muted" if got[1] else f"{got[0]:+.0f} dB"
    return f"{mic_raw_to_db(raw):+d} dB"


NOT_ANSWERING = ("The sound card stopped answering, so changes don't reach it. Reload the driver "
                 "(Sound Blaster Command shows the steps) or power the PC off and on.")
# Reloading the driver: everything that holds the card's ALSA devices has to
# let go first, or modprobe -r says the module is in use. The app lets go by
# itself while the card isn't answering.
_UNITS = "pipewire.socket pipewire-pulse.socket pipewire pipewire-pulse wireplumber"
_OURS = "sbae9-sbc-encoder.service ae9-headroom.service"
RELOAD_TOOL = "ae9-reload"     # driver 0.12.9+: the whole sequence below in one command
                               # (ae-reload from 0.15.1: see tool_name)


def _which(name):
    return shutil.which(name)


def driver_tool(name):
    """The path of the driver's command `name` ("reload", "hp-profile", ...):
    ae-<name> (driver 0.15.1+) if installed, else ae9-<name>, else None."""
    return ae9.driver_tool(name, which=lambda n: _which(n))


def tool_name(name):
    """The driver's command `name` as users should type it: the installed
    name (ae-<name> or ae9-<name>), else ae9-<name>, which every driver to
    0.15.x has."""
    return ae9.tool_name(name, which=lambda n: _which(n))


_TOOL_RE = re.compile(r"\bae9?-(reload|full-dump|get-firmware|hp-profile|optical-passthrough|"
                      r"ae7-enable|ae5-enable)\b")


def tool_text(text):
    """`text` with each of the driver's command names as installed (tool_name)."""
    return _TOOL_RE.sub(lambda m: tool_name(m.group(1)), text)


def reload_tool():
    """The driver's reload command, if it's installed (driver 0.12.9+). None for
    a card on the kernel's ca0132 driver: it reloads ours, not that one."""
    return _which_reload() if on_our_driver() else None


def _which_reload():
    return driver_tool("reload")


# ae9-reload (driver 0.12.13+) writes its PID while it reloads (the rules
# live in the kit: sbae9kit.ae9.reload_notice_*); every app holding the card
# lets go, so a healthy card can be reloaded too. The timings are this app's.
RELOAD_NOTICE_MAX_S = ae9.RELOAD_NOTICE_MAX_S
RELOAD_NOTICE_POLL_MS = 250   # ae9-reload waits 5 s for the card to be let go
RELOAD_BACK_WAIT_S = 30       # after the notice: how long to watch for the card to come back
RELOAD_SETTLE_MS = 1000       # the card is back: settle, then reopen


def reload_notice_path():
    return ae9.reload_notice_path()


def reload_notice_active():
    """ae9-reload is reloading the driver (see sbae9kit.ae9.reload_notice_active).
    Never for a card on the kernel's ca0132 driver: our reload leaves it be."""
    return on_our_driver() and ae9.reload_notice_active(reload_notice_path())


RELOAD_STEPS = (
    f"systemctl --user stop {_OURS} {_UNITS}\n"
    "sudo systemctl stop alsa-state\n"
    "sudo modprobe -r snd-hda-codec-creative-ae9 && sudo modprobe snd-hda-codec-creative-ae9\n"
    "sleep 25    # the DSP firmware loads\n"
    "sudo systemctl start alsa-state\n"
    f"systemctl --user start {_UNITS} {_OURS}")


class AE9(QObject):
    changed = Signal(str)         # control name whose value changed
    info_changed = Signal(str)    # control name whose active state changed
    connection_changed = Signal(bool)
    answering_changed = Signal(bool)
    reloading_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.mixer = None
        self.card_index = -1
        self.longname = ""
        # controls whose value changes aren't signalled: frames the app sends
        # many times a second itself (the Lighting motions' colours)
        self.quiet = set()
        self.answering = True     # False: writes fail with ENODEV (driver 0.12.8: codecs
                                  # stopped answering, or the card dropped off the bus)
        self._reload_seen = False  # while not answering: the driver went away since
        self._notifier = None
        self._retry = QTimer(self, interval=3000)
        self._retry.timeout.connect(self._try_open)
        # ae9-reload's notice (driver 0.12.13+): let go of the card while it reloads
        self.reloading = False
        self._back_by = None      # after the notice: watch for the card until then
        self._notice = QTimer(self, interval=RELOAD_NOTICE_POLL_MS)
        self._notice.timeout.connect(self._check_notice)
        self._notice.start()
        if reload_notice_active():
            self._start_reloading()
        else:
            self._try_open()

    # --- connection ---------------------------------------------------------
    @property
    def present(self):
        return self.mixer is not None

    def _check_notice(self):
        active = reload_notice_active()
        if active and not self.reloading:
            self._start_reloading()
        elif not active and self.reloading:
            self._set_reloading(False)
            self._reload_seen = True      # the driver went away and is coming back
            self._back_by = time.monotonic() + RELOAD_BACK_WAIT_S
        if self._back_by is not None and not self.reloading:
            if driver_loaded() and card_listed():
                self._back_by = None
                QTimer.singleShot(RELOAD_SETTLE_MS, self._try_open)
            elif time.monotonic() > self._back_by:
                self._back_by = None      # not back: the usual retry looks from now on
                self._retry.start()

    def _start_reloading(self):
        """ae9-reload is reloading: close everything, touch nothing until it's done."""
        self._back_by = None
        self._retry.stop()
        had = self.mixer is not None
        self._close()
        self._set_reloading(True)
        if had:
            self.connection_changed.emit(False)

    def _set_reloading(self, on):
        if on != self.reloading:
            self.reloading = on
            self.reloading_changed.emit(on)

    def _try_open(self):
        if self.reloading or self.mixer is not None:
            return
        if not self.answering:
            # Not answering: the card's devices stay closed (an open one keeps
            # modprobe -r from unloading the driver), and only /sys and /proc
            # are looked at until the driver has gone away and come back.
            here = driver_loaded() and card_listed()
            if not self._reload_seen:
                self._reload_seen = not here
                return
            if not here:
                return
        redetect()          # the card (or which one) may have changed since
        idx = alsa.find_card(*card_hints())
        if idx < 0:
            self._retry.start()
            return
        try:
            self.mixer = alsa.Mixer(idx)
        except OSError:
            self._retry.start()
            return
        use_mixer(self.mixer)
        if not self._card_answering():
            # already stopped (e.g. "Try again" too early): let go at once
            self._close()
            self._reload_seen = False
            self._set_answering(False)
            return
        self._retry.stop()
        self._set_answering(True)
        self.card_index = idx
        self.longname = alsa.card_longname(idx)
        try:
            fd = self.mixer.subscribe()
        except OSError:
            # gone between the open and now (CardLost): look for it again
            self._close()
            self.card_index = -1
            self._retry.start()
            return
        self._notifier = QSocketNotifier(fd, QSocketNotifier.Read, self)
        self._notifier.activated.connect(self._on_events)
        self.connection_changed.emit(True)

    def _close(self):
        if self._notifier:
            self._notifier.setEnabled(False)
            self._notifier.deleteLater()
            self._notifier = None
        if self.mixer:
            self.mixer.close()
            if _LIVE is self.mixer:
                use_mixer(None)
        self.mixer = None

    def _lost(self):
        self._close()
        self.connection_changed.emit(False)
        if not self.reloading:
            self._retry.start()

    def _card_lost(self):
        """A call raised CardLost (kit 0.5.0): the card is gone and the mixer
        has let go of it (its fd is closed). Stop watching the fd now, and
        let go of the mixer once the caller's call has returned."""
        if self._notifier:
            self._notifier.setEnabled(False)
        QTimer.singleShot(0, self._lost_if_gone)

    def _lost_if_gone(self):
        if self.mixer is not None and self.mixer.lost:
            self._lost()

    def _read_failed(self, e):
        if isinstance(e, alsa.CardLost):
            self._card_lost()

    def _card_answering(self):
        """The driver's "Card Answering" (0.12.9+); True without it."""
        if not (self.mixer and self.mixer.has(CARD_ANSWERING)):
            return True
        try:
            return bool(self.mixer.get(CARD_ANSWERING))
        except OSError as e:
            self._read_failed(e)   # CardLost: let go of it
            return True       # a failed read: the ENODEV write path still catches it

    def _stopped_answering(self):
        """ENODEV: let go of the card so the driver can be reloaded."""
        self._reload_seen = False
        self._set_answering(False)
        self._lost()

    def switch_to(self, card_id):
        """Manage another card (two cards in the machine): let go of this one
        and open that one. Returns False while the driver reloads."""
        if self.reloading:
            return False
        select(card_id)
        had = self.mixer is not None
        self._close()
        self._retry.stop()
        self.card_index = -1
        self.longname = ""
        self._reload_seen = True
        self._set_answering(True)
        if had:
            self.connection_changed.emit(False)
        self._try_open()
        return True

    def retry(self):
        """The user's "Try again": open the card now, reloaded or not."""
        if self.reloading:
            return
        self._reload_seen = True
        self._try_open()

    def _on_events(self, *_):
        if not self.mixer:
            return
        try:
            events = self.mixer.read_events()
        except OSError:         # CardLost (kit 0.5.0): the card is gone
            self._lost()
            return
        if not events:
            # readable but nothing to read: the kit raises CardLost for a
            # card that's gone, and so does this read if it went quietly
            try:
                self.mixer.get(MASTER)
            except (OSError, KeyError):
                self._lost()
            return
        for numid, mask in events:
            if self.mixer is None:      # a handler let go of the card
                return
            if mask == alsa.EVENT_MASK_REMOVE:
                # one control removed: the card going away is CardLost (kit
                # 0.5.0), not this. Its row goes, as an added one's comes.
                c = self.mixer.by_numid.get(numid)
                try:
                    self.mixer.rescan()
                except OSError:
                    self._lost()
                    return
                if c:
                    self.info_changed.emit(self._ours(c.name))
                continue
            if mask & alsa.EVENT_MASK_ADD:
                try:
                    self.mixer.rescan()
                except OSError:         # the card went away while listing (kit 0.4.3 raises)
                    self._lost()
                    return
            c = self.mixer.by_numid.get(numid)
            if not c:
                continue
            if mask & alsa.EVENT_MASK_INFO:
                try:
                    self.mixer.refresh_info(numid)
                except OSError:
                    # e.g. a handler's read found the card gone (kit 0.5.0's
                    # CardLost) and the mixer closed: nothing more to read
                    if self.mixer.lost:
                        self._lost()
                        return
            if mask & (alsa.EVENT_MASK_INFO | alsa.EVENT_MASK_ADD):
                # a new control can show a row (Line-In, NR level): pages re-check
                self.info_changed.emit(self._ours(c.name))
            if mask & alsa.EVENT_MASK_VALUE and c.name not in self.quiet:
                if c.name == CARD_ANSWERING and not self._card_answering():
                    self._stopped_answering()
                    return
                self.changed.emit(self._ours(c.name))

    # --- generic access ----------------------------------------------------------
    def _name(self, name):
        """The control's name on this driver: `name`, or an older name for it;
        on a ca0132 card, that driver's name for it (CA0132_NAMES)."""
        if name in CA0132_NAMES and not on_our_driver():
            return CA0132_NAMES[name] or ""
        if self.mixer and not self.mixer.has(name):
            for old in ALIASES.get(name, ()):
                if self.mixer.has(old):
                    return old
        return name

    def _ours(self, name):
        """A control's name in events: ours for a ca0132 one (CA0132_OURS)."""
        if name in CA0132_OURS and not on_our_driver():
            return CA0132_OURS[name]
        return name

    def _items_ours(self, name, items):
        """A ca0132 enum's items in our words (CA0132_ITEMS). The AE-7 on
        ca0132 lists "Front Microphone" but refuses it (no front mic, kit
        feature front_mic): left off the end."""
        words = CA0132_ITEMS.get(name)
        if not words or on_our_driver():
            return list(items)
        items = list(items)
        if (name == INPUT_SELECT and items and items[-1] == "Front Microphone"
                and not feature("front_mic", True)):
            items = items[:-1]
        return [words.get(i, i) for i in items]

    def _value(self, name, value, ours=True):
        """A value of our control `name` on a ca0132 card: from ca0132's
        scale to ours (ours=True) or back (CA0132_VALUES). Unchanged on
        our driver, and for enums given by name and switches."""
        conv = CA0132_VALUES.get(name)
        if conv is None or isinstance(value, (str, bool)) or on_our_driver():
            return value
        return conv[0 if not ours else 1](self, value)

    def has(self, name):
        return bool(self.mixer and self.mixer.has(self._name(name)))

    def get(self, name, default=None):
        ours, name = name, self._name(name)
        if not self.has(name):
            return default
        try:
            return self._value(ours, self.mixer.get(name))
        except OSError as e:
            self._read_failed(e)
            return default

    def set(self, name, value, force=False):
        ours, name = name, self._name(name)
        if not self.has(name):
            return False
        try:
            if isinstance(value, str):
                value = self._items_ours(ours, self.mixer.controls[name].items).index(value)
            value = self._value(ours, value, ours=False)
            if not force and self.mixer.get(name) == value:
                return True
            self.mixer.set(name, value)
            self._set_answering(True)
            return True
        except OSError as e:
            self._write_failed(e)
            return False

    def write(self, name, value):
        """Write a control and say why it failed: 0, or the error number
        (e.g. EBUSY: phantom power right after the card started)."""
        ours, name = name, self._name(name)
        if not self.has(name):
            return errno.ENOENT
        try:
            self.mixer.set(name, self._value(ours, value, ours=False))
            self._set_answering(True)
            return 0
        except OSError as e:
            self._write_failed(e)
            return e.errno or errno.EIO

    def _write_failed(self, e):
        if isinstance(e, alsa.CardLost):
            # the card is gone, not stopped answering: open it again when it's back
            self._card_lost()
            return
        if e.errno == errno.ENODEV and self.answering:
            # after the caller's write returns: it may still use the mixer
            QTimer.singleShot(0, self._stopped_answering)
            self._set_answering(False)

    def _set_answering(self, ok):
        if ok != self.answering:
            self.answering = ok
            self.answering_changed.emit(ok)

    def iec958(self, name):
        """An IEC958 control's 24 channel-status bytes, or None."""
        name = self._name(name)
        if not self.has(name):
            return None
        try:
            return self.mixer.get_iec958(name)
        except OSError as e:
            self._read_failed(e)
            return None

    def has_strip(self):
        """The AE-5's LED strip controls (newer kernels), and a kit that
        reads and writes bytes controls."""
        return (self.has(LED_STRIP) and hasattr(self.mixer, "get_bytes")
                and hasattr(self.mixer, "set_bytes"))

    def strip_colors(self):
        """The strip's LEDs as (r, g, b), LED_STRIP_MAX of them; None
        without the control."""
        if not self.has_strip():
            return None
        try:
            data = bytes(self.mixer.get_bytes(self._name(LED_STRIP)))
        except OSError as e:
            self._read_failed(e)
            return None
        data = data[:LED_STRIP_MAX * 3].ljust(LED_STRIP_MAX * 3, b"\0")
        return [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]

    def set_strip_colors(self, colors):
        """Send the strip (r, g, b) per LED: one frame, the rest dark."""
        if not self.has_strip():
            return False
        data = bytearray(LED_STRIP_MAX * 3)
        for i, rgb in enumerate(list(colors)[:LED_STRIP_MAX]):
            data[i * 3:i * 3 + 3] = bytes(max(0, min(255, int(v))) for v in rgb)
        try:
            self.mixer.set_bytes(self._name(LED_STRIP), bytes(data))
            self._set_answering(True)
            return True
        except OSError as e:
            self._write_failed(e)
            return False

    # Our driver's LED colour controls (the Lighting page's, names in
    # lighting.CONTROLS): bytes, R,G,B per LED, as the strip's above
    def has_bytes(self, name):
        """A bytes control, and a kit that reads and writes them."""
        return (self.has(name) and hasattr(self.mixer, "get_bytes")
                and hasattr(self.mixer, "set_bytes"))

    def led_colors(self, name):
        """A bytes control's LEDs as (r, g, b); None without it."""
        if not self.has_bytes(name):
            return None
        try:
            data = bytes(self.mixer.get_bytes(self._name(name)))
        except OSError as e:
            self._read_failed(e)
            return None
        data = data[:len(data) // 3 * 3]
        return [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]

    def set_led_colors(self, name, colors):
        """Send (r, g, b) per LED to a bytes control: the rest of it dark."""
        if not self.has_bytes(name):
            return False
        size = self.mixer.controls[self._name(name)].count
        data = bytearray(size)
        for i, rgb in enumerate(list(colors)[:size // 3]):
            data[i * 3:i * 3 + 3] = bytes(max(0, min(255, int(v))) for v in rgb)
        try:
            self.mixer.set_bytes(self._name(name), bytes(data))
            self._set_answering(True)
            return True
        except OSError as e:
            self._write_failed(e)
            return False

    def int_range(self, name):
        """An integer control's (min, max); None without it."""
        if not self.has(name):
            return None
        c = self.mixer.controls[self._name(name)]
        return (c.min, c.max)

    def passthrough(self):
        """Optical out sends non-audio (AC-3 / DTS): None without the control."""
        st = self.iec958(OPTICAL_IEC958)
        return None if st is None else bool(st[0] & IEC958_NONAUDIO)

    def clear_passthrough(self):
        """Back to PCM audio on optical out (a stuck passthrough)."""
        st = self.iec958(OPTICAL_IEC958)
        if st is None or not st[0] & IEC958_NONAUDIO:
            return True
        try:
            self.mixer.set_iec958(OPTICAL_IEC958, bytes([st[0] & ~IEC958_NONAUDIO]) + st[1:])
            return True
        except OSError as e:
            self._write_failed(e)
            return False

    def writable(self, name):
        c = self.control(name)
        return bool(c and c.writable)

    def control(self, name):
        return self.mixer.controls.get(self._name(name)) if self.mixer else None

    def items(self, name):
        c = self.control(name)
        return self._items_ours(name, c.items) if c else []

    def get_item(self, name):
        c = self.control(name)
        v = self.get(name)
        if c is None or v is None or v >= len(c.items):
            return None
        return self._items_ours(name, c.items)[v]

    def inactive(self, name):
        c = self.control(name)
        return bool(c and c.inactive)

    def all_controls(self):
        return list(self.mixer.controls.values()) if self.mixer else []

    # --- feature helpers --------------------------------------------------------
    def master_max(self):
        """Master's top raw value, 0 dB: 254 on the AE-9, 180 on the AE-7."""
        c = self.control(MASTER)
        return c.max if c and c.max > 0 else MASTER_MAX

    def has_direct(self):
        """The card has a Direct Mode Switch (the AE-7 only with ae7=4+)."""
        return self.has(DIRECT)

    def is_direct(self, default=True):
        return direct_on(self, default)

    @property
    def dsp_active(self):
        """True when audio runs through the DSP with SBX on (effects audible)."""
        return self.present and not self.is_direct() and bool(self.get(SBX, False))

    @property
    def eq_path(self):
        """True when the EQ is in the DSP's path (heard, if it's on). With SBX
        on, as dsp_active. With SBX off: drivers before 0.15.3 mark the EQ
        controls inactive where it isn't heard (drivers before 0.14, the
        AE-7 before 0.14, Scout Mode on). From 0.15.3 nothing is marked
        inactive (so a restore at boot keeps them), and the driver's rule is
        applied here: with SBX off, Scout Mode takes the EQ out."""
        if not self.present or self.is_direct():
            return False
        if self.get(SBX, False):
            return True
        if self.inactive(EQ_ON):
            return False
        return self.has(EQ_ON) and not self.get(SCOUT, False)

    def eq_db(self):
        """[pre-gain, 31Hz .. 16kHz] in dB."""
        return [(self.get(n, 12) or 0) - 12 for n in EQ_CONTROLS]

    def set_eq_db(self, values):
        for name, db in zip(EQ_CONTROLS, values):
            self.set(name, int(round(db)) + 12)

    def snapshot(self):
        """Everything an SBX profile stores."""
        return {
            "fx": {e: [bool(self.get(fx_switch(e), False)), int(self.get(fx_level(e), 50))] for e in EFFECTS},
            "sv_mode": self.get_item(SV_MODE) or "Normal",
            "eq_on": bool(self.get(EQ_ON, False)),
            "eq_preset": self.get_item(EQ_PRESET),
            "eq": self.eq_db(),
        }

    def apply(self, profile, include_eq=True):
        for e, (on, lvl) in profile.get("fx", {}).items():
            self.set(fx_level(e), int(lvl))
            self.set(fx_switch(e), bool(on))
        if profile.get("sv_mode") in self.items(SV_MODE):
            self.set(SV_MODE, profile["sv_mode"])
        if include_eq and "eq" in profile:
            preset = profile.get("eq_preset")
            if preset in self.items(EQ_PRESET):
                # The preset carries 0.1 dB values the band controls can't; only
                # write bands when the profile edited them.
                self.set(EQ_PRESET, preset, force=True)
            if any(abs(a - b) > 0.55 for a, b in zip(self.eq_db(), profile["eq"])):
                self.set_eq_db(profile["eq"])
            self.set(EQ_ON, bool(profile.get("eq_on", True)))


def direct_on(card, default=True):
    """Direct Mode is on, for any card object with present / has / get. An
    AE-7 without the switch plays through the DSP (no ae7=4): False. The
    AE-9 reads a missing switch as Direct Mode, as it always has. `default`
    is for no card at all."""
    if not card.present:
        return default
    if not on_our_driver():
        return False          # the kernel's ca0132: DSP only, no Direct Mode
    if not card.has(DIRECT):
        return is_ae9()
    return bool(card.get(DIRECT, True))


def no_direct(card):
    """A card that plays through the DSP only: an AE-7 without the Direct
    Mode Switch (no ae7=4). Never the AE-9: its old drivers' missing switch
    reads as Direct Mode, as before. Every card on the kernel's ca0132."""
    if not card.present:
        return False
    if not on_our_driver():
        return True
    return not card.has(DIRECT) and not is_ae9()


def dsp_waiting_rate(card, live):
    """Direct Mode is off but the stream still plays direct, at this rate (Hz):
    the driver puts only 48 kHz streams (and 96 kHz with dsp_96k) through
    the DSP, so DSP mode and the effects start with the next 48 kHz stream.
    None when DSP mode is on, Direct Mode is on, or nothing plays (the
    switch then happens at the next stream by itself)."""
    if not live or not card.present or card.is_direct() or not on_our_driver():
        return None     # (our driver's DSP switching: not the kernel's ca0132)
    rate = live[0]
    if rate == 48000 or (rate == 96000 and dsp_96k()):
        return None
    return rate


# --- which card (sbae9kit's board detection) ------------------------------------
# The AE-9 now, the AE-7 later: the ALSA id, names and wording come from the
# picked card. With none found they fall back to the AE-9's, so an AE-9
# machine looks exactly as before. What a card can do is still decided by its
# controls and PCMs (AE9.has(), has_playback_pcm()); the card's profile (its
# model's features) only says what controls can't: wording, which head-unit
# texts make sense, the DAC filter count.
#
# With two cards in the machine the user picks one (the title bar's menu,
# settings["card"]): select() takes its ALSA id, which stays put across boots
# (card numbers don't).
AE9_SHORT = "AE-9"
_found = []        # [cards] once looked (find_cards()), until redetect()
_pick = [None]     # the picked card's ALSA id; None: the first
# The driver families to look for. Ours only by default; with the opt-in
# (settings["ca0132_cards"], route B, not finished) also the cards the
# kernel's ca0132 driver runs: the Z, ZxR, Recon3D, Recon3Di, and an AE-5 or
# AE-7 left on it.
_drivers = [(ae9.boards.AE,)]


# Models the kit keeps reserved (supported=False) until the driver that runs
# them is out, and how the app tells that driver is here: the AE-5 / AE-5 Plus
# from driver 0.15.0 (experimental, opt-in ae5=1). Its test builds still say
# 0.14.1, so the module's ae5 option being on counts too (no 0.14.x has it).
RESERVED = {"ae5": ((0, 15, 0), "ae5")}


def _reserved_ok(c):
    """A card of a RESERVED model counts only once our driver really runs
    it (kit 0.7.6 lists the AE-5 as supported; the app still checks, which
    a real driver passes: it binds an AE-5 only with ae5=1). Other cards:
    as the kit says."""
    if c.driver != DRIVER_AE or c.key not in RESERVED:
        return c.model.supported or c.driver != DRIVER_AE
    version, option = RESERVED[c.key]
    if ae9.driver_at_least(*version, version=_version() or ""):
        return True
    return str(_param(option) or "").strip().upper() in ("1", "Y")


def cards():
    """Every card on our driver (sbae9kit Cards, by ALSA card number). The
    driver's "Card Model" names each card when it has one (0.13.0+, read by
    the kit); the ALSA id, names and PCI subsystem are the fallback. A
    reserved model (the AE-5) only once our driver runs it (RESERVED)."""
    if not _found:
        found = ae9.detect_cards(drivers=_drivers[0], supported_only=False)
        _found.append([c for c in found if _reserved_ok(c)])
    return _found[0]


def ca0132_found():
    """The cards on the kernel's ca0132 driver the opt-in would add, while
    it's off ([] with it on): what the no-card screen offers to try."""
    if ae9.boards.CA0132 in _drivers[0]:
        return []
    return ae9.find_cards(drivers=(ae9.boards.CA0132,))


def look_for_ca0132(on):
    """Also find cards on the kernel's ca0132 driver (the opt-in), or not.
    A change takes effect at the next cards() call."""
    want = (ae9.boards.AE, ae9.boards.CA0132) if on else (ae9.boards.AE,)
    if want != _drivers[0]:
        _drivers[0] = want
        _found.clear()


# An AE-7 our driver doesn't run (0.13.0: experimental, opt-in): the kit's
# ae9.ae7_waiting() says "kernel", "parked" or "unbound", and
# ae9.AE7_WAITING[state] gives the words and the command. The AE-5 / AE-5
# Plus the same from driver 0.15.0 (ae9.waiting("ae5"), no "parked"), offered
# only by a driver that can run it: one with the ae5 option.


def waiting():
    """A card our driver could run but doesn't, its opt-in off: (model key,
    state) as ("ae7", "parked"), or None. Words: ae9.WAITING[key][state]."""
    state = ae9.ae7_waiting()
    if state:
        return "ae7", state
    if _param("ae5") is not None:
        state = ae9.waiting("ae5")
        if state:
            return "ae5", state
    return None


def select(card_id):
    """Manage this card (its ALSA id, "AE9" / "AE7"); None: the first one."""
    _pick[0] = card_id or None


def picked():
    """The ALSA id select() was given (None: the first card)."""
    return _pick[0]


def board():
    """The card to manage (sbae9kit Card: .id, .short, .name, .key, .hw(n)):
    the picked one if it's here, else the first. None if there's none."""
    found = cards()
    pick = (_pick[0] or "").lower()
    for c in found:
        if pick and pick in (c.id.lower(), c.key):
            return c
    # no pick: the first card on our driver, then any (a ca0132 card is
    # only found with the opt-in, and never comes before ours)
    ours = [c for c in found if getattr(c, "driver", DRIVER_AE) == DRIVER_AE]
    return (ours or found or [None])[0]


def card_label(c, among=None):
    """A card's name in the card menu: "AE-9"; "AE-9 (card 2)" when another
    card has the same name."""
    among = cards() if among is None else among
    twin = sum(1 for o in among if o.short == c.short) > 1
    return f"{c.short} (card {c.index})" if twin else c.short


def card_id():
    """The managed card's ALSA id ("AE9", "AE7"); "AE9" when none is found."""
    b = board()
    return b.id if b else "AE9"


def _this_id():
    """card_id() for functions whose `card_id` argument hides it."""
    return card_id()


def card_short():
    """ "AE-9" / "AE-7": the title bar and labels."""
    b = board()
    return b.short if b else AE9_SHORT


def card_hints():
    """What alsa.find_card looks for: the ALSA id, the full name, the short name."""
    b = board()
    return (b.id, b.name, b.short) if b else ("AE9", "Sound Blaster AE-9", AE9_SHORT)


def for_card(text):
    """`text` written for the AE-9, worded for the managed card ("AE-9" ->
    "AE-7"); unchanged on an AE-9. Module and command names (ae9-reload,
    snd-hda-codec-creative-ae9) are lower case and stay."""
    short = card_short()
    return text if short == AE9_SHORT else text.replace(AE9_SHORT, short)


def redetect():
    """Look for the cards again (after a driver reload). Returns board()."""
    _found.clear()
    ae9.refresh()
    return board()


# --- the card's profile ------------------------------------------------------------
def model():
    """The managed card's model (sbae9kit Model); the AE-9's with no card, so
    an AE-9 machine words everything as before."""
    b = board()
    return b.model if b else ae9.MODELS["ae9"]


# Cards whose Direct Mode, switched off while a stream plays above the DSP's
# rates (192 / 384 kHz), stays on until that stream stops (the AE-7 and the
# AE-5 share that code: from SBAE9)
DIRECT_UNTIL_STOP = {"ae7", "ae5"}

# The driver's start-up value of each control Settings > Reset puts back
# (driver 0.15.2). Left out: the output, the master volume, the mic and
# line-in levels, Direct Mode (the AE-9 starts in it), Head Unit Auto
# Switch and phantom power.
DEVICE_DEFAULTS_ALL = {
    "Capture Bit Depth": "24-bit",
    "Optical Out Playback Switch": True,
    "Optical Out Mirror Switch": False,
    "Line Out Virtualization Switch": False,
    "Headphone Virtualization Switch": True,
    "SBX Switch": False,
    "FX Surround Switch": True,
    "FX Surround Volume": 67,
    "FX Dialog Plus Switch": False,
    "FX Dialog Plus Volume": 50,
    "FX Smart Volume Switch": True,
    "FX Smart Volume Volume": 74,
    "FX Crystalizer Switch": True,
    "FX Crystalizer Volume": 65,
    "FX Bass Switch": False,
    "FX Bass Volume": 50,
    "FX Smart Volume Mode": "Normal",
    "EQ Switch": False,
    "EQ Preset": "Flat",
    "EQ Pre-gain Volume": 12,
    "EQ 31Hz Volume": 12,
    "EQ 62Hz Volume": 12,
    "EQ 125Hz Volume": 12,
    "EQ 250Hz Volume": 12,
    "EQ 500Hz Volume": 12,
    "EQ 1kHz Volume": 12,
    "EQ 2kHz Volume": 12,
    "EQ 4kHz Volume": 12,
    "EQ 8kHz Volume": 12,
    "EQ 16kHz Volume": 12,
    "Scout Mode Switch": False,
    "Bass Redirect Crossover": 80,
    "Bass Redirect Sub Boost Switch": False,
    "Speaker Level Front L Volume": 0,
    "Speaker Distance Front L": 0,
    "Speaker Level Front R Volume": 0,
    "Speaker Distance Front R": 0,
    "Speaker Level Center Volume": 0,
    "Speaker Distance Center": 0,
    "Speaker Level Sub Volume": 0,
    "Speaker Distance Sub": 0,
    "Speaker Level Rear L Volume": 0,
    "Speaker Distance Rear L": 0,
    "Speaker Level Rear R Volume": 0,
    "Speaker Distance Rear R": 0,
    "Headphone Profile": "Off",
    "Mic Monitor Playback Switch": False,
    "Voice Clarity Capture Switch": False,
    "Acoustic Echo Cancellation Capture Switch": False,
    "Noise Reduction Capture Switch": False,
    "Mic Smart Volume Capture Switch": False,
    "Voice Morphing Capture Enum": "Neutral",
    "Mic EQ Capture Enum": "Off",
}
DEVICE_DEFAULTS = {
    "ae9": dict(DEVICE_DEFAULTS_ALL, **{
        "PCM Bit Depth": "24-bit",
        "Head Unit Display": True,
        "DAC Filter": "Apodizing Fast Roll Off",
        "Speaker Config": "2.1",
        "Bass Redirect Switch": False,
    }),
    "ae7": dict(DEVICE_DEFAULTS_ALL, **{
        "Headphone Gain": "Low",
        "DAC Filter": "Fast Roll Off",
        "Multipurpose Input Select": "Microphone",
        "Speaker Config": "2.0",
        "Bass Redirect Switch": True,
    }),
    "ae5": dict(DEVICE_DEFAULTS_ALL, **{
        "Headphone Gain": "Low",
        "DAC Filter": "Fast Roll Off",
        "Multipurpose Input Select": "Microphone",
        "AE-5 On-Card LEDs": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        "LED Switch": True,
        "LED Brightness": 100,
        "Speaker Config": "2.0",
        "Bass Redirect Switch": True,
    }),
}


def device_defaults():
    """The managed card's reset values ({} for a card not listed)."""
    return DEVICE_DEFAULTS.get(model().key, {})


def feature(name, default=None):
    """A profile feature of the managed card (see sbae9kit.boards: head_unit,
    optical_in, direct_51, dsd, hp_gain, optical_out_max, dac_filters, lighting,
    speaker_setup, and the rate model: direct_rates, dsp_rates, mic_rates,
    whu_rates, formats; the AE-7's are driver kit 11's, provisional until 0.13.0)."""
    return model().features.get(name, default)


# The driver a card runs on. "ae": ours (snd-hda-codec-creative-ae9), the
# AE-9 and the AE-7. "ca0132": the kernel's own (the Z, ZxR, R3D, AE-5 and
# others): DSP only, no Direct Mode, none of our driver's options. The kit
# names it on the Card or its Model (`driver`); until it does, every card
# is ours, so the AE-9 and AE-7 work as before.
DRIVER_AE = "ae"
DRIVER_CA0132 = "ca0132"
CA0132_MODULE = "/sys/module/snd_hda_codec_ca0132"


def driver_family():
    """The managed card's driver: DRIVER_AE (also with no card, or when the
    kit doesn't say) or DRIVER_CA0132."""
    b = board()
    fam = getattr(b, "driver", None) or getattr(model(), "driver", None)
    return fam if fam in (DRIVER_AE, DRIVER_CA0132) else DRIVER_AE


def on_our_driver():
    """The managed card runs on our driver (or no card is found)."""
    return driver_family() == DRIVER_AE


def is_ae9():
    """The managed card is an AE-9 (or none is found: worded as the AE-9).
    For the AE-9's own texts and warnings, and to keep its behaviour as is."""
    return model().key == "ae9"


def fixed_bits():
    """The bit depth when the driver has no PCM Bit Depth control: the card's
    one format ("32-bit" on the AE-7), else the pcm_bits option (24 by default)."""
    fmts = feature("formats")
    if fmts:
        m = re.search(r"\d+", fmts[0])
        if m:
            return f"{m.group()}-bit"
    return f"{module_param('pcm_bits') or '24'}-bit"


def hp_gain_labels(items):
    """Headphone Gain's choices as Windows words them ("Low (16 - 31 ohm)"),
    when the profile's names match the control's items; else the items."""
    names = feature("hp_gain_names") or ()
    if len(names) == len(items) and all(n.startswith(i) for n, i in zip(names, items)):
        return list(names)
    return list(items)


# Controls a card has that nobody has tried on it yet: shown, marked untested.
# (The AE-7's headphone profiles were, until one was tested on a real card.)
# driver 0.14: speaker setup, optical out, and Line-In on the Input Select
UNTESTED = {"ae7": (OPTICAL_OUT,)}


# Switches a card keeps on: an off write snaps back (the driver's choice). The
# AE-7 (0.13.0): Headphone Virtualization stays on; Creative's software turns
# it off there with SBX Surround off or Direct Mode.
LOCKED_ON = {"ae7": (HP_VIRT,), "ae5": (HP_VIRT,)}   # the AE-5 as the AE-7 (SBAE9)


def locked_on(name):
    """The managed card keeps this switch on (shown on, greyed out)."""
    return name in LOCKED_ON.get(model().key, ())


def untested(name):
    """The control is there on the managed card but untested on it."""
    return name in UNTESTED.get(model().key, ())


# Cards whose Line-In records the jack as it is (driver 0.15.1's AE-5,
# card-tested): Mic Gain is held at 0 dB, Voice Clarity and Voice Morph
# leave it alone (the voice processor never takes Line-In), and the card's
# mic monitor doesn't play it. Line-In's level is LINE_IN; Capture Volume
# and Mic Gain stay the mic's, kept for the next switch back.
LINE_IN_PLAIN = ("ae5",)


def input_item(card):
    """The Multipurpose Input Select item picked ("Line-In", ...), or None."""
    return card.get_item(INPUT_SELECT) if card.present and card.has(INPUT_SELECT) else None


def line_in_picked(card):
    """The combo jack takes a line-level source (Multipurpose Input Select)."""
    return (input_item(card) or "").lower().startswith("line")


def line_in_plain(card):
    """Line-In is picked on a card whose Line-In skips Mic Gain, Voice
    Clarity and the card's mic monitor (LINE_IN_PLAIN)."""
    return model().key in LINE_IN_PLAIN and on_our_driver() and line_in_picked(card)


def has_head_unit():
    """The card has the AE-9's external head unit (jacks, knob, phantom button)."""
    return bool(feature("head_unit"))


def phones_jacks():
    """Where headphones plug in, for sentences: "the head unit's headphone jacks"."""
    return "the head unit's headphone jacks" if has_head_unit() else "the card's headphone jack"


def volume_tip(db=None):
    """The volume slider's tooltip."""
    head = "Volume" if db is None else f"Volume {db:.1f} dB"
    return head + (" (same as the head unit knob)" if has_head_unit() else "")


# Rates at which a card holds optical silent while Direct Mode plays: the
# AE-7's S/PDIF transmitter feeds its DAC then (driver 0.14). Not the AE-9.
OPTICAL_SILENT_DIRECT = {"ae7": (44100, 88200), "ae5": (44100, 88200)}   # AE-5: by its design, unmeasured
# The driver from which a card's optical keeps playing then: the AE-7 from
# 0.15.2 (only native DSD64 still holds it, a reason of its own). The AE-5
# keeps the hold.
OPTICAL_HOLD_ENDS = {"ae7": (0, 15, 2)}


def optical_holds_in_direct():
    """This card's optical goes silent while Direct Mode plays 44.1 / 88.2 kHz
    (OPTICAL_SILENT_DIRECT), on its loaded driver (OPTICAL_HOLD_ENDS)."""
    key = model().key
    if key not in OPTICAL_SILENT_DIRECT:
        return False
    ends = OPTICAL_HOLD_ENDS.get(key)
    return not (ends and driver_at_least(*ends))


def optical_silent_direct(rate):
    """Optical is silent on this card while Direct Mode plays at `rate`."""
    return (bool(rate) and rate in OPTICAL_SILENT_DIRECT.get(model().key, ())
            and optical_holds_in_direct())


def has_encoder():
    """The card has the optical encoder (Dolby / DTS on the PC): the AE-9.
    The AE-7 has PCM 4 from driver 0.14, but no encoder."""
    return bool(feature("encoder", True))


def optical_out_max():
    """The optical output's top rate (Hz), from the profile; None: not known."""
    return feature("optical_out_max")


def card_listed(card_id=None):
    """The card is in /proc/asound (looked up without opening a device)."""
    return os.path.exists(f"/proc/asound/{card_id or _this_id()}")


def driver_loaded():
    """The managed card's driver module is loaded (the card can still be
    missing): ours, or the kernel's ca0132 for a card on it."""
    return _module_loaded(ae9.MODULE if on_our_driver() else CA0132_MODULE)


def _module_loaded(path):
    return os.path.isdir(path)


def _param(name):
    """Our driver's option, read from /sys (the tests' fake replaces this)."""
    return ae9.module_param(name)


def _version():
    """Our driver's loaded version (the tests' fake replaces this)."""
    return ae9.module_version()


def module_param(name):
    """Our driver's option `name` (a string from /sys); None when the managed
    card isn't on our driver: its options belong to other cards then."""
    return _param(name) if on_our_driver() else None


# Native DSD64 (driver 0.12.14+, its pcm_dsd option; off by default on
# 0.12.14, on by default from 0.12.15): the card also offers DSD_U32_BE at
# "88200" to players that open hw:AE9,0 directly. Set live through /sys, and
# kept for the next boot in DSD_CONF (the file the driver's docs/USING.md
# names) as an explicit pcm_dsd=1 or 0: removing the file would bring back
# the driver's default, which is on from 0.12.15.
PCM_DSD = "pcm_dsd"
DSD_CONF = "/etc/modprobe.d/ae9-dsd.conf"


def dsd_conf_text(on):
    return ("# Written by Sound Blaster Command: native DSD64 on the AE-9 (driver 0.12.14+)\n"
            f"options snd-hda-codec-creative-ae9 pcm_dsd={1 if on else 0}\n")


# The AE-7's native DSD64 (driver 0.14.2, experimental): its own option,
# ae7_dsd, read at stream open like pcm_dsd, and it needs pcm_dsd on too.
# Kept for the next boot in its own file, so the AE-9's switch can't
# clobber it (and not ae7-override.conf, which ae9-ae7-enable owns).
AE7_DSD = "ae7_dsd"
AE7_DSD_CONF = "/etc/modprobe.d/ae9-ae7-dsd.conf"


def ae7_dsd_conf_text(on):
    return ("# Written by Sound Blaster Command: native DSD64 on the AE-7 (driver 0.14.2+)\n"
            f"options snd-hda-codec-creative-ae9 ae7_dsd={1 if on else 0}\n")


def _ae7_dsd():
    """The managed card is an AE-7 on a driver with its DSD option."""
    return model().key == "ae7" and module_param(AE7_DSD) is not None


def has_native_dsd():
    """The driver can play native DSD64 on this card: the AE-9 with the
    pcm_dsd option, the AE-7 with ae7_dsd (0.14.2)."""
    if model().key == "ae7":
        return _ae7_dsd()
    return bool(feature("dsd", True)) and module_param(PCM_DSD) is not None


def native_dsd_on():
    if model().key == "ae7":
        return module_param(AE7_DSD) in ("Y", "1") and module_param(PCM_DSD) in ("Y", "1")
    return module_param(PCM_DSD) in ("Y", "1")


def native_dsd_script(on):
    """The root shell script that turns native DSD on or off now and for the
    next boot (run through pkexec). The AE-7: its ae7_dsd, plus pcm_dsd when
    turning on finds that off (it needs both)."""
    v = 1 if on else 0
    if model().key == "ae7":
        path = os.path.join(MODULE_PARAMS, AE7_DSD)
        script = f"echo {v} > {path} && printf %s {shlex.quote(ae7_dsd_conf_text(on))} > {AE7_DSD_CONF}"
        if on and module_param(PCM_DSD) not in ("Y", "1"):
            script += (f" && echo 1 > {os.path.join(MODULE_PARAMS, PCM_DSD)}"
                       f" && printf %s {shlex.quote(dsd_conf_text(True))} > {DSD_CONF}")
        return script
    path = os.path.join(MODULE_PARAMS, PCM_DSD)
    return f"echo {v} > {path} && printf %s {shlex.quote(dsd_conf_text(on))} > {DSD_CONF}"


def set_native_dsd(on):
    """Turn native DSD on or off (asks for the password). True if it took."""
    if not shutil.which("pkexec"):
        return False
    try:
        subprocess.run(["pkexec", "sh", "-c", native_dsd_script(on)], timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return native_dsd_on() == on


def has_playback_pcm(device, card_id=None):
    """The driver offers playback device `device` (4 = the separate optical out)."""
    return os.path.exists(f"/proc/asound/{card_id or _this_id()}/pcm{device}p")


def has_capture_pcm(device, card_id=None):
    """The driver offers capture device `device` (1 = optical in, 2 = What U Hear,
    3 = head unit rear RCA)."""
    return ae9.has_capture_pcm(device, card_id or _this_id())


def module_version():
    """Our driver's version, for the managed card; None when the card isn't
    on our driver (our version numbers mean nothing there)."""
    return _version() if on_our_driver() else None


def installed_driver_version():
    """Our driver's loaded version whatever card is managed: the update
    dialog's (it's about our driver package, not the card)."""
    return _version()


def driver_at_least(*want):
    """True if the loaded driver's version is want (e.g. 0, 7, 0) or newer.
    False for a card that isn't on our driver."""
    return ae9.driver_at_least(*want, version=module_version() or "")


# The open mixer (the app's or a ctl command's), for the few module-level
# checks that go by a control; None while no card is open.
_LIVE = None


def use_mixer(mixer):
    global _LIVE
    _LIVE = mixer


def live_has(name):
    """The open card has this control (False while none is open)."""
    return _LIVE is not None and _LIVE.has(name)


# Cards whose Optical Out Mirror Switch plays the card's own mix, after SBX
# and the EQ (Creative's "Play stereo mix to digital output"), not the main
# output's stream bit for bit as on the AE-9: the AE-7 (driver 0.14.1).
# Tested at 44.1 / 48 kHz only; Direct Mode's 44.1 / 88.2 kHz silence of
# AE-7 Optical Out doesn't touch it.
MIRROR_MIX = ("ae7", "ae5")


def mirror_mix():
    """The managed card's optical mirror is its mix after SBX and the EQ."""
    return model().key in MIRROR_MIX


# The AE-7's DSP mode at 44.1-96 kHz came in the same driver change as its
# Multipurpose Input Select (driver kit 12, 0.14): without that control
# (0.13.0 / 0.13.1) DSP mode plays 48 kHz only. The version can't tell:
# 0.14's test builds still say 0.13.1.
AE7_DSP_OLD = (48000,)


def board_rates(kind):
    """The managed card's own rate list (the AE-7: "direct_rates",
    "dsp_rates", "mic_rates", "whu_rates"), or None: the AE-9, whose rates
    follow the driver's version and options (the functions below)."""
    r = feature(kind)
    if (r and kind == "dsp_rates" and model().key == "ae7"
            and _LIVE is not None and not _LIVE.has(INPUT_SELECT)):
        return AE7_DSP_OLD
    return tuple(r) if r else None


def all_rates_on():
    """Every rate feature is on in driver 0.12.11+ (5.1 at 96 and 192 kHz,
    DSP mode at 96 kHz, 176.4 kHz, 44.1 / 88.2 kHz, live headphone-profile
    upload): the version says so, and the driver will drop the options that
    used to. Older drivers: read the options."""
    return driver_at_least(0, 12, 11)


def surround_96k_stable():
    """Driver 0.7.0 fixed 5.1 at 96 kHz and turned it on by default
    (surround_96k=1). Before that the option was an unstable experiment."""
    if board_rates("dsp_rates"):
        return True
    if all_rates_on():
        return True
    return driver_at_least(0, 7, 0) and module_param("surround_96k") == "1"


def surround_max():
    """The highest rate 5.1 plays at: 192 kHz with the driver's surround_192k
    option on (0.9.4+), 96 kHz with a stable surround_96k (0.7.0+), else 48."""
    dsp = board_rates("dsp_rates")
    if dsp:
        return max(dsp)       # the AE-7: 5.1 in DSP mode only
    if all_rates_on():
        return 192000
    if not surround_96k_stable():
        return 48000
    return 192000 if module_param("surround_192k") == "1" else 96000


def hp_live_upload():
    """Headphone profiles load while audio plays (driver 0.12.10's default,
    its hp_live_upload option). N or missing (0.11.0-0.12.9): a new curve
    waits until every stream has stopped."""
    return all_rates_on() or module_param("hp_live_upload") in ("Y", "1")


# Driver 0.12.11 routes all of the DSP's DAC lanes: DSP mode (Direct Mode
# off) plays at Direct Mode's level. Before, it played 6 dB low.
DSP_LOUDER = ("DSP mode is 6 dB louder than before (driver 0.12.11+), on the headphones "
              "too: lower the volume before switching.")


def dsp_full_level():
    """DSP mode plays at the same level as Direct Mode (driver 0.12.11+);
    older drivers play it 6 dB low. The AE-9's change only (its warnings)."""
    return is_ae9() and driver_at_least(0, 12, 11)


def dsp_96k():
    """DSP mode (Direct Mode off) takes 96 kHz as well as 48 (driver 0.9.4+,
    its dsp_96k option, on by default)."""
    dsp = board_rates("dsp_rates")
    if dsp:
        return 96000 in dsp
    return all_rates_on() or module_param("dsp_96k") in ("Y", "1")


def wuh_96k():
    """What U Hear can record at 96 kHz as well as 48 (driver 0.9.5+, its
    wuh_96k option, on by default; always on in 0.12.11+, and 0.12.14 drops
    the option)."""
    whu = board_rates("whu_rates")
    if whu:
        return 96000 in whu
    return all_rates_on() or module_param("wuh_96k") in ("Y", "1")


def plays_176k4():
    """The driver plays 176.4 kHz (0.9.7+, its pcm_176k4 option)."""
    direct = board_rates("direct_rates")
    if direct:
        return 176400 in direct
    return all_rates_on() or module_param("pcm_176k4") in ("Y", "1")


def plays_cd_rates():
    """The driver can play 44.1 and 88.2 kHz (0.9.4+, its dac_441 option)."""
    direct = board_rates("direct_rates")
    if direct:
        return 44100 in direct
    return all_rates_on() or module_param("dac_441") is not None


def restarts_stream_on_direct():
    """Drivers with surround_192k (0.9.4+) restart a playing stream when
    Direct Mode turns on, so no pause and play is needed."""
    return all_rates_on() or module_param("surround_192k") is not None
