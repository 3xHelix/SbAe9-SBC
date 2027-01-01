"""Lighting (experimental): the AE-5 / AE-5 Plus LEDs.

On the kernel's ca0132 driver: the LED strip ("AE-5 LED Strip", 100 LEDs x
R,G,B bytes, and "AE-5 LED Strip Count"; newer kernels only), static
colours written only on the user's changes. Against the kit's fake ca0132
AE-5.

On our driver: the provisional LED controls (lighting.CONTROLS), added here
to the kit's fake AE-5 Plus (testing.ae5), and the app's motion engine,
driven by hand (tick()) instead of its timer, on a fake clock.

The motions (frame()) frame by frame, at their periods (P = 60000 / bpm, or
1000 ms with no speed set), and the built-in profiles' data."""
import unittest
from unittest import mock

import support as S
from sbae9kit import testing as kt
from sbae9kit.testing import ae5
from sbae9kit.testing.ca0132 import FakeCa0132Mixer
from sbcommand import alsa, card as C, config, lighting, window
from test_ae5 import AE5Case as OurAE5Case
from test_ca0132_names import Ca0132Case

STRIP, COUNT = C.LED_STRIP, C.LED_STRIP_COUNT
L = lighting.CONTROLS
RAINBOW7 = ["#ff0000", "#ff7f00", "#ffff00", "#00ff00", "#0000ff", "#4b0082", "#8b00ff"]


class StripMixer(FakeCa0132Mixer):
    """The fake ca0132 card; get_bytes / set_bytes are the kit's (0.8.0)."""


def lighting_entry():
    return next(e for e in window.NAV if e and e[0] == "Lighting")


def nav_button(w):
    return w.buttons[[e for e in window.NAV if e].index(lighting_entry())]


def pick(combo, text):
    """As the user picks `text` in a combo box."""
    i = combo.findText(text)
    assert i >= 0, f"{text!r} not in {[combo.itemText(j) for j in range(combo.count())]}"
    combo.setCurrentIndex(i)
    combo.activated.emit(i)


def items(combo):
    return [combo.itemText(i) for i in range(combo.count())]


