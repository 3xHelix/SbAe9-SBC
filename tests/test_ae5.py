# SPDX-License-Identifier: GPL-2.0-only
"""The AE-5 / AE-5 Plus on our driver (0.15.0, experimental, opt-in ae5=1).

The card is kit 0.7.3's fake (testing.ae5): the 76 controls snapshotted from
an AE-5 Plus on the ae5-port build, and the profile set's PipeWire nodes. The
kit keeps the model reserved until the driver is out; the app finds the card
once our driver runs it: driver 0.15.0+, or the module's ae5 option on (the
test builds still say 0.14.1).
"""
import unittest

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing import ae5
from sbcommand import card as C, pages, window
from test_ae7 import fake_pci


class AE5Case(S.AppTestCase):
    plus = True
    version = "0.14.1"     # the ae5-port builds' version string
    option = "1"           # ae5=1; None: a driver without the option
    driver = "0.15.1"      # the kit's fake AE-5 (kit 0.9.0): "0.15.0" for the older card

    def setup_card(self):
        S.sound_cards(kt.AE5_PLUS_CARD if self.plus else kt.AE5_CARD)
        S.MIXER_SPEC[0] = ae5.controls(self.plus, driver=self.driver)
        S.PARAMS.update(ae5.card_info(driver=self.driver)["params"])
        S.PARAMS["version"] = self.version
        if self.option is None:
            S.PARAMS.pop("ae5", None)
        else:
            S.PARAMS["ae5"] = self.option
        S.PCMS.add(2)
        S.PLAYBACK_PCMS.add(4)
        S.PW.objects = ae5.pw_objects(True, plus=self.plus)


class FoundTest(AE5Case):
    def test_found_with_the_option(self):
        self.assertEqual([c.id for c in C.cards()], ["AE5"])
        self.assertEqual(C.card_short(), "AE-5 Plus")            # kit 0.7.6: by subsystem
        self.assertEqual(C.board().name, "Sound BlasterX AE-5 Plus")
        self.assertTrue(C.on_our_driver())

    def test_title(self):
        w = self.window()
        self.assertIn("AE-5", C.for_card("AE-9"))
        self.assertTrue(w.no_card_bar.isHidden())


