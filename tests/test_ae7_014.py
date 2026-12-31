# SPDX-License-Identifier: GPL-2.0-only
"""The AE-7 on driver 0.14: speaker setup (levels cut only), optical out
(untested, silent in Direct Mode at 44.1 / 88.2 kHz), the Multipurpose Input
Select, and no encoder though PCM 4 is there. Each checks the AE-9 stays as
it was."""

import errno
import os
import shutil
import unittest

import support as S
from sbae9kit import mixer as alsa
from sbae9kit import testing as kt
from sbcommand import card as C, encoder, pages

JACK_ITEMS = ["Microphone", "Line-In"]


class AE9Case(S.AppTestCase):
    def add_speaker_setup(self, top):
        m = self.mixer
        m.add_bool(C.BASS_REDIRECT, False)
        m._add(C.BASS_XOVER, 80, type=alsa.TYPE_INTEGER, min=50, max=200, items=[])
        m.add_bool(C.BASS_SUB_BOOST, False)
        for ch in C.SPEAKER_CHANNELS:
            m._add(C.speaker_level(ch), 0, type=alsa.TYPE_INTEGER, min=-12, max=top, items=[])
            m._add(C.speaker_distance(ch), 0, type=alsa.TYPE_INTEGER, min=0, max=500, items=[])

    def playback(self, tab):
        self.snapshot()
        pg = self.page(pages.PlaybackPage)
        pg.show_tab(tab)
        S.process(20)
        pg.refresh()
        return pg

    def with_encoder_tools(self):
        os.makedirs(os.path.dirname(encoder.UNIT_PATH), exist_ok=True)
        open(encoder.UNIT_PATH, "w").close()
        self.addCleanup(lambda: os.path.exists(encoder.UNIT_PATH) and os.remove(encoder.UNIT_PATH))
        which = shutil.which
        encoder.shutil.which = lambda tool: "/usr/bin/" + tool
        self.addCleanup(setattr, encoder.shutil, "which", which)
        S.PW.add_optical_out()
        S.PW.add_input("alsa_input.pci-0000_06_00.0.what_u_hear", "What U Hear", 2, 996,
                       False, True)


class AE7Case(AE9Case):
    def setup_card(self):
        S.sound_cards(kt.AE7_CARD)
        S.use_controls("ae7_controls.json")


class AE9SpeakerTest(AE9Case):
    TOP = 12

    def test_levels(self):
        self.add_speaker_setup(self.TOP)
        st = self.playback(1).setup
        lvl = st.rows["FL"][1] if "FL" in st.rows else next(iter(st.rows.values()))[1]
        self.assertEqual((lvl.minimum(), lvl.maximum()), (-12, self.TOP))
        self.check_note(st.layout_note.text())

    def check_note(self, note):
        self.assertNotIn("only cut", note)
        self.assertNotIn("tested", note)


class AE7SpeakerTest(AE9SpeakerTest, AE7Case):
    TOP = 0

    def check_note(self, note):
        self.assertIn("The AE-7's speaker levels only cut: 0 dB is the most.", note)
        self.assertNotIn("tested", note)       # card-tested on an AE-7 (driver docs, 2026-12-30)

    def test_no_write_on_range_change(self):
        self.add_speaker_setup(self.TOP)
        before = len(self.mixer.writes)
        self.playback(1)
        self.assertEqual(len(self.mixer.writes), before)


class AE9OpticalTest(AE9Case):
    def setUp(self):
        super().setUp()
        self.mixer.add_bool(C.OPTICAL_OUT, True)
        if C.DIRECT in self.mixer.controls:
            self.mixer.external(C.DIRECT, True)
        else:
            self.mixer.add_bool(C.DIRECT, True)

    def test_not_marked(self):
        pg = self.playback(2)
        self.assertTrue(pg.optical_untested.isHidden())

    def test_direct_44k1_plays(self):
        self.mixer.external(C.BIT_DEPTH, "24-bit")
        pg = self.playback(2)
        for rate in (44100, 88200):
            S.PW.stream = (rate, 2)
            self.assertEqual(pg.optical_silent_because("stereo"), [])

    def test_encoder_offered(self):
        self.with_encoder_tools()
        self.assertTrue(C.has_encoder())
        self.assertEqual(encoder.missing("ac3"), "")
        pg = self.playback(2)
        self.assertIn("enc", [pg.plays.itemData(k) for k in range(pg.plays.count())])


