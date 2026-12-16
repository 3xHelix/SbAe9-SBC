# SPDX-License-Identifier: GPL-2.0-only
"""The Parametric EQ tab of "Make custom profile…": a band table, the
combined curve, and ParametricEQ.txt import / export."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QPushButton, QSizePolicy, QTableWidget, QToolButton, QVBoxLayout, QWidget)

from . import peq
from . import theme as T
from .widgets import label, tint

GRID_FREQS = (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)
COARSE_BELOW = 150          # Hz: the 512-tap filter's bass resolution


def freq_text(f):
    return f"{f / 1000:g}k" if f >= 1000 else f"{f:g}"


class PeqGraph(QWidget):
    """The bands' combined curve, 20 Hz to 20 kHz on a log scale."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bands = []
        self.setMinimumSize(520, 230)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_bands(self, bands):
        self.bands = list(bands)
        self.update()

    def span(self, gains):
        """The dB range shown: ±12, or wider for bigger curves (6 dB steps)."""
        top = max([12.0] + [abs(g) for g in gains])
        return 6 * math.ceil(top / 6)

    def _plot(self):
        return QRectF(40, 12, self.width() - 56, self.height() - 40)

    def _x(self, plot, f):
        lo, hi = peq.FREQ_RANGE
        return plot.left() + plot.width() * math.log(f / lo) / math.log(hi / lo)

    def _y(self, plot, db, span):
        return plot.top() + (span - db) / (2 * span) * plot.height()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), T.surface_q(T.GRAPH_BG))
        plot = self._plot()
        n = max(60, int(plot.width() / 3))
        freqs = peq.log_freqs(n, *peq.FREQ_RANGE)
        gains = peq.curve(self.bands, freqs)
        span = self.span(gains)
        f = p.font()
        f.setPixelSize(12)
        p.setFont(f)
        # where the card's filter plays bands broader than drawn
        coarse = QRectF(plot.left(), plot.top(), self._x(plot, COARSE_BELOW) - plot.left(), plot.height())
        p.fillRect(coarse, tint(T.OVERLAY, 12))
        for fr in GRID_FREQS:
            x = self._x(plot, fr)
            p.setPen(QPen(tint(T.OVERLAY, 30), 1))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            p.setPen(QColor(T.GRAPH_TEXT))
            p.drawText(QRectF(x - 22, plot.bottom() + 6, 44, 18), Qt.AlignCenter, freq_text(fr))
        for db in range(-span, span + 1, 6):
            y = self._y(plot, db, span)
            p.setPen(QPen(tint(T.OVERLAY, 50 if db == 0 else 22), 1, Qt.DashLine if db == 0 else Qt.SolidLine))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(T.GRAPH_TEXT))
            p.drawText(QRectF(0, y - 9, 34, 18), Qt.AlignRight | Qt.AlignVCenter, f"{db:+d}" if db else "0")
        path = QPainterPath()
        for i, (fr, g) in enumerate(zip(freqs, gains)):
            pt = QPointF(self._x(plot, fr), self._y(plot, g, span))
            path.moveTo(pt) if i == 0 else path.lineTo(pt)
        line = QColor(T.EQ_LINE)
        fill = QPainterPath(path)
        fill.lineTo(plot.right(), self._y(plot, 0, span))
        fill.lineTo(plot.left(), self._y(plot, 0, span))
        fill.closeSubpath()
        col = QColor(line)
        col.setAlpha(40)
        p.fillPath(fill, col)
        p.setPen(QPen(line, 2.2))
        p.drawPath(path)
        # a dot per band, on the curve
        for b in self.bands:
            if not b.on:
                continue
            x = self._x(plot, b.freq)
            y = self._y(plot, sum(o.db_at(b.freq) for o in self.bands), span)
            p.setPen(QPen(QColor(T.GRAPH_TEXT), 1.5))
            p.setBrush(line)
            p.drawEllipse(QPointF(x, y), 4.5, 4.5)
        p.end()