class PlainAE5Test(AE5Case):
    plus = False

    def test_name(self):
        self.assertEqual(C.board().name, "Sound BlasterX AE-5")
        self.assertEqual(C.card_short(), "AE-5")

    def test_untested_note(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertIn(pages.AE5_PLAIN_NOTE, pg.info.text())


class ReleasedDriverTest(AE5Case):
    version = "0.15.0-dev"
    option = "0"

    def test_found_by_version(self):
        self.assertEqual([c.id for c in C.cards()], ["AE5"])


class OptionOffTest(AE5Case):
    option = "0"

    def test_not_found(self):
        self.assertEqual(C.cards(), [])


class OldDriverTest(AE5Case):
    option = None

    def test_not_found(self):
        self.assertEqual(C.cards(), [])


class PlaybackTest(AE5Case):
    def test_headphone_gain_and_filters(self):
        pg = self.page(pages.PlaybackPage)
        self.assertEqual([pg.hp_gain.itemText(i) for i in range(pg.hp_gain.count())],
                         list(C.feature("hp_gain_names")))
        self.assertEqual([pg.filter.itemText(i) for i in range(pg.filter.count())],
                         ["Fast Roll Off", "Slow Roll Off", "Minimum Phase"])

    def test_dsp_note_is_the_cards_rates(self):
        pg = self.page(pages.PlaybackPage)
        self.assertEqual(pg.rate_note.text(), "DSP mode runs at 44.1–96 kHz.")

    def test_direct_rates(self):
        self.assertEqual(C.board_rates("direct_rates"),
                         (44100, 48000, 88200, 96000, 192000, 384000))


class LineOutVirtTest(AE5Case):
    """Driver 0.15: Line Out Virtualization on the AE-5's line out; no head unit."""

    def test_wording(self):
        tip = pages.line_virt_tip()
        self.assertNotIn("knob", tip)
        self.assertNotIn("RCA", tip)
        self.assertIn("headphone jack is muted", tip)

    def test_greyed_in_direct_mode(self):
        pg = self.page(pages.PlaybackPage)
        self.assertTrue(pg.line_virt.isEnabled())
        self.mixer.external(C.DIRECT, True)
        S.process()
        pg.refresh()
        self.assertFalse(pg.line_virt.isEnabled())


class Recording0150Test(AE5Case):
    driver = "0.15.0"

    def test_no_input_select(self):
        pg = self.page(pages.RecordingPage)
        self.assertTrue(pg.jack_row.isHidden())


class RecordingTest(AE5Case):
    def test_input_select_on_0151(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        self.assertFalse(pg.jack_row.isHidden())

    def test_no_optical_in(self):
        pg = self.page(pages.RecordingPage)
        sec = {s.key: s for s in pg.inputs}
        self.assertTrue(sec["optical_in"].isHidden())
        self.assertFalse(sec["what_u_hear"].isHidden())

    def test_what_u_hear_rates(self):
        pg = self.page(pages.RecordingPage)
        whu = {s.key: s for s in pg.inputs}["what_u_hear"]
        self.assertIn("at 44.1–48 kHz.", whu.about)
        self.assertNotIn("0.9.5", whu.about)


class DeviceTest(AE5Case):
    def test_experimental_note(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertIn(pages.AE5_NOTE, pg.info.text())
        self.assertNotIn(pages.AE5_PLAIN_NOTE, pg.info.text())

    def test_like_the_ae7(self):
        self.assertTrue(C.locked_on(C.HP_VIRT))
        self.assertTrue(C.mirror_mix())

    def test_mixer_channels(self):
        pg = self.page(pages.MixerPage)
        pg.refresh()
        self.assertTrue(pg.no_chan.isHidden())
        self.assertEqual(len(pg.chan_sliders), 2)        # Analog Out, stereo

    def test_mic_rates(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        self.assertEqual([pg.mic_rate.itemData(k) for k in range(1, pg.mic_rate.count())
                          if pg.mic_rate.model().item(k).isEnabled()], [44100, 48000, 96000])
        self.assertNotIn("0.9.1", pg.mic_now.text())

    def test_mixer_names_the_card(self):
        pg = self.page(pages.MixerPage)
        S.PW.objects = ae5.pw_objects(False)          # no profile set: no channel map
        self.ctx.pw.refresh()
        pg.refresh()
        self.assertIn("AE-5", pg.no_chan.text())


class AE5OffTest(S.AppTestCase):
    """An AE-5 our driver doesn't run: its opt-in off."""

    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD)
        S.PARAMS["ae5"] = "0"      # a driver that can run it (0.15.0)

    def test_on_the_kernel_driver(self):
        fake_pci("0000:05:00.0", C.ae9.boards.AE5_PCI[:3] + (0x0191,), "snd_hda_intel")
        self.assertEqual(C.waiting(), ("ae5", "kernel"))
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.title.text(), window.AE5_OFF_TITLE)
        self.assertIn("docs/AE5.md", w.no_card.sub.text())
        self.assertEqual(w.no_card.steps.text(), "sudo ae9-ae5-enable")
        self.assertEqual(window.no_card_reason(self.ctx.card), window.AE5_OFF_BAR)

    def test_unbound(self):
        fake_pci("0000:05:00.0", C.ae9.boards.AE5_PCI[:3] + (0x0051,))
        self.assertEqual(C.waiting(), ("ae5", "unbound"))
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.steps.text(), "ae9-ae5-enable --status")
        self.assertEqual(window.no_card_reason(self.ctx.card), window.AE5_UNBOUND_BAR)

    def test_a_driver_without_the_ae5(self):
        S.PARAMS.pop("ae5")
        fake_pci("0000:05:00.0", C.ae9.boards.AE5_PCI[:3] + (0x0191,), "snd_hda_intel")
        self.assertIsNone(C.waiting())
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.title.text(), window.NO_CARD_TITLE)
        self.assertTrue(w.no_card.steps_box.isHidden())


class AE7NoOpticalInTest(S.AppTestCase):
    """The AE-7 has optical out but no optical in: no optical-in row."""

    def setup_card(self):
        S.sound_cards(kt.AE7_CARD)
        S.use_controls("ae7_controls.json")

    def test_hidden(self):
        self.mixer.add_bool(C.OPTICAL_OUT, False)     # the AE-7's (driver 0.14)
        self.assertTrue(self.ctx.card.has(C.OPTICAL_OUT))
        pg = self.page(pages.RecordingPage)
        self.assertTrue({s.key: s for s in pg.inputs}["optical_in"].isHidden())


class AE9UnchangedTest(S.AppTestCase):
    def test_line_virt_tip(self):
        self.assertIs(pages.line_virt_tip(), pages.LINE_VIRT_TIP)

    def test_no_ae5_note(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertNotIn(pages.AE5_NOTE, pg.info.text())

    def test_optical_in_offered(self):
        pg = self.page(pages.RecordingPage)
        if self.ctx.card.has(C.OPTICAL_OUT):
            self.assertFalse({s.key: s for s in pg.inputs}["optical_in"].isHidden())

    def test_what_u_hear_text(self):
        pg = self.page(pages.RecordingPage)
        whu = {s.key: s for s in pg.inputs}["what_u_hear"]
        self.assertIn("48 or 96 kHz (96 kHz with driver 0.9.5+)", whu.about)

    def test_no_waiting(self):
        self.assertIsNone(C.waiting())


if __name__ == "__main__":
    unittest.main()
