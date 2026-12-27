# SPDX-License-Identifier: GPL-2.0-only
"""The AE-5's recording inputs on driver 0.15.1: Multipurpose Input Select
(Microphone / Line-In / Front Microphone), Line-In Capture Volume and the
front-panel header's read-only "Front Panel Headphone Plugged".

The card is the SBKit session's snapshot of an AE-5 Plus on the 0.15.1-rc2
build (fixtures/ae5_controls_0151.json: 79 controls, the 76 of 0.15.0 plus
those three). Driver 0.15.0 (the kit's ae5 fixture) has none of them: the
app hides what isn't there. The driver refuses an input change while a
recording is open (EBUSY): the app says so and shows the card's input.
"""
import errno
import unittest

import support as S
from sbcommand import card as C, pages
from test_ae5 import AE5Case


NEW_PHONES = "Card Headphone Plugged"       # the AE-5's card jack from driver 0.15.1


class Ae5Case(AE5Case):
    version = "0.15.1-rc2"

    def setup_card(self):
        super().setup_card()
        S.use_controls("ae5_controls_0151.json")

    def recording(self):
        pg = self.page(pages.RecordingPage)
        pg.refresh()
        return pg

    def mixer_page(self):
        pg = self.page(pages.MixerPage)
        pg.refresh()
        return pg

    def pick(self, item):
        items = self.ctx.card.items(C.INPUT_SELECT)
        self.mixer.external(C.INPUT_SELECT, items.index(item))
        S.process(20)

    def busy(self):
        def refuse(name, value):
            raise OSError(errno.EBUSY, "busy")
        self.mixer.set = refuse


class FixtureTest(Ae5Case):
    def test_the_snapshot(self):
        card = self.ctx.card
        self.assertEqual(card.items(C.INPUT_SELECT), ["Microphone", "Line-In", "Front Microphone"])
        self.assertTrue(card.has(C.LINE_IN))
        self.assertTrue(card.has(C.FP_PHONES))
        self.assertFalse(card.writable(C.FP_PHONES))


class RecordingSelectTest(Ae5Case):
    def test_three_inputs(self):
        pg = self.recording()
        self.assertFalse(pg.jack_row.isHidden())
        self.assertEqual([pg.jack_sel.itemText(k) for k in range(pg.jack_sel.count())],
                         ["Microphone", "Line-In", "Front Microphone"])
        self.assertEqual(pg.jack_lbl.text(), "Input")          # not "The jack takes"
        self.assertEqual(pg.jack_sel.currentIndex(), 0)

    def test_switches(self):
        pg = self.recording()
        pg._pick_jack(2)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 2)
        self.assertTrue(pg.jack_note.isHidden())               # card-tested: no "Experimental"
        self.assertIn("front-panel mic", pg.mic_jack.text())
        pg._pick_jack(1)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 1)
        self.assertTrue(pg.jack_note.isHidden())

    def test_busy_while_recording(self):
        pg = self.recording()
        self.busy()
        pg.jack_sel.setCurrentIndex(1)                         # as a user's pick shows it
        pg._pick_jack(1)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 0)
        self.assertFalse(pg.jack_note.isHidden())
        self.assertEqual(pg.jack_note.text(), pages.INPUT_BUSY)
        self.assertEqual(pg.jack_sel.currentIndex(), 0)        # back to the card's input

    def test_follows_the_card(self):
        pg = self.recording()
        self.pick("Front Microphone")
        pg.refresh()
        self.assertEqual(pg.jack_sel.currentIndex(), 2)

    def test_tip_names_the_front_mic(self):
        self.assertIs(pages.jack_tip(self.ctx.card.items(C.INPUT_SELECT)), pages.JACK_TIP_FRONT)
        self.assertIs(pages.jack_tip(["Microphone", "Line-In"]), pages.JACK_TIP)


