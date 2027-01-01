# SPDX-License-Identifier: GPL-2.0-only
"""Playback → Headphones: the Headphone Profile picker (Creative's EQ curves)."""

import os
import unittest

import support as S
from sbcommand import card as C, pages

MODELS = ["Off", "AKG M220", "Apple Earphone", "audio-technica ATH-M50", "Sound BlasterX P5"]


class HeadphoneProfileCase(S.AppTestCase):
    def setUp(self):
        super().setUp()
        self.mixer.external(C.DIRECT, False)
        self.mixer.external(C.OUTPUT, 1)

    def add(self, value=0, curves=True):
        self.mixer.add_enum(C.HP_PROFILE, MODELS, value)
        if curves:
            d = os.path.join(C.HP_DIRS[0], "creative-ae9", "hp")
            os.makedirs(d, exist_ok=True)
            for m in MODELS[1:]:
                open(os.path.join(d, C.HP_KEYS[m] + ".bin"), "wb").close()

    def playback(self):
        pg = self.page(pages.PlaybackPage)
        pg.show_tab(0)
        pg.refresh()
        return pg


class HeadphoneProfileTest(HeadphoneProfileCase):
    live = True     # the Playback page on the realistic fake card
    greys = True    # drivers before 0.15.3 (HeadphoneProfile0153Test: 0.15.3)

    def test_lists_the_drivers_models_and_sets_one(self):
        self.add()
        pg = self.playback()
        self.assertTrue(pg.hp_prof_row.isVisible())
        self.assertEqual([pg.hp_prof.itemText(k) for k in range(pg.hp_prof.count())], MODELS)
        self.assertTrue(pg.hp_prof.isEnabled())
        pg.hp_prof.activated.emit(3)
        self.assertEqual(self.card(C.HP_PROFILE), 3)
        self.assertFalse(pg.hp_prof_note.isVisible())

    def test_follows_direct_mode_from_outside(self):
        """The driver greys the picker out under Direct Mode; no refresh needed."""
        self.add()
        pg = self.playback()
        self.assertTrue(pg.hp_prof.isEnabled())
        self.mixer.external(C.DIRECT, True)
        S.process(50)
        self.assertTrue(self.mixer.controls[C.HP_PROFILE].inactive)
        self.assertFalse(pg.hp_prof.isEnabled())
        self.mixer.external(C.DIRECT, False)
        S.process(50)
        self.assertTrue(pg.hp_prof.isEnabled())

    def test_follows_changes_from_elsewhere(self):
        self.add()
        pg = self.playback()
        self.mixer.external(C.HP_PROFILE, 1)
        S.process(20)
        pg.refresh()
        self.assertEqual(pg.hp_prof.currentText(), "AKG M220")

    def test_greyed_without_curves_and_says_how_to_get_them(self):
        self.add(curves=False)
        pg = self.playback()
        self.assertFalse(pg.hp_prof.isEnabled())
        self.assertIn("ae9-get-firmware", pg.hp_prof_note.text())

    def test_greyed_in_direct_mode(self):
        self.add()
        self.mixer.external(C.DIRECT, True)
        pg = self.playback()
        self.assertFalse(pg.hp_prof.isEnabled())
        self.assertIn("Direct Mode off", pg.hp_prof.toolTip())      # the greyed box says why
        self.assertTrue(pg.hp_note.isHidden())

    def test_says_when_it_rests(self):
        self.add(value=3)
        self.mixer.external(C.OUTPUT, 0)
        pg = self.playback()
        self.assertEqual(pg.hp_prof_note.text(), "")                # on Speakers: nothing's wrong
        self.mixer.external(C.OUTPUT, 1)
        S.PW.stream = (96000, 2)
        S.process(20)
        pg.refresh()
        self.assertIn("48 kHz", pg.hp_prof_note.text())
        S.PW.stream = (48000, 2)
        pg.refresh()
        self.assertFalse(pg.hp_prof_note.isVisible())


    def test_renamed_items_show_live(self):
        """Driver 0.12.2's custom slots: renaming one (hp_custom) sends an INFO
        event, and the picker shows the new name without a restart."""
        self.add()
        pg = self.playback()
        named = MODELS + ["Beyerdynamic DT 990 Pro", "Custom 2"]
        self.mixer.set_items(C.HP_PROFILE, named)
        self.mixer._event(self.mixer.controls[C.HP_PROFILE].numid, S.alsa.EVENT_MASK_INFO)
        S.process(50)       # the card's event watcher; no manual refresh
        self.assertEqual([pg.hp_prof.itemText(k) for k in range(pg.hp_prof.count())], named)


    def test_says_the_encoder_holds_profiles_back(self):
        self.add(value=1)
        S.ENCODER["active"] = True
        self.ctx.settings["encoder"] = "ac3"
        pg = self.playback()
        self.assertIn("switch the encoder off", pg.hp_prof_note.text())
        self.ctx.settings["encoder"] = "fx"       # the effects loop stops by itself
        pg.refresh()
        self.assertNotIn("encoder", pg.hp_prof_note.text())

    def test_live_uploads_drop_the_wait(self):
        """Driver 0.12.10: hp_live_upload=Y, curves load while audio plays."""
        S.PARAMS["hp_live_upload"] = "Y"
        self.add(value=1)
        S.ENCODER["active"] = True
        self.ctx.settings["encoder"] = "ac3"
        pg = self.playback()
        self.assertNotIn("encoder", pg.hp_prof_note.text())
        self.assertIn("even while audio plays", pages.hp_profile_tip())
        self.assertNotIn("waits until nothing is playing", pages.hp_profile_tip())

    def test_without_live_uploads_the_tip_says_it_waits(self):
        for value in (None, "N", "0"):
            S.PARAMS.pop("hp_live_upload", None)
            if value:
                S.PARAMS["hp_live_upload"] = value
            self.assertFalse(C.hp_live_upload(), value)
            self.assertIn("waits until nothing is playing", pages.hp_profile_tip())
        S.PARAMS["hp_live_upload"] = "1"
        self.assertTrue(C.hp_live_upload())

    def test_encoder_page_hint_follows_the_driver(self):
        texts = lambda pg: " ".join(l.text() for l in pg.findChildren(pages.QLabel))
        pg = self.page(pages.EncoderPage)
        self.assertIn("switch the encoder off", texts(pg))
        S.PARAMS["hp_live_upload"] = "Y"
        pg2 = pages.EncoderPage(self.ctx)
        self.assertNotIn("switch the encoder off", texts(pg2))
        pg2.deleteLater()


    def full_list(self, slots="DT990=Beyerdynamic DT 990 Pro;;;"):
        """Driver 0.12.2: Off + Creative's 32 + 4 custom slots."""
        items = ["Off"] + list(C.HP_KEYS) + ["Beyerdynamic DT 990 Pro", "Custom 2", "Custom 3", "Custom 4"]
        S.PARAMS["hp_custom"] = slots
        self.mixer.add_enum(C.HP_PROFILE, items, 0)
        d = os.path.join(C.HP_DIRS[0], "creative-ae9", "hp")
        os.makedirs(d, exist_ok=True)
        for key in list(C.HP_KEYS.values()) + ["DT990"]:
            if key != "HD280Pro":                 # one of Creative's files missing
                open(os.path.join(d, key + ".bin"), "wb").close()
        return items

    def test_empty_custom_slots_hidden_missing_files_greyed(self):
        items = self.full_list()
        pg = self.playback()
        texts = [pg.hp_prof.itemText(k) for k in range(pg.hp_prof.count())]
        self.assertIn("Beyerdynamic DT 990 Pro", texts)
        self.assertNotIn("Custom 2", texts)                       # empty: hidden
        self.assertIn("SENNHEISER HD 280 Pro (file missing)", texts)
        row = pg.hp_prof.findText("SENNHEISER HD 280 Pro (file missing)")
        self.assertFalse(pg.hp_prof.model().item(row).isEnabled())
        # the rows map to the control's own numbers
        pg._pick_hp_profile(pg.hp_prof.findText("Beyerdynamic DT 990 Pro"))
        self.assertEqual(self.card(C.HP_PROFILE), items.index("Beyerdynamic DT 990 Pro"))

    def test_empty_slot_with_its_file_is_shown(self):
        self.full_list()
        open(os.path.join(C.HP_DIRS[0], "creative-ae9", "hp", "custom3.bin"), "wb").close()
        pg = self.playback()
        self.assertGreaterEqual(pg.hp_prof.findText("Custom 3"), 0)

    def test_a_picked_missing_profile_says_so(self):
        items = self.full_list()
        self.mixer.external(C.HP_PROFILE, items.index("SENNHEISER HD 280 Pro"))
        pg = self.playback()
        self.assertEqual(pg.hp_prof.currentText(), "SENNHEISER HD 280 Pro (file missing)")
        self.assertIn("file is missing", pg.hp_prof_note.text())

    def test_make_without_the_command_says_how_to_install_it(self):
        self.full_list()
        pg = self.playback()
        self.assertTrue(pg.hp_make.isVisible())
        shown = []
        old_which, old_exec = pages.shutil.which, pages.QMessageBox.exec
        self.addCleanup(setattr, pages.shutil, "which", old_which)
        self.addCleanup(setattr, pages.QMessageBox, "exec", old_exec)
        pages.shutil.which = lambda name: None
        pages.QMessageBox.exec = lambda box: shown.append(box.text())
        pg.refresh()
        self.assertTrue(pg.hp_make.isEnabled())          # clickable, to say how
        self.assertIn("isn't installed", pg.hp_make.toolTip())
        pg.hp_make.click()
        self.assertEqual(len(shown), 1)
        self.assertIn("sudo install -m755 scripts/ae9-hp-profile /usr/local/bin/", shown[0])
        self.assertNotIn("0.12.2", shown[0])

    def test_reload_after_install_picks_off_then_it_again(self):
        items = self.full_list()
        k = items.index("Beyerdynamic DT 990 Pro")
        self.mixer.external(C.HP_PROFILE, k)
        pg = self.playback()
        self.mixer.writes.clear()
        pg._reload_hp_slot("Beyerdynamic DT 990 Pro")
        self.assertEqual(self.mixer.writes, [(C.HP_PROFILE, 0)])
        S.wait_until(lambda: len(self.mixer.writes) > 1, 3)
        self.assertEqual(self.mixer.writes[-1], (C.HP_PROFILE, k))


