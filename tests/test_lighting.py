"""Lighting: the AE-5's LED strip on the kernel's ca0132 driver ("AE-5 LED
Strip", 100 LEDs x R,G,B bytes, and "AE-5 LED Strip Count"; newer kernels
only). The page is the ca0132 AE-5's only, writes only on the user's
changes, and remembers them. Against the kit's fake ca0132 AE-5, with the
bytes reads and writes the kit's Mixer is to get (get_bytes / set_bytes)
added here."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing.ca0132 import FakeCa0132Mixer
from sbcommand import alsa, card as C, config, lighting, window
from test_ca0132_names import Ca0132Case

STRIP, COUNT = C.LED_STRIP, C.LED_STRIP_COUNT


class StripMixer(FakeCa0132Mixer):
    """The fake ca0132 card, with the kit's coming bytes calls."""

    def get_bytes(self, key):
        self._live()
        return bytes(self._value(self._control(key)))

    def set_bytes(self, key, data):
        c = self._control(key)
        self._writable(c)
        data = bytes(data)
        self.writes.append((c.name, data))
        self._store(c.name, list(data))


def lighting_entry():
    return next(e for e in window.NAV if e and e[0] == "Lighting")


def nav_button(w):
    return w.buttons[[e for e in window.NAV if e].index(lighting_entry())]


class AE9Test(S.AppTestCase):
    def test_hidden_on_the_ae9(self):
        self.assertFalse(window.page_offered(lighting_entry()))
        self.assertTrue(nav_button(self.window()).isHidden())


class SbzTest(Ca0132Case):
    def test_hidden_on_a_ca0132_sb_z(self):
        self.assertFalse(window.page_offered(lighting_entry()))
        self.assertTrue(nav_button(self.window()).isHidden())


class AE5Case(Ca0132Case):
    model = "ae5"
    fixture = kt.AE5_CA0132
    led_strip = True
    stored = None           # settings["lighting"] before the app starts

    def setup_card(self):
        S.sound_cards(kt.HDMI_CARD, self.fixture)
        st = config.Settings()
        st["ca0132_cards"] = True
        if self.stored is not None:
            st["lighting"] = self.stored
        st.save()
        patcher = mock.patch.object(alsa, "Mixer",
                                    lambda idx=0: StripMixer(self.model, idx, led_strip=self.led_strip))
        patcher.start()
        self.addCleanup(patcher.stop)

    def strip_writes(self):
        return [v for n, v in self.mixer.writes if n == STRIP]

    def last_frame(self):
        frames = self.strip_writes()
        self.assertTrue(frames, "nothing sent to the strip")
        data = frames[-1]
        self.assertEqual(len(data), 300)
        return [tuple(data[i:i + 3]) for i in range(0, 300, 3)]

    def open(self):
        self.pg = self.page(lighting.LightingPage)
        self.mixer.writes.clear()
        return self.pg

    def settle_throttle(self):
        S.process(lighting.WRITE_MS + 40)


class ShownTest(AE5Case):
    def test_shown_on_the_ca0132_ae5(self):
        self.assertTrue(window.page_offered(lighting_entry()))
        self.assertFalse(nav_button(self.window()).isHidden())

    def test_controls_and_hint(self):
        pg = self.open()
        self.assertFalse(pg.missing.isVisibleTo(pg))
        self.assertTrue(pg.box.isVisibleTo(pg))
        self.assertEqual(pg.count.value(), 10)        # the fake's start


class NoControlsTest(AE5Case):
    led_strip = False

    def test_note_and_no_controls(self):
        pg = self.open()
        self.assertTrue(pg.missing.isVisibleTo(pg))
        self.assertIn("newer kernels add them", pg.missing.text())
        self.assertFalse(pg.box.isVisibleTo(pg))
        self.assertFalse(self.card.has_strip())
        self.assertIsNone(self.card.strip_colors())
        self.assertFalse(self.card.set_strip_colors([(255, 0, 0)]))


