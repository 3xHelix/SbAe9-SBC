# SPDX-License-Identifier: GPL-2.0-only
"""Lighting: the AE-5's RGB LED strip, through the kernel's ca0132 driver
(newer kernels only: "AE-5 LED Strip" and "AE-5 LED Strip Count").

Each write of the strip sends one frame to it, which briefly reprograms the
card's audio serializer (about 10 ms): so the page writes only when the user
changes something, at most every WRITE_MS, and has no animations."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSlider, QSpinBox, QWidget)

from . import card as C
from .pages import Page
from .widgets import Segmented, Throttle, label

WRITE_MS = 100

OFF, SINGLE, GRADIENT = "off", "single", "gradient"
MODE_LABELS = {OFF: "Off", SINGLE: "Single colour", GRADIENT: "Gradient"}
PRESETS = ("#ff0000", "#ff6a00", "#ffd000", "#00ff40", "#00c8ff", "#2040ff", "#b000ff", "#ffffff")
DEFAULT_STATE = {"mode": SINGLE, "colors": ["#ff0000", "#0040ff"], "brightness": 100}

NO_CONTROLS = ("This kernel's ca0132 driver doesn't have the AE-5's LED strip controls yet; "
               "newer kernels add them.")
NO_BYTES = ("The kernel has the AE-5's LED strip controls, but this version of the app "
            "can't write them yet.")


def rgb(hex_color):
    c = QColor(hex_color)
    return (c.red(), c.green(), c.blue())


def hex_of(color):
    return "#%02x%02x%02x" % tuple(color)


def scaled(color, brightness):
    """A colour at `brightness` percent (linear on each of R, G, B)."""
    return tuple(round(v * brightness / 100) for v in color)


def render(mode, colors, brightness, count):
    """The strip's LEDs (r, g, b) for a mode: `count` lit, the rest dark."""
    count = max(1, min(C.LED_STRIP_MAX, int(count)))
    a, b = (rgb(c) for c in colors[:2])
    if mode == SINGLE:
        lit = [a] * count
    elif mode == GRADIENT:
        lit = []
        for i in range(count):
            t = i / (count - 1) if count > 1 else 0.0
            lit.append(tuple(round(x + (y - x) * t) for x, y in zip(a, b)))
    else:
        lit = [(0, 0, 0)] * count
    lit = [scaled(c, brightness) for c in lit]
    return lit + [(0, 0, 0)] * (C.LED_STRIP_MAX - count)


def guess(leds, count):
    """Best guess at the mode the strip shows: (mode, first colour, last)."""
    lit = leds[:max(1, count)]
    if not any(any(c) for c in lit):
        return OFF, None, None
    if all(c == lit[0] for c in lit):
        return SINGLE, lit[0], None
    return GRADIENT, lit[0], lit[-1]


class ColorButton(QPushButton):
    """A swatch that opens a colour picker; the colour follows the picker
    live (the page throttles the writes)."""

    def __init__(self, on_color, size=(44, 28)):
        super().__init__()
        self.on_color = on_color
        self.color = "#ffffff"
        self.setFixedSize(*size)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Pick a colour")
        self.clicked.connect(self._pick)
        self._dlg = None
        self._before = None

    def set_color(self, hex_color):
        self.color = hex_color
        self.setStyleSheet(f"QPushButton{{background:{hex_color};border:1px solid rgba(128,128,128,0.6);"
                           "border-radius:6px;}}")

    def _pick(self):
        self._before = self.color
        dlg = self._dlg = QColorDialog(QColor(self.color), self.window())
        dlg.setWindowTitle("LED colour")
        dlg.currentColorChanged.connect(lambda c: self._chosen(c.name()))
        dlg.colorSelected.connect(lambda c: self._chosen(c.name()))
        dlg.rejected.connect(self._cancelled)
        dlg.open()

    def _chosen(self, hex_color):
        if hex_color != self.color:
            self.set_color(hex_color)
            self.on_color(hex_color)

    def _cancelled(self):
        if self._before is not None:
            self._chosen(self._before)


