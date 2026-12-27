# SPDX-License-Identifier: GPL-2.0-only
"""The AE-5's texts worded from its own facts, not the AE-9's: rates, the
still-Direct note, speaker jacks and levels, driver options, the optical
mirror's driver, headphone profiles marked untested. The AE-9's stay as they
were."""

import support as S
from sbcommand import card as C, pages
from test_ae5 import AE5Case
from test_ae7 import AE7Case


class RateTextsTest(AE5Case):
    def test_audio_quality_tip(self):
        self.page(pages.PlaybackPage)
        tip = pages.quality_tip()
        self.assertIn("Direct Mode plays 44.1/48/88.2/96/192/384 kHz, in stereo", tip)
        self.assertIn("DSP runs at 44.1/48/88.2/96 kHz", tip)
        self.assertNotIn("176.4", tip)
        self.assertNotIn("5.1", tip)

    def test_direct_tip(self):
        self.page(pages.PlaybackPage)
        tip = pages.direct_tip()
        self.assertIn("up to 384 kHz", tip)
        self.assertIn("DSP at 44.1/48/88.2/96 kHz", tip)
        self.assertNotIn("48 or 96", tip)

    def test_still_direct_above_the_dsp_rates(self):
        S.PW.stream = (192000, 2)
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertEqual(pg.rate_note.text(), "Still in Direct Mode at 192 kHz until this stream "
                                              "stops; then DSP mode, at 44.1–96 kHz.")

    def test_dsp_rate_stream_is_dsp(self):
        S.PW.stream = (96000, 2)
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertEqual(pg.rate_note.text(), "DSP mode runs at 44.1–96 kHz.")


class AE7StillDirectTest(AE7Case):
    def test_still_direct_above_the_dsp_rates(self):
        S.PW.stream = (192000, 2)
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertTrue(pg.rate_note.text().startswith(
            "Still in Direct Mode at 192 kHz until this stream stops"))


class SpeakerTextsTest(AE5Case):
    def test_jacks_are_the_cards(self):
        pg = self.page(pages.PlaybackPage)
        self.assertNotIn("RCA", pg.spk_sub.toolTip())

    def test_levels_only_cut(self):
        pg = self.page(pages.PlaybackPage)
        tip = pg.setup._calibration_tip()
        self.assertIn("Level lowers one speaker, from -12 to 0 dB (it only cuts)", tip)
        self.assertNotIn("+12", tip)


class DeviceTextsTest(AE5Case):
    def test_no_bit_depth_option(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertNotIn("pcm_bits", pg.info.text())

    def test_mirror_from_0150(self):
        self.page(pages.PlaybackPage)
        if C.live_has(C.OPTICAL_MIRROR):
            self.assertIn("From driver 0.15.0 a mirror switch", pages.optical_tip())


class HeadphoneProfileTest(AE5Case):
    def test_not_marked_experimental(self):
        """Checked by ear on an AE-5 Plus (driver 0.15.1): no experimental note."""
        self.assertFalse(C.untested(C.HP_PROFILE))
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertNotIn("Experimental", pg.hp_prof_note.text())


class AE9UnchangedTest(S.AppTestCase):
    live = True

    def test_texts(self):
        pg = self.page(pages.PlaybackPage)
        self.assertIs(pages.quality_tip(), pages.QUALITY_TIP)
        self.assertIs(pages.direct_tip(), pages.DIRECT_TIP)
        self.assertIs(pg.setup._calibration_tip(), pages.CALIBRATION_TIP)
        self.assertFalse(C.untested(C.HP_PROFILE))