class FakeClock:
    """The engine's clock: moves only when a test says."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class NoEngineTimer:
    """The engine's timer off and its clock fake: tests advance the clock
    and tick() the engine by hand."""

    def setUp(self):
        self.clock = FakeClock()
        for attr, value in (("autorun", False), ("clock", self.clock)):
            patcher = mock.patch.object(lighting.LightingEngine, attr, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()


class AE9Test(NoEngineTimer, S.AppTestCase):
    def test_hidden_on_the_ae9(self):
        self.assertFalse(window.page_offered(lighting_entry()))
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertTrue(nav_button(self.window()).isHidden())

    def test_engine_idle(self):
        self.ctx.lighting.show(lighting.EXTERNAL, {"motion": lighting.WAVE, "speed": None,
                                                   "direction": lighting.LEFT,
                                                   "colors": RAINBOW7, "n": 10, "scale": 100})
        self.ctx.lighting.tick()
        self.assertEqual(self.mixer.writes, [])
        self.assertEqual(self.ctx.lighting.zones, {})


class SbzTest(NoEngineTimer, Ca0132Case):
    def test_hidden_on_a_ca0132_sb_z(self):
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertTrue(nav_button(self.window()).isHidden())


# =====================================================================================
# the kernel's ca0132 driver
class AE5Case(NoEngineTimer, Ca0132Case):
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

    def turn_on(self, pg):
        pg.master.setChecked(True)
        self.settle_throttle()

    def settle_throttle(self):
        S.process(lighting.WRITE_MS + 40)


class ShownTest(AE5Case):
    def test_shown_on_the_ca0132_ae5(self):
        self.assertTrue(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertFalse(nav_button(self.window()).isHidden())

    def test_controls_and_hint(self):
        pg = self.open()
        self.assertFalse(pg.missing.isVisibleTo(pg))
        self.assertTrue(pg.box.isVisibleTo(pg))
        self.assertEqual(pg.count.value(), 10)        # the fake's start
        self.assertIn("ca0132", pg.hint.text())
        self.assertIn("experimental", pg.hint.text())

    def test_static_rows_only(self):
        pg = self.open()
        self.turn_on(pg)
        for w in (pg.motion_w, pg.speed_w, pg.direction_w, pg.zone_pick, pg.zone_switch):
            self.assertFalse(w.isVisibleTo(pg))
        for w in (pg.style_w, pg.colors_w, pg.editor_w, pg.brightness_w, pg.count_w, pg.master):
            self.assertTrue(w.isVisibleTo(pg))
        self.assertEqual(lighting.MOTIONS, tuple(items(pg.motion)))   # there, but hidden

    def test_static_profiles_only(self):
        pg = self.open()
        self.assertEqual(items(pg.profile), ["Solo Orange", "Mood Yellow", "Personal"])

    def test_static_user_profiles_only(self):
        pg = self.open()
        pg.state["profiles"] = [{"name": "Mine", "motion": lighting.GRADIENT, "speed": None,
                                 "direction": lighting.LEFT, "colors": ["#ff0000", "#00ff00"]},
                                {"name": "Waves", "motion": lighting.WAVE, "speed": 125,
                                 "direction": lighting.LEFT, "colors": ["#ff0000"]}]
        pg.refresh()
        self.assertEqual(items(pg.profile), ["Solo Orange", "Mood Yellow", "Personal", "Mine"])

    def test_a_motion_from_our_driver_shows_as_solo(self):
        st = lighting.load_state(self.ctx.settings)
        self.assertEqual(st["zones"]["external"]["motion"], lighting.CYCLE)     # the factory's
        pg = self.open()
        self.assertEqual(pg.state["zones"]["external"]["motion"], lighting.SOLO)
        self.assertEqual(self.mixer.writes, [])

    def test_engine_never_runs(self):
        pg = self.open()
        self.turn_on(pg)
        pick(pg.profile, "Solo Orange")
        self.settle_throttle()
        self.ctx.lighting.tick()
        self.assertEqual(self.ctx.lighting.zones, {})
        self.assertFalse(self.ctx.lighting.timer.isActive())
        self.assertEqual({n for n, _ in self.mixer.writes}, {STRIP})


class NoControlsTest(AE5Case):
    led_strip = False

    def test_note_and_no_controls(self):
        pg = self.open()
        self.assertTrue(pg.missing.isVisibleTo(pg))
        self.assertIn("newer kernels add them", pg.missing.text())
        self.assertFalse(pg.box.isVisibleTo(pg))
        self.assertFalse(pg.master.isVisibleTo(pg))
        self.assertFalse(self.card.has_strip())
        self.assertIsNone(self.card.strip_colors())
        self.assertFalse(self.card.set_strip_colors([(255, 0, 0)]))


class WriteTest(AE5Case):
    def test_single_colour(self):
        pg = self.open()
        self.turn_on(pg)
        pg._color_picked("#ff6a00")
        leds = self.last_frame()
        n = self.mixer.get(COUNT)
        self.assertEqual(leds[:n], [(0xff, 0x6a, 0x00)] * n)
        self.assertEqual(leds[n:], [(0, 0, 0)] * (100 - n))

    def test_solo_orange_profile(self):
        pg = self.open()
        self.turn_on(pg)
        pick(pg.profile, "Solo Orange")
        n = self.mixer.get(COUNT)
        self.assertEqual(self.last_frame()[:n], [(0xfc, 0x5e, 0x00)] * n)

    def test_gradient_endpoints(self):
        pg = self.open()
        self.turn_on(pg)
        pg.style._click(lighting.GRADIENT)
        self.settle_throttle()
        pg.sel = 1
        pg._color_picked("#0000ff")
        leds = self.last_frame()
        n = self.mixer.get(COUNT)
        self.assertEqual(leds[0], (255, 0, 0))
        self.assertEqual(leds[n - 1], (0, 0, 255))
        self.assertNotIn(leds[n // 2], ((255, 0, 0), (0, 0, 255)))
        self.assertEqual(leds[n:], [(0, 0, 0)] * (100 - n))

    def test_mood_groups(self):
        pg = self.open()
        self.turn_on(pg)
        pg.style._click(lighting.MOOD)
        n = self.mixer.get(COUNT)
        self.assertEqual(n, 10)
        cols = [lighting.rgb(c) for c in lighting.GROUP_COLORS["external"]]
        self.assertEqual(self.last_frame()[:10], cols + [cols[6]] * 3)

    def test_mood_yellow_profile_with_its_alpha(self):
        pg = self.open()
        self.turn_on(pg)
        pick(pg.profile, "Mood Yellow")
        a, b = (0xc0, 0xa3, 0x10), (0xc0, 0x60, 0x10)
        self.assertEqual(self.last_frame()[:10], [a, a, b, b, b, a, a, a, a, a])

    def test_brightness_scales(self):
        pg = self.open()
        self.turn_on(pg)
        pg._color_picked("#c86420")
        self.settle_throttle()
        pg.brightness.setValue(50)
        self.assertEqual(self.last_frame()[0], (100, 50, 16))
        self.settle_throttle()
        pg.brightness.setValue(0)
        self.assertEqual(self.last_frame()[0], (0, 0, 0))

    def test_off_writes_zeros(self):
        pg = self.open()
        self.turn_on(pg)
        self.assertNotEqual(self.last_frame()[0], (0, 0, 0))
        pg.master.setChecked(False)
        self.assertEqual(self.last_frame(), [(0, 0, 0)] * 100)

    def test_count_writes_the_count_control(self):
        pg = self.open()
        self.turn_on(pg)
        pg.count.setValue(24)
        self.settle_throttle()
        self.assertIn((COUNT, 24), self.mixer.writes)
        self.assertEqual(self.mixer.get(COUNT), 24)
        leds = self.last_frame()
        self.assertNotEqual(leds[23], (0, 0, 0))
        self.assertEqual(leds[24], (0, 0, 0))

    def test_count_buttons(self):
        pg = self.open()
        self.assertEqual(pg.count.buttonSymbols(), lighting.QSpinBox.NoButtons)
        pg.count_up.click()
        self.settle_throttle()
        self.assertEqual(self.mixer.get(COUNT), 11)

    def test_drags_are_throttled(self):
        pg = self.open()
        self.turn_on(pg)
        self.mixer.writes.clear()
        for v in range(100, 40, -5):
            pg.brightness.setValue(v)
        self.assertEqual(len(self.strip_writes()), 1)
        self.settle_throttle()
        self.assertEqual(len(self.strip_writes()), 2)            # the last value, once
        color = lighting.rgb(pg.state["zones"]["external"]["colors"][0])
        self.assertEqual(self.last_frame()[0], lighting.scaled(color, 45))

    def test_remembered(self):
        pg = self.open()
        self.turn_on(pg)
        pg.style._click(lighting.GRADIENT)
        self.settle_throttle()
        pg.sel = 1
        pg._color_picked("#00ff00")
        self.settle_throttle()
        pg.brightness.setValue(70)
        saved = self.ctx.settings["lighting"]
        self.assertEqual(saved["mode"], "gradient")            # the first version's keys
        self.assertEqual(saved["colors"][1], "#00ff00")
        self.assertEqual(saved["brightness"], 70)
        self.assertEqual(saved["zones"]["external"]["motion"], lighting.GRADIENT)
        self.assertEqual(lighting.load_state(self.ctx.settings)["zones"]["external"]["brightness"], 70)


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
        self.assertFalse(pg.state["on"])
        self.assertFalse(pg.master.isChecked())

    def test_all_equal_is_single(self):
        self.set_strip([(10, 20, 30)] * 10)
        pg = self.open()
        z = pg.state["zones"]["external"]
        self.assertTrue(pg.state["on"])
        self.assertEqual(z["motion"], lighting.SOLO)
        self.assertEqual(pg.hex.text(), "#0a141e")
        self.assertEqual(z["brightness"], 100)

    def test_else_gradient(self):
        self.set_strip([(255, 0, 0)] + [(100, 0, 100)] * 2 + [(0, 0, 255)], count=4)
        pg = self.open()
        z = pg.state["zones"]["external"]
        self.assertEqual(z["motion"], lighting.GRADIENT)
        self.assertEqual(z["colors"][:2], ["#ff0000", "#0000ff"])
        self.assertEqual(pg.count.value(), 4)
        self.assertEqual(len(pg.preview.rows[0][1]), 4)


class StoredTest(AE5Case):
    stored = {"mode": "single", "colors": ["#c86420", "#00ff00"], "brightness": 50}   # 0.28

    def test_settings_win_when_they_match_the_strip(self):
        self.mixer.values[STRIP] = [100, 50, 16] * 10 + [0] * 270
        pg = self.open()
        z = pg.state["zones"]["external"]
        self.assertTrue(pg.state["on"])
        self.assertEqual(z["motion"], lighting.SOLO)
        self.assertEqual(z["brightness"], 50)
        self.assertEqual(pg.brightness.value(), 50)
        self.assertEqual(pg.hex.text(), "#c86420")
        self.assertEqual(self.mixer.writes, [])

    def test_off_strip_keeps_the_colours(self):
        pg = self.open()                       # the strip is dark
        z = pg.state["zones"]["external"]
        self.assertFalse(pg.state["on"])
        self.assertEqual(z["colors"][:2], ["#c86420", "#00ff00"])
        self.assertEqual(z["brightness"], 50)


# =====================================================================================
# our driver: the provisional LED controls on the fake AE-5 Plus
def _spec(name, type_, value, count=1, lo=0, hi=1):
    return {"name": name, "type": type_, "count": count, "min": lo, "max": hi, "items": [],
            "writable": True, "inactive": False, "value": value}


def led_specs(skip=()):
    B, I, BY = alsa.TYPE_BOOLEAN, alsa.TYPE_INTEGER, alsa.TYPE_BYTES
    specs = {
        "master": _spec(L["master"], B, True),
        "internal_switch": _spec(L["internal_switch"], B, True),
        "external_switch": _spec(L["external_switch"], B, True),
        "internal_colors": _spec(L["internal_colors"], BY, [0] * 15, count=15, hi=0),
        "external_colors": _spec(L["external_colors"], BY, [0] * 300, count=300, hi=0),
        "external_count": _spec(L["external_count"], I, 10, lo=1, hi=100),
        "brightness": _spec(L["brightness"], I, 100, lo=0, hi=100),
    }
    return [s for k, s in specs.items() if k not in skip]


class ControlsTest(unittest.TestCase):
    def test_driver_0151_names(self):
        self.assertEqual(L["master"], "LED Switch")
        self.assertEqual(L["internal_colors"], "AE-5 On-Card LEDs")
        self.assertEqual(L["brightness"], "LED Brightness")


class OursCase(NoEngineTimer, OurAE5Case):
    skip = ("brightness",)  # led_specs() keys the driver doesn't have
    leds = True             # False: none of the LED controls
    kit_leds = False        # True: the kit's 0.15.1 card with ae5_led=1 (its own LED controls)
    stored = None

    def setup_card(self):
        super().setup_card()
        if self.kit_leds:
            S.MIXER_SPEC[0] = ae5.controls(self.plus, led=True)
        elif self.leds:
            S.MIXER_SPEC[0] = ae5.controls(self.plus, led=False) + led_specs(self.skip)
        if self.stored is not None:
            st = config.Settings()
            st["lighting"] = self.stored
            st.save()

    def open(self):
        self.pg = self.page(lighting.LightingPage)
        self.mixer.writes.clear()
        return self.pg

    def settle_throttle(self):
        S.process(lighting.WRITE_MS + 40)

    def colors_written(self, zone):
        name = L[f"{zone}_colors"]
        return [v for n, v in self.mixer.writes if n == name]

    def leds_of(self, data):
        return [tuple(data[i:i + 3]) for i in range(0, len(data), 3)]

    def last_leds(self, zone, n):
        frames = self.colors_written(zone)
        self.assertTrue(frames, f"nothing sent to {zone}")
        return self.leds_of(frames[-1])[:n]

    def zone(self, pg, zone):
        pg.zone_pick.setCurrentIndex(lighting.ZONES.index(zone))
        return pg


class OursHiddenTest(OursCase):
    leds = False

    def test_hidden_without_the_controls(self):
        self.assertTrue(C.on_our_driver())
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertTrue(nav_button(self.window()).isHidden())

    def test_note(self):
        pg = self.open()
        self.assertTrue(pg.missing.isVisibleTo(pg))
        self.assertEqual(pg.missing.text(), lighting.NO_DRIVER_CONTROLS)
        self.assertFalse(pg.body.isVisibleTo(pg))


class OursNoMasterTest(OursCase):
    skip = ("brightness", "master",)

    def test_hidden_without_the_master(self):
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        pg = self.open()
        self.assertTrue(pg.missing.isVisibleTo(pg))


class OursMasterOnlyTest(OursCase):
    """A driver with the master switch but no zone colours: not offered."""
    skip = ("brightness", "internal_colors", "external_colors")

    def test_hidden_without_any_colours(self):
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertTrue(nav_button(self.window()).isHidden())


class OursShownTest(OursCase):
    def test_shown(self):
        self.assertEqual(C.model().key, "ae5")
        self.assertFalse(C.feature("lighting"))          # the kit's row: not by the feature
        self.assertTrue(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertFalse(nav_button(self.window()).isHidden())

    def test_every_row(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.WAVE)
        for w in (pg.master, pg.zone_switch, pg.zone_pick, pg.motion_w, pg.speed_w,
                  pg.direction_w, pg.colors_w, pg.editor_w, pg.brightness_w, pg.count_w):
            self.assertTrue(w.isVisibleTo(pg), w)
        self.assertFalse(pg.style_w.isVisibleTo(pg))                  # ca0132's
        self.assertIn("SbAe9-Drv", pg.hint.text())
        self.assertEqual(items(pg.profile), [p["name"] for p in lighting.BUILTIN] + ["Personal"])
        self.assertEqual(items(pg.direction), ["Left", "Right", "Bounce"])
        self.assertEqual(pg.direction.currentText(), "Left")

    def test_speed_box(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        self.assertEqual(pg.state["zones"]["external"]["motion"], lighting.CYCLE)
        # no speed set: its own entry, not one of the six
        self.assertEqual(items(pg.speed), ["Default"] + list(lighting.SPEEDS))
        self.assertEqual(pg.speed.currentText(), "Default")
        self.assertNotIn("Slowest", items(pg.speed))
        pick(pg.speed, "Fast")
        self.assertEqual(items(pg.speed), list(lighting.SPEEDS))
        self.assertEqual(pg.state["zones"]["external"]["speed"], 160)
        pick(pg.profile, "Wave Rainbow")                                # 24 bpm
        self.assertEqual(pg.speed.currentText(), "24 bpm")
        pick(pg.motion, lighting.SOLO)
        self.assertFalse(pg.speed.isEnabled())                          # static

    def test_internal_rows(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.WAVE)
        self.assertTrue(pg.direction_w.isVisibleTo(pg))      # Wave, on either zone
        self.assertFalse(pg.count_w.isVisibleTo(pg))
        self.assertTrue(pg.brightness_w.isVisibleTo(pg))
        self.assertEqual([c for c, _ in pg.preview.rows], ["Card LEDs", "LED strip"])
        self.assertEqual(len(pg.preview.rows[0][1]), 5)
        self.assertEqual(len(pg.preview.rows[1][1]), 10)

    def test_direction_only_for_wave(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        for motion in lighting.MOTIONS:
            pick(pg.motion, motion)
            self.assertEqual(pg.direction_w.isVisibleTo(pg), motion == lighting.WAVE, motion)

    def test_count_range(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        self.assertEqual((pg.count.minimum(), pg.count.maximum()), (10, 100))


class OursNoInternalTest(OursCase):
    skip = ("brightness", "internal_switch", "internal_colors")

    def test_no_zone_picker(self):
        pg = self.open()
        self.assertFalse(pg.zone_pick.isVisibleTo(pg))
        self.assertEqual(pg.zone(), lighting.EXTERNAL)
        self.assertEqual([c for c, _ in pg.preview.rows], ["LED strip"])


class OursNoCountTest(OursCase):
    skip = ("brightness", "external_count", "external_switch")

    def test_rows_follow_the_controls(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        self.assertFalse(pg.count_w.isVisibleTo(pg))
        self.assertFalse(pg.zone_switch.isVisibleTo(pg))
        self.assertTrue(pg.brightness_w.isVisibleTo(pg))       # in the colours: always
        self.assertTrue(pg.motion_w.isVisibleTo(pg))


class OursNoColorsTest(OursCase):
    skip = ("brightness", "internal_colors", "external_colors")

    def test_no_motion_or_colours(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        for w in (pg.motion_w, pg.speed_w, pg.direction_w, pg.colors_w, pg.editor_w,
                  pg.brightness_w):
            self.assertFalse(w.isVisibleTo(pg))


class OursWriteTest(OursCase):
    def test_master_switch(self):
        pg = self.open()
        pg.master.setChecked(False)
        self.assertIn((L["master"], False), self.mixer.writes)
        self.assertEqual(self.ctx.lighting.zones, {})

    def test_zone_switch(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.zone_switch.setChecked(False)
        self.assertIn((L["external_switch"], False), self.mixer.writes)
        self.assertNotIn((L["internal_switch"], False), self.mixer.writes)

    def test_brightness_in_the_colours(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        pg._color_picked("#c86420")
        self.settle_throttle()
        pg.brightness.setValue(50)
        self.assertEqual(self.last_leds("internal", 5), [(100, 50, 16)] * 5)
        self.assertFalse([n for n, _ in self.mixer.writes if "Brightness" in n])

    def test_count(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.count.setValue(24)
        self.assertEqual(self.mixer.get(L["external_count"]), 24)
        leds = self.leds_of(self.colors_written(lighting.EXTERNAL)[-1])
        self.assertNotEqual(leds[23], (0, 0, 0))
        self.assertEqual(leds[24:], [(0, 0, 0)] * 76)

    def test_colours_as_rgb_bytes(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        pg._color_picked("#ff6a00")
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], bytes([0xff, 0x6a, 0x00]) * 5)
        self.settle_throttle()
        self.zone(pg, lighting.EXTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        pg.r.setValue(0x12)
        data = self.colors_written(lighting.EXTERNAL)[-1]
        self.assertEqual(len(data), 300)
        self.assertEqual(data[:30], bytes([0x12, 0x00, 0xff]) * 10)      # on Solo's #0000ff
        self.assertEqual(data[30:], bytes(270))

    def test_hex_field(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        pg.hex.setText("00ff80")
        pg.hex.editingFinished.emit()
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], bytes([0, 0xff, 0x80]) * 5)

    def test_wheel(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        c = pg.wheel.color_at(4, pg.wheel.height() / 2)        # the rim at 180°: cyan
        self.assertEqual(c, "#00ffff")
        pg.wheel.picked.emit(c)
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], bytes([0, 0xff, 0xff]) * 5)

    def test_motion_speed_direction(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.WAVE)
        eng = self.ctx.lighting
        self.assertEqual(eng.zones["external"]["motion"], lighting.WAVE)
        self.assertIsNone(eng.zones["external"]["speed"])            # none set: 1000 ms
        self.assertTrue(self.colors_written(lighting.EXTERNAL))
        self.settle_throttle()
        pick(pg.speed, "Fastest")
        self.settle_throttle()
        pick(pg.direction, lighting.RIGHT)
        self.assertEqual(eng.zones["external"]["speed"], 240)
        self.assertEqual(eng.zones["external"]["direction"], lighting.RIGHT)
        self.assertEqual(pg.state["zones"]["external"]["profile"], "Personal")

    def test_builtin_profile(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.profile, "Wave Rainbow")
        eng = self.ctx.lighting
        z = eng.zones["external"]
        self.assertEqual((z["motion"], z["speed"], z["direction"], z["colors"]),
                         (lighting.WAVE, 24, lighting.LEFT, RAINBOW7))
        self.assertEqual(pg.motion.currentText(), lighting.WAVE)
        self.assertTrue(pg.colors_w.isVisibleTo(pg))                  # a Wave's colours
        want = lighting.frame(lighting.WAVE, RAINBOW7, 10, eng.time_of("external"), 24)
        self.assertEqual(self.last_leds("external", 10), want)
        self.assertEqual(self.ctx.settings["lighting"]["zones"]["external"]["profile"],
                         "Wave Rainbow")
        self.settle_throttle()
        pick(pg.profile, "Solo Orange")
        self.assertEqual(self.colors_written(lighting.EXTERNAL)[-1][:30], bytes([0xfc, 0x5e, 0]) * 10)

    def test_profile_per_zone(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.profile, "Wave Fire")
        z = pg.state["zones"]["internal"]
        self.assertEqual(z["colors"], ["#fa3300", "#fa3300", "#ff0000", "#fa7e0c", "#fa330c"])
        self.assertEqual(pg.state["zones"]["external"]["motion"], lighting.CYCLE)   # untouched
        self.assertEqual(len(pg.chips), 5)

    def test_personal_comes_back(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        pg._color_picked("#123456")
        self.settle_throttle()
        pick(pg.profile, "Wave Blue")
        self.settle_throttle()
        pick(pg.profile, "Personal")
        z = pg.state["zones"]["internal"]
        self.assertEqual((z["motion"], z["colors"]), (lighting.SOLO, ["#123456"]))

    def test_fixed_colour_slots(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        for motion, k in ((lighting.SOLO, 1), (lighting.MOOD, 5), (lighting.WAVE, 5),
                          (lighting.PULSATE, 5)):
            pick(pg.motion, motion)
            self.assertEqual(len(pg.chips), k, motion)
        self.zone(pg, lighting.EXTERNAL)
        for motion, k in ((lighting.SOLO, 1), (lighting.MOOD, 7), (lighting.WAVE, 7),
                          (lighting.PULSATE, 7)):
            pick(pg.motion, motion)
            self.assertEqual(len(pg.chips), k, motion)
        for motion in (lighting.CYCLE, lighting.AURORA):           # their own colours
            pick(pg.motion, motion)
            self.assertFalse(pg.colors_w.isVisibleTo(pg), motion)
            self.assertFalse(pg.editor_w.isVisibleTo(pg), motion)

    def test_each_motion_keeps_its_colours(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.assertEqual(pg.state["zones"]["external"]["colors"], ["#0000ff"])     # a fresh Solo
        pg._color_picked("#123456")
        pick(pg.motion, lighting.MOOD)
        z = pg.state["zones"]["external"]
        self.assertEqual(z["colors"], lighting.GROUP_COLORS["external"])
        pg.chips[2].click()
        pg._color_picked("#abcdef")
        pick(pg.motion, lighting.SOLO)
        self.assertEqual(z["colors"], ["#123456"])
        pick(pg.motion, lighting.MOOD)
        self.assertEqual(z["colors"][2], "#abcdef")
        saved = lighting.load_state(self.ctx.settings)["zones"]["external"]
        self.assertEqual(saved["memory"][lighting.SOLO]["colors"], ["#123456"])

    def test_profile_colour_with_alpha(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.profile, "Mood Yellow")
        self.assertEqual(pg.hex.text(), "#c0a310")             # as the LEDs show it
        a, b = (0xc0, 0xa3, 0x10), (0xc0, 0x60, 0x10)
        self.assertEqual(self.last_leds("external", 10), [a, a, b, b, b, a, a, a, a, a])
        self.settle_throttle()
        pg.brightness.setValue(50)                               # alpha, then brightness
        self.assertEqual(self.last_leds("external", 1), [(0x60, 0x52, 0x08)])


class OursCountResetTest(OursCase):
    def test_count_resets_a_personal_look(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.SOLO)
        pg._color_picked("#123456")
        pick(pg.motion, lighting.WAVE)
        pick(pg.speed, "Fast")
        pick(pg.direction, lighting.BOUNCE)
        self.settle_throttle()
        pg.count.setValue(30)
        z = pg.state["zones"]["external"]
        self.assertEqual((z["motion"], z["speed"], z["direction"], z["memory"]),
                         (lighting.CYCLE, None, lighting.LEFT, {}))
        self.assertEqual((z["profile"], z["personal"]["motion"]), ("Personal", lighting.CYCLE))
        self.assertEqual(z["count"], 30)
        self.assertEqual(self.ctx.lighting.zones["external"]["motion"], lighting.CYCLE)
        pick(pg.motion, lighting.SOLO)
        self.assertEqual(z["colors"], ["#0000ff"])               # forgotten
        self.assertEqual(pg.state["zones"]["internal"]["memory"], {})    # the other zone: as was

    def test_count_reapplies_the_profile(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.profile, "Wave Fire")
        self.settle_throttle()
        pg.count.setValue(14)
        z = pg.state["zones"]["external"]
        self.assertEqual((z["profile"], z["motion"], z["speed"]), ("Wave Fire", lighting.WAVE, 120))
        self.assertEqual(z["personal"]["motion"], lighting.WAVE)
        self.assertEqual(self.mixer.get(L["external_count"]), 14)


class OursProfileTest(OursCase):
    def test_save_and_delete(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.PULSATE)
        with mock.patch.object(lighting.QInputDialog, "getText", return_value=("Mine", True)):
            pg.add_profile.click()
        saved = self.ctx.settings["lighting"]["profiles"]
        self.assertEqual([p["name"] for p in saved], ["Mine"])
        self.assertEqual(saved[0]["motion"], lighting.PULSATE)
        self.assertEqual(pg.profile.currentText(), "Mine")
        self.assertTrue(pg.del_profile.isEnabled())
        with mock.patch.object(lighting.QMessageBox, "question",
                               return_value=lighting.QMessageBox.Yes):
            pg.del_profile.click()
        self.assertEqual(self.ctx.settings["lighting"]["profiles"], [])
        self.assertNotIn("Mine", items(pg.profile))
        self.assertEqual(pg.profile.currentText(), "Personal")

    def test_builtin_name_refused(self):
        pg = self.open()
        with mock.patch.object(lighting.QInputDialog, "getText", return_value=("Wave Blue", True)), \
                mock.patch.object(lighting.QMessageBox, "warning") as warn:
            pg.add_profile.click()
        warn.assert_called_once()
        self.assertEqual(pg.state["profiles"], [])

    def test_remembered_zone_and_profile(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.profile, "Mood Yellow")
        st = lighting.load_state(self.ctx.settings)
        self.assertEqual(st["zone"], lighting.EXTERNAL)
        self.assertEqual(st["zones"]["external"]["profile"], "Mood Yellow")
        self.assertEqual(st["zones"]["external"]["colors"],
                         lighting.builtin("Mood Yellow")["external"]["colors"])


class OursNoWriteTest(OursCase):
    def test_fresh_settings_run_nothing(self):
        self.assertEqual(self.ctx.lighting.zones, {})       # not the factory Cycle
        self.ctx.lighting.resume()
        self.assertEqual(self.mixer.writes, [])

    def test_nothing_written_on_open_or_refresh(self):
        pg = self.page(lighting.LightingPage)
        pg.refresh()
        self.mixer.external(L["external_count"], 12)
        S.process()
        pg.refresh()
        self.window()
        self.ctx.lighting.resume()
        S.process(lighting.WRITE_MS + 40)
        self.assertEqual(self.mixer.writes, [])
        self.assertEqual(pg.state["zones"]["external"]["count"], 12)
        self.assertEqual(pg.state["zones"]["external"]["motion"], lighting.CYCLE)  # no reset


class Driver0151Case(OursCase):
    """Driver 0.15.1 with ae5_led=1: LED Switch, AE-5 On-Card LEDs and LED
    Brightness; no zone switch and no strip: the kit's fake card (kit 0.9.0)."""
    kit_leds = True


