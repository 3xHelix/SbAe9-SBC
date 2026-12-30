# SPDX-License-Identifier: GPL-2.0-only
"""The AE-7 on driver 0.15.2: optical keeps playing while Direct Mode plays
44.1 / 88.2 kHz (older drivers hold it silent). The AE-5 keeps the hold."""

import support as S
from sbcommand import card as C, pages
from test_ae5 import AE5Case
from test_ae7_014 import AE7Case


class OpticalCase(AE7Case):
    version = None

    def setup_card(self):
        super().setup_card()
        S.PARAMS["version"] = self.version

    def setUp(self):
        super().setUp()
        self.mixer.add_bool(C.OPTICAL_OUT, True)
        if C.DIRECT in self.mixer.controls:
            self.mixer.external(C.DIRECT, True)
        else:
            self.mixer.add_bool(C.DIRECT, True)


class AE7Optical0152Test(OpticalCase):
    version = "0.15.2"

    def test_no_hold(self):
        self.assertFalse(C.optical_holds_in_direct())
        pg = self.playback(2)
        for rate in (44100, 88200):
            S.PW.stream = (rate, 2)
            self.assertFalse(C.optical_silent_direct(rate))
            self.assertIsNone(pg._direct_silence())
            self.assertEqual(pg.optical_silent_because("stereo"), [])
            pg.refresh()
            self.assertNotEqual(pg.optical_lbl.text(), "On — silent right now")

    def test_tip_says_it_plays(self):
        t = pages.optical_tip()
        self.assertIn("From driver 0.15.2 AE-7 Optical Out keeps playing", t)
        self.assertNotIn("is silent while Direct Mode", t)


class AE7Optical0151Test(OpticalCase):
    version = "0.15.1"

    def test_still_held(self):
        self.assertTrue(C.optical_holds_in_direct())
        self.assertTrue(C.optical_silent_direct(44100))
        self.assertIn("is silent while Direct Mode", pages.optical_tip())


class AE5Hold0152Test(AE5Case):
    version = "0.15.2"

    def test_ae5_keeps_the_hold(self):
        self.assertTrue(C.optical_holds_in_direct())
        self.assertTrue(C.optical_silent_direct(88200))
        self.assertFalse(C.optical_silent_direct(48000))
