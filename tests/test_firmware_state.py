# SPDX-License-Identifier: GPL-2.0-only
"""An AE-7 / AE-5 with its support on but Creative's DSP firmware not
installed (driver 0.15.2, kit 0.9.2): the window says so and offers
ae-get-firmware, or the opt-in command when the images are only in the old
place, never "support is off"."""

import os

import support as S
from sbae9kit import testing as kt
from sbcommand import card as C, window
from test_ae7 import fake_pci

GET = "sudo ae-get-firmware <Creative's AE-9 installer .exe>"


def old_images():
    """Both images in the firmware root only, at their AE-9 sizes."""
    for rel, size in C.ae9.boards.OLD_FIRMWARE:
        path = os.path.join(C.ae9.boards.ROOT, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(b"\0" * size)


class FirmwareCase:
    key = None
    pci = None

    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD)
        S.PARAMS["ae5"] = "0"
        S.DRIVER_TOOLS.update({"ae-get-firmware", "ae9-get-firmware",
                               f"ae-{self.key}-enable", f"ae9-{self.key}-enable"})

    def setUp(self):
        super().setUp()
        fake_pci("0000:05:00.0", self.pci, "snd_hda_intel")
        kt.fake_opt_in(C.ae9.boards.ROOT, self.key, on=True, firmware=False)

    def shown(self):
        w = self.window()
        w.no_card.show_state(True)
        return w.no_card

    def test_firmware_state(self):
        self.assertEqual(C.waiting(), (self.key, "firmware"))
        page = self.shown()
        self.assertEqual(page.title.text(), window.FIRMWARE_TITLE[self.key])
        self.assertIn("DSP firmware isn't installed", page.sub.text())
        self.assertIn("then reboot", page.sub.text())
        self.assertEqual(page.steps.text(), GET)
        bar = window.no_card_reason(self.ctx.card)
        self.assertIn(GET, bar)
        self.assertNotIn("support is off", bar)

    def test_old_images_get_the_opt_in_command(self):
        old_images()
        self.assertEqual(C.waiting(), (self.key, "firmware"))
        page = self.shown()
        self.assertEqual(page.steps.text(), f"sudo ae-{self.key}-enable")
        self.assertIn(f"sudo ae-{self.key}-enable, then reboot",
                      window.no_card_reason(self.ctx.card))

    def test_with_firmware_back_to_the_old_states(self):
        kt.fake_opt_in(C.ae9.boards.ROOT, self.key, on=True, firmware=True)
        self.assertNotEqual((C.waiting() or (None, None))[1], "firmware")


class AE7FirmwareTest(FirmwareCase, S.AppTestCase):
    key = "ae7"
    pci = C.ae9.boards.AE7_PCI


class AE5FirmwareTest(FirmwareCase, S.AppTestCase):
    key = "ae5"
    pci = C.ae9.boards.AE5_PCI[:3] + (0x0191,)
