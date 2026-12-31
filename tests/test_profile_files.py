# SPDX-License-Identifier: GPL-2.0-only
"""SBX profiles to and from a file, the per-output lock, the genre
profiles and Speaker Setup's Bookshelf type."""

import json
import os
import tempfile
import unittest
from unittest import mock

import support as S
from sbcommand import card as C, pages, profiles
from test_speaker_setup import SpeakerSetupCase


def settings(**kw):
    s = {"profiles": [], "active_profile": "Default", "profile_lock": True, "output_profiles": {}}
    s.update(kw)
    return s


def user_profile(name="Mine"):
    return {"name": name, "fx": {e: [True, 40] for e in C.EFFECTS}, "sv_mode": "Loud",
            "eq_on": True, "eq_preset": "Rock", "eq": [1] * len(profiles.FLAT)}


class FileTest(unittest.TestCase):
    def test_round_trip(self):
        p = user_profile()
        got = profiles.parse_file(json.loads(json.dumps(profiles.export_data([p]))))
        self.assertEqual(got, [p])

    def test_builtin_exports_without_its_flags(self):
        data = profiles.export_data([profiles.BUILTIN[1]])
        self.assertEqual(set(data["profiles"][0]), {"name", "fx", "sv_mode", "eq_on", "eq_preset", "eq"})

    def test_refuses_what_isnt_a_profile_file(self):
        good = profiles.export_data([user_profile()])
        bad = [
            {"kind": "something else", "version": 1, "profiles": good["profiles"]},
            dict(good, version=2),
            dict(good, profiles=[]),
            [good],
        ]
        for data in bad:
            with self.assertRaises(ValueError):
                profiles.parse_file(data)

    def test_refuses_bad_values(self):
        for change in ({"name": ""}, {"name": "x" * 65}, {"fx": {}},
                       {"fx": {"Surround": [True, 101]}}, {"fx": {"Surround": ["on", 50]}},
                       {"fx": {"Surround": [True, True]}}, {"sv_mode": "Max"},
                       {"eq": [0] * 3}, {"eq": [13] + [0] * 10}, {"eq": ["0"] * 11}):
            p = dict(user_profile(), **change)
            with self.assertRaises(ValueError, msg=change):
                profiles.parse_file(profiles.export_data([p]))

    def test_unknown_effects_are_dropped(self):
        p = user_profile()
        p["fx"]["Rumble"] = [True, 50]
        got = profiles.parse_file(profiles.export_data([p]))[0]
        self.assertNotIn("Rumble", got["fx"])

    def test_import_never_takes_a_used_name(self):
        s = settings()
        names = profiles.import_profiles(s, [user_profile("Gaming"), user_profile("Mine"),
                                             user_profile("Mine")])
        self.assertEqual(names, ["Gaming (2)", "Mine", "Mine (2)"])
        self.assertTrue(all(not p["builtin"] for p in s["profiles"]))
        self.assertEqual(profiles.find(s, "Mine")["sv_mode"], "Loud")


class LockTest(unittest.TestCase):
    def test_locked_changes_nothing(self):
        s = settings()
        profiles.remember_output(s, "Speakers")
        self.assertEqual(s["output_profiles"], {})
        s["output_profiles"] = {"Headphones": "Night"}
        self.assertIsNone(profiles.profile_for_output(s, "Headphones"))

    def test_unlocked_each_output_keeps_its_own(self):
        s = settings(profile_lock=False, active_profile="Gaming")
        profiles.remember_output(s, "Speakers")
        s["active_profile"] = "Night"
        profiles.remember_output(s, "Headphones")
        self.assertEqual(s["output_profiles"], {"Speakers": "Gaming", "Headphones": "Night"})
        self.assertEqual(profiles.profile_for_output(s, "Speakers"), "Gaming")
        self.assertIsNone(profiles.profile_for_output(s, "Headphones"))     # already active
        s["output_profiles"]["Speakers"] = "Deleted since"
        self.assertIsNone(profiles.profile_for_output(s, "Speakers"))


