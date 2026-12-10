# SPDX-License-Identifier: GPL-2.0-only
"""The AE-7 on driver 0.14.1: speaker distances capped at 200 cm by the
driver, the Noise Reduction strength, Line-In's own level, and the optical
mirror that plays the card's mix (after SBX and the EQ). Each checks the
AE-9 stays as it was."""

import unittest

import support as S
from sbae9kit import mixer as alsa
from sbcommand import card as C, pages
from test_ae7_014 import AE7Case, AE9Case


class AE9DistanceTest(AE9Case):
    TOP = 500

    def test_distance_range(self):
        self.add_speaker_setup(12)
        st = self.playback(1).setup
        dist = next(iter(st.rows.values()))[3]
        self.assertEqual((dist.minimum(), dist.maximum()), (0, 500))


class AE7DistanceTest(AE7Case):
    def test_capped_at_200(self):
        m = self.mixer
        m.add_bool(C.BASS_REDIRECT, False)
        for ch in C.SPEAKER_CHANNELS:
            m._add(C.speaker_level(ch), 0, type=alsa.TYPE_INTEGER, min=-12, max=0, items=[])
            m._add(C.speaker_distance(ch), 150, type=alsa.TYPE_INTEGER, min=0, max=200, items=[])
        before = len(m.writes)
        st = self.playback(1).setup
        dist = next(iter(st.rows.values()))[3]
        self.assertEqual((dist.minimum(), dist.maximum()), (0, 200))
        self.assertEqual(dist.value(), 150)
        self.assertEqual(len(m.writes), before)


class RecordingCase:
    def recording(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        return pg


class AE9RecordingTest(AE9Case, RecordingCase):
    def test_no_new_controls(self):
        pg = self.recording()
        self.assertTrue(pg.line_row.isHidden())
        self.assertTrue(pg.vc.nr_row.isHidden())
        self.assertTrue(pg.vc.nr_lbl.isHidden())


class AE7NoiseReductionTest(AE7Case, RecordingCase):
    def setUp(self):
        super().setUp()
        self.mixer._add(C.VC_NR_LEVEL, 40, type=alsa.TYPE_INTEGER, min=0, max=100, items=[])
        self.ctx.card.changed.emit(C.VC_NR_LEVEL)
        S.process()

    def test_shown_with_value(self):
        vc = self.recording().vc
        self.assertFalse(vc.nr_row.isHidden())
        self.assertEqual((vc.nr.minimum(), vc.nr.maximum()), (0, 100))
        self.assertEqual(vc.nr.value(), 40)

    def test_enabled_only_with_noise_reduction_on(self):
        self.mixer.external(C.VC, False)
        self.mixer.external(C.VC_NR, True)
        vc = self.recording().vc
        self.assertFalse(vc.nr_row.isEnabled())
        self.mixer.external(C.VC, True)
        S.process(20)
        vc.refresh()
        self.assertTrue(vc.nr_row.isEnabled())
        self.mixer.external(C.VC_NR, False)
        S.process(20)
        vc.refresh()
        self.assertFalse(vc.nr_row.isEnabled())

    def test_moving_writes(self):
        vc = self.recording().vc
        before = len(self.mixer.writes)
        vc.nr.setValue(75)
        S.process(150)
        self.assertEqual(self.mixer.values[C.VC_NR_LEVEL], 75)
        self.assertGreater(len(self.mixer.writes), before)


class AE7LineInTest(AE7Case, RecordingCase):
    def setUp(self):
        super().setUp()
        self.mixer.add_enum(C.INPUT_SELECT, ["Microphone", "Line-In"], 0)
        self.mixer._add(C.LINE_IN, 90, type=alsa.TYPE_INTEGER, min=0, max=99, items=[])
        for name in (C.INPUT_SELECT, C.LINE_IN):
            self.ctx.card.changed.emit(name)
        S.process()

    def test_shown_with_level(self):
        pg = self.recording()
        self.assertFalse(pg.line_row.isHidden())
        self.assertEqual(pg.line_in.value(), 90)
        self.assertEqual(pg.line_val.text(), "+0 dB")

    def test_own_level_not_the_mic(self):
        pg = self.recording()
        mic = self.mixer.values[C.MIC]
        pg.line_in.setValue(60)
        S.process(150)
        self.assertEqual(self.mixer.values[C.LINE_IN], 60)
        self.assertEqual(self.mixer.values[C.MIC], mic)
        self.assertEqual(pg.line_val.text(), "-30 dB")

    def test_follows_the_card(self):
        pg = self.recording()
        self.mixer.external(C.LINE_IN, 0)
        S.process(20)
        pg.refresh()
        self.assertEqual(pg.line_in.value(), 0)
        self.assertEqual(pg.line_val.text(), "muted")


class AE9MirrorTest(AE9Case):
    def test_mirror_wording_as_was(self):
        self.mixer.add_bool(C.OPTICAL_OUT, True)
        if C.OPTICAL_MIRROR in self.mixer.controls:
            self.mixer.external(C.OPTICAL_MIRROR, True)
        else:
            self.mixer.add_bool(C.OPTICAL_MIRROR, True)
        S.PW.add_optical_out()
        pg = self.playback(2)
        texts = [pg.plays.itemText(k) for k in range(pg.plays.count())]
        self.assertIn("Mirror of the main output (bit-exact, no effects)", texts)
        self.assertIs(pages.optical_tip(), pages.OPTICAL_TIP)


class AE7MirrorTest(AE7Case):
    def setUp(self):
        super().setUp()
        self.mixer.add_bool(C.OPTICAL_OUT, True)
        self.mixer.add_bool(C.OPTICAL_MIRROR, True)
        if C.DIRECT in self.mixer.controls:
            self.mixer.external(C.DIRECT, False)
        else:
            self.mixer.add_bool(C.DIRECT, False)
        S.PW.add_optical_out()

    def test_plays_the_mix(self):
        pg = self.playback(2)
        texts = [pg.plays.itemText(k) for k in range(pg.plays.count())]
        self.assertIn("Mirror of the card's mix (with SBX / EQ)", texts)
        self.assertNotIn("Mirror of the main output (bit-exact, no effects)", texts)
        self.assertEqual(pg.optical_lbl.text(), "On — the card's mix")
        self.assertIn("tested at 44.1 and 48 kHz", pg.optical_note.text())
        self.assertIn("after SBX and the EQ", pg.plays_note.text())
        self.assertIn("Play stereo mix to digital output", pages.optical_tip())
        self.assertNotIn("doesn't copy the main output", pages.optical_tip())
        self.assertIn("tested on one AE-7", pg.optical_untested.text())

    def test_not_silenced_by_direct_44k1(self):
        self.mixer.external(C.DIRECT, True)
        S.PW.stream = (44100, 2)
        pg = self.playback(2)
        self.assertEqual(pg.optical_silent_because("stereo"), [])
        self.assertEqual(pg.optical_lbl.text(), "On — the card's mix")

    def test_mirror_off_waits_for_optical_out(self):
        self.mixer.external(C.OPTICAL_MIRROR, False)
        pg = self.playback(2)
        self.assertEqual(pg.optical_lbl.text(), "On — waiting for AE-7 Optical Out")
        self.assertIn("switch mirroring on", pg.optical_note.text())


if __name__ == "__main__":
    unittest.main()
