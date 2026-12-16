# SPDX-License-Identifier: GPL-2.0-only
"""Parametric EQ for custom headphone profiles: the bands' math (RBJ
cookbook biquads), ParametricEQ.txt in and out, the CSV handed to
ae9-hp-profile, and the "Parametric EQ" tab of "Make custom profile…"
(the commands it would run; nothing runs here)."""

import os
import unittest
from unittest import mock

import support as S
from sbcommand import pages, peq

AUTOEQ = """Preamp: -6.4 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.0 dB Q 0.70
Filter 2: ON PK Fc 2300 Hz Gain -3.5 dB Q 1.20
Filter 3: ON HSC Fc 10000 Hz Gain -2.0 dB Q 0.70
Filter 4: ON PK Fc 5470 Hz Gain 1.2 dB Q 3.86
"""


class MathTest(unittest.TestCase):
    def test_peak(self):
        b = peq.Band("PK", 1000, 6, 1.0)
        self.assertAlmostEqual(b.db_at(1000), 6.0, places=2)
        self.assertLess(abs(b.db_at(50)), 0.1)
        self.assertLess(abs(b.db_at(20000)), 0.1)

    def test_shelves_half_gain_at_corner(self):
        ls, hs = peq.Band("LSC", 100, 6, 0.707), peq.Band("HSC", 8000, -4, 0.707)
        self.assertAlmostEqual(ls.db_at(100), 3.0, places=1)
        self.assertAlmostEqual(ls.db_at(20), 6.0, places=0)
        self.assertLess(abs(ls.db_at(5000)), 0.05)
        self.assertAlmostEqual(hs.db_at(8000), -2.0, places=1)
        self.assertAlmostEqual(hs.db_at(20000), -4.0, places=0)

    def test_off_and_sum(self):
        a, b = peq.Band("PK", 1000, 6, 1.0), peq.Band("PK", 1000, -6, 1.0, on=False)
        self.assertEqual(b.db_at(1000), 0.0)
        self.assertAlmostEqual(peq.curve([a, a], [1000])[0], 12.0, places=2)

    def test_limits(self):
        b = peq.Band("XX", 5, 99, 0)
        self.assertEqual((b.kind, b.freq, b.gain, b.q), ("PK", 20.0, 20.0, 0.1))

    def test_peak_gain(self):
        self.assertEqual(peq.peak_gain([peq.Band("PK", 1000, -6, 1)]), 0.0)
        self.assertAlmostEqual(peq.peak_gain([peq.Band("PK", 1000, 4, 1)]), 4.0, places=1)


class FileTest(unittest.TestCase):
    def test_autoeq_file(self):
        bands, notes = peq.parse_apo(AUTOEQ)
        self.assertEqual(notes, [])
        self.assertEqual([b.kind for b in bands], ["LSC", "PK", "HSC", "PK"])
        self.assertEqual((bands[3].freq, bands[3].gain, bands[3].q), (5470, 1.2, 3.86))

    def test_junk_file_gives_a_few_notes(self):
        text = "Filter 1: ON LP Fc 18000 Hz\n" * 5000
        bands, notes = peq.parse_apo(text)
        self.assertEqual(bands, [])
        self.assertEqual(len(notes), peq.MAX_NOTES + 1)
        self.assertIn(f"and {5000 - peq.MAX_NOTES} more", notes[-1])

    def test_skips_and_limits_with_notes(self):
        text = ("Filter 1: ON LP Fc 18000 Hz\n"
                "Filter 2: OFF PK Fc 500 Hz Gain 2 dB Q 2\n"
                "Filter 3: ON PK Fc 1000 Hz Gain 30 dB Q 1\n"
                "Filter: ON LS 12dB Fc 80 Hz Gain 3 dB\n"
                "Filter 5: ON PK Fc 2000 Hz Q 1\n"
                "# a comment\nnonsense\n")
        bands, notes = peq.parse_apo(text)
        self.assertEqual([(b.kind, b.on) for b in bands], [("PK", False), ("PK", True), ("LSC", True)])
        self.assertEqual(bands[1].gain, 20.0)
        self.assertEqual(bands[2].q, peq.DEFAULT_Q)
        self.assertEqual(len(notes), 3)
        self.assertIn("LP", notes[0])

    def test_decimal_comma(self):
        bands, _ = peq.parse_apo("Filter 1: ON PK Fc 1000 Hz Gain -2,5 dB Q 1,41\n")
        self.assertEqual((bands[0].gain, bands[0].q), (-2.5, 1.41))

    def test_at_most_max_bands(self):
        text = "".join(f"Filter {i}: ON PK Fc {100 + i} Hz Gain 1 dB Q 1\n" for i in range(30))
        bands, notes = peq.parse_apo(text)
        self.assertEqual(len(bands), peq.MAX_BANDS)
        self.assertTrue(notes)

    def test_round_trip(self):
        bands, _ = peq.parse_apo(AUTOEQ)
        out = peq.to_apo(bands)
        self.assertTrue(out.startswith("Preamp: -"))
        again, notes = peq.parse_apo(out)
        self.assertEqual(notes, [])
        self.assertEqual(again, bands)

    def test_csv_for_the_tool(self):
        bands, _ = peq.parse_apo(AUTOEQ)
        lines = peq.to_csv(bands).splitlines()
        self.assertEqual(lines[0], "frequency,gain")
        rows = [tuple(map(float, ln.split(","))) for ln in lines[1:]]
        self.assertGreaterEqual(len(rows), 10)
        self.assertEqual(rows, sorted(rows))
        self.assertLessEqual(rows[0][0], 20)
        self.assertGreaterEqual(rows[-1][0], 20000)