class AE7OpticalTest(AE7Case):
    def setUp(self):
        super().setUp()
        self.mixer.add_bool(C.OPTICAL_OUT, True)    # 0.14.0: no Mirror Switch on the AE-7
        if C.DIRECT in self.mixer.controls:
            self.mixer.external(C.DIRECT, True)
        else:
            self.mixer.add_bool(C.DIRECT, True)

    def test_marked_untested(self):
        pg = self.playback(2)
        self.assertTrue(pg.optical_box.isVisible())
        self.assertFalse(pg.optical_untested.isHidden())
        self.assertIn("hasn't been tested on the AE-7", pg.optical_untested.text())
        self.assertIn("44.1 or 88.2 kHz", pages.optical_tip())
        self.assertIn("doesn't copy the main output", pages.optical_tip())

    def test_no_mirror_without_the_switch(self):
        self.mixer.external(C.DIRECT, False)
        S.PW.add_optical_out()
        pg = self.playback(2)
        self.assertFalse(pg._mirroring())
        keys = [pg.plays.itemData(k) for k in range(pg.plays.count())]
        self.assertNotIn("mirror", keys)
        self.assertEqual(pg.plays.itemText(0), "Its own output")
        self.assertIn("only what apps send to AE-7 Optical Out", pg.plays_note.text())
        self.assertEqual(pg.optical_lbl.text(), "On — waiting for AE-7 Optical Out")
        self.assertIn("no mirror", pg.optical_note.text())
        self.assertNotIn("switch mirroring on", pg.optical_note.text())

    def test_mirror_switch_when_the_driver_has_it(self):
        self.mixer.external(C.DIRECT, False)
        S.PW.add_optical_out()
        self.mixer.add_bool(C.OPTICAL_MIRROR, True)        # 0.14.1
        pg = self.playback(2)
        self.assertTrue(pg._mirroring())
        self.assertIn("mirror", [pg.plays.itemData(k) for k in range(pg.plays.count())])

    def test_direct_silence_shown(self):
        S.PW.stream = (44100, 2)
        pg = self.playback(2)
        self.assertEqual(pg.optical_lbl.text(), "On — silent right now")
        self.assertIn("Direct Mode plays 44.1 kHz", pg.optical_note.text())
        S.PW.stream = (96000, 2)
        pg.refresh()
        self.assertNotEqual(pg.optical_lbl.text(), "On — silent right now")

    def test_top_rate_from_the_kit(self):
        self.assertIn(f"44.1–{C.optical_out_max() / 1000:g} kHz", pages.optical_tip())

    def test_silent_in_direct_mode_at_44k1_and_88k2(self):
        pg = self.playback(2)
        for rate in (44100, 88200):
            S.PW.stream = (rate, 2)
            self.assertIn(f"Direct Mode at {rate / 1000:g} kHz", pg.optical_silent_because("stereo"))
        S.PW.stream = (96000, 2)
        self.assertEqual(pg.optical_silent_because("stereo"), [])
        self.mixer.external(C.DIRECT, False)
        S.PW.stream = (44100, 2)
        self.assertEqual(pg.optical_silent_because("stereo"), [])

    def test_no_encoder(self):
        self.with_encoder_tools()
        self.assertFalse(C.has_encoder())
        self.assertIn("AE-7 has no encoder", encoder.missing("ac3"))
        self.assertIn("AE-7 has no encoder", encoder.missing("dts"))
        pg = self.playback(2)
        keys = [pg.plays.itemData(k) for k in range(pg.plays.count())]
        self.assertNotIn("enc", keys)
        self.assertIn("own", keys)

    def test_saved_encoder_not_picked(self):
        self.ctx.settings["encoder"] = "ac3"
        pg = self.playback(2)
        self.assertNotEqual(pg._plays_choice(), "enc")


class AE9JackTest(AE9Case):
    def recording(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        return pg

    def test_no_jack_choice(self):
        self.assertTrue(self.recording().jack_row.isHidden())


class AE7JackTest(AE9JackTest, AE7Case):
    def setUp(self):
        super().setUp()
        self.mixer.add_enum(C.INPUT_SELECT, JACK_ITEMS, 0)
        self.ctx.card.changed.emit(C.INPUT_SELECT)
        S.process()

    def test_no_jack_choice(self):
        pass

    def test_shows_and_switches(self):
        pg = self.recording()
        self.assertFalse(pg.jack_row.isHidden())
        self.assertEqual([pg.jack_sel.itemText(k) for k in range(pg.jack_sel.count())], JACK_ITEMS)
        self.assertEqual(pg.jack_sel.currentIndex(), 0)
        self.assertTrue(pg.jack_note.isHidden())
        pg._pick_jack(1)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 1)
        self.assertNotIn("Experimental", pg.jack_note.text())   # Line-In card-tested on an AE-7
        self.mixer.external(C.INPUT_SELECT, 0)
        S.process(20)
        pg.refresh()
        self.assertEqual(pg.jack_sel.currentIndex(), 0)
        self.assertTrue(pg.jack_note.isHidden())

    def test_busy_while_recording(self):
        pg = self.recording()

        def busy(name, value):
            raise OSError(errno.EBUSY, "busy")
        self.mixer.set = busy
        pg._pick_jack(1)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 0)
        self.assertFalse(pg.jack_note.isHidden())
        self.assertIn("stop the recording", pg.jack_note.text())
        self.assertEqual(pg.jack_sel.currentIndex(), 0)


if __name__ == "__main__":
    unittest.main()