class GenreProfilesTest(unittest.TestCase):
    def test_listed_after_the_first_five(self):
        names = [p["name"] for p in profiles.BUILTIN]
        self.assertEqual(names[:5], ["Default", "Gaming", "Movie", "Music", "Night"])
        self.assertEqual(names[5:], ["Concert", "Stadium", "FPS", "Racing", "RPG",
                                     "Real Time Strategy", "Adventure and Action"])

    def test_concert(self):
        p = next(p for p in profiles.BUILTIN if p["name"] == "Concert")
        self.assertEqual(p["fx"], {"Surround": [True, 67], "Crystalizer": [True, 50], "Bass": [True, 40],
                                   "Smart Volume": [True, 60], "Dialog Plus": [False, 50]})
        self.assertFalse(p["eq_on"])

    def test_each_has_its_own_art(self):
        from sbcommand.widgets import ART
        for p in profiles.BUILTIN:
            self.assertIn(p["art"], ART, p["name"])


class PageTest(S.AppTestCase):
    def sbx(self):
        return self.page(pages.SbxPage)

    def test_export_then_import(self):
        pg = self.sbx()
        pg.pick("Concert")
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "c.json")
            with mock.patch.object(pages.QFileDialog, "getSaveFileName", return_value=(path, "")):
                pg.export()
            with mock.patch.object(pages.QFileDialog, "getOpenFileName", return_value=(path, "")), \
                    mock.patch.object(pages.QMessageBox, "information") as told:
                pg.import_()
        self.assertIn("Concert (2)", told.call_args[0][2])
        mine = profiles.find(self.ctx.settings, "Concert (2)")
        self.assertFalse(mine["builtin"])
        self.assertEqual(mine["fx"], profiles.find(self.ctx.settings, "Concert")["fx"])
        self.assertEqual(self.ctx.settings["active_profile"], "Concert")     # not applied

    def test_import_says_why_it_refused(self):
        pg = self.sbx()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "x.json")
            with open(path, "w") as f:
                f.write("{not json")
            with mock.patch.object(pages.QFileDialog, "getOpenFileName", return_value=(path, "")), \
                    mock.patch.object(pages.QMessageBox, "warning") as warned:
                pg.import_()
        self.assertIn("Couldn't import it", warned.call_args[0][2])
        self.assertEqual(self.ctx.settings["profiles"], [])

    def test_lock_on_by_default(self):
        pg = self.sbx()
        self.assertTrue(pg.act_lock.isChecked())
        self.mixer.external(C.OUTPUT, 1)
        S.process(20)
        pg.pick("Night")
        self.mixer.external(C.OUTPUT, 0)
        S.process(20)
        self.assertEqual(self.ctx.settings["active_profile"], "Night")
        self.assertEqual(self.ctx.settings["output_profiles"], {})

    def test_unlocked_switching_outputs_loads_their_profiles(self):
        pg = self.sbx()
        items = self.ctx.card.items(C.OUTPUT)
        spk, hp = items.index("Speakers"), items.index("Headphones")
        self.mixer.external(C.OUTPUT, spk)
        S.process(20)
        pg.act_lock.setChecked(False)
        pg.pick("FPS")
        self.mixer.external(C.OUTPUT, hp)
        S.process(20)
        self.assertEqual(self.ctx.settings["active_profile"], "FPS")    # nothing kept for it yet
        pg.pick("Night")
        self.mixer.external(C.OUTPUT, spk)
        S.process(20)
        self.assertEqual(self.ctx.settings["active_profile"], "FPS")
        self.assertEqual(self.card(C.fx_level("Surround")), 12)          # FPS's, written
        self.mixer.external(C.OUTPUT, hp)
        S.process(20)
        self.assertEqual(self.ctx.settings["active_profile"], "Night")


class BookshelfTest(SpeakerSetupCase):
    def test_bookshelf_stays_picked_at_80_hz(self):
        self.add_controls()
        st = self.setup_tab()
        st.redirect.setChecked(True)
        names = [st.spk_type.itemText(k) for k in range(st.spk_type.count())]
        self.assertEqual(names, ["Tower (80 Hz)", "Desktop (120 Hz)", "Bookshelf (80 Hz)", "Custom"])
        st._pick_type(names.index("Bookshelf (80 Hz)"))
        self.assertEqual(self.card(C.BASS_XOVER), 80)
        st.refresh()
        self.assertEqual(st.spk_type.currentText(), "Bookshelf (80 Hz)")
        st._pick_type(names.index("Tower (80 Hz)"))
        st.refresh()
        self.assertEqual(st.spk_type.currentText(), "Tower (80 Hz)")

if __name__ == "__main__":
    unittest.main()