class WriteTest(AE5Case):
    def test_single_colour(self):
        pg = self.open()
        pg.mode._click(lighting.SINGLE)
        self.settle_throttle()
        pg._preset("#ff6a00")
        leds = self.last_frame()
        n = self.mixer.get(COUNT)
        self.assertEqual(leds[:n], [(0xff, 0x6a, 0x00)] * n)
        self.assertEqual(leds[n:], [(0, 0, 0)] * (100 - n))

    def test_gradient_endpoints(self):
        pg = self.open()
        pg.state["colors"] = ["#ff0000", "#0000ff"]
        pg.mode._click(lighting.GRADIENT)
        leds = self.last_frame()
        n = self.mixer.get(COUNT)
        self.assertEqual(leds[0], (255, 0, 0))
        self.assertEqual(leds[n - 1], (0, 0, 255))
        self.assertNotIn(leds[n // 2], ((255, 0, 0), (0, 0, 255)))
        self.assertEqual(leds[n:], [(0, 0, 0)] * (100 - n))

    def test_brightness_scales(self):
        pg = self.open()
        pg.state["colors"][0] = "#c86420"
        pg.mode._click(lighting.SINGLE)
        self.settle_throttle()
        pg.brightness.setValue(50)
        self.assertEqual(self.last_frame()[0], (100, 50, 16))
        self.settle_throttle()
        pg.brightness.setValue(0)
        self.assertEqual(self.last_frame()[0], (0, 0, 0))

    def test_off_writes_zeros(self):
        pg = self.open()
        pg.mode._click(lighting.SINGLE)
        self.settle_throttle()
        pg.mode._click(lighting.OFF)
        self.assertEqual(self.last_frame(), [(0, 0, 0)] * 100)

    def test_count_writes_the_count_control(self):
        pg = self.open()
        pg.mode._click(lighting.SINGLE)
        self.settle_throttle()
        pg.count.setValue(24)
        self.settle_throttle()
        self.assertIn((COUNT, 24), self.mixer.writes)
        self.assertEqual(self.mixer.get(COUNT), 24)
        leds = self.last_frame()
        self.assertNotEqual(leds[23], (0, 0, 0))
        self.assertEqual(leds[24], (0, 0, 0))

    def test_drags_are_throttled(self):
        pg = self.open()
        pg.mode._click(lighting.SINGLE)
        self.settle_throttle()
        self.mixer.writes.clear()
        for v in range(100, 40, -5):
            pg.brightness.setValue(v)
        self.assertEqual(len(self.strip_writes()), 1)
        self.settle_throttle()
        self.assertEqual(len(self.strip_writes()), 2)            # the last value, once
        self.assertEqual(self.last_frame()[0], lighting.scaled(lighting.rgb(pg.state["colors"][0]), 45))

    def test_remembered(self):
        pg = self.open()
        pg.state["colors"][1] = "#00ff00"
        pg.mode._click(lighting.GRADIENT)
        self.settle_throttle()
        pg.brightness.setValue(70)
        saved = self.ctx.settings["lighting"]
        self.assertEqual(saved["mode"], lighting.GRADIENT)
        self.assertEqual(saved["colors"][1], "#00ff00")
        self.assertEqual(saved["brightness"], 70)


class NoWriteTest(AE5Case):
    def test_nothing_written_on_open_or_refresh(self):
        pg = self.page(lighting.LightingPage)
        pg.refresh()
        self.mixer.external(COUNT, 12)        # another app changes it
        S.process()
        pg.refresh()
        self.window()
        S.process(lighting.WRITE_MS + 40)
        self.assertEqual([n for n, _ in self.mixer.writes if n in (STRIP, COUNT)], [])
        self.assertEqual(pg.count.value(), 12)


class ReadTest(AE5Case):
    def set_strip(self, leds, count=None):
        self.mixer.values[STRIP] = [v for c in leds for v in c] + [0] * (300 - 3 * len(leds))
        if count:
            self.mixer.values[COUNT] = count

    def test_all_zero_is_off(self):
        pg = self.open()
        self.assertEqual(pg.state["mode"], lighting.OFF)

    def test_all_equal_is_single(self):
        self.set_strip([(10, 20, 30)] * 10)
        pg = self.open()
        self.assertEqual(pg.state["mode"], lighting.SINGLE)
        self.assertEqual(pg.color1.color, "#0a141e")
        self.assertEqual(pg.state["brightness"], 100)

    def test_else_gradient(self):
        self.set_strip([(255, 0, 0)] + [(100, 0, 100)] * 2 + [(0, 0, 255)], count=4)
        pg = self.open()
        self.assertEqual(pg.state["mode"], lighting.GRADIENT)
        self.assertEqual(pg.state["colors"], ["#ff0000", "#0000ff"])
        self.assertEqual(pg.count.value(), 4)


class StoredTest(AE5Case):
    stored = {"mode": "single", "colors": ["#c86420", "#00ff00"], "brightness": 50}

    def test_settings_win_when_they_match_the_strip(self):
        self.mixer.values[STRIP] = [100, 50, 16] * 10 + [0] * 270
        pg = self.open()
        self.assertEqual(pg.state["mode"], lighting.SINGLE)
        self.assertEqual(pg.state["brightness"], 50)
        self.assertEqual(pg.brightness.value(), 50)
        self.assertEqual(pg.color1.color, "#c86420")
        self.assertEqual(self.mixer.writes, [])

    def test_off_strip_keeps_the_colours(self):
        pg = self.open()                       # the strip is dark
        self.assertEqual(pg.state["mode"], lighting.OFF)
        self.assertEqual(pg.state["colors"], ["#c86420", "#00ff00"])
        self.assertEqual(pg.state["brightness"], 50)


if __name__ == "__main__":
    unittest.main()
