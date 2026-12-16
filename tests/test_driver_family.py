"""The driver a card runs on (route B, phase 0). Ours ("ae": the AE-9 and the
AE-7) by default, so those work as before. A card on the kernel's ca0132
plays through the DSP only, and none of our driver's options or version
apply to it, even with our driver loaded for another card.

The kit doesn't name a card's driver yet: these tests give the managed card
a `driver` by hand, on the Card or on its Model."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbcommand import card as C


class StubCard:
    """A card with no Direct Mode Switch, as every ca0132 card."""
    present = True

    def has(self, name):
        return False

    def get(self, name, default=None):
        return default


def on_ca0132(where="card"):
    """Patch board() to an AE-9 Card whose driver is the kernel's ca0132."""
    b = C.board()
    if where == "card":
        b = mock.Mock(wraps=b, driver=C.DRIVER_CA0132, model=b.model)
    else:
        model = mock.Mock(wraps=b.model, driver=C.DRIVER_CA0132, key="z",
                          features=b.model.features)
        b = mock.Mock(wraps=b, driver=None, model=model)
    return mock.patch.object(C, "board", lambda: b)


class DriverFamilyTest(S.AppTestCase):
    def setUp(self):
        super().setUp()
        S.sound_cards(kt.HDMI_CARD, kt.AE9_CARD)
        S.PARAMS.update({"pcm_rates": "2", "version": "0.14.1"})

    def test_ours_by_default(self):
        self.assertEqual(C.driver_family(), C.DRIVER_AE)
        self.assertTrue(C.on_our_driver())
        self.assertEqual(C.module_param("pcm_rates"), "2")
        self.assertEqual(C.module_version(), "0.14.1")
        self.assertTrue(C.driver_at_least(0, 12, 0))

    def test_ours_with_no_card(self):
        S.sound_cards(kt.HDMI_CARD)
        self.assertIsNone(C.board())
        self.assertEqual(C.driver_family(), C.DRIVER_AE)

    def test_unknown_driver_reads_as_ours(self):
        b = mock.Mock(wraps=C.board(), driver="something-else", model=C.board().model)
        with mock.patch.object(C, "board", lambda: b):
            self.assertEqual(C.driver_family(), C.DRIVER_AE)

    def test_ca0132_on_the_card(self):
        with on_ca0132("card"):
            self.assertEqual(C.driver_family(), C.DRIVER_CA0132)
            self.assertFalse(C.on_our_driver())

    def test_ca0132_on_the_model(self):
        with on_ca0132("model"):
            self.assertEqual(C.driver_family(), C.DRIVER_CA0132)

    def test_no_options_or_version_on_ca0132(self):
        with on_ca0132():
            self.assertIsNone(C.module_param("pcm_rates"))
            self.assertIsNone(C.module_version())
            self.assertFalse(C.driver_at_least(0, 0, 1))
            # the update dialog still sees our driver: it's about the package
            self.assertEqual(C.installed_driver_version(), "0.14.1")

    def test_driver_loaded_checks_the_cards_module(self):
        seen = []
        with mock.patch.object(C, "_module_loaded", lambda p: seen.append(p) or True):
            C.driver_loaded()
            with on_ca0132():
                C.driver_loaded()
        self.assertEqual(seen, [C.ae9.MODULE, C.CA0132_MODULE])


class DirectModeTest(S.AppTestCase):
    """ca0132 cards have no Direct Mode: DSP only, as an AE-7 without ae7=4."""

    def setUp(self):
        super().setUp()
        S.sound_cards(kt.HDMI_CARD, kt.AE9_CARD)

    def test_ae9_missing_switch_still_reads_as_direct(self):
        self.assertTrue(C.direct_on(StubCard()))
        self.assertFalse(C.no_direct(StubCard()))

    def test_ca0132_is_dsp_only(self):
        with on_ca0132():
            self.assertFalse(C.direct_on(StubCard()))
            self.assertTrue(C.no_direct(StubCard()))

    def test_ca0132_ignores_a_direct_switch(self):
        card = StubCard()
        card.has = lambda name: True
        card.get = lambda name, default=None: True
        with on_ca0132():
            self.assertFalse(C.direct_on(card))
            self.assertTrue(C.no_direct(card))

    def test_no_card_keeps_the_default(self):
        card = StubCard()
        card.present = False
        with on_ca0132():
            self.assertTrue(C.direct_on(card))
            self.assertFalse(C.direct_on(card, default=False))
            self.assertFalse(C.no_direct(card))


if __name__ == "__main__":
    unittest.main()
