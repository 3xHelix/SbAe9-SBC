# SPDX-License-Identifier: GPL-2.0-only
"""A control added while the card goes away: kit 0.4.3's rescan() raises
then, and the card is taken as lost instead of the error escaping."""

import errno
import unittest
from unittest import mock

import support as S
from sbae9kit import mixer as alsa
from sbcommand import card as C


class RescanLostTest(S.AppTestCase):
    def test_rescan_error_is_lost(self):
        card = self.ctx.card
        m = self.mixer

        def gone():
            raise alsa.AlsaError(errno.ENODEV, "list controls")
        m.rescan = gone
        m._event(m.controls[C.MASTER].numid, alsa.EVENT_MASK_ADD)
        with mock.patch.object(card, "_lost") as lost:
            card._on_events()
        lost.assert_called_once_with()

    def test_rescan_ok_carries_on(self):
        card = self.ctx.card
        m = self.mixer
        m._event(m.controls[C.MASTER].numid, alsa.EVENT_MASK_ADD)
        with mock.patch.object(card, "_lost") as lost:
            card._on_events()
        lost.assert_not_called()


if __name__ == "__main__":
    unittest.main()
