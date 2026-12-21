"""Lighting (experimental): the AE-5 / AE-5 Plus LEDs.

On the kernel's ca0132 driver: the LED strip ("AE-5 LED Strip", 100 LEDs x
R,G,B bytes, and "AE-5 LED Strip Count"; newer kernels only), static
colours written only on the user's changes. Against the kit's fake ca0132
AE-5.

On our driver: the provisional LED controls (lighting.CONTROLS), added here
to the kit's fake AE-5 Plus (testing.ae5), and the app's motion engine,
driven by hand (tick()) instead of its timer, on a fake clock.

The motions (frame()) against their known timings at the "Normal" speed."""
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
        self.ctx.lighting.show(lighting.EXTERNAL, {"motion": lighting.WAVE, "speed": "Normal",
                                                   "direction": lighting.FORWARD,
                                                   "colors": lighting.RAINBOW, "n": 10,
                                                   "scale": None})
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
        self.assertEqual(items(pg.profile), ["Solo Orange", "Personal"])

    def test_static_user_profiles_only(self):
        pg = self.open()
        pg.state["profiles"] = [{"name": "Mine", "motion": lighting.GRADIENT, "speed": "Normal",
                                 "direction": lighting.FORWARD, "colors": ["#ff0000", "#00ff00"]},
                                {"name": "Waves", "motion": lighting.WAVE, "speed": "Normal",
                                 "direction": lighting.FORWARD, "colors": ["#ff0000"]}]
        pg.refresh()
        self.assertEqual(items(pg.profile), ["Solo Orange", "Personal", "Mine"])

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
        pg.state["zones"]["external"]["colors"] = ["#ff0000", "#0000ff"]
        pg.style._click(lighting.GRADIENT)
        leds = self.last_frame()
        n = self.mixer.get(COUNT)
        self.assertEqual(leds[0], (255, 0, 0))
        self.assertEqual(leds[n - 1], (0, 0, 255))
        self.assertNotIn(leds[n // 2], ((255, 0, 0), (0, 0, 255)))
        self.assertEqual(leds[n:], [(0, 0, 0)] * (100 - n))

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
        pg.state["zones"]["external"]["colors"] = ["#ff0000", "#00ff00"]
        pg.style._click(lighting.GRADIENT)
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
        "internal_brightness": _spec(L["internal_brightness"], I, 31, hi=31),
        "external_colors": _spec(L["external_colors"], BY, [0] * 300, count=300, hi=0),
        "external_count": _spec(L["external_count"], I, 10, lo=1, hi=100),
        "external_brightness": _spec(L["external_brightness"], I, 100, hi=100),
    }
    return [s for k, s in specs.items() if k not in skip]


class OursCase(NoEngineTimer, OurAE5Case):
    skip = ()               # led_specs() keys the driver doesn't have
    leds = True             # False: none of the LED controls
    stored = None

    def setup_card(self):
        super().setup_card()
        if self.leds:
            S.MIXER_SPEC[0] = ae5.controls(self.plus) + led_specs(self.skip)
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
    skip = ("master",)

    def test_hidden_without_the_master(self):
        self.assertFalse(window.page_offered(lighting_entry(), self.ctx.card))
        pg = self.open()
        self.assertTrue(pg.missing.isVisibleTo(pg))


class OursMasterOnlyTest(OursCase):
    """A driver with the master switch but no zone colours: not offered."""
    skip = ("internal_colors", "external_colors")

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
        self.assertEqual(items(pg.profile)[:9], [p["name"] for p in lighting.BUILTIN] + ["Personal"])
        self.assertEqual(items(pg.speed), list(lighting.SPEEDS))

    def test_internal_rows(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.WAVE)
        self.assertFalse(pg.direction_w.isVisibleTo(pg))     # External only
        self.assertFalse(pg.count_w.isVisibleTo(pg))
        self.assertTrue(pg.brightness_w.isVisibleTo(pg))
        self.assertEqual([c for c, _ in pg.preview.rows], ["Card LEDs", "LED strip"])
        self.assertEqual(len(pg.preview.rows[0][1]), 5)
        self.assertEqual(len(pg.preview.rows[1][1]), 10)

    def test_direction_only_for_moving_motions(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.assertFalse(pg.direction_w.isVisibleTo(pg))
        pick(pg.motion, lighting.AURORA)
        self.assertTrue(pg.direction_w.isVisibleTo(pg))


class OursNoInternalTest(OursCase):
    skip = ("internal_switch", "internal_colors", "internal_brightness")

    def test_no_zone_picker(self):
        pg = self.open()
        self.assertFalse(pg.zone_pick.isVisibleTo(pg))
        self.assertEqual(pg.zone(), lighting.EXTERNAL)
        self.assertEqual([c for c, _ in pg.preview.rows], ["LED strip"])


class OursNoCountTest(OursCase):
    skip = ("external_count", "external_switch", "external_brightness")

    def test_rows_follow_the_controls(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        self.assertFalse(pg.count_w.isVisibleTo(pg))
        self.assertFalse(pg.zone_switch.isVisibleTo(pg))
        self.assertFalse(pg.brightness_w.isVisibleTo(pg))
        self.assertTrue(pg.motion_w.isVisibleTo(pg))


class OursNoColorsTest(OursCase):
    skip = ("internal_colors", "external_colors")

    def test_no_motion_or_colours(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        for w in (pg.motion_w, pg.speed_w, pg.direction_w, pg.colors_w, pg.editor_w):
            self.assertFalse(w.isVisibleTo(pg))
        self.assertTrue(pg.brightness_w.isVisibleTo(pg))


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

    def test_brightness_scaled_to_the_control(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        self.assertEqual(pg.brightness.value(), 100)          # 31 of 0..31
        pg.brightness.setValue(50)
        self.assertEqual(self.mixer.get(L["internal_brightness"]), 16)
        self.settle_throttle()
        self.zone(pg, lighting.EXTERNAL)
        pg.brightness.setValue(40)
        self.assertEqual(self.mixer.get(L["external_brightness"]), 40)

    def test_count(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pg.count.setValue(24)
        self.assertEqual(self.mixer.get(L["external_count"]), 24)
        leds = self.leds_of(self.colors_written(lighting.EXTERNAL)[-1])
        self.assertNotEqual(leds[23], (0, 0, 0))
        self.assertEqual(leds[24:], [(0, 0, 0)] * 76)

    def defaults_after(self, first):
        """The card's 5 LEDs: `first` on LED0, the default colours on the rest."""
        return bytes(first) + b"".join(bytes(lighting.rgb(c)) for c in lighting.INTERNAL_DEFAULTS[1:])

    def test_colours_as_rgb_bytes(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pg._color_picked("#ff6a00")             # LED0's colour (Solo: one per LED)
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1],
                         self.defaults_after([0xff, 0x6a, 0x00]))
        self.settle_throttle()
        self.zone(pg, lighting.EXTERNAL)
        pg.r.setValue(0x12)
        data = self.colors_written(lighting.EXTERNAL)[-1]
        self.assertEqual(len(data), 300)
        z = pg.state["zones"]["external"]
        self.assertEqual(data[:3], bytes(lighting.rgb(z["colors"][0])))
        self.assertEqual(data[0], 0x12)
        self.assertEqual(data[30:], bytes(270))

    def test_hex_field(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pg.hex.setText("00ff80")
        pg.hex.editingFinished.emit()
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], self.defaults_after([0, 0xff, 0x80]))

    def test_wheel(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        c = pg.wheel.color_at(4, pg.wheel.height() / 2)        # the rim at 180°: cyan
        self.assertEqual(c, "#00ffff")
        pg.wheel.picked.emit(c)
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], self.defaults_after([0, 0xff, 0xff]))

    def test_motion_speed_direction(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.motion, lighting.WAVE)
        eng = self.ctx.lighting
        self.assertEqual(eng.zones["external"]["motion"], lighting.WAVE)
        self.assertTrue(self.colors_written(lighting.EXTERNAL))
        self.settle_throttle()
        pick(pg.speed, "Fastest")
        self.settle_throttle()
        pick(pg.direction, lighting.REVERSE)
        self.assertEqual(eng.zones["external"]["speed"], "Fastest")
        self.assertEqual(eng.zones["external"]["direction"], lighting.REVERSE)
        self.assertEqual(pg.state["zones"]["external"]["profile"], "Personal")

    def test_builtin_profile(self):
        pg = self.zone(self.open(), lighting.EXTERNAL)
        pick(pg.profile, "Wave Rainbow")
        eng = self.ctx.lighting
        z = eng.zones["external"]
        self.assertEqual((z["motion"], z["colors"]), (lighting.CHASE, lighting.RAINBOW))
        self.assertEqual(pg.motion.currentText(), lighting.WAVE)      # shown as a Wave
        self.assertFalse(pg.colors_w.isVisibleTo(pg))                 # its own colours
        want = lighting.frame(lighting.CHASE, lighting.RAINBOW, 10, eng.time_of("external"),
                              zone=lighting.EXTERNAL)
        self.assertEqual(self.leds_of(self.colors_written(lighting.EXTERNAL)[-1])[:10], want)
        self.assertEqual(self.ctx.settings["lighting"]["zones"]["external"]["profile"],
                         "Wave Rainbow")
        self.settle_throttle()
        pick(pg.profile, "Solo Orange")
        self.assertEqual(self.colors_written(lighting.EXTERNAL)[-1][:30], bytes([0xfc, 0x5e, 0]) * 10)

    def test_personal_comes_back(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pg._color_picked("#123456")
        self.settle_throttle()
        pick(pg.profile, "Wave Blue")
        self.settle_throttle()
        pick(pg.profile, "Personal")
        z = pg.state["zones"]["internal"]
        self.assertEqual((z["motion"], z["colors"][0]), (lighting.SOLO, "#123456"))

    def test_palette_add_and_remove(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.assertFalse(pg.add_color.isEnabled())         # Solo: one colour
        pick(pg.motion, lighting.CYCLE)
        n = len(pg.chips)
        pg.add_color.click()
        self.assertEqual(len(pg.chips), n + 1)
        pg.del_color.click()
        self.assertEqual(len(pg.chips), n)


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
        self.assertEqual(st["zones"]["external"]["colors"], ["#ffd000"])


class OursNoWriteTest(OursCase):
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


class OursEngineTest(OursCase):
    def run_motion(self, motion, zone=lighting.EXTERNAL):
        pg = self.zone(self.open(), zone)
        pick(pg.motion, motion)
        self.mixer.writes.clear()
        return pg

    def frames(self, ticks, zone=lighting.EXTERNAL, dt=0.06):
        """`ticks` ticks, the clock `dt` on before each."""
        for _ in range(ticks):
            self.clock.advance(dt)
            self.ctx.lighting.tick()
        return self.colors_written(zone)

    def test_wave_moves(self):
        self.run_motion(lighting.WAVE)
        frames = self.frames(3)
        self.assertEqual(len(frames), 3)
        self.assertEqual(len(set(frames)), 3)

    def test_cycle_moves(self):
        pg = self.run_motion(lighting.CYCLE, lighting.INTERNAL)
        pg.add_color.click()
        pg._color_picked("#0000ff")
        self.mixer.writes.clear()
        frames = self.frames(3, lighting.INTERNAL, dt=0.2)
        self.assertEqual(len(set(frames)), 3)
        self.assertEqual(len(set(self.leds_of(frames[0]))), 1)     # every LED the same

    def test_solo_still(self):
        self.run_motion(lighting.SOLO)
        self.assertEqual(self.frames(5), [])           # nothing to send again
        self.assertEqual(self.ctx.lighting.animating(), [])

    def test_solo_frame_constant(self):
        a = lighting.frame(lighting.SOLO, ["#ff0000"], 10, 0.0)
        b = lighting.frame(lighting.SOLO, ["#ff0000"], 10, 3.3, "Fastest")
        self.assertEqual(a, b)

    def test_every_motion_renders(self):
        for m in lighting.MOTIONS:
            for n in (1, 5, 100):
                leds = lighting.frame(m, lighting.RAINBOW, n, 1.7, "Fast", lighting.REVERSE)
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

    def test_brightness_in_frames_without_its_control(self):
        eng = self.ctx.lighting
        eng.show("external", {"motion": lighting.SOLO, "speed": "Normal",
                              "direction": lighting.FORWARD, "colors": ["#c86420"], "n": 10,
                              "scale": 50})
        self.assertEqual(self.colors_written("external")[-1][:3], bytes([100, 50, 16]))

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

    def test_timer_15_fps_and_20_for_wave(self):
        eng = self.ctx.lighting
        self.assertGreaterEqual(eng.timer.interval(), 1000 // 15)
        self.run_motion(lighting.PULSATE)
        self.assertEqual(eng.timer.interval(), round(1000 / 15))
        self.run_motion(lighting.WAVE)                  # 50 ms fades
        self.assertEqual(eng.timer.interval(), 50)
        self.run_motion(lighting.SOLO)
        self.assertGreaterEqual(eng.timer.interval(), 1000 // 15)

    def test_wall_clock_not_ticks(self):
        """A late tick shows the frame for the time it is, not the next one."""
        self.run_motion(lighting.WAVE)
        eng = self.ctx.lighting
        self.clock.advance(0.73)                        # a tick ~11 frames late
        eng.tick()
        z = eng.zones["external"]
        want = lighting.frame(lighting.WAVE, lighting.in_use(lighting.WAVE, z["colors"]), 10, 0.73)
        self.assertEqual(self.leds_of(self.colors_written(lighting.EXTERNAL)[-1])[:10], want)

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
        self.assertEqual(self.leds_of(self.colors_written(lighting.EXTERNAL)[-1])[:10],
                         [(0, 0, 0)] * 10)

    def test_unchanged_frames_not_sent(self):
        eng = self.ctx.lighting
        eng.show("internal", {"motion": lighting.CHASE, "speed": "Normal",
                              "direction": lighting.FORWARD, "colors": lighting.RAINBOW, "n": 5,
                              "scale": None})
        self.mixer.writes.clear()
        self.assertEqual(self.frames(3, lighting.INTERNAL, dt=0.06), [])    # 0.18 s: one step
        self.assertEqual(len(self.frames(1, lighting.INTERNAL, dt=0.04)), 1)  # 0.22 s: the next


class OursInternalColoursTest(OursCase):
    """The card's 5 LEDs take one colour each for Solo, Wave and Pulsate."""

    def test_five_default_colours(self):
        z = lighting.default_zone(lighting.INTERNAL)
        self.assertEqual(z["colors"], ["#ff0000", "#ffff00", "#00ff00", "#0000ff", "#8b00ff"])
        self.assertEqual(lighting.default_zone(lighting.EXTERNAL)["colors"], ["#ff0000", "#0040ff"])

    def test_editor_takes_five_per_led_colours(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        for motion in (lighting.SOLO, lighting.WAVE, lighting.PULSATE):
            pick(pg.motion, motion)
            self.assertEqual(len(pg.chips), 5, motion)
            self.assertFalse(pg.add_color.isEnabled(), motion)     # one per LED: no more
        self.zone(pg, lighting.EXTERNAL)
        pick(pg.motion, lighting.SOLO)
        self.assertEqual(len(pg.chips), 1)                         # the strip: one (provisional)

    def test_solo_one_colour_per_led(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pg.chips[3].click()
        pg._color_picked("#123456")
        want = [lighting.rgb(c) for c in lighting.INTERNAL_DEFAULTS]
        want[3] = (0x12, 0x34, 0x56)
        self.assertEqual(self.leds_of(self.colors_written(lighting.INTERNAL)[-1]), want)

    def test_solo_orange_on_all_five(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.profile, "Solo Orange")
        self.assertEqual(self.colors_written(lighting.INTERNAL)[-1], bytes([0xfc, 0x5e, 0x00]) * 5)

    def test_aurora_hides_the_colours(self):
        pg = self.zone(self.open(), lighting.INTERNAL)
        pick(pg.motion, lighting.AURORA)
        self.assertFalse(pg.colors_w.isVisibleTo(pg))
        pick(pg.motion, lighting.WAVE)
        self.assertTrue(pg.colors_w.isVisibleTo(pg))


class OursResumeTest(OursCase):
    stored = {"on": True, "zone": "external",
              "zones": {"external": {"on": True, "profile": "Wave Fire", "motion": "Wave",
                                     "speed": "Fast", "direction": "Forward",
                                     "colors": ["#ff0000", "#ffa000"], "brightness": 100,
                                     "count": 10}}}

    def test_a_motion_resumes(self):
        self.assertEqual(self.ctx.lighting.animating(), ["external"])     # at start
        self.ctx.lighting.stop()
        self.ctx.lighting.resume()
        self.assertEqual(self.ctx.lighting.animating(), ["external"])
        self.assertTrue(self.colors_written("external"))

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


# =====================================================================================
# the motions themselves (frame()), at the "Normal" speed
DEFAULTS5 = ["#ff0000", "#ffff00", "#00ff00", "#0000ff", "#8b00ff"]
EPS = 0.001         # a little past a step's start


def wave(t, n=5, colors=DEFAULTS5):
    return lighting.frame(lighting.WAVE, colors, n, t)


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


class WaveTest(unittest.TestCase):
    P = [lighting.rgb(c) for c in DEFAULTS5]

    def test_starts_with_a_black_frame(self):
        self.assertEqual(wave(0.0), [(0, 0, 0)] * 5)
        self.assertEqual(wave(0.049), [(0, 0, 0)] * 5)
        self.assertNotEqual(wave(0.05 + EPS), [(0, 0, 0)] * 5)

    def test_one_colour_per_led_flowing_from_led0(self):
        P = self.P
        self.assertEqual(wave(0.05 + EPS), [P[0], P[4], P[3], P[2], P[1]])
        self.assertEqual(wave(0.05 + 0.2 + EPS), [P[1], P[0], P[4], P[3], P[2]])

    def test_four_50ms_linear_fades_per_led_step(self):
        P = self.P
        for j in range(4):
            t = 0.05 + 0.05 * j
            want = lighting.fade(P[0], P[1], j, 4)
            self.assertEqual(wave(t + EPS)[0], want, j)
            self.assertEqual(wave(t + 0.049)[0], want, j)        # held for the 50 ms
        self.assertEqual(wave(0.1 + EPS)[0], (255, 63, 0))       # red a quarter to yellow

    def test_one_second_loop(self):
        frames = [wave(0.05 + 0.05 * q + EPS) for q in range(20)]
        self.assertEqual(len(set(map(tuple, frames))), 20)       # 20 fades a loop
        for q in range(20):
            self.assertEqual(wave(0.05 + 0.05 * q + 1.0 + EPS), frames[q], q)

    def test_speed_scales_around_normal(self):
        slow = lighting.SPEED_SCALE["Slow"]
        self.assertEqual(lighting.SPEED_SCALE["Normal"], 1.0)
        self.assertEqual(lighting.frame(lighting.WAVE, DEFAULTS5, 5, (0.3 + EPS) * slow, "Slow"),
                         wave(0.3 + EPS))


class RainbowTest(unittest.TestCase):
    CARD = [(255, 0, 0), (204, 255, 0), (0, 255, 102), (0, 102, 255), (204, 0, 255)]
    STRIP = [(255, 0, 0), (255, 255, 0), (0, 255, 0), (0, 255, 255), (0, 0, 255), (255, 0, 255)]

    def chase(self, zone, n, t):
        return lighting.frame(lighting.CHASE, ["#123456"], n, t, zone=zone)

    def test_the_profile(self):
        p = lighting.builtin("Wave Rainbow")
        self.assertEqual(p["motion"], lighting.CHASE)
        self.assertNotIn(lighting.CHASE, lighting.MOTIONS)       # Creative's six motions

    def test_card_200ms_hard_steps_of_5_hues(self):
        H = self.CARD
        self.assertEqual(self.chase(lighting.INTERNAL, 5, 0.0), [H[0], H[4], H[3], H[2], H[1]])
        self.assertEqual(self.chase(lighting.INTERNAL, 5, 0.199), [H[0], H[4], H[3], H[2], H[1]])
        self.assertEqual(self.chase(lighting.INTERNAL, 5, 0.2 + EPS), [H[1], H[0], H[4], H[3], H[2]])
        self.assertEqual(self.chase(lighting.INTERNAL, 5, 1.0 + EPS), self.chase(lighting.INTERNAL, 5, EPS))
        for i in range(50):                                      # no in-between colours
            self.assertTrue(set(self.chase(lighting.INTERNAL, 5, i * 0.037)) <= set(H))

    def test_strip_100ms_hard_steps_of_6_hues(self):
        H = self.STRIP
        leds = self.chase(lighting.EXTERNAL, 10, EPS)
        self.assertEqual(leds, [H[(0 - k) % 6] for k in range(10)])
        self.assertEqual(self.chase(lighting.EXTERNAL, 10, 0.099), leds)
        self.assertEqual(self.chase(lighting.EXTERNAL, 10, 0.1 + EPS)[0], H[1])
        self.assertEqual(self.chase(lighting.EXTERNAL, 10, 0.6 + EPS), leds)
        for i in range(50):
            self.assertTrue(set(self.chase(lighting.EXTERNAL, 10, i * 0.037)) <= set(H))

    def test_user_colours_ignored(self):
        self.assertEqual(self.chase(lighting.INTERNAL, 5, 0.5),
                         lighting.frame(lighting.CHASE, DEFAULTS5, 5, 0.5, zone=lighting.INTERNAL))


class PulsateTest(unittest.TestCase):
    P = [lighting.rgb(c) for c in DEFAULTS5]

    def pulse(self, t):
        return lighting.frame(lighting.PULSATE, DEFAULTS5, 5, t)

    def level(self, t):
        """The level 0..20 the frame is at (from the red LED)."""
        r = self.pulse(t)[0][0]
        return next(k for k in range(21) if 255 * k // 20 == r)

    def test_21_levels_triangle(self):
        T = 1.37
        levels = [self.level(T * i / 2000) for i in range(2000)]
        self.assertEqual(sorted(set(levels)), list(range(21)))
        self.assertEqual(levels[0], 0)                           # starts dark
        self.assertEqual(self.level(T / 2), 20)                  # full at mid pulse
        self.assertEqual(levels[:1000], sorted(levels[:1000]))   # up, then down
        self.assertEqual(levels[1000:], sorted(levels[1000:], reverse=True))

    def test_period_137s(self):
        for t in (0.1, 0.33, 0.7, 1.2):
            self.assertEqual(self.pulse(t + 1.37), self.pulse(t))
        self.assertEqual(self.pulse(0.0), [(0, 0, 0)] * 5)
        self.assertEqual(self.pulse(1.37 + EPS), [(0, 0, 0)] * 5)

    def test_each_led_its_own_colour_scaled_together(self):
        self.assertEqual(self.pulse(1.37 / 2), self.P)
        t = 1.37 * (0.25 + 0.001)                                # level 10
        self.assertEqual(self.pulse(t), [tuple(v * 10 // 20 for v in c) for c in self.P])
        self.assertEqual(self.pulse(t)[4], (69, 0, 127))


class AuroraTest(unittest.TestCase):
    DB, dB, TL, GR = (1, 6, 146), (6, 6, 98), (6, 179, 146), (9, 184, 65)
    Mg, MG, PU = (7, 145, 80), (133, 5, 138), (173, 24, 179)

    def aurora(self, t, n=5, colors=DEFAULTS5):
        return lighting.frame(lighting.AURORA, colors, n, t)

    def slot(self, i, n=5):
        return self.aurora(1.05 * i + EPS, n)

    def test_its_seven_colours(self):
        self.assertEqual(sorted(lighting.rgb(c) for c in lighting.AURORA_COLORS.values()),
                         sorted([self.DB, self.dB, self.TL, self.GR, self.Mg, self.MG, self.PU]))

    def test_follows_the_script(self):
        DB, dB, TL, GR, Mg, MG, PU = self.DB, self.dB, self.TL, self.GR, self.Mg, self.MG, self.PU
        self.assertEqual(self.slot(0), [DB, DB, dB, DB, DB])
        self.assertEqual(self.slot(1), [DB, TL, TL, TL, TL])
        self.assertEqual(self.slot(12), [MG, MG, TL, TL, TL])
        self.assertEqual(self.slot(18), [GR, MG, GR, GR, Mg])
        self.assertEqual(self.slot(23), [DB, MG, Mg, Mg, DB])
        for led, i in ((1, 3), (2, 4), (3, 5), (4, 6)):          # the purple passing along
            self.assertEqual(self.slot(i)[led], PU)
            self.assertEqual(self.slot(i - 1)[led], TL)
        for led in range(5):
            row = [lighting.rgb(lighting.AURORA_COLORS[k]) for k in lighting.AURORA_SCRIPT[led]]
            self.assertEqual([self.slot(i)[led] for i in range(24)], row)

    def test_20_linear_fades_per_slot(self):
        x = 1.05 * (2 + 10.5 / 20)                               # slot 2, step 10: DB -> TL
        self.assertEqual(self.aurora(x)[0], (3, 92, 146))
        steps = {tuple(self.aurora(1.05 * (2 + f / 400))[0]) for f in range(400)}
        self.assertEqual(len(steps), 20)
        self.assertEqual(self.aurora(1.05 * 1.5)[0], self.DB)    # equal neighbours: a hold

    def test_loop_and_no_black_start(self):
        self.assertEqual(self.aurora(0.0), [self.DB, self.DB, self.dB, self.DB, self.DB])
        for t in (0.3, 7.77, 20.0):
            self.assertEqual(self.aurora(t + 24 * 1.05), self.aurora(t))

    def test_ignores_the_colours_and_repeats_on_the_strip(self):
        self.assertEqual(self.aurora(5.5, colors=["#ffffff"]), self.aurora(5.5))
        strip = self.aurora(5.5, n=10)
        self.assertEqual(strip[5:], strip[:5])


class SoloTest(unittest.TestCase):
    def test_solo_orange(self):
        p = lighting.builtin("Solo Orange")
        self.assertEqual((p["motion"], p["colors"]), (lighting.SOLO, ["#fc5e00"]))
        self.assertEqual(lighting.frame(lighting.SOLO, p["colors"], 5), [(0xfc, 0x5e, 0x00)] * 5)

    def test_one_colour_per_led(self):
        self.assertEqual(lighting.frame(lighting.SOLO, DEFAULTS5, 5, 2.0, zone=lighting.INTERNAL),
                         [lighting.rgb(c) for c in DEFAULTS5])
        self.assertEqual(len(lighting.in_use(lighting.SOLO, DEFAULTS5, lighting.INTERNAL)), 5)
        self.assertEqual(len(lighting.in_use(lighting.SOLO, DEFAULTS5, lighting.EXTERNAL)), 1)


if __name__ == "__main__":
    unittest.main()