class PeqEditor(QWidget):
    """Bands in a table (on, type, frequency, gain, Q) over their curve."""
    changed = Signal()
    COLS = ("On", "Type", "Frequency (Hz)", "Gain (dB)", "Q", "")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bands = []
        self._filling = False
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.graph = PeqGraph()
        v.addWidget(self.graph, 1)
        self.level = label("", "hint", wrap=True)
        v.addWidget(self.level)
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QTableWidget.NoSelection)
        self.table.verticalHeader().setDefaultSectionSize(34)
        hh = self.table.horizontalHeader()
        for i in range(len(self.COLS)):
            hh.setSectionResizeMode(i, QHeaderView.Stretch if i in (2, 3, 4) else QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(220)
        v.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.add_btn = QPushButton("Add band")
        self.add_btn.clicked.connect(self.add_band)
        row.addWidget(self.add_btn)
        self.import_btn = QPushButton("Import…")
        self.import_btn.setToolTip("A ParametricEQ.txt from AutoEQ or Equalizer APO")
        self.import_btn.clicked.connect(self._import)
        row.addWidget(self.import_btn)
        self.export_btn = QPushButton("Export…")
        self.export_btn.setToolTip("Save the bands as a ParametricEQ.txt (Equalizer APO's format)")
        self.export_btn.clicked.connect(self._export)
        row.addWidget(self.export_btn)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(lambda: self.set_bands([]))
        row.addWidget(self.clear_btn)
        row.addStretch()
        v.addLayout(row)
        self.notes = label("", "hint", wrap=True)
        self.notes.hide()
        v.addWidget(self.notes)
        self._refresh()

    # --- bands -------------------------------------------------------------------
    def bands(self):
        return [peq.Band(b.kind, b.freq, b.gain, b.q, b.on) for b in self._bands]

    def set_bands(self, bands):
        self._bands = [peq.Band(b.kind, b.freq, b.gain, b.q, b.on) for b in bands][:peq.MAX_BANDS]
        self._fill()
        self._refresh()

    def add_band(self):
        if len(self._bands) >= peq.MAX_BANDS:
            return
        # the next band an octave above the last, so it doesn't sit on top of it
        freq = min(self._bands[-1].freq * 2, 16000) if self._bands else 1000
        self._bands.append(peq.Band("PK", freq, 0.0, 1.0))
        self._fill()
        self._refresh()

    def remove_band(self, i):
        if 0 <= i < len(self._bands):
            del self._bands[i]
            self._fill()
            self._refresh()

    def _fill(self):
        self._filling = True
        self.table.setRowCount(len(self._bands))
        for i, b in enumerate(self._bands):
            on = QCheckBox()
            on.setChecked(b.on)
            on.toggled.connect(lambda v, i=i: self._edit(i, "on", v))
            self.table.setCellWidget(i, 0, on)
            kind = QComboBox()
            for key, text in peq.TYPES.items():
                kind.addItem(text, key)
            kind.setCurrentIndex(kind.findData(b.kind))
            kind.activated.connect(lambda _, w=kind, i=i: self._edit(i, "kind", w.currentData()))
            self.table.setCellWidget(i, 1, kind)
            for col, attr, rng, step, dec in ((2, "freq", peq.FREQ_RANGE, 10, 0),
                                              (3, "gain", peq.GAIN_RANGE, 0.5, 1),
                                              (4, "q", peq.Q_RANGE, 0.1, 2)):
                sb = QDoubleSpinBox()
                sb.setRange(*rng)
                sb.setDecimals(dec)
                sb.setSingleStep(step)
                sb.setKeyboardTracking(False)
                sb.setValue(getattr(b, attr))
                sb.valueChanged.connect(lambda val, i=i, a=attr: self._edit(i, a, val))
                self.table.setCellWidget(i, col, sb)
            rm = QToolButton()
            rm.setText("✕")
            rm.setToolTip("Remove this band")
            rm.clicked.connect(lambda _=False, i=i: self.remove_band(i))
            self.table.setCellWidget(i, 5, rm)
        self._filling = False

    def _edit(self, i, attr, value):
        if self._filling or not 0 <= i < len(self._bands):
            return
        setattr(self._bands[i], attr, value)
        self._refresh()

    def _refresh(self):
        self.graph.set_bands(self._bands)
        self.add_btn.setEnabled(len(self._bands) < peq.MAX_BANDS)
        self.export_btn.setEnabled(bool(self._bands))
        top = peq.peak_gain(self._bands)
        if not any(b.on and b.gain for b in self._bands):
            text = "Add bands, or import a ParametricEQ.txt (AutoEQ, Equalizer APO)."
        elif top > 0.05:
            text = (f"The curve peaks at {top:+.1f} dB. The card never boosts, so the profile "
                    f"plays about {top:.1f} dB quieter than without it; turn the volume up to match.")
        else:
            text = "Cuts only: the profile plays at about the same level."
        self.level.setText(text + " The shaded part, below 150 Hz, comes out broader than drawn.")
        self.changed.emit()

    def show_notes(self, notes):
        self.notes.setText("\n".join(notes))
        self.notes.setVisible(bool(notes))

    # --- files -------------------------------------------------------------------
    def load_text(self, text):
        """Bands from ParametricEQ.txt text; False when it had none."""
        bands, notes = peq.parse_apo(text)
        if not bands:
            self.show_notes(notes + ["No peak or shelf filters found in that file."])
            return False
        self.set_bands(bands)
        self.show_notes(notes)
        return True

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import ParametricEQ.txt", "",
                                              "Parametric EQ (*.txt);;All files (*)")
        if not path:
            return
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                text = f.read(1024 * 1024)
        except OSError as e:
            self.show_notes([f"Couldn't read it: {e.strerror or e}"])
            return
        self.load_text(text)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export ParametricEQ.txt", "ParametricEQ.txt",
                                              "Parametric EQ (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(peq.to_apo(self._bands))
        except OSError as e:
            self.show_notes([f"Couldn't save it: {e.strerror or e}"])
            return
        self.show_notes([f"Saved {path}."])
