# SPDX-License-Identifier: GPL-2.0-only
"""The SBX Profile page on the kit's live fake card, which follows the
driver's rule: Direct Mode locks SBX (a write is refused and snaps back),
and the effects grey out with SBX off but keep what's written to them."""

import unittest

import support as S
from sbcommand import card as C, pages


class SbxPageTest(S.AppTestCase):
    live = True
    greys = True    # drivers before 0.15.3 (SbxPage0153Test: 0.15.3)

    def page_in(self, direct=False, sbx=False):
        if direct:
            self.mixer.direct_mode(sbx=sbx)
        else:
            self.mixer.dsp_mode(sbx=sbx)
        S.process(20)
        return self.page(pages.SbxPage)

    def inactive(self, name):
        return self.mixer.controls[name].inactive

    def test_switch_turns_sbx_on_and_off(self):
        pg = self.page_in(sbx=False)
        fx = C.fx_switch("Crystalizer")
        self.assertTrue(self.inactive(fx))
        pg.sbx.setChecked(True)
        S.process(20)
        self.assertTrue(self.card(C.SBX))
        self.assertFalse(self.inactive(fx))
        pg.sbx.setChecked(False)
        S.process(20)
        self.assertFalse(self.card(C.SBX))
        self.assertTrue(self.inactive(fx))

    def test_direct_mode_locks_the_switch(self):
        pg = self.page_in(direct=True, sbx=True)
        self.assertFalse(pg.sbx.isEnabled())
        self.assertTrue(pg.sbx.isChecked())
        self.assertFalse(pg.banner.isHidden())
        self.assertIn("Direct Mode is on", pg.banner.text.text())

    def test_follows_direct_mode_from_outside(self):
        """The head-unit knob or alsamixer: the page follows without a refresh."""
        pg = self.page_in(sbx=True)
        self.assertTrue(pg.sbx.isEnabled())
        self.assertTrue(pg.banner.isHidden())
        self.mixer.external(C.DIRECT, True)
        S.process(50)
        self.assertFalse(pg.sbx.isEnabled())
        self.assertFalse(pg.banner.isHidden())
        self.mixer.external(C.DIRECT, False)
        S.process(50)
        self.assertTrue(pg.sbx.isEnabled())
        self.assertTrue(pg.banner.isHidden())

    def test_refused_write_snaps_back(self):
        """Under Direct Mode the driver refuses an SBX write: the page keeps
        showing what the card has."""
        pg = self.page_in(direct=True, sbx=True)
        self.ctx.card.set(C.SBX, False)
        S.process(50)
        self.assertTrue(self.card(C.SBX))
        self.assertTrue(pg.sbx.isChecked())

    def test_banner_button_turns_direct_mode_off(self):
        pg = self.page_in(direct=True, sbx=True)
        pg.banner.button.click()
        self.settle()
        S.process(50)
        self.assertFalse(self.card(C.DIRECT))
        self.assertTrue(pg.sbx.isEnabled())
        self.assertTrue(pg.banner.isHidden())
        self.assertFalse(self.inactive(C.fx_switch("Bass")))

    def test_effect_changes_kept_while_sbx_off(self):
        """The banner's promise: changes are kept for when the effects are heard."""
        pg = self.page_in(sbx=False)
        fx = C.fx_switch("Crystalizer")
        want = not self.card(fx)
        pg.effects["Crystalizer"].switch.setChecked(want)
        S.process(20)
        self.assertEqual(self.card(fx), want)
        self.assertTrue(self.inactive(fx))
        pg.sbx.setChecked(True)
        S.process(20)
        self.assertEqual(self.card(fx), want)
        self.assertFalse(self.inactive(fx))
        self.assertEqual(pg.effects["Crystalizer"].switch.isChecked(), want)

    def test_follows_an_effect_changed_outside(self):
        pg = self.page_in(sbx=True)
        fx = C.fx_switch("Bass")
        want = not self.card(fx)
        self.mixer.external(fx, want)
        S.process(50)
        self.assertEqual(pg.effects["Bass"].switch.isChecked(), want)



class SbxPage0153Test(SbxPageTest):
    """Driver 0.15.3: nothing greyed out, and the AE-9 keeps an SBX write
    made in Direct Mode (no snap-back). The page follows Direct Mode itself."""
    greys = False

    def test_switch_turns_sbx_on_and_off(self):
        pg = self.page_in(sbx=False)
        pg.sbx.setChecked(True)
        S.process(20)
        self.assertTrue(self.card(C.SBX))
        pg.sbx.setChecked(False)
        S.process(20)
        self.assertFalse(self.card(C.SBX))
        self.assertFalse(self.inactive(C.fx_switch("Crystalizer")))

    def test_refused_write_snaps_back(self):
        """No refusal on 0.15.3: the switch stays locked in Direct Mode."""
        pg = self.page_in(direct=True, sbx=True)
        self.assertFalse(pg.sbx.isEnabled())
        self.ctx.card.set(C.SBX, False)
        S.process(50)
        self.assertFalse(self.card(C.SBX))
        self.assertFalse(pg.sbx.isChecked())

    def test_effect_changes_kept_while_sbx_off(self):
        pg = self.page_in(sbx=False)
        fx = C.fx_switch("Crystalizer")
        want = not self.card(fx)
        pg.effects["Crystalizer"].switch.setChecked(want)
        S.process(20)
        self.assertEqual(self.card(fx), want)
        self.assertFalse(self.inactive(fx))
        pg.sbx.setChecked(True)
        S.process(20)
        self.assertEqual(self.card(fx), want)
        self.assertEqual(pg.effects["Crystalizer"].switch.isChecked(), want)

if __name__ == "__main__":
    unittest.main()