class LightingPage(Page):
    title = "Lighting"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._loaded = False
        self.state = self._stored()
        self._push = Throttle(self._write, WRITE_MS)
        self._count_set = Throttle(self._write_count, WRITE_MS)
        self.header("Lighting")

        self.missing = label(NO_CONTROLS, "muted", wrap=True)
        self.lay.addWidget(self.missing)

        box = self.box = QFrame()
        box.setObjectName("card")
        g = QGridLayout(box)
        g.setContentsMargins(22, 18, 22, 18)
        g.setHorizontalSpacing(16)
        g.setVerticalSpacing(14)

        g.addWidget(label("Mode"), 0, 0)
        self.mode = Segmented(list(MODE_LABELS), labels=MODE_LABELS)
        self.mode.selected.connect(self._mode_picked)
        g.addWidget(self.mode, 0, 1, Qt.AlignLeft)

        self.single_lbl = label("Colour")
        g.addWidget(self.single_lbl, 1, 0)
        self.single_row = QWidget()
        sr = QHBoxLayout(self.single_row)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(8)
        self.color1 = ColorButton(lambda c: self._color_picked(0, c))
        sr.addWidget(self.color1)
        sr.addSpacing(10)
        self.swatches = []
        for p in PRESETS:
            b = QPushButton()
            b.setFixedSize(24, 24)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(p)
            b.setStyleSheet(f"QPushButton{{background:{p};border:1px solid rgba(128,128,128,0.6);"
                            "border-radius:12px;}}")
            b.clicked.connect(lambda _=False, p=p: self._preset(p))
            sr.addWidget(b)
            self.swatches.append(b)
        sr.addStretch()
        g.addWidget(self.single_row, 1, 1)

        self.grad_lbl = label("Colours")
        g.addWidget(self.grad_lbl, 2, 0)
        self.grad_row = QWidget()
        gr = QHBoxLayout(self.grad_row)
        gr.setContentsMargins(0, 0, 0, 0)
        gr.setSpacing(8)
        gr.addWidget(label("From", "muted"))
        self.grad_from = ColorButton(lambda c: self._color_picked(0, c))
        gr.addWidget(self.grad_from)
        gr.addSpacing(12)
        gr.addWidget(label("To", "muted"))
        self.grad_to = ColorButton(lambda c: self._color_picked(1, c))
        gr.addWidget(self.grad_to)
        gr.addStretch()
        g.addWidget(self.grad_row, 2, 1)

        g.addWidget(label("Brightness"), 3, 0)
        br = QHBoxLayout()
        self.brightness = QSlider(Qt.Horizontal)
        self.brightness.setRange(0, 100)
        self.brightness.setMaximumWidth(320)
        self.brightness.valueChanged.connect(self._brightness_moved)
        br.addWidget(self.brightness)
        self.brightness_lbl = QLabel()
        self.brightness_lbl.setMinimumWidth(44)
        br.addWidget(self.brightness_lbl)
        br.addStretch()
        g.addLayout(br, 3, 1)

        g.addWidget(label("LEDs on the strip"), 4, 0)
        self.count = QSpinBox()
        self.count.setRange(1, C.LED_STRIP_MAX)
        self.count.setKeyboardTracking(False)
        self.count.valueChanged.connect(self._count_changed)
        g.addWidget(self.count, 4, 1, Qt.AlignLeft)
        g.setColumnStretch(1, 1)
        self.lay.addWidget(box)

        self.effects_hint = label(
            "No animations or effects: each change briefly reprograms the card's audio path, "
            "so the strip changes only when you change it here.", "hint", wrap=True)
        self.lay.addWidget(self.effects_hint)
        self.lay.addWidget(label(
            "Lighting for the AE-5's LED strip, through the kernel's ca0132 driver (experimental).",
            "hint", wrap=True))
        self.lay.addStretch()
        self._show_state()

    # --- settings ---------------------------------------------------------------
    def _stored(self):
        st = dict(DEFAULT_STATE)
        saved = self.ctx.settings["lighting"]
        if isinstance(saved, dict):
            if saved.get("mode") in MODE_LABELS:
                st["mode"] = saved["mode"]
            cols = saved.get("colors")
            if (isinstance(cols, list) and len(cols) >= 2
                    and all(isinstance(c, str) and QColor(c).isValid() for c in cols[:2])):
                st["colors"] = [QColor(c).name() for c in cols[:2]]
            b = saved.get("brightness")
            if isinstance(b, int) and 0 <= b <= 100:
                st["brightness"] = b
        st["colors"] = list(st["colors"])
        return st

    def _save(self):
        self.ctx.settings["lighting"] = {"mode": self.state["mode"],
                                         "colors": list(self.state["colors"]),
                                         "brightness": self.state["brightness"]}

    # --- reading the card -------------------------------------------------------
    def _led_count(self):
        n = self.card.get(C.LED_STRIP_COUNT)
        return n if isinstance(n, int) and 1 <= n <= C.LED_STRIP_MAX else C.LED_STRIP_MAX

    def _load(self):
        """What the strip shows now: the remembered settings if they're what
        it shows, else a best guess from its colours. Never writes."""
        leds = self.card.strip_colors()
        if leds is None:
            return
        self._loaded = True
        count = self._led_count()
        st = self.state
        if render(st["mode"], st["colors"], st["brightness"], count)[:count] == leds[:count]:
            self._show_state()
            return
        mode, first, last = guess(leds, count)
        st["mode"] = mode
        if mode != OFF:
            st["brightness"] = 100      # the colours read are as bright as they show
            st["colors"][0] = hex_of(first)
            if last is not None:
                st["colors"][1] = hex_of(last)
        self._show_state()

    def _show_state(self):
        st = self.state
        self.mode.set_value(st["mode"])
        self.color1.set_color(st["colors"][0])
        self.grad_from.set_color(st["colors"][0])
        self.grad_to.set_color(st["colors"][1])
        self.brightness.blockSignals(True)
        self.brightness.setValue(st["brightness"])
        self.brightness.blockSignals(False)
        self.brightness_lbl.setText(f"{st['brightness']}%")
        single, grad = st["mode"] == SINGLE, st["mode"] == GRADIENT
        for w in (self.single_lbl, self.single_row):
            w.setVisible(single)
        for w in (self.grad_lbl, self.grad_row):
            w.setVisible(grad)
        self.brightness.setEnabled(st["mode"] != OFF)

    def _on_connection(self, *_):
        self._loaded = False        # another card, or the same one back: read it again
        super()._on_connection()

    def refresh(self):
        if not self.card.present:
            return
        ok = self.card.has_strip()
        self.missing.setText(NO_BYTES if self.card.has(C.LED_STRIP) and not ok else NO_CONTROLS)
        self.missing.setVisible(not ok)
        self.box.setVisible(ok)
        self.effects_hint.setVisible(ok)
        if not ok:
            return
        if not self._loaded:
            self._load()
        if not self.count.hasFocus():
            self.count.blockSignals(True)
            self.count.setValue(self._led_count())
            self.count.blockSignals(False)

    # --- the user's changes -----------------------------------------------------
    def _mode_picked(self, mode):
        self.state["mode"] = mode
        self._show_state()
        self._changed_by_user()

    def _color_picked(self, i, hex_color):
        self.state["colors"][i] = hex_color
        self._show_state()
        self._changed_by_user()

    def _preset(self, hex_color):
        self._color_picked(0, hex_color)

    def _brightness_moved(self, v):
        self.state["brightness"] = v
        self.brightness_lbl.setText(f"{v}%")
        self._changed_by_user()

    def _count_changed(self, n):
        self._count_set(n)

    def _changed_by_user(self):
        self._push(dict(self.state, colors=list(self.state["colors"])))

    def _write_count(self, n):
        if self.card.set(C.LED_STRIP_COUNT, n):
            self._changed_by_user()     # the lit LEDs follow the count

    def _write(self, st):
        """One frame to the strip (Throttle: at most every WRITE_MS)."""
        self._save()
        self.card.set_strip_colors(render(st["mode"], st["colors"], st["brightness"],
                                          self._led_count()))
