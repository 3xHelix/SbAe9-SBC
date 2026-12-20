# SPDX-License-Identifier: GPL-2.0-only
"""The opt-in for cards on the kernel's ca0132 driver (experimental): the
Settings switch, the no-card screen's "Try it", and the screens a ca0132
card gets when it stops answering."""
import os
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing.ca0132 import FakeCa0132Mixer
from sbcommand import alsa, card as C, config, pages, window
from test_ae7 import fake_pci


class SwitchCase(S.AppTestCase):
    model = "sbz"
    fixture = kt.SBZ_CARD
    opted_in = False

    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD, self.fixture)
        if self.opted_in:
            st = config.Settings()
            st["ca0132_cards"] = True
            st.save()
        patcher = mock.patch.object(alsa, "Mixer",
                                    lambda idx=0: FakeCa0132Mixer(self.model, idx, led_strip=False))
        patcher.start()
        self.addCleanup(patcher.stop)
        # no card found: nothing to open (the shared fake always finds one)
        finder = mock.patch.object(alsa, "find_card", lambda *h: 0 if C.board() else -1)
        finder.start()
        self.addCleanup(finder.stop)

    def tearDown(self):
        self.ctx.card._retry.stop()
        super().tearDown()


class OfferTest(SwitchCase):
    """Only a ca0132 card in the machine, the opt-in off: the no-card
    screen offers it, a click away (Settings has the switch too)."""

    def test_not_managed(self):
        self.assertFalse(self.ctx.card.present)
        self.assertEqual([c.short for c in C.ca0132_found()], ["SB Z"])

    def test_screen_offers_it(self):
        w = self.window()
        w.no_card.show_state(True)
        self.assertIn("found, on the kernel's ca0132 driver", w.no_card.title.text())
        self.assertFalse(w.no_card.ca0132_btn.isHidden())
        self.assertTrue(w.no_card.steps_box.isHidden())
        self.assertIn("experimental support for it is off", window.no_card_reason(self.ctx.card))

    def test_try_it(self):
        w = self.window()
        w.no_card.show_state(True)
        w.no_card.ca0132_btn.click()
        S.process()
        self.assertTrue(self.ctx.settings["ca0132_cards"])
        self.assertTrue(self.ctx.card.present)
        self.assertEqual(C.card_short(), "SB Z")
        self.assertEqual(C.driver_family(), C.DRIVER_CA0132)
        self.assertEqual(C.ca0132_found(), [])
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertTrue(pg.ca0132.isChecked())


class SettingsSwitchTest(SwitchCase):
    opted_in = True

    def test_on(self):
        pg = self.page(pages.SettingsPage)
        self.assertTrue(pg.ca0132.isChecked())
        self.assertTrue(self.ctx.card.present)

    def test_off_lets_go_of_the_card(self):
        pg = self.page(pages.SettingsPage)
        pg.ca0132.setChecked(False)
        S.process()
        self.assertFalse(self.ctx.settings["ca0132_cards"])
        self.assertFalse(self.ctx.card.present)
        self.assertEqual(C.cards(), [])

    def test_back_on(self):
        pg = self.page(pages.SettingsPage)
        pg.ca0132.setChecked(False)
        S.process()
        pg.ca0132.setChecked(True)
        S.process()
        self.assertTrue(self.ctx.card.present)
        self.assertEqual(C.card_short(), "SB Z")


class NotAnsweringTest(SwitchCase):
    opted_in = True

    def test_no_reload_steps(self):
        w = self.window()
        w.no_card.show_state(False)
        self.assertIn("SB Z stopped answering", w.no_card.title.text())
        self.assertEqual(w.no_card.sub.text(), window.CA0132_NOT_ANSWERING_SUB)
        self.assertTrue(w.no_card.steps.isHidden())
        self.assertTrue(w.no_card.copy_btn.isHidden())
        self.assertFalse(w.no_card.retry_btn.isHidden())
        self.ctx.card.answering = False
        self.assertEqual(window.no_card_reason(self.ctx.card), window.CA0132_NOT_ANSWERING_BAR)


class AE7OnCa0132Test(SwitchCase):
    """An AE-7 on the kernel's driver, managed through the opt-in: shown
    as the card (no "support is off" screen), and Device names our driver's
    command for it."""
    model = "ae7"
    fixture = kt.AE7_CA0132
    opted_in = True

    def setup_card(self):
        super().setup_card()
        fake_pci("0000:05:00.0", C.ae9.boards.AE7_PCI, "snd_hda_intel")

    def test_managed_not_waiting(self):
        self.assertTrue(self.ctx.card.present)
        self.assertEqual(C.card_short(), "AE-7")
        w = self.window()
        self.assertTrue(w.no_card.isHidden() or w.body.currentWidget() is not w.no_card)

    def test_device_names_our_driver(self):
        pg = self.page(pages.SettingsPage)
        pg.refresh()
        self.assertIn("SbAe9-Drv can run this card too (experimental): sudo ae9-ae7-enable",
                      pg.info.text())


class AE9UnchangedTest(S.AppTestCase):
    def test_switch_off_and_card_open(self):
        pg = self.page(pages.SettingsPage)
        self.assertFalse(pg.ca0132.isChecked())
        self.assertTrue(self.ctx.card.present)
        self.assertEqual(C.ca0132_found(), [])

    def test_no_card_screen(self):
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.title.text(), window.NO_CARD_TITLE)
        self.assertTrue(w.no_card.ca0132_btn.isHidden())

    def test_not_answering_has_reload_steps(self):
        w = self.window()
        w.no_card.show_state(False)
        self.assertFalse(w.no_card.steps.isHidden())
        self.assertFalse(w.no_card.copy_btn.isHidden())

    def test_switch_on_keeps_the_ae9(self):
        pg = self.page(pages.SettingsPage)
        pg.ca0132.setChecked(True)
        S.process()
        self.assertTrue(self.ctx.card.present)
        self.assertEqual(C.card_short(), "AE-9")


if __name__ == "__main__":
    unittest.main()
