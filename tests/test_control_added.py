# SPDX-License-Identifier: GPL-2.0-only
"""A control the driver adds while the app runs (an ADD event alone):
pages re-check, so a row it brings (Line-In's level) shows. And the (i)
buttons word their tooltip when shown, as their popup does."""

import unittest

from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QHelpEvent
from PySide6.QtWidgets import QApplication

import support as S
from sbae9kit import mixer as alsa
from sbcommand import card as C, pages
from test_ae7_014 import AE7Case


class ControlAddedTest(AE7Case):
    def test_add_event_alone_shows_the_row(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        self.assertTrue(pg.line_row.isHidden())
        seen = []
        self.ctx.card.info_changed.connect(seen.append)
        c = self.mixer._add(C.LINE_IN, 90, type=alsa.TYPE_INTEGER, min=0, max=99, items=[])
        self.mixer._event(c.numid, alsa.EVENT_MASK_ADD)
        self.ctx.card._on_events()
        S.process()
        self.assertEqual(seen, [C.LINE_IN])
        pg.refresh()
        self.assertFalse(pg.line_row.isHidden())

    def test_add_with_info_emits_once(self):
        seen = []
        self.ctx.card.info_changed.connect(seen.append)
        c = self.mixer._add(C.LINE_IN, 90, type=alsa.TYPE_INTEGER, min=0, max=99, items=[])
        self.mixer._event(c.numid, alsa.EVENT_MASK_ADD | alsa.EVENT_MASK_INFO)
        self.ctx.card._on_events()
        self.assertEqual(seen, [C.LINE_IN])


class FreshTipTest(S.AppTestCase):
    def tip_event(self, b):
        QApplication.sendEvent(b, QHelpEvent(QEvent.ToolTip, QPoint(1, 1), QPoint(1, 1)))

    def test_tooltip_worded_when_shown(self):
        text = ["before"]
        b = pages.info_button(lambda: text[0])
        self.assertEqual(b.toolTip(), "before")
        text[0] = "after"
        self.tip_event(b)
        self.assertEqual(b.toolTip(), "after")

    def test_given_tip_kept(self):
        b = pages.info_button("body", tip="short")
        self.tip_event(b)
        self.assertEqual(b.toolTip(), "short")


if __name__ == "__main__":
    unittest.main()