class OlderDriverHeadphoneProfileTest(HeadphoneProfileCase):
    """Drivers without the picker: driver 0.6.8's snapshot."""

    def test_hidden_on_older_drivers(self):
        self.assertFalse(self.playback().hp_prof_row.isVisible())



class HeadphoneProfile0153Test(HeadphoneProfileCase):
    """Driver 0.15.3 greys nothing out: the picker follows Direct Mode itself."""
    live = True

    def test_follows_direct_mode_from_outside(self):
        self.add()
        pg = self.playback()
        self.assertTrue(pg.hp_prof.isEnabled())
        self.mixer.external(C.DIRECT, True)
        S.process(50)
        self.assertFalse(self.mixer.controls[C.HP_PROFILE].inactive)
        self.assertFalse(pg.hp_prof.isEnabled())
        self.mixer.external(C.DIRECT, False)
        S.process(50)
        self.assertTrue(pg.hp_prof.isEnabled())

if __name__ == "__main__":
    unittest.main()


class HeadphoneNoteTest(S.AppTestCase):
    """Playback > Headphones: one note, only for what's wrong (2026-12-30)."""
    live = True

    def setUp(self):
        super().setUp()
        self._curves, self._file = C.headphone_curves, C.hp_file
        C.headphone_curves, C.hp_file = (lambda: 11), (lambda key: "/x.bin")
        self.addCleanup(setattr, C, "headphone_curves", self._curves)
        self.addCleanup(setattr, C, "hp_file", self._file)

    def playback(self):
        pg = self.page(pages.PlaybackPage)
        pg.show_tab(0)
        pg.refresh()
        return pg

    def test_no_note_on_speakers_or_in_direct_mode(self):
        self.mixer.external(C.HP_PROFILE, 1)
        self.mixer.external(C.OUTPUT, 0)
        pg = self.playback()
        self.assertTrue(pg.hp_note.isHidden())
        self.mixer.external(C.OUTPUT, 1)
        self.mixer.external(C.DIRECT, True)
        S.process(20)
        pg.refresh()
        self.assertTrue(pg.hp_note.isHidden())
        self.assertIn("Direct Mode off", pg.hp_prof.toolTip())
        self.assertIn("Direct Mode off", pg.line_virt.toolTip())

    def test_one_note_under_the_section(self):
        self.mixer.external(C.DIRECT, False)
        self.mixer.external(C.OUTPUT, 1)
        self.mixer.external(C.HP_PROFILE, 1)
        self.mixer.external(C.LINE_VIRT, True)
        S.PW.stream = (96000, 2)
        pg = self.playback()
        self.assertFalse(pg.hp_note.isHidden())
        self.assertIn("48 kHz", pg.hp_note.text())
        self.assertIn("headphone jack is muted", pg.hp_note.text())
        self.assertTrue(pg.hp_prof_note.isHidden() and pg.virt_note.isHidden())