class Driver0151Test(Driver0151Case):
    def test_shown_with_the_card_leds_only(self):
        self.assertTrue(window.page_offered(lighting_entry(), self.ctx.card))
        pg = self.open()
        self.assertFalse(pg.zone_pick.isVisibleTo(pg))
        self.assertEqual(pg.zone(), lighting.INTERNAL)
        self.assertEqual([c for c, _ in pg.preview.rows], ["Card LEDs"])
        self.assertFalse(pg.zone_switch.isVisibleTo(pg))
        self.assertFalse(pg.count_w.isVisibleTo(pg))
        for w in (pg.master, pg.motion_w, pg.brightness_w):          # Cycle: no colours to edit
            self.assertTrue(w.isVisibleTo(pg), w)

    def test_brightness_is_the_drivers(self):
        pg = self.open()
        pick(pg.motion, lighting.SOLO)
        self.settle_throttle()
        pg._color_picked("#c86420")
        self.settle_throttle()
        pg.brightness.setValue(50)
        self.settle_throttle()
        self.assertEqual(self.mixer.get(L["brightness"]), 50)
        self.assertEqual(self.last_leds("internal", 5), [(200, 100, 32)] * 5)   # not dimmed twice

    def test_brightness_read_from_the_card(self):
        self.mixer.external(L["brightness"], 30)
        S.process()
        pg = self.open()
        pg.refresh()
        self.assertEqual(pg.state["zones"]["internal"]["brightness"], 30)
        self.assertEqual(pg.brightness.value(), 30)

    def test_master(self):
        pg = self.open()
        pg.master.setChecked(False)
        self.settle_throttle()
        self.assertIn((L["master"], False), self.mixer.writes)

    def test_nothing_written_on_open_or_start(self):
        self.ctx.lighting.resume()
        pg = self.page(lighting.LightingPage)
        pg.refresh()
        S.process(lighting.WRITE_MS + 40)
        self.assertEqual(self.mixer.writes, [])