class DialogTest(S.AppTestCase):
    def dialog(self):
        d = pages.HpProfileDialog(None, self.ctx.settings)
        d.tool = "/usr/bin/ae9-hp-profile"
        self._dialogs = getattr(self, "_dialogs", []) + [d]
        return d

    def tearDown(self):
        for d in getattr(self, "_dialogs", []):
            d._cleanup()
            d.deleteLater()
        super().tearDown()

    def started(self):
        return [(prog, args) for prog, args in S.PW.processes]

    def test_measurement_tab_unchanged(self):
        d = self.dialog()
        d.model.setText("Beyerdynamic DT 990 Pro")
        self.assertEqual(d.key.text(), "DT990Pro")
        with mock.patch.object(pages.shutil, "which", return_value="/usr/bin/pkexec"):
            d.go.click()
        (prog, args), = self.started()
        self.assertEqual((prog, args[0], args[1]), ("/usr/bin/ae9-hp-profile", "fetch", "Beyerdynamic DT 990 Pro"))

    def test_peq_needs_a_band(self):
        d = self.dialog()
        d.show_tab(d.PEQ)
        d.peq_name.setText("My EQ")
        with mock.patch.object(pages.shutil, "which", return_value="/usr/bin/pkexec"):
            d.go.click()
        self.assertEqual(self.started(), [])
        self.assertIn("Add a band", d.log.toPlainText())

    def test_peq_makes_and_installs(self):
        d = self.dialog()
        d.show_tab(d.PEQ)
        d.peq_name.setText("My HD 559 EQ")
        self.assertEqual(d.peq_key.text(), "MyHD559EQ")
        self.assertTrue(d.peq.load_text(AUTOEQ))
        with mock.patch.object(pages.shutil, "which", return_value="/usr/bin/pkexec"):
            d.go.click()
        (prog, args), = self.started()
        self.assertEqual(args[0], "make")                  # no fetch: the curve is ours
        csv_path, bin_path = args[1], args[2]
        with open(csv_path) as f:
            self.assertEqual(f.read(), peq.to_csv(peq.parse_apo(AUTOEQ)[0]))
        self.assertFalse(d.peq.isEnabled())
        d._done(0, None)
        prog, args = self.started()[-1]
        self.assertEqual((prog, args), ("pkexec", ["/usr/bin/ae9-hp-profile", "install", bin_path,
                                                   "MyHD559EQ", "My HD 559 EQ"]))
        d._done(0, None)
        self.assertEqual(d.installed, "My HD 559 EQ")
        self.assertFalse(os.path.exists(csv_path))         # cleaned up

    def test_failed_step_gives_fields_back(self):
        d = self.dialog()
        d.show_tab(d.PEQ)
        d.peq_name.setText("Mine")
        d.peq.load_text(AUTOEQ)
        with mock.patch.object(pages.shutil, "which", return_value="/usr/bin/pkexec"):
            d.go.click()
        d._done(1, None)
        self.assertTrue(d.peq.isEnabled())
        self.assertTrue(d.go.isEnabled())

    def test_bad_name_refused(self):
        d = self.dialog()
        d.show_tab(d.PEQ)
        d.peq.load_text(AUTOEQ)
        d.peq_name.setText('Bad "name"')
        with mock.patch.object(pages.shutil, "which", return_value="/usr/bin/pkexec"):
            d.go.click()
        self.assertEqual(self.started(), [])

    def test_bands_kept_between_uses(self):
        d = self.dialog()
        d.peq.load_text(AUTOEQ)
        again = self.dialog()
        self.assertEqual(again.peq.bands(), peq.parse_apo(AUTOEQ)[0])


class EditorTest(S.AppTestCase):
    def editor(self):
        from sbcommand.peq_ui import PeqEditor
        e = PeqEditor()
        self._e = e
        return e

    def tearDown(self):
        self._e.deleteLater()
        super().tearDown()

    def test_add_edit_remove(self):
        e = self.editor()
        self.assertFalse(e.export_btn.isEnabled())
        e.add_band()
        e.add_band()
        self.assertEqual([b.freq for b in e.bands()], [1000, 2000])
        e.table.cellWidget(0, 3).setValue(4.5)              # gain
        self.assertEqual(e.bands()[0].gain, 4.5)
        self.assertIn("+4.5 dB", e.level.text())
        e.table.cellWidget(1, 1).setCurrentIndex(2)
        e.table.cellWidget(1, 1).activated.emit(2)
        self.assertEqual(e.bands()[1].kind, "HSC")
        e.remove_band(0)
        self.assertEqual(len(e.bands()), 1)
        self.assertEqual(e.table.rowCount(), 1)

    def test_import_notes(self):
        e = self.editor()
        self.assertFalse(e.load_text("Preamp: -3 dB\n"))
        self.assertFalse(e.notes.isHidden())
        self.assertTrue(e.load_text("Filter 1: ON LP Fc 100 Hz\nFilter 2: ON PK Fc 100 Hz Gain -2 dB Q 1\n"))
        self.assertEqual(len(e.bands()), 1)
        self.assertIn("LP", e.notes.text())
        self.assertIn("Cuts only", e.level.text())

    def test_max_bands(self):
        e = self.editor()
        for _ in range(peq.MAX_BANDS + 3):
            e.add_band()
        self.assertEqual(len(e.bands()), peq.MAX_BANDS)
        self.assertFalse(e.add_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