class JoesLayoutTest(Ae5Case):
    """The answers to the six Line-In questions (2026-12-26)."""

    def test_select_at_the_top(self):
        pg = self.recording()
        self.assertEqual(pg.lay.indexOf(pg.jack_row), 1)         # under the recording device
        self.assertEqual(pg.lay.indexOf(pg.jack_note), 2)
        self.assertEqual(pg.lay.indexOf(pg.line_row), 3)
        pg.refresh()                                             # moved once
        self.assertEqual(pg.lay.indexOf(pg.jack_row), 1)

    def test_tooltip_names_creatives_control(self):
        self.assertEqual(self.recording().jack_sel.toolTip(), "Multipurpose Input Select")
        self.assertEqual(self.mixer_page().input_sel.toolTip(), "Multipurpose Input Select")

    def test_mic_level_dimmed_in_line_in(self):
        pg, mx = self.recording(), self.mixer_page()
        self.assertTrue(pg.mic.isEnabled() and mx.mic.isEnabled())
        self.pick("Line-In")
        pg.refresh()
        mx.refresh()
        self.assertFalse(pg.mic.isEnabled())
        self.assertFalse(mx.mic.isEnabled())
        self.pick("Microphone")
        pg.refresh()
        self.assertTrue(pg.mic.isEnabled())

    def test_greyed_gain_keeps_the_stored_step(self):
        pg = self.recording()
        self.mixer.external(C.MIC_GAIN, 2)
        self.pick("Line-In")
        pg.refresh()
        self.assertFalse(pg.xlr.isEnabled())
        self.assertTrue(pg.xlr.buttons["2"].isChecked())
        self.assertEqual(pg.gain_note.text(), "Held at 0 dB in Line-In")


class LineInTest(Ae5Case):
    def test_level_row(self):
        pg = self.recording()
        self.assertFalse(pg.line_row.isHidden())
        self.assertEqual(pg.line_in.value(), 90)
        self.assertEqual(pg.line_val.text(), "+0 dB")
        self.assertIs(pages.line_in_tip(), pages.LINE_IN_TIP_PLAIN)

    def test_own_level_not_the_mic(self):
        pg = self.recording()
        mic = self.mixer.values[C.MIC]
        pg.line_in.setValue(0)
        S.process(150)
        self.assertEqual(self.mixer.values[C.LINE_IN], 0)
        self.assertEqual(self.mixer.values[C.MIC], mic)
        self.assertEqual(pg.line_val.text(), "muted")

    def test_mic_gain_held_in_line_in(self):
        pg = self.recording()
        self.assertTrue(pg.xlr.isEnabled())
        self.assertTrue(pg.gain_note.isHidden())
        self.pick("Line-In")
        pg.refresh()
        self.assertTrue(C.line_in_plain(self.ctx.card))
        self.assertFalse(pg.xlr.isEnabled())
        self.assertFalse(pg.gain_note.isHidden())
        self.pick("Front Microphone")                          # Mic Gain works there
        pg.refresh()
        self.assertTrue(pg.xlr.isEnabled())
        self.assertTrue(pg.gain_note.isHidden())

    def test_voice_clarity_note(self):
        pg = self.recording()
        self.pick("Line-In")
        pg.refresh()
        self.assertEqual(pg.vc.note.text(), pages.LINE_IN_VC_NOTE)
        self.pick("Microphone")
        pg.refresh()
        self.assertNotEqual(pg.vc.note.text(), pages.LINE_IN_VC_NOTE)

    def test_listen_through_pipewire_in_line_in(self):
        self.mixer.external(C.DIRECT, False)       # the card's monitor needs DSP mode
        S.process(20)
        pg = self.recording()
        self.assertTrue(pg._card_monitor())
        self.pick("Line-In")
        pg.refresh()
        self.assertFalse(pg._card_monitor())
        self.assertIn("Line-In through PipeWire", pg.listen_lbl.text())

    def test_card_monitor_left_on_says_so(self):
        self.mixer.external(C.DIRECT, False)
        self.mixer.external(C.MIC_MONITOR, True)
        S.process(20)
        self.pick("Line-In")
        pg = self.recording()
        self.assertTrue(pg._card_monitor())        # still on: the switch turns it off
        self.assertIn("doesn't play Line-In", pg.listen_lbl.text())
        pg._listen(False)
        self.assertFalse(self.mixer.values[C.MIC_MONITOR])
        self.assertFalse(pg._card_monitor())


