# SPDX-License-Identifier: GPL-2.0-only
"""The driver's commands by their installed name: driver 0.15.1 renames
ae9-<x> to ae-<x> and keeps the old names as links. The app finds and shows
ae-<x> when it's installed, else ae9-<x> (also when neither is)."""

import unittest

import support as S
from sbae9kit import testing as kt
from sbcommand import card as C, pages, window
from test_ae7 import fake_pci


class NamesTest(unittest.TestCase):
    def setUp(self):
        S.DRIVER_TOOLS.clear()

    tearDown = setUp

    def test_neither_installed_the_old_name(self):
        self.assertEqual(C.tool_name("reload"), "ae9-reload")
        self.assertIsNone(C.driver_tool("hp-profile"))

    def test_old_driver(self):
        S.DRIVER_TOOLS.update({"ae9-reload", "ae9-hp-profile"})
        self.assertEqual(C.tool_name("reload"), "ae9-reload")
        self.assertEqual(C.driver_tool("hp-profile"), "/usr/bin/ae9-hp-profile")

    def test_new_name_first(self):
        S.DRIVER_TOOLS.update({"ae-reload", "ae9-reload", "ae-hp-profile", "ae9-hp-profile"})
        self.assertEqual(C.tool_name("reload"), "ae-reload")
        self.assertEqual(C.driver_tool("hp-profile"), "/usr/bin/ae-hp-profile")

    def test_text(self):
        S.DRIVER_TOOLS.update({"ae-get-firmware", "ae-ae7-enable"})
        self.assertEqual(C.tool_text("run sudo ae9-get-firmware X; sudo ae9-ae7-enable, "
                                     "ae9-hp-profile --help"),
                         "run sudo ae-get-firmware X; sudo ae-ae7-enable, ae9-hp-profile --help")

    def test_text_leaves_other_names(self):
        S.DRIVER_TOOLS.update({"ae-reload"})
        text = "ae9-optical-in.conf, ~/ae9-dumps, sbae9-sbc, ae9-headroom.service"
        self.assertEqual(C.tool_text(text), text)


class ReloadStepsTest(S.AppTestCase):
    def test_new_reload_name(self):
        S.DRIVER["reload_tool"] = True
        S.DRIVER_TOOLS.update({"ae-reload", "ae9-reload"})
        w = self.window()
        self.ctx.card.answering = False
        w.no_card.show_state(False)
        self.assertEqual(w.no_card.steps.text(), "ae-reload")


class WaitingTest(S.AppTestCase):
    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD)
        S.PARAMS["ae5"] = "0"

    def test_ae7_new_name(self):
        S.DRIVER_TOOLS.update({"ae-ae7-enable", "ae9-ae7-enable"})
        fake_pci("0000:05:00.0", C.ae9.boards.AE7_PCI, "snd_hda_intel")
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.steps.text(), "sudo ae-ae7-enable")
        reason = window.no_card_reason(self.ctx.card)
        self.assertIn("sudo ae-ae7-enable", reason)
        self.assertNotIn("ae9-", reason)

    def test_ae5_status_new_name(self):
        S.DRIVER_TOOLS.add("ae-ae5-enable")
        fake_pci("0000:05:00.0", C.ae9.boards.AE5_PCI[:3] + (0x0051,))
        w = self.window()
        w.no_card.show_state(True)
        self.assertEqual(w.no_card.steps.text(), "ae-ae5-enable --status")
        self.assertIn("ae-ae5-enable --status", window.no_card_reason(self.ctx.card))


class HeadphoneProfileToolTest(S.AppTestCase):
    def test_dialog_uses_the_new_command(self):
        S.DRIVER_TOOLS.update({"ae-hp-profile", "ae9-hp-profile"})
        d = pages.HpProfileDialog(None, self.ctx.settings)
        self.addCleanup(d.deleteLater)
        self.assertEqual(d.tool, "/usr/bin/ae-hp-profile")

    def test_missing_text_names_the_old_command(self):
        self.assertIn("ae9-hp-profile", C.tool_text(pages.HP_TOOL_MISSING))


if __name__ == "__main__":
    unittest.main()
