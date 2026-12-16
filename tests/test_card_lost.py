# SPDX-License-Identifier: GPL-2.0-only
"""The card going away under an open mixer (kit 0.5.0's CardLost): unplugged,
unbound, or torn down after a failure. Not a card whose codecs stopped
answering (driver 0.12.8): that write fails with a plain ENODEV while the
card is still there, and keeps its own "reload the driver" path. A
control the driver removes on its own is not a lost card either."""

import unittest
from unittest import mock

import support as S
from sbae9kit import mixer as alsa
from sbcommand import card as C


class CardLostTest(S.AppTestCase):
    live = True

    def watch(self):
        said = []
        self.ctx.card.connection_changed.connect(said.append)
        return said

    def test_lost_from_the_event_watcher(self):
        card = self.ctx.card
        said = self.watch()
        self.mixer.lose_card()
        S.process(50)                 # the fd turns readable: read_events raises
        self.assertIsNone(card.mixer)
        self.assertEqual(said, [False])
        self.assertTrue(card.answering)            # not the "stopped answering" screen
        self.assertTrue(card._retry.isActive())    # looks for it again

    def test_pending_events_come_first(self):
        card = self.ctx.card
        seen = []
        card.changed.connect(seen.append)
        self.mixer.external(C.MASTER, 10)
        self.mixer.lose_card()
        S.process(50)                 # the fd stays readable: the watcher runs again
        self.assertIn(C.MASTER, seen)
        self.assertIsNone(card.mixer)

    def test_a_write_finds_it_lost(self):
        """A write before the watcher has seen it: it fails, and the app lets
        go of the card once the write has returned, not in the middle of it."""
        card = self.ctx.card
        old = self.mixer
        old.lost = True               # gone, and the fd not yet read
        self.assertFalse(card.set(C.MASTER, 5))
        self.assertIs(card.mixer, old)
        self.assertTrue(card.answering)
        S.process(20)
        self.assertIsNone(card.mixer)

    def test_a_read_finds_it_lost(self):
        card = self.ctx.card
        self.mixer.lost = True
        self.assertEqual(card.get(C.MASTER, "dflt"), "dflt")
        S.process(20)
        self.assertIsNone(card.mixer)
        self.assertTrue(card.answering)

    def test_a_handler_finds_it_lost_mid_batch(self):
        """A batch's first event's handler reads and finds the card gone: the
        rest of the batch isn't read from the closed mixer."""
        card = self.ctx.card
        m = self.mixer

        def handler(name):
            if name == C.MASTER:
                m.lost = True
                card.get(C.MASTER)
        card.changed.connect(handler)
        m._events += [(m.controls[C.MASTER].numid, alsa.EVENT_MASK_VALUE),
                      (m.controls[C.SCOUT].numid, alsa.EVENT_MASK_INFO)]
        card._on_events()             # raised CardLost from refresh_info before
        self.assertIsNone(card.mixer)
        self.assertTrue(card._retry.isActive())

    def test_lost_between_open_and_watch(self):
        """Gone right after the open: no stuck half-open card, the retry goes on."""
        card = self.ctx.card
        self.mixer.lose_card()
        S.process(50)
        with mock.patch.object(S.CardMixer, "subscribe", side_effect=alsa.CardLost(0)):
            card._try_open()
        self.assertIsNone(card.mixer)
        self.assertTrue(card._retry.isActive())
        card._try_open()
        self.assertIsNotNone(card.mixer)

    def test_lost_on_the_answering_read(self):
        card = self.ctx.card
        self.assertTrue(self.mixer.has(C.CARD_ANSWERING))
        self.mixer.lost = True
        self.assertTrue(card._card_answering())     # not "stopped answering"
        S.process(20)
        self.assertIsNone(card.mixer)
        self.assertTrue(card.answering)

    def test_reloaded_card_is_opened_again(self):
        card = self.ctx.card
        said = self.watch()
        old = self.mixer
        old.reload_card()
        S.process(50)
        self.assertIsNone(card.mixer)
        card._try_open()              # the 3 s retry timer, without the wait
        self.assertIsNotNone(card.mixer)
        self.assertIsNot(card.mixer, old)
        self.assertFalse(card.mixer.lost)
        self.assertEqual(said, [False, True])

    def test_stopped_answering_keeps_its_own_path(self):
        """The codecs stop answering: a plain ENODEV, the card still there."""
        card = self.ctx.card
        self.mixer.stop_answering()
        S.process(50)
        self.assertFalse(card.answering)
        self.assertFalse(self.mixer.lost)


class ControlRemovedTest(S.AppTestCase):
    """The driver removes one control (a REMOVE event): the card stays open."""
    live = True

    def test_one_control_removed(self):
        card = self.ctx.card
        m = self.mixer
        name = C.HP_VIRT if m.has(C.HP_VIRT) else C.SCOUT
        numid = m.controls[name].numid
        m.rescan = lambda: m.remove(name)     # the kit drops it when it lists again
        info, said = [], self.watch_both()
        card.info_changed.connect(info.append)
        m._event(numid, alsa.EVENT_MASK_REMOVE)
        S.process(50)
        self.assertIs(card.mixer, m)
        self.assertEqual(said, [])
        self.assertFalse(card.has(name))
        self.assertIn(name, info)

    def watch_both(self):
        said = []
        self.ctx.card.connection_changed.connect(said.append)
        return said

    def test_card_gone_while_listing(self):
        card = self.ctx.card
        m = self.mixer
        numid = m.controls[C.SCOUT].numid

        def gone():
            raise alsa.CardLost(0)
        m.rescan = gone
        m._event(numid, alsa.EVENT_MASK_REMOVE)
        S.process(50)
        self.assertIsNone(card.mixer)


if __name__ == "__main__":
    unittest.main()
