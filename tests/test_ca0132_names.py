"""A card on the kernel's ca0132 driver (route B, phase 0): the app keeps its
own control names, and the card's lookups turn them into ca0132's
(C.CA0132_NAMES). Events come back under our names. Against the kit's fake
ca0132 card (sbae9kit.testing.ca0132, built from ca0132.c).

Values on another scale there (the EQ bands, the bass crossover, the mic
level) are turned into ours and back (C.CA0132_VALUES)."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing.ca0132 import FakeCa0132Mixer, controls
from sbcommand import alsa, card as C, config, pipewire
from sbae9kit.testing import ca0132 as kc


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
        for name in (C.DIRECT, C.HP_PROFILE, C.HU_AUTO, C.CARD_ANSWERING,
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



class ValuesTest(Ca0132Case):
    def test_eq_band_zero_is_ours(self):
        band = C.eq_band(C.EQ_BANDS[0])
        self.assertEqual(self.mixer.get("EQ Band0 Playback Volume"), 24)   # 0 dB there
        self.assertEqual(self.card.get(band), 12)                          # 0 dB here
        self.assertEqual(self.card.eq_db()[1:], [0] * 10)

    def test_eq_db_both_ways(self):
        self.card.set_eq_db([0, -12, -6, 0, 3, 12, 0, 0, 0, 0, 1])
        self.assertEqual(self.mixer.get("EQ Band0 Playback Volume"), 12)    # -12 dB
        self.assertEqual(self.mixer.get("EQ Band1 Playback Volume"), 18)    # -6 dB
        self.assertEqual(self.mixer.get("EQ Band4 Playback Volume"), 36)    # +12 dB
        self.assertEqual(self.card.eq_db(), [0, -12, -6, 0, 3, 12, 0, 0, 0, 0, 1])

    def test_eq_beyond_our_range_reads_as_our_ends(self):
        self.mixer.external("EQ Band0 Playback Volume", 48)    # +24 dB from elsewhere
        self.mixer.external("EQ Band1 Playback Volume", 0)     # -24 dB
        self.assertEqual(self.card.eq_db()[1:3], [12, -12])

    def test_no_pregain_reads_zero(self):
        self.assertEqual(self.card.eq_db()[0], 0)

    def test_bass_crossover_in_hz(self):
        self.assertEqual(self.card.get(C.BASS_XOVER), 90)     # the driver's 8: lookup[8]
        self.card.set(C.BASS_XOVER, 120)
        self.assertEqual(self.mixer.get("Bass Redirection Crossover"), 11)
        self.assertEqual(self.card.get(C.BASS_XOVER), 120)
        self.card.set(C.BASS_XOVER, 5000)
        self.assertEqual(self.mixer.get("Bass Redirection Crossover"), 100)

    def test_mic_level_scaled_to_the_controls_top(self):
        self.assertEqual(self.card.get(C.MIC), 99)            # 99 of 99 (the real amps' top)
        self.card.set(C.MIC, 66)
        self.assertEqual(self.mixer.get_all("Capture Volume"), [66, 66])   # both channels
        self.assertEqual(self.card.get(C.MIC), 66)
        self.assertEqual(self.card.write(C.MIC, 0), 0)
        self.assertEqual(self.mixer.get("Capture Volume"), 0)

    def test_mic_boost_steps(self):
        self.assertTrue(self.card.has(C.MIC_GAIN))
        self.card.set(C.MIC_GAIN, 2)
        self.assertEqual(self.mixer.get("Mic Boost Capture Switch"), 2)    # 20 dB
        self.assertEqual(self.card.get(C.MIC_GAIN), 2)

    def test_switches_pass_through(self):
        self.card.set(C.EQ_ON, False)
        self.assertIs(self.card.get(C.EQ_ON), False)


class AE9ValuesUnchangedTest(S.AppTestCase):
    live = True     # the snapshot has no bass redirection
    def test_ae9_values_as_they_are(self):
        card = self.ctx.card
        card.set(C.BASS_XOVER, 120)
        card.set(C.MIC, 66)
        self.assertEqual(self.mixer.get(C.BASS_XOVER), 120)
        self.assertEqual(self.mixer.get(C.MIC), 66)
        card.set_eq_db([0, -12] + [0] * 9)
        self.assertEqual(self.mixer.get(C.eq_band("31Hz")), 0)


def _props(objs):
    return {o["info"]["props"].get("node.name") or "device": o["info"]["props"] for o in objs}


class PipeWireNodesTest(Ca0132Case):
    """The card's own nodes count (snd_hda_intel's, kit 0.7.1); HDMI ones on
    the same driver, or the same card id, never do."""

    def objs(self, **kw):
        b = C.board()
        return _props(kc.pw_objects(index=b.index, card_id=b.id, **kw))

    def test_its_nodes_count(self):
        for name, props in self.objs(digital=True).items():
            with self.subTest(name):
                self.assertTrue(pipewire._is_ae9(props))

    def test_hdmi_never(self):
        b = C.board()
        for props in (_props(kc.hdmi_objects(index=0, card_id="HDMI")).values(),
                      _props(kc.hdmi_objects(index=b.index, card_id=b.id)).values()):
            for p in props:
                self.assertFalse(pipewire._is_ae9(p))


class AE9IgnoresCa0132NodesTest(S.AppTestCase):
    """An AE-9 machine: a ca0132 card's nodes (ignored without the opt-in)
    never count as the AE-9's, as before."""

    def test_not_ours(self):
        for name, props in _props(kc.pw_objects(index=3, card_id="Creative")).items():
            with self.subTest(name):
                self.assertFalse(pipewire._is_ae9(props))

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
