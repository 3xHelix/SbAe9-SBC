"""A card on the kernel's ca0132 driver (route B, phase 0): the app keeps its
own control names, and the card's lookups turn them into ca0132's
(C.CA0132_NAMES). Events come back under our names. Against the kit's fake
ca0132 card (sbae9kit.testing.ca0132, built from ca0132.c).

Values aren't translated yet: these tests check names, items and events."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing.ca0132 import FakeCa0132Mixer, controls
from sbcommand import alsa, card as C, config


class Ca0132Case(S.AppTestCase):
    model = "sbz"
    fixture = kt.SBZ_CARD

    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD, self.fixture)
        st = config.Settings()
        st["ca0132_cards"] = True
        st.save()
        patcher = mock.patch.object(alsa, "Mixer",
                                    lambda idx=0: FakeCa0132Mixer(self.model, idx, led_strip=False))
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def card(self):
        return self.ctx.card


class NamesTest(Ca0132Case):
    def test_the_card_is_open_on_ca0132(self):
        self.assertTrue(self.card.present)
        self.assertEqual(C.driver_family(), C.DRIVER_CA0132)
        self.assertEqual(C.card_short(), "SB Z")

    def test_every_mapped_name_is_a_ca0132_control(self):
        # each ca0132 name in the map is a control some ca0132 card has
        every = {c["name"] for m in ("sbz", "zxr", "r3d", "r3di", "ae5", "ae7")
                 for c in controls(m, led_strip=False)}
        for ours, theirs in C.CA0132_NAMES.items():
            if theirs:
                with self.subTest(ours):
                    self.assertIn(theirs, every)

    def test_sbx_and_effects(self):
        self.assertTrue(self.card.has(C.SBX))
        self.assertTrue(self.card.get(C.SBX))            # OutFX starts on
        for e in C.EFFECTS:
            with self.subTest(e):
                self.assertTrue(self.card.has(C.fx_switch(e)))
                self.assertTrue(self.card.has(C.fx_level(e)))
        self.assertFalse(self.card.get(C.fx_switch("Surround")))   # the driver's start
        self.assertEqual(self.card.get(C.fx_level("Bass")), 50)    # X-Bass

    def test_writes_go_to_ca0132_names(self):
        self.card.set(C.fx_switch("Bass"), False)
        self.card.set(C.EQ_ON, False)
        self.assertFalse(self.mixer.get("FX: X-Bass Playback Switch"))
        self.assertFalse(self.mixer.get("FX: Equalizer Playback Switch"))

    def test_eq(self):
        self.assertTrue(self.card.has(C.EQ_ON))
        self.assertIn("Vocal", self.card.items(C.EQ_PRESET))
        for i, band in enumerate(C.EQ_BANDS):
            with self.subTest(band):
                self.assertTrue(self.card.has(C.eq_band(band)))
        self.assertFalse(self.card.has(C.EQ_PREGAIN))      # ca0132 has none

    def test_output_items_in_our_words(self):
        self.assertEqual(self.card.items(C.OUTPUT), ["Speakers", "Headphones"])
        self.assertTrue(self.card.set(C.OUTPUT, "Headphones"))
        self.assertEqual(self.mixer.get("Output Select"), 1)
        self.assertEqual(self.card.get_item(C.OUTPUT), "Headphones")

    def test_input_items_in_our_words(self):
        self.assertIn("Line-In", self.card.items(C.INPUT_SELECT))
        self.assertTrue(self.card.set(C.INPUT_SELECT, "Line-In"))
        self.assertEqual(self.mixer.get("Input Source"), 1)

    def test_voice_and_routing(self):
        for name in (C.VC, C.VC_NR, C.VC_SVM, C.VC_MORPH, C.SV_MODE, C.SPEAKER_CFG,
                     C.BASS_REDIRECT, C.BASS_XOVER):
            with self.subTest(name):
                self.assertTrue(self.card.has(name))
        self.assertFalse(self.card.has(C.VC_AEC))        # the Recon3Di's only

    def test_ours_only_are_missing(self):
        for name in (C.DIRECT, C.HP_PROFILE, C.HU_AUTO, C.MIC_GAIN, C.CARD_ANSWERING,
                     C.speaker_level("Front L")):
            with self.subTest(name):
                self.assertFalse(self.card.has(name))

    def test_optical_status_isnt_ours(self):
        # ca0132's "IEC958 Playback Default" is the S/PDIF PCM's, not PCM 4's
        self.assertTrue(self.mixer.has(C.OPTICAL_IEC958))
        self.assertFalse(self.card.has(C.OPTICAL_IEC958))
        self.assertIsNone(self.card.passthrough())
        self.assertTrue(self.card.clear_passthrough())
        self.assertEqual(self.mixer.writes, [])

    def test_events_come_under_our_names(self):
        seen = []
        self.card.changed.connect(seen.append)
        self.mixer.external("FX: Crystalizer Playback Switch", False)
        self.mixer.external("Enable OutFX Playback Switch", False)
        S.process()
        self.assertIn(C.fx_switch("Crystalizer"), seen)
        self.assertIn(C.SBX, seen)

    def test_direct_mode_reads_dsp_only(self):
        self.assertFalse(self.card.is_direct())
        self.assertTrue(C.no_direct(self.card))


class Recon3DiTest(Ca0132Case):
    model = "r3di"
    fixture = kt.R3DI_CARD

    def test_echo_cancellation(self):
        self.assertTrue(self.card.has(C.VC_AEC))


class AE5Test(Ca0132Case):
    model = "ae5"
    fixture = kt.AE5_CA0132

    def test_gain_and_filter(self):
        self.assertTrue(self.card.has(C.HP_GAIN))
        self.assertTrue(self.card.has(C.DAC_FILTER))
        self.assertIn("Minimum Phase", self.card.items(C.DAC_FILTER))


class AE9NamesUnchangedTest(S.AppTestCase):
    """The map is for ca0132 cards only: the AE-9's names stay as they are."""

    def test_ae9_names(self):
        card = self.ctx.card
        self.assertEqual(card._name(C.SBX), C.SBX)
        self.assertEqual(card._name(C.OPTICAL_IEC958), C.OPTICAL_IEC958)
        self.assertEqual(card.items(C.OUTPUT), ["Speakers", "Headphones"])
        self.assertTrue(card.has(C.SBX))


if __name__ == "__main__":
    unittest.main()
