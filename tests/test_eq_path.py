# SPDX-License-Identifier: GPL-2.0-only
"""The EQ with SBX off: heard on the AE-9 from driver 0.14 (the EQ controls
stay active), bypassed on older drivers and the AE-7 (marked inactive)."""

import unittest

import support as S
from sbae9kit import testing as kt
from sbcommand import card as C, pages

BYPASSED = "so the EQ is bypassed"


class EqPathTest(S.AppTestCase):
    def state(self, direct=False, sbx=False, scout=False, eq=True, eq_alone=True):
        """The card as a driver leaves it. Flags as read from an AE-9 (eq_alone:
        0.14's fx_eq_path) or as 0.13.1 and the AE-7 set them."""
        for name, v in ((C.DIRECT, direct), (C.SBX, sbx), (C.SCOUT, scout), (C.EQ_ON, eq)):
            if name in self.mixer.controls:
                self.mixer.external(name, v)
        path = not direct and (sbx or (eq_alone and not scout))
        self.mixer.set_inactive(C.EQ_ON, not path)
        S.process(20)
        pg = self.page(pages.EqPage)
        pg.refresh()
        return pg

    def check(self, pg, active, text):
        self.assertEqual(pg.graph._active, active)
        if text:
            self.assertIn(text, pg.banner.text.text())
        else:
            self.assertTrue(pg.banner.isHidden())

    def test_sbx_off(self):
        self.check(self.state(), True, None)

    def test_sbx_off_eq_off(self):
        self.check(self.state(eq=False), False, None)

    def test_sbx_on(self):
        self.check(self.state(sbx=True), True, None)

    def test_direct_mode(self):
        self.check(self.state(direct=True), False, "Direct Mode is on")

    def test_scout_without_sbx(self):
        self.check(self.state(scout=True), False, "neither its EQ curve nor yours")

    def test_scout_with_sbx(self):
        self.check(self.state(scout=True, sbx=True), True, "is using the EQ")

    def test_older_driver(self):
        self.check(self.state(eq_alone=False), False, BYPASSED)
        self.check(self.state(eq_alone=False, sbx=True), True, None)

    def test_follows_the_flag_live(self):
        pg = self.state(eq_alone=False)
        self.mixer.set_inactive(C.EQ_ON, False)     # only an INFO event
        S.process(50)
        self.check(pg, True, None)

    def test_sbx_page_notice(self):
        """SBX off has no notice on the SBX page; Direct Mode still has."""
        if C.DIRECT not in self.mixer.controls:
            self.mixer.add_bool(C.DIRECT, False)
        for direct, sbx in ((False, False), (False, True), (True, False)):
            self.state(direct=direct, sbx=sbx)
            pg = self.page(pages.SbxPage)
            pg.refresh()
            self.assertEqual(pg.banner.isHidden(), not direct)

    def test_effects_still_need_sbx(self):
        self.state()
        self.assertFalse(self.ctx.card.dsp_active)
        self.assertTrue(self.ctx.card.eq_path)


class AE7Eq014Test(EqPathTest):
    """The AE-7 on driver 0.14.0: the EQ is heard with SBX off, as on the AE-9."""

    def setup_card(self):
        S.sound_cards(kt.AE7_CARD)
        S.use_controls("ae7_controls.json")

    def test_direct_mode(self):
        self.mixer.add_bool(C.DIRECT, False)
        super().test_direct_mode()


class AE7EqPathTest(EqPathTest):
    """The AE-7 before driver 0.14.0 marks the EQ inactive with SBX off."""

    def setup_card(self):
        S.sound_cards(kt.AE7_CARD)
        S.use_controls("ae7_controls.json")

    def state(self, eq_alone=False, **kw):
        return super().state(eq_alone=False, **kw)

    def test_sbx_off(self):
        self.check(self.state(), False, BYPASSED)

    def test_sbx_off_eq_off(self):
        self.check(self.state(eq=False), False, BYPASSED)

    def test_direct_mode(self):
        self.mixer.add_bool(C.DIRECT, False)
        self.check(self.state(direct=True), False, "Direct Mode is on")

    def test_effects_still_need_sbx(self):
        self.state()
        self.assertFalse(self.ctx.card.eq_path)


if __name__ == "__main__":
    unittest.main()
