"""What a card on the kernel's ca0132 driver doesn't have stays out of the
pages (route B, phase 0): Direct Mode, our rate and bit-depth choices, the
DAC filter on cards without one, speaker calibration, Scout Mode, Mic EQ,
our driver's reload and its old-version fixes. Levels read as percentages
(ca0132's dB steps come from the card). Against the kit's fake ca0132 cards;
the AE-9's own pages are covered by the rest of the suite."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbcommand import card as C, pages, pipewire
from test_ca0132_names import Ca0132Case


def shown(w):
    return w.isVisibleTo(w.window())


class PlaybackTest(Ca0132Case):
    def setUp(self):
        super().setUp()
        self.pg = self.page(pages.PlaybackPage)

    def test_no_direct_mode_row(self):
        for w in self.pg.direct_head + (self.pg.direct, self.pg.direct_lbl):
            self.assertFalse(shown(w))

    def test_no_rate_or_depth_choice(self):
        for w in (self.pg.quality, self.pg.depth, self.pg.quality_info, self.pg.rate_note):
            self.assertFalse(shown(w))
        self.assertEqual(self.pg.now_playing.text(), "Idle")

    def test_what_plays_now(self):
        S.PW.stream = (48000, 2)
        self.pg.refresh()
        self.assertEqual(self.pg.now_playing.text(), "Running now: 48 kHz · 2 ch")

    def test_no_filter_row_without_the_control(self):
        self.assertFalse(shown(self.pg.filter))
        self.assertFalse(shown(self.pg.filter_head[0]))

    def test_no_calibration(self):
        self.pg.show_tab(1, save=False)
        self.pg.setup.refresh()
        for w in self.pg.setup.cal_head + self.pg.setup.cal_cols + (self.pg.setup.reset,):
            self.assertFalse(shown(w))
        self.assertNotIn("Speaker Config are greyed out", self.pg.setup.layout_note.text())

    def test_optical_wording(self):
        self.assertIn("kernel's ca0132 driver", self.pg.optical_missing.text())
        self.assertNotIn("v0.8.0", self.pg.optical_missing.text())


class AE5PlaybackTest(Ca0132Case):
    model = "ae5"
    fixture = kt.AE5_CA0132

    def test_filter_row_with_the_control(self):
        pg = self.page(pages.PlaybackPage)
        self.assertTrue(shown(pg.filter))
        self.assertIn("Minimum Phase", [pg.filter.itemText(k) for k in range(pg.filter.count())])


class RecordingTest(Ca0132Case):
    def setUp(self):
        super().setUp()
        self.pg = self.page(pages.RecordingPage)

    def test_no_rate_or_depth_choice(self):
        for w in (self.pg.mic_quality_lbl, self.pg.mic_rate, self.pg.mic_depth,
                  self.pg.mic_quality_info):
            self.assertFalse(shown(w))
        self.assertEqual(self.pg.mic_now.text(), "Not recording right now.")

    def test_no_head_unit_phantom_wording(self):
        self.assertEqual(self.pg.mic_hint.text(), "The card's mic jack.")

    def test_voice_clarity_has_only_its_effects(self):
        self.pg.show_tab(1, save=False)        # Voice Clarity
        vc = self.pg.vc
        vc.refresh()
        self.assertFalse(shown(vc.fx[C.VC_AEC][0]))       # the Recon3Di's only
        self.assertTrue(shown(vc.fx[C.VC_NR][0]))
        self.assertFalse(shown(vc.miceq))
        self.assertFalse(shown(vc.miceq_lbl))

    def test_other_inputs_wording(self):
        self.assertIn("kernel's ca0132 driver", self.pg.other_none.text())

    def test_mic_level_in_db(self):
        """Capture: -90 dB in 1 dB steps, 99 = +9 dB (the AE-5 Plus's dump)."""
        self.assertEqual(C.mic_text(99), "+9 dB")
        self.assertEqual(C.mic_text(90), "+0 dB")
        self.assertEqual(C.mic_text(0), "muted")


class VoiceFocusTest(Ca0132Case):
    """ca0132's Voice Focus: a Voice Clarity effect, written to its control."""

    def test_shown_and_written(self):
        pg = self.page(pages.RecordingPage)
        pg.show_tab(1, save=False)
        vc = pg.vc
        vc.refresh()
        sw, t = vc.fx[C.VC_FOCUS]
        self.assertTrue(shown(sw))
        self.assertTrue(sw.isChecked())                    # the driver's start
        self.card.set(C.VC, True)
        vc.refresh()
        sw.setChecked(False)
        S.process()
        self.assertFalse(self.mixer.get("FX: Voice Focus Capture Switch"))
        self.assertTrue(C.vc_in_use(self.card))


class XBassCrossoverTest(Ca0132Case):
    """X-Bass's own crossover, under Bass on the SBX page: value v is v * 10 Hz."""

    def test_reads_and_writes_hz(self):
        self.assertEqual(self.card.get(C.FX_BASS_XOVER), 80)    # the driver's 8
        pg = self.page(pages.SbxPage)
        pg.refresh()
        self.assertTrue(shown(pg.bass_xover))
        self.assertEqual(pg.bass_xover.value(), 80)
        pg.bass_xover.setValue(120)
        S.process()
        self.assertEqual(self.mixer.get("FX: X-Bass Crossover Playback Volume"), 12)
        self.assertEqual(self.card.get(C.FX_BASS_XOVER), 120)


class Recon3DiVoiceTest(Ca0132Case):
    model = "r3di"
    fixture = kt.R3DI_CARD

    def test_echo_cancellation_shows(self):
        pg = self.page(pages.RecordingPage)
        pg.show_tab(1, save=False)
        pg.vc.refresh()
        self.assertTrue(shown(pg.vc.fx[C.VC_AEC][0]))


class AE7InputTest(Ca0132Case):
    model = "ae7"
    fixture = kt.AE7_CA0132

    def test_no_front_microphone(self):
        self.assertEqual(self.card.items(C.INPUT_SELECT), ["Microphone", "Line-In"])


class WindowTest(Ca0132Case):
    def test_no_scout_page(self):
        w = self.window()
        scout = next(b for b in w.buttons if b.text() == "Scout Mode")
        self.assertFalse(scout.isVisible())

    def test_device_info(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        text = pg.info.text()
        self.assertIn("set by the card (the kernel's ca0132 driver)", text)
        self.assertNotIn("Playback rates", text)
        self.assertNotIn("Driver options", text)


class DriverFixesTest(Ca0132Case):
    def test_no_reload_tool(self):
        S.DRIVER["reload_tool"] = True        # ours is installed, for another card
        self.assertIsNone(C.reload_tool())

    def test_our_reload_notice_ignored(self):
        with open(S.RELOAD_NOTICE, "w") as f:
            f.write("x")
        self.assertFalse(C.reload_notice_active())

    def test_no_old_driver_listen_fix(self):
        self.card.set(C.VC, True)
        self.assertFalse(C.vc_needs_listen(self.card))

    def test_no_dsp_waiting_banner(self):
        self.assertIsNone(C.dsp_waiting_rate(self.card, (44100, 2)))

    def test_master_linear_in_percent(self):
        top = self.card.master_max()
        self.assertEqual(top, 99)                    # the real HD-audio amp: 0..99
        self.assertAlmostEqual(C.master_raw_to_pct(33, top), 1 / 3)
        self.assertEqual(C.master_pct_to_raw(2 / 3, top), 66)

    def test_master_db_from_the_card(self):
        """Its dB scale (the AE-5 Plus's dump: -99 dB in 1 dB steps)."""
        top = self.card.master_max()
        self.assertEqual(C.master_text(33, top), "-66.0 dB")
        self.assertEqual(C.master_text(99, top), "0.0 dB")
        self.assertEqual(C.master_db(0, top), -99.0)

    def test_percent_without_a_db_scale(self):
        with mock.patch.object(type(self.mixer), "db_scale", lambda self, key: None):
            top = self.card.master_max()
            self.assertEqual(C.master_text(33, top), "33%")
            self.assertEqual(C.mic_text(99), "100%")
            self.assertIsNone(C.master_db(33, top))


class AE9NoCa0132ControlsTest(S.AppTestCase):
    """The AE-9 has neither: no greyed Voice Focus row, no crossover box."""
    live = True     # the card as the driver has it today (Voice Clarity, 0.12.2+)

    def test_hidden(self):
        pg = self.page(pages.RecordingPage)
        pg.show_tab(1, save=False)
        pg.vc.refresh()
        self.assertFalse(shown(pg.vc.fx[C.VC_FOCUS][0]))
        self.assertTrue(shown(pg.vc.fx[C.VC_NR][0]))
        sbx = self.page(pages.SbxPage)
        sbx.refresh()
        self.assertFalse(shown(sbx.bass_xover))


class AE9UnchangedTest(S.AppTestCase):
    """The same helpers on the AE-9: as before."""

    def test_helpers(self):
        S.DRIVER["reload_tool"] = True
        self.assertEqual(C.reload_tool(), "/usr/bin/ae9-reload")
        self.assertEqual(C.master_text(254, 254), "0.0 dB")
        self.assertEqual(C.master_text(0, 254), "−∞ dB")
        self.assertEqual(C.mic_text(99), "+9 dB")
        self.assertEqual(C.master_pct_to_raw(0.5, 254), 218)

    def test_scout_and_direct_mode_shown(self):
        w = self.window()
        self.assertTrue(next(b for b in w.buttons if b.text() == "Scout Mode").isVisible())
        pg = self.page(pages.PlaybackPage)
        self.assertTrue(shown(pg.direct))
        self.assertTrue(shown(pg.quality))


if __name__ == "__main__":
    unittest.main()
