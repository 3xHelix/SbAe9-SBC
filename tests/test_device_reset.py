# SPDX-License-Identifier: GPL-2.0-only
"""Settings > Reset: every setting the app manages back to the driver's
start-up value (C.DEVICE_DEFAULTS, per card), while the output, the
volumes and mic levels, Direct Mode, Head Unit Auto Switch and phantom
power stay as they are."""

import unittest
from unittest import mock

import support as S
from sbcommand import card as C, encoder, pages
from test_ae5 import AE5Case
from test_ae7_014 import AE7Case

KEPT = (C.OUTPUT, "Master Playback Volume", "Master Playback Switch", C.DIRECT, C.HU_AUTO,
        C.HU_PHANTOM, "Mic Gain Capture Volume", "Capture Volume", "Line-In Capture Volume",
        "Noise Reduction Capture Volume")


class ResetChecks:
    def want(self, name, value):
        """A default as the fake mixer stores it (an enum's index)."""
        c = self.ctx.card.control(name)
        if isinstance(value, str):
            items = list(c.items)
            return items.index(value) if value in items else self.ctx.card.items(name).index(value)
        return value

    def stir(self):
        """Move every reset control off its default, and the kept ones too."""
        moved = {}
        for name, value in C.device_defaults().items():
            c = self.ctx.card.control(name)
            if c is None or isinstance(value, list):
                continue
            want = self.want(name, value)
            if isinstance(want, bool):
                other = not want
            elif c.items:
                other = (want + 1) % len(c.items)
            else:
                other = want + 1 if want + 1 <= c.max else want - 1
            self.mixer.external(name, other)
            moved[name] = other
        kept = {}
        for name in KEPT:
            c = self.ctx.card.control(name)
            if c is not None:
                kept[name] = self.mixer.values[name]
        S.process(20)
        return moved, kept

    def reset(self):
        self.mixer.writes.clear()
        with mock.patch.object(pages.QMessageBox, "question", return_value=pages.QMessageBox.Yes):
            self.page(pages.SettingsPage)._reset()
        self.settle(8.0)
        S.process(20)

    def check(self):
        moved, kept = self.stir()
        self.assertGreater(len(moved), 30)
        self.reset()
        for name, value in C.device_defaults().items():
            if self.ctx.card.control(name) is None:
                continue
            self.assertEqual(self.mixer.values[name], self.want(name, value), name)
        for name, value in kept.items():
            self.assertEqual(self.mixer.values[name], value, name)
        written = {n for n, _ in self.mixer.writes}
        for name in KEPT:
            self.assertNotIn(name, written)
        self.assertEqual(self.ctx.settings["active_profile"], "Default")


class AE9ResetTest(ResetChecks, S.AppTestCase):
    live = True

    def test_back_to_start_up_values(self):
        self.mixer.dsp_mode(sbx=True)
        S.process(20)
        self.check()
        self.assertFalse(self.mixer.values[C.DIRECT])          # the AE-9 starts in it: kept off

    def test_encoder_and_listen_off(self):
        self.ctx.settings["encoder"] = "ac3"
        with mock.patch.object(encoder, "set_mode", return_value=(True, "")) as set_mode:
            self.reset()
        set_mode.assert_called_once_with("off")
        self.assertEqual(self.ctx.settings["encoder"], "off")

    def test_asks_first(self):
        self.mixer.external(C.SBX, True)
        S.process(20)
        self.mixer.writes.clear()
        with mock.patch.object(pages.QMessageBox, "question", return_value=pages.QMessageBox.No):
            self.page(pages.SettingsPage)._reset()
        self.assertEqual(self.mixer.writes, [])

    def test_bookshelf_forgotten(self):
        self.ctx.settings["speaker_type"] = "Bookshelf"
        self.reset()
        self.assertIsNone(self.ctx.settings["speaker_type"])


class AE7ResetTest(ResetChecks, AE7Case):
    def setup_card(self):
        super().setup_card()
        from sbae9kit.testing import ae7
        S.MIXER_SPEC[0] = ae7.controls()          # the kit's AE-7 on driver 0.15.1

    def test_back_to_start_up_values(self):
        self.check()
        self.assertEqual(self.ctx.card.get_item("Headphone Gain"), "Low")
        self.assertTrue(self.mixer.values[C.BASS_REDIRECT])


class AE5ResetTest(ResetChecks, AE5Case):
    def test_back_to_start_up_values(self):
        self.check()


class AE5LedResetTest(ResetChecks, AE5Case):
    def setup_card(self):
        super().setup_card()
        from sbae9kit.testing import ae5
        S.MIXER_SPEC[0] = ae5.controls(self.plus, led=True)

    def test_leds_go_dark(self):
        self.mixer.external("AE-5 On-Card LEDs", [200, 100, 32] * 5)
        self.ctx.settings["lighting"] = {"zones": {"internal": {"motion": "Solo"}}}
        S.process(20)
        self.reset()
        self.assertEqual(list(self.mixer.values["AE-5 On-Card LEDs"]), [0] * 15)
        self.assertEqual(self.ctx.settings["lighting"], {})


if __name__ == "__main__":
    unittest.main()