class Driver0151NoOptionTest(OursCase):
    """Driver 0.15.1 without ae5_led=1: no LED controls, no page."""
    leds = False

    def test_hidden(self):
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        self.assertIn("ae5_led=1", lighting.NO_DRIVER_CONTROLS)


class OursCountBelowRangeTest(OursCase):
    """A strip count below 10 on the card (another tool's): set to 10, the
    count the page and its frames use."""

    def setup_card(self):
        super().setup_card()
        for spec in S.MIXER_SPEC[0]:
            if spec["name"] == L["external_count"]:
                spec["value"] = 5

    def test_card_set_to_the_lowest(self):
        pg = self.zone(self.page(lighting.LightingPage), lighting.EXTERNAL)
        S.process()
        self.assertEqual(self.mixer.get(L["external_count"]), lighting.COUNT_RANGE[0])
        self.assertEqual(pg.count.value(), lighting.COUNT_RANGE[0])


    def test_not_written_by_just_starting_the_app(self):
        self.ctx.lighting.resume()
        S.process(lighting.WRITE_MS + 40)
        self.assertEqual(self.mixer.get(L["external_count"]), 5)


class OursQuickChangesTest(OursCase):
    """Two changes inside one write interval: the card's echo of the first
    write must not undo the second (the read-back waits for the burst)."""

    def test_two_quick_count_clicks(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.count_up.click()                     # 10 -> 11: written at once
        pg.count_up.click()                     # 11 -> 12: due after WRITE_MS
        S.process(lighting.WRITE_MS + 200)
        self.assertEqual(self.mixer.get(L["external_count"]), 12)
        self.assertEqual(pg.count.value(), 12)

    def test_zone_switch_then_master(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.zone_switch.setChecked(False)        # written at once
        pg.master.setChecked(False)             # due after WRITE_MS
        S.process(lighting.WRITE_MS + 200)
        self.assertFalse(self.mixer.get(L["master"]))
        self.assertFalse(pg.master.isChecked())

    def test_card_change_after_the_burst_is_read(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.count_up.click()
        S.process(lighting.WRITE_MS + 200)
        self.mixer.external(L["external_count"], 30)
        S.process()
        self.assertEqual(pg.count.value(), 30)


class OursEngineTest(OursCase):
    def run_motion(self, motion, zone=lighting.EXTERNAL):
        pg = self.zone(self.open(), zone)
        pick(pg.motion, motion)
        self.mixer.writes.clear()
        return pg

    def frames(self, ticks, zone=lighting.EXTERNAL, dt=0.05):
        """`ticks` ticks, the clock `dt` on before each."""
        for _ in range(ticks):
            self.clock.advance(dt)
            self.ctx.lighting.tick()
        return self.colors_written(zone)

    def show(self, zone, motion, n, speed=None, colors=(), direction=lighting.LEFT, scale=100):
        self.ctx.lighting.show(zone, {"motion": motion, "speed": speed, "direction": direction,
                                      "colors": list(colors), "n": n, "scale": scale})

    def test_wave_moves(self):
        self.run_motion(lighting.WAVE)
        frames = self.frames(3)
        self.assertEqual(len(frames), 3)
        self.assertEqual(len(set(frames)), 3)

    def test_cycle_moves(self):
        self.run_motion(lighting.CYCLE, lighting.INTERNAL)
        frames = self.frames(3, lighting.INTERNAL, dt=0.2)
        self.assertEqual(len(set(frames)), 3)
        tab = lighting.hue_table(5)
        self.assertEqual(self.leds_of(frames[-1]), [tab[(3 - k) % 5] for k in range(5)])

    def test_solo_still(self):
        self.run_motion(lighting.SOLO)
        self.assertEqual(self.frames(5), [])           # nothing to send again
        self.assertEqual(self.ctx.lighting.animating(), [])
        self.assertIsNone(self.ctx.lighting.next_delay())

    def test_mood_still(self):
        self.run_motion(lighting.MOOD)
        self.assertEqual(self.frames(5), [])
        self.assertEqual(self.ctx.lighting.animating(), [])

    def test_every_motion_renders(self):
        for m in lighting.MOTIONS:
            for n in (1, 5, 10, 100):
                for d in lighting.DIRECTIONS:
                    for t in (0.0, 1.7, 33.3):
                        leds = lighting.frame(m, RAINBOW7, n, t, 240, d)
                        self.assertEqual(len(leds), n)
                        self.assertTrue(all(0 <= v <= 255 for c in leds for v in c))

    def test_stops_on_master_off(self):
        pg = self.run_motion(lighting.WAVE)
        self.settle_throttle()
        pg.master.setChecked(False)
        self.mixer.writes.clear()
        self.assertEqual(self.frames(3), [])

    def test_stops_on_zone_off(self):
        pg = self.run_motion(lighting.WAVE)
        self.settle_throttle()
        pg.zone_switch.setChecked(False)
        self.mixer.writes.clear()
        self.assertEqual(self.frames(3), [])

    def test_runs_without_the_page(self):
        pg = self.run_motion(lighting.WAVE)
        w = pg.window()
        w.go(0)
        S.process()
        self.assertEqual(len(self.frames(2)), 2)

    def test_stops_when_the_card_goes(self):
        self.run_motion(lighting.WAVE)
        self.ctx.card.connection_changed.emit(False)
        self.assertEqual(self.frames(2), [])

    def test_stops_on_close(self):
        pg = self.run_motion(lighting.WAVE)
        pg.window().close()
        self.assertEqual(self.ctx.lighting.zones, {})

    def test_brightness_and_alpha_in_the_frames(self):
        self.show("external", lighting.SOLO, 10, colors=["#c86420"], scale=50)
        self.assertEqual(self.colors_written("external")[-1][:3], bytes([100, 50, 16]))
        self.show("external", lighting.SOLO, 10, colors=["#7f09f207"], scale=100)
        self.assertEqual(self.colors_written("external")[-1][:3], bytes([4, 0x79, 3]))
        self.show("external", lighting.SOLO, 10, colors=["#7f09f207"], scale=50)
        self.assertEqual(self.colors_written("external")[-1][:3], bytes([2, 61, 2]))

    def test_frames_not_signalled(self):
        self.run_motion(lighting.WAVE)
        heard = []
        self.ctx.card.changed.connect(heard.append)
        self.frames(3)
        S.process(20)
        self.assertNotIn(L["external_colors"], heard)
        self.mixer.external(L["external_count"], 20)       # the rest still are
        S.process(20)
        self.assertIn(L["external_count"], heard)

    def test_next_frame_on_the_motions_tick(self):
        eng = self.ctx.lighting
        self.show("internal", lighting.CYCLE, 5)                # P 1000: a step every 200 ms
        self.assertEqual(eng.next_delay(), 200)
        self.clock.advance(0.03)
        self.assertEqual(eng.next_delay(), 170)
        self.show("internal", lighting.AURORA, 5)               # 50 ms ticks
        self.assertEqual(eng.next_delay(), 50)
        self.show("internal", lighting.CYCLE, 5, speed=50)      # 1200 / 5
        self.show("external", lighting.CYCLE, 10, speed=50)     # 1200 / 10: the sooner
        self.assertEqual(eng.next_delay(), 120)
        eng.stop()
        self.assertIsNone(eng.next_delay())

    def test_at_most_20_frames_a_second(self):
        eng = self.ctx.lighting
        self.show("internal", lighting.PULSATE, 5)              # a 25 ms tick
        self.assertEqual(eng.tick_of("internal"), 25)
        self.assertEqual(eng.next_delay(), lighting.MIN_FRAME_MS)
        self.show("internal", lighting.CYCLE, 5)
        self.show("external", lighting.CYCLE, 100, speed=240)   # 2 ms steps
        self.assertEqual(eng.next_delay(), 50)

    def test_timer_set_to_the_next_frame(self):
        eng = self.ctx.lighting
        eng.autorun = True
        try:
            self.show("internal", lighting.CYCLE, 5)
            self.assertTrue(eng.timer.isActive())
            self.assertTrue(eng.timer.isSingleShot())
            self.assertEqual(eng.timer.interval(), 201)         # just past the tick
            self.show("internal", lighting.SOLO, 5, colors=["#ff0000"])
            self.assertFalse(eng.timer.isActive())
        finally:
            eng.autorun = False
            eng.stop()

    def test_wall_clock_not_ticks(self):
        """A late tick shows the frame for the time it is, not the next one."""
        self.run_motion(lighting.WAVE)
        eng = self.ctx.lighting
        self.clock.advance(0.73)                        # a tick ~14 frames late
        eng.tick()
        z = eng.zones["external"]
        want = lighting.frame(lighting.WAVE, z["colors"], 10, 0.73)
        self.assertEqual(self.last_leds("external", 10), want)

    def test_starts_from_black_and_carries_on(self):
        pg = self.run_motion(lighting.WAVE)
        eng = self.ctx.lighting
        self.assertEqual(eng.time_of("external"), 0.0)
        self.settle_throttle()
        self.clock.advance(0.4)
        pick(pg.speed, "Fast")                          # not a new motion: no restart
        self.assertAlmostEqual(eng.time_of("external"), 0.4)
        self.settle_throttle()
        pick(pg.motion, lighting.PULSATE)               # a new one starts dark
        self.assertEqual(eng.time_of("external"), 0.0)
        self.assertEqual(self.last_leds("external", 10), [(0, 0, 0)] * 10)

    def test_unchanged_frames_not_sent(self):
        self.show("internal", lighting.CYCLE, 5)
        self.mixer.writes.clear()
        self.assertEqual(self.frames(3, lighting.INTERNAL, dt=0.06), [])    # 0.18 s: one step
        self.assertEqual(len(self.frames(1, lighting.INTERNAL, dt=0.04)), 1)  # 0.22 s: the next


class OursResumeTest(OursCase):
    stored = {"on": True, "zone": "external",
              "zones": {"external": {"on": True, "profile": "Wave Fire", "motion": "Wave",
                                     "speed": "Fast", "direction": "Forward",
                                     "colors": ["#ff0000", "#ffa000"], "brightness": 100,
                                     "count": 10}}}

    def test_a_motion_resumes(self):
        # at start: the strip's kept Wave; not the card's LEDs (nothing kept: the factory's)
        self.assertEqual(self.ctx.lighting.animating(), ["external"])
        self.ctx.lighting.stop()
        self.ctx.lighting.resume()
        self.assertEqual(self.ctx.lighting.animating(), ["external"])
        self.assertTrue(self.colors_written("external"))
        z = self.ctx.lighting.zones["external"]
        self.assertEqual((z["speed"], z["direction"]), (160, lighting.LEFT))   # the 0.30 app's

    def test_not_with_the_strip_off(self):
        self.mixer.values[L["external_switch"]] = False
        self.ctx.lighting.stop()
        self.mixer.writes.clear()
        self.ctx.lighting.resume()
        self.assertEqual(self.ctx.lighting.zones, {})
        self.assertEqual(self.mixer.writes, [])


class OursStoredSoloTest(OursCase):
    stored = {"on": True, "zones": {"internal": {"motion": "Solo", "colors": ["#00ff00"]}}}

    def test_solo_never_written_by_starting(self):
        self.ctx.lighting.resume()
        pg = self.open()
        pg.refresh()
        self.assertEqual(self.mixer.writes, [])
        self.assertEqual(pg.state["zones"]["internal"]["colors"], ["#00ff00"])


class StateTest(unittest.TestCase):
    def settings(self, saved):
        return {"lighting": saved}

    def test_factory_default(self):
        for zone in lighting.ZONES:
            z = lighting.default_zone(zone)
            self.assertEqual((z["motion"], z["speed"], z["direction"]),
                             (lighting.CYCLE, None, lighting.LEFT))
            self.assertEqual(lighting.period(z["speed"]), 1000)
        self.assertEqual(lighting.default_zone("external")["count"], 10)

    def test_old_settings(self):
        st = lighting.load_state(self.settings({"zones": {
            "internal": {"motion": "Rainbow", "speed": "Normal", "direction": "Forward",
                         "colors": ["#ff0000"]},
            "external": {"motion": "Wave", "speed": "Slower", "direction": "Reverse",
                         "colors": ["#ff0000", "#00ff00"]}}}))
        i, e = st["zones"]["internal"], st["zones"]["external"]
        self.assertEqual((i["motion"], i["speed"], i["direction"]), (lighting.WAVE, 24, lighting.LEFT))
        self.assertEqual((e["motion"], e["speed"], e["direction"]), (lighting.WAVE, 50, lighting.RIGHT))

    def test_keeps_alpha_and_memory(self):
        saved = {"zones": {"external": {"motion": "Mood", "speed": None,
                                        "colors": ["#C8F5D014", "#ff0000"],
                                        "memory": {"Solo": {"colors": ["#123456"], "speed": None},
                                                   "Wave": {"colors": [], "speed": 90},
                                                   "Bogus": {}}}}}
        z = lighting.load_state(self.settings(saved))["zones"]["external"]
        self.assertEqual(z["colors"], ["#c8f5d014", "#ff0000"])
        self.assertEqual(set(z["memory"]), {"Solo", "Wave"})
        self.assertEqual(z["memory"]["Wave"]["speed"], 90)


# =====================================================================================
# the motions themselves (frame()), against values worked out from their rules
DEFAULTS5 = lighting.GROUP_COLORS["internal"]
DEFAULTS7 = lighting.GROUP_COLORS["external"]
I, E = lighting.INTERNAL, lighting.EXTERNAL
BLACK = (0, 0, 0)
EPS = 0.0001        # a little past a tick's start


def rgbs(cols):
    return [lighting.rgb(c) for c in cols]


class FadeTest(unittest.TestCase):
    def test_truncates_toward_zero(self):
        f = lighting.fade
        self.assertEqual(f((0, 0, 0), (255, 255, 255), 1, 4), (63, 63, 63))
        self.assertEqual(f((255, 255, 255), (0, 0, 0), 1, 4), (192, 192, 192))   # not 191
        self.assertEqual(f((1, 6, 146), (6, 179, 146), 10, 20), (3, 92, 146))
        self.assertEqual(f((10, 20, 30), (200, 0, 7), 0, 20), (10, 20, 30))
        self.assertEqual(f((10, 20, 30), (200, 0, 7), 20, 20), (200, 0, 7))
        for a, b, j, n in (((7, 200, 3), (250, 1, 99), 3, 20), ((255, 0, 128), (0, 255, 1), 3, 4)):
            self.assertEqual(f(a, b, j, n), tuple(x + int((y - x) * j / n) for x, y in zip(a, b)))


class SpeedTest(unittest.TestCase):
    def test_periods(self):
        want = {"Slowest": 6000, "Slower": 1200, "Slow": 666, "Normal": 480, "Fast": 375,
                "Faster": 300, "Fastest": 250}
        self.assertEqual({s: lighting.period(b) for s, b in lighting.SPEED_BPM.items()}, want)
        self.assertEqual(lighting.period(None), 1000)
        self.assertEqual(lighting.period(24), 2500)
        self.assertEqual(lighting.period(84), 714)

    def test_six_offered(self):
        self.assertEqual(lighting.SPEEDS, ("Slower", "Slow", "Normal", "Fast", "Faster", "Fastest"))
        self.assertIn("Slowest", lighting.SPEED_BPM)
        self.assertEqual(lighting.speed_label(None), "Default")
        self.assertEqual(lighting.speed_label(125), "Normal")
        self.assertEqual(lighting.speed_label(10), "10 bpm")


class AlphaBrightnessTest(unittest.TestCase):
    def test_alpha_rounded(self):
        self.assertEqual(lighting.with_alpha("#7f09f207"), (4, 0x79, 3))          # Wave Green
        self.assertEqual(lighting.shown("#c8f5d014"), "#c0a310")                  # Mood Yellow
        self.assertEqual(lighting.shown("#c8f57a14"), "#c06010")
        self.assertEqual(lighting.with_alpha("#ff123456"), (0x12, 0x34, 0x56))
        self.assertEqual(lighting.color_name("#FF123456"), "#123456")
        self.assertEqual(lighting.color_name("#7F09F207"), "#7f09f207")

    def test_brightness_rounded_halves_up(self):
        self.assertEqual(lighting.scaled((200, 100, 32), 50), (100, 50, 16))
        self.assertEqual(lighting.scaled((1, 3, 5), 50), (1, 2, 3))
        self.assertEqual(lighting.scaled((255, 255, 255), 0), (0, 0, 0))
        self.assertEqual(lighting.scaled((255, 128, 7), 100), (255, 128, 7))

    def test_alpha_in_every_motion(self):
        self.assertEqual(lighting.frame(lighting.SOLO, ["#7f09f207"], 3), [(4, 0x79, 3)] * 3)
        lit = lighting.frame(lighting.PULSATE, ["#7f09f207"] * 5, 5, 0.5, zone=I)    # full
        self.assertEqual(lit, [(4, 0x79, 3)] * 5)


class SoloTest(unittest.TestCase):
    def test_all_leds_one_colour(self):
        self.assertEqual(lighting.frame(lighting.SOLO, ["#fc5e00"], 10), [(0xfc, 0x5e, 0)] * 10)
        self.assertEqual(lighting.frame(lighting.SOLO, DEFAULTS5, 5, 2.0, 240, zone=I),
                         [(255, 0, 0)] * 5)                        # only its one colour
        self.assertEqual(lighting.in_use(lighting.SOLO, [], I), ["#0000ff"])      # a fresh one

    def test_solo_orange(self):
        p = lighting.builtin("Solo Orange")
        for zone in lighting.ZONES:
            self.assertEqual((p[zone]["motion"], p[zone]["colors"]), (lighting.SOLO, ["#fc5e00"]))


class MoodTest(unittest.TestCase):
    def test_card_one_colour_per_led(self):
        self.assertEqual(lighting.frame(lighting.MOOD, [], 5, zone=I), rgbs(DEFAULTS5))

    def test_strip_seven_groups(self):
        c = rgbs(DEFAULTS7)
        self.assertEqual(lighting.frame(lighting.MOOD, DEFAULTS7, 10, zone=E), c + [c[6]] * 3)
        want23 = [x for x in c for _ in range(3)] + [c[6]] * 2     # 7 x 3, the last gets 2 more
        self.assertEqual(lighting.frame(lighting.MOOD, DEFAULTS7, 23, zone=E), want23)

    def test_static(self):
        self.assertEqual(lighting.frame(lighting.MOOD, DEFAULTS7, 10, 0.0),
                         lighting.frame(lighting.MOOD, DEFAULTS7, 10, 9.9, 240))
        self.assertIsNone(lighting.motion_tick(lighting.MOOD, 10))


class CycleTest(unittest.TestCase):
    CARD = [(255, 0, 0), (204, 255, 0), (0, 255, 102), (0, 102, 255), (204, 0, 255)]
    STRIP = [(255, 0, 0), (255, 255, 0), (0, 255, 0), (0, 255, 255), (0, 0, 255), (255, 0, 255)]

    def cycle(self, n, t, speed=None):
        return lighting.frame(lighting.CYCLE, ["#123456"], n, t, speed)

    def test_tables(self):
        self.assertEqual(lighting.hue_table(5), self.CARD)
        self.assertEqual(lighting.hue_table(10), self.STRIP)
        self.assertEqual(len(lighting.hue_table(23)), 18)

    def test_card_200ms_hard_steps(self):
        H = self.CARD
        self.assertEqual(lighting.motion_tick(lighting.CYCLE, 5), 200)
        self.assertEqual(self.cycle(5, 0.0), [H[0], H[4], H[3], H[2], H[1]])
        self.assertEqual(self.cycle(5, 0.199), [H[0], H[4], H[3], H[2], H[1]])
        self.assertEqual(self.cycle(5, 0.2 + EPS), [H[1], H[0], H[4], H[3], H[2]])
        self.assertEqual(self.cycle(5, 1.0 + EPS), self.cycle(5, EPS))      # P: one loop
        for i in range(50):                                                 # no fades
            self.assertTrue(set(self.cycle(5, i * 0.037)) <= set(H))

    def test_strip_starts_then_runs_from_led0(self):
        H = self.STRIP
        self.assertEqual(lighting.motion_tick(lighting.CYCLE, 10), 100)
        # the start: the table laid back from LED9, LED0 already one step on
        self.assertEqual(self.cycle(10, 0.0), [H[i] for i in (0, 3, 2, 1, 0, 5, 4, 3, 2, 1)])
        # step 12: LED k shows hue (12 - k) mod 6, falling along the strip
        self.assertEqual(self.cycle(10, 1.2 + EPS), [H[(12 - k) % 6] for k in range(10)])
        self.assertEqual(self.cycle(10, 1.3 + EPS)[0], H[1])
        self.assertEqual(self.cycle(10, 1.3 + EPS)[1:], self.cycle(10, 1.2 + EPS)[:9])

    def test_step_is_p_over_n(self):
        self.assertEqual(lighting.motion_tick(lighting.CYCLE, 5, 240), 50)
        self.assertEqual(lighting.motion_tick(lighting.CYCLE, 10, 90), 66)
        self.assertEqual(lighting.motion_tick(lighting.CYCLE, 23, 125), 20)
        self.assertEqual(self.cycle(5, 0.049, 240), self.cycle(5, 0.0, 240))
        self.assertNotEqual(self.cycle(5, 0.05, 240), self.cycle(5, 0.0, 240))


class WaveTest(unittest.TestCase):
    P5 = rgbs(DEFAULTS5)

    def wave(self, t, direction=lighting.LEFT, n=5, colors=DEFAULTS5, speed=None, zone=I):
        return lighting.frame(lighting.WAVE, colors, n, t, speed, direction, zone)

    def test_timing(self):
        wt = lighting.wave_timing
        self.assertEqual(wt(5, 1000), (50, 3))          # a 200 ms step: 3 fades between
        self.assertEqual(wt(10, 1000), (50, 1))         # 100 ms: 1
        self.assertEqual(wt(5, 6000), (120, 9))         # 1200 ms: 9
        self.assertEqual(wt(10, 250), (25, 0))          # 25 ms: none
        self.assertEqual(wt(5, 480), (48, 1))           # Normal on the card
        self.assertEqual(wt(5, 1000, True, 1), (62, 3))     # Bounce: P / (n - 1)
        self.assertEqual(wt(10, 1000, True, 1), (55, 1))

    def test_left_fills_from_led0(self):
        P, B = self.P5, BLACK
        self.assertEqual(self.wave(0.0), [B] * 5)                        # starts dark
        self.assertEqual(self.wave(0.05 + EPS), [P[0], B, B, B, B])
        # in between: every LED a quarter toward the one before it (LED0: LED4)
        self.assertEqual(self.wave(0.10 + EPS), [(192, 0, 0), (63, 0, 0), B, B, B])
        self.assertEqual(self.wave(0.25 + EPS), [P[1], P[0], B, B, B])

    def test_left_steady(self):
        P = self.P5
        self.assertEqual(self.wave(1.25 + EPS), [P[1], P[0], P[4], P[3], P[2]])    # 7 fed
        self.assertEqual(self.wave(1.35 + EPS)[0], (128, 255, 0))          # half to LED4's
        for q in range(40):                                                # a loop is P
            t = 1.25 + 0.05 * q + EPS
            self.assertEqual(self.wave(t + 1.0), self.wave(t), q)

    def test_right_enters_at_the_end(self):
        P, B = self.P5, BLACK
        self.assertEqual(self.wave(0.05 + EPS, lighting.RIGHT), [B, B, B, B, P[0]])
        self.assertEqual(self.wave(1.25 + EPS, lighting.RIGHT), [P[2], P[3], P[4], P[0], P[1]])
        # in between: toward the LED after it (LED4: LED0)
        self.assertEqual(self.wave(1.30 + EPS, lighting.RIGHT)[4],
                         lighting.fade(P[1], P[2], 1, 4))

    def test_bounce(self):
        P = self.P5
        t = lambda q: q * 0.062 + EPS                    # 62 ms ticks, 4 a step
        self.assertEqual(self.wave(0.0, lighting.BOUNCE), P)          # the colours, as laid
        self.assertEqual(self.wave(t(1), lighting.BOUNCE)[1], lighting.fade(P[1], P[0], 1, 4))
        self.assertEqual(self.wave(t(4), lighting.BOUNCE), [P[4], P[0], P[1], P[2], P[3]])
        self.assertEqual(self.wave(t(16), lighting.BOUNCE), [P[1], P[2], P[3], P[4], P[0]])
        # then back: fades toward the LED after, and moves down
        self.assertEqual(self.wave(t(17), lighting.BOUNCE)[0], lighting.fade(P[1], P[2], 1, 4))
        self.assertEqual(self.wave(t(20), lighting.BOUNCE), [P[2], P[3], P[4], P[0], P[1]])
        self.assertEqual(self.wave(t(32), lighting.BOUNCE), P)
        self.assertEqual(self.wave(t(36), lighting.BOUNCE), self.wave(t(4), lighting.BOUNCE))

    def test_ice_blue_scanner(self):
        p = lighting.builtin("Wave Ice Blue")
        dot = lighting.rgb("#3091ad")
        cols = p["internal"]["colors"]
        t = lambda q: q * 0.062 + EPS
        for step in range(5):                                       # LED0 -> LED4
            leds = self.wave(t(4 * step), lighting.BOUNCE, colors=cols)
            self.assertEqual(leds.index(dot), step)
        self.assertEqual(self.wave(t(24), lighting.BOUNCE, colors=cols).index(dot), 2)  # back
        # the strip at 14 LEDs: a 2-LED dot, 12 steps each way
        strip = lighting.frame(lighting.WAVE, p["external"]["colors"], 14, 0.0, 60,
                               lighting.BOUNCE, E)
        self.assertEqual(strip[:3], [dot, dot, BLACK])
        self.assertEqual(lighting.motion_tick(lighting.WAVE, 14, 60, lighting.BOUNCE, E), 41)

    def test_strip_layout(self):
        c = rgbs(DEFAULTS7)
        full = lighting.frame(lighting.WAVE, DEFAULTS7, 10, 0.0, None, lighting.BOUNCE, E)
        self.assertEqual(full, c + [c[6]] * 3)          # the 7 colours over 10 LEDs

    def test_speed_sets_the_loop(self):
        # Wave Rainbow: 24 bpm, a 2.5 s loop
        p = lighting.builtin("Wave Rainbow")["internal"]
        f = lambda t: lighting.frame(lighting.WAVE, p["colors"], 5, t, p["speed"], zone=I)
        self.assertEqual(lighting.motion_tick(lighting.WAVE, 5, 24), 50)     # 500 ms / 10
        for t in (3.0 + EPS, 4.21, 6.66):
            self.assertEqual(f(t + 2.5), f(t))
        self.assertNotEqual(f(3.0 + EPS + 1.25), f(3.0 + EPS))


class PulsateTest(unittest.TestCase):
    P5 = rgbs(DEFAULTS5)

    def pulse(self, t, speed=None):
        return lighting.frame(lighting.PULSATE, DEFAULTS5, 5, t, speed, zone=I)

    def level(self, t, speed=None, half=20):
        r = self.pulse(t, speed)[0][0]
        return next(k for k in range(half + 1) if 255 * k // half == r)

    def test_tick(self):
        tick = lambda bpm: lighting.motion_tick(lighting.PULSATE, 5, bpm)
        self.assertEqual(tick(None), 25)
        self.assertEqual(tick(90), 21)              # 666 mod 15 + 15
        self.assertEqual(tick(125), 15)
        self.assertEqual(tick(240), 25)
        self.assertEqual(tick(30), 20)              # Pulsate Red

    def test_21_levels_in_one_second(self):
        levels = [self.level(q * 0.025 + EPS) for q in range(40)]
        self.assertEqual(levels, list(range(20)) + list(range(20, 0, -1)))
        self.assertEqual(self.pulse(0.0), [BLACK] * 5)                  # starts dark
        self.assertEqual(self.pulse(0.5 + EPS), self.P5)                # full mid-pulse
        self.assertEqual(self.pulse(1.0 + EPS), [BLACK] * 5)            # one pulse: P
        self.assertEqual(self.pulse(0.024), [BLACK] * 5)

    def test_slow_pulse(self):
        # Slow: 21 ms x 15 levels up, 15 down = 630 ms
        self.assertEqual(self.level(15 * 0.021 + EPS, 90, 15), 15)
        self.assertEqual(self.pulse(0.630 + EPS, 90), [BLACK] * 5)
        self.assertNotEqual(self.pulse(0.609 + EPS, 90), [BLACK] * 5)

    def test_each_led_its_own_colour(self):
        t = 10 * 0.025 + EPS                                             # level 10
        self.assertEqual(self.pulse(t), [tuple(v * 10 // 20 for v in c) for c in self.P5])
        self.assertEqual(self.pulse(t)[4], (69, 0, 127))


class AuroraTest(unittest.TestCase):
    DB, dB, TL, GR = (1, 6, 146), (6, 6, 98), (6, 179, 146), (9, 184, 65)
    Mg, MG, PU = (7, 145, 80), (133, 5, 138), (173, 24, 179)

    def aurora(self, t, n=5, colors=DEFAULTS5, speed=None):
        return lighting.frame(lighting.AURORA, colors, n, t, speed)

    def slot(self, i, n=5):
        return self.aurora(1.05 * i + EPS, n)

    def test_slot_timing(self):
        self.assertEqual(lighting.motion_tick(lighting.AURORA, 5, 240), 50)
        # P = 1000: 20 fades, then the next slot's colour: 21 ticks = 1.05 s
        self.assertEqual(self.aurora(1.0 + EPS), self.slot(1))
        self.assertEqual(self.aurora(1.05 + EPS), self.slot(1))           # held a tick more
        self.assertNotEqual(self.aurora(0.95 + EPS), self.slot(1))
        # Normal (480 ms): 11 ticks = 550 ms a slot
        self.assertEqual(self.aurora(0.55 + EPS, speed=125), self.slot(1))
        self.assertEqual(self.aurora(0.50 + EPS, speed=125), self.slot(1))
        self.assertNotEqual(self.aurora(0.45 + EPS, speed=125), self.slot(1))

    def test_follows_the_table(self):
        DB, dB, TL, GR, Mg, MG, PU = self.DB, self.dB, self.TL, self.GR, self.Mg, self.MG, self.PU
        self.assertEqual(self.slot(0), [DB, DB, dB, DB, DB])
        self.assertEqual(self.slot(1), [DB, TL, TL, TL, TL])
        self.assertEqual(self.slot(12), [MG, MG, TL, TL, TL])
        self.assertEqual(self.slot(18), [GR, MG, GR, GR, Mg])
        self.assertEqual(self.slot(23), [DB, MG, Mg, Mg, DB])
        for i in range(24):
            self.assertEqual(self.slot(i), lighting.AURORA_TABLE[i])

    def test_linear_fades(self):
        x = 1.05 * 2 + 0.5 + EPS                                 # slot 2, 500 of 1000 ms
        self.assertEqual(self.aurora(x)[0], (3, 92, 146))
        steps = {tuple(self.aurora(2.1 + q * 0.05 + EPS)[0]) for q in range(21)}
        self.assertEqual(len(steps), 21)

    def test_loop_and_no_black_start(self):
        self.assertEqual(self.aurora(0.0), [self.DB, self.DB, self.dB, self.DB, self.DB])
        for t in (0.3, 7.77, 20.0):
            self.assertEqual(self.aurora(t + 24 * 1.05), self.aurora(t))

    def test_ignores_the_colours(self):
        self.assertEqual(self.aurora(5.5, colors=["#ffffff"]), self.aurora(5.5))

    def test_columns_on_longer_strips(self):
        self.assertEqual(lighting.aurora_columns(5), [0, 1, 2, 3, 4])
        self.assertEqual(lighting.aurora_columns(10), [0, 0, 1, 1, 2, 2, 3, 3, 4, 4])
        self.assertEqual(lighting.aurora_columns(20), [c for c in range(5) for _ in range(4)])
        self.assertEqual(lighting.aurora_columns(26), [c for c in range(5) for _ in range(5)] + [4])
        strip = self.aurora(5.5, n=10)
        self.assertEqual(strip[::2], self.aurora(5.5))
        self.assertEqual(strip[1::2], self.aurora(5.5))


class ProfileTest(unittest.TestCase):
    # name: (motion, bpm, direction, the card's 5 colours as shown, the strip's 7 as shown)
    WANT = {
        "Wave Rainbow": (lighting.WAVE, 24, "Left", RAINBOW7[:5], RAINBOW7),
        "Solo Orange": (lighting.SOLO, None, None, ["#fc5e00"], ["#fc5e00"]),
        "Wave Ice Blue": (lighting.WAVE, 60, "Bounce", ["#3091ad"] + ["#000000"] * 4,
                          ["#3091ad"] + ["#000000"] * 6),
        "Pulsate Red": (lighting.PULSATE, 30, None, ["#f70904"] * 5, ["#f70904"] * 7),
        "Wave Fire": (lighting.WAVE, 120, "Left",
                      ["#fa3300", "#fa3300", "#ff0000", "#fa7e0c", "#fa330c"],
                      ["#fa3300", "#fa3300", "#ff0000", "#fa7e0c", "#fa330c", "#ff0000",
                       "#f57a14"]),
        "Wave Green": (lighting.WAVE, 24, "Left", ["#047903"] * 3 + ["#000000"] * 2,
                       ["#047903"] * 3 + ["#000000"] * 4),
        "Wave Blue": (lighting.WAVE, 84, "Left", ["#23ccf6"] + ["#000000"] * 4,
                      ["#23ccf6"] + ["#000000"] * 6),
        "Mood Yellow": (lighting.MOOD, None, None,
                        ["#c0a310", "#c0a310", "#c06010", "#c06010", "#c06010"],
                        ["#c0a310", "#c0a310", "#c06010", "#c06010", "#c06010", "#c0a310",
                         "#c0a310"]),
    }

    def test_the_eight(self):
        self.assertEqual([p["name"] for p in lighting.BUILTIN], list(self.WANT))
        for p in lighting.BUILTIN:
            motion, bpm, direction, card, strip = self.WANT[p["name"]]
            for zone, cols in ((I, card), (E, strip)):
                lk = lighting.profile_look(p, zone)
                self.assertEqual((lk["motion"], lk["speed"], lk["direction"]),
                                 (motion, bpm, direction), (p["name"], zone))
                self.assertEqual([lighting.shown(c) for c in lk["colors"]], cols, (p["name"], zone))

    def test_wave_green_keeps_its_alpha(self):
        self.assertEqual(lighting.builtin("Wave Green")["internal"]["colors"][0], "#7f09f207")

    def test_no_rainbow_motion(self):
        self.assertEqual(lighting.MOTIONS, ("Solo", "Aurora", "Mood", "Cycle", "Wave", "Pulsate"))
        self.assertFalse(hasattr(lighting, "CHASE"))

    def test_applied_per_zone(self):
        z = lighting.default_zone(E)
        lighting.apply_look(z, lighting.profile_look(lighting.builtin("Wave Ice Blue"), E), E)
        self.assertEqual((z["motion"], z["speed"], z["direction"]), (lighting.WAVE, 60, "Bounce"))
        self.assertEqual(len(z["colors"]), 7)


if __name__ == "__main__":
    unittest.main()


class MirrorCase(OursCase):
    def show(self, zone, motion, n):
        self.open()
        self.ctx.lighting.show(zone, {"motion": motion, "speed": None, "direction": lighting.LEFT,
                                      "colors": [], "n": n, "scale": 100})


class OriginalAE5MirrorTest(MirrorCase):
    """The original AE-5 (0x0051): the card's five LEDs are sent reversed,
    for every motion but Aurora; the strip never is."""
    plus = False

    def sent_and_shown(self, zone, motion, n):
        self.show(zone, motion, n)
        self.clock.advance(0.3)
        self.ctx.lighting.tick()
        return self.last_leds(zone, n), self.ctx.lighting.frame_of(zone)

    def test_card_leds_reversed(self):
        self.assertTrue(lighting.mirrored_card())
        for motion in (lighting.CYCLE, lighting.WAVE, lighting.PULSATE, lighting.MOOD):
            with self.subTest(motion):
                sent, shown = self.sent_and_shown(lighting.INTERNAL, motion, 5)
                self.assertEqual(sent, list(reversed(shown)))

    def test_aurora_not_reversed(self):
        sent, shown = self.sent_and_shown(lighting.INTERNAL, lighting.AURORA, 5)
        self.assertEqual(sent, shown)

    def test_strip_not_reversed(self):
        sent, shown = self.sent_and_shown(lighting.EXTERNAL, lighting.CYCLE, 10)
        self.assertEqual(sent, shown)


class PlusNotMirroredTest(MirrorCase):
    def test_card_leds_as_shown(self):
        self.assertFalse(lighting.mirrored_card())
        self.show(lighting.INTERNAL, lighting.CYCLE, 5)
        self.clock.advance(0.3)
        self.ctx.lighting.tick()
        self.assertEqual(self.last_leds(lighting.INTERNAL, 5),
                         self.ctx.lighting.frame_of(lighting.INTERNAL))