class MixerPageTest(Ae5Case):
    def test_input_and_line_in(self):
        pg = self.mixer_page()
        self.assertFalse(pg.input_row.isHidden())
        self.assertEqual([pg.input_sel.itemText(k) for k in range(pg.input_sel.count())],
                         ["Microphone", "Line-In", "Front Microphone"])
        self.assertFalse(pg.line_row.isHidden())
        self.assertEqual(pg.line_in.value(), 90)
        pg._pick_input(1)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 1)
        self.assertTrue(pg.input_note.isHidden())
        self.assertFalse(pg.xlr.isEnabled())
        self.assertFalse(pg.gain_note.isHidden())
        pg.line_in.setValue(70)
        S.process(150)
        self.assertEqual(self.mixer.values[C.LINE_IN], 70)

    def test_busy_while_recording(self):
        pg = self.mixer_page()
        self.busy()
        pg._pick_input(2)
        self.assertEqual(self.mixer.values[C.INPUT_SELECT], 0)
        self.assertEqual(pg.input_note.text(), pages.INPUT_BUSY)
        self.assertFalse(pg.input_note.isHidden())
        self.assertEqual(pg.input_sel.currentIndex(), 0)

    def test_same_page_as_recording(self):
        rec = self.recording()
        mix = self.mixer_page()
        mix._pick_input(2)
        rec.refresh()
        self.assertEqual(rec.jack_sel.currentIndex(), 2)


class FrontPanelTest(Ae5Case):
    def test_shown_with_the_card_jack(self):
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertIn("Headphone jack: plugged in", pg.hp_sub.text())
        self.assertIn("Front panel: nothing plugged in", pg.hp_sub.text())
        self.mixer.external(C.FP_PHONES, True)
        S.process(20)
        pg.refresh()
        self.assertIn("Front panel: plugged in", pg.hp_sub.text())

    def test_front_plug_hint_on_speakers(self):
        self.mixer.external(NEW_PHONES, False)
        self.mixer.external(C.FP_PHONES, True)
        self.mixer.external(C.OUTPUT, 0)
        S.process(20)
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertIn("front panel", pg.hp_hint.text.text())


class CardPhonesNameTest(Ae5Case):
    """Driver 0.15.1 renames the AE-5's card jack to "Card Headphone Plugged"
    (0.15.0 and the AE-7: "Card Headphone Headset-out Plugged"): both work."""

    def test_new_name(self):
        card = self.ctx.card
        self.assertFalse(self.mixer.has(C.CARD_PHONES))
        self.assertTrue(card.has(C.CARD_PHONES))
        self.mixer.external(NEW_PHONES, False)
        S.process(20)
        pg = self.page(pages.PlaybackPage)
        pg.refresh()
        self.assertIn("Headphone jack: nothing plugged in", pg.hp_sub.text())
        self.mixer.external(NEW_PHONES, True)
        S.process(20)
        pg.refresh()
        self.assertIn("Headphone jack: plugged in", pg.hp_sub.text())


class Driver0150Test(AE5Case):
    """Driver 0.15.0 (the kit's ae5 fixture): no select, Line-In level or
    front-panel plug: nothing of them shows, nothing breaks."""
    version = "0.15.0"
    driver = "0.15.0"

    def test_hidden(self):
        card = self.ctx.card
        self.assertFalse(card.has(C.INPUT_SELECT))
        self.assertFalse(C.line_in_plain(card))
        rec = self.page(pages.RecordingPage)
        rec.refresh()
        self.assertTrue(rec.jack_row.isHidden())
        self.assertTrue(rec.line_row.isHidden())
        self.assertTrue(rec.xlr.isEnabled())
        self.assertTrue(rec.gain_note.isHidden())
        mix = self.page(pages.MixerPage)
        mix.refresh()
        self.assertTrue(mix.input_row.isHidden())
        self.assertTrue(mix.line_row.isHidden())
        play = self.page(pages.PlaybackPage)
        play.refresh()
        self.assertNotIn("Front panel", play.hp_sub.text())
        self.assertTrue(self.mixer.has(C.CARD_PHONES))           # the old name, on 0.15.0
        self.assertIn("Headphone jack:", play.hp_sub.text())

    def test_two_items_only(self):
        """A driver offering fewer items (no Front Microphone): only those show."""
        self.mixer.add_enum(C.INPUT_SELECT, ["Microphone", "Line-In"], 0)
        self.ctx.card.changed.emit(C.INPUT_SELECT)
        S.process()
        rec = self.page(pages.RecordingPage)
        rec.refresh()
        self.assertEqual(rec.jack_sel.count(), 2)
        self.assertEqual(rec.jack_lbl.text(), "The jack takes")


if __name__ == "__main__":
    unittest.main()
