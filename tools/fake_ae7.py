# SPDX-License-Identifier: GPL-2.0-only
"""Open the app on a fake Sound Blaster AE-7, to look at its pages.

    python3 tools/fake_ae7.py [palette] [--direct] [--0.14] [--0.14.1]

Uses the test fakes from tests/support.py and the AE-7's control list
(tests/fixtures/ae7_controls.json). No real card, PipeWire or settings are
touched: clicks change only the fake card, and settings go to a temp folder.
--direct adds the Direct Mode Switch (as driver 0.13.0 has with ae7=1).
--0.14 adds driver 0.14.0's AE-7 controls: speaker setup (levels -12..0 dB),
optical out (no mirror switch yet), and the Multipurpose Input Select.
--0.14.1 adds 0.14.1's too (implies --0.14): speaker distances to 200 cm, the
Optical Out Mirror Switch, Line-In Capture Volume and the Noise Reduction
strength.
"""
import os
import sys

# a real window, not the tests' offscreen one
if not os.environ.get("QT_QPA_PLATFORM"):
    os.environ["QT_QPA_PLATFORM"] = "wayland" if os.environ.get("WAYLAND_DISPLAY") else "xcb"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import support as S  # noqa: E402
from sbae9kit import mixer as alsa, testing as kt  # noqa: E402
from sbcommand import card as C, theme  # noqa: E402
from sbcommand.window import Context, MainWindow  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
palette = args[0] if args else "command"
S.reset()
S.sound_cards(kt.AE7_CARD)
S.use_controls("ae7_controls.json")
S.PARAMS.update({"version": "0.13.0"})
theme.apply(palette)
S.app.setStyle("Fusion")
S.app.setStyleSheet(theme.stylesheet())

ctx = Context()
if "--direct" in sys.argv:
    S.FakeMixer.last.add_bool(C.DIRECT, False)
    ctx.card.changed.emit(C.DIRECT)
new = "--0.14.1" in sys.argv
if "--0.14" in sys.argv or new:
    m = S.FakeMixer.last
    S.PARAMS.update({"version": "0.14.0"})
    m.add_bool(C.BASS_REDIRECT, False)
    m._add(C.BASS_XOVER, 80, type=alsa.TYPE_INTEGER, min=50, max=200, items=[])
    m.add_bool(C.BASS_SUB_BOOST, False)
    for ch in C.SPEAKER_CHANNELS:
        m._add(C.speaker_level(ch), 0, type=alsa.TYPE_INTEGER, min=-12, max=0, items=[])
        m._add(C.speaker_distance(ch), 0, type=alsa.TYPE_INTEGER, min=0, max=200 if new else 500,
               items=[])
    m.add_bool(C.OPTICAL_OUT, True)
    m.add_enum(C.INPUT_SELECT, ["Microphone", "Line-In"], 0)
    if new:
        S.PARAMS.update({"version": "0.14.1"})
        m.add_bool(C.OPTICAL_MIRROR, False)
        m._add(C.LINE_IN, 90, type=alsa.TYPE_INTEGER, min=0, max=99, items=[])
        m._add(C.VC_NR_LEVEL, 0, type=alsa.TYPE_INTEGER, min=0, max=100, items=[])
    for name in (C.BASS_REDIRECT, C.OPTICAL_OUT, C.INPUT_SELECT, C.OPTICAL_MIRROR, C.LINE_IN,
                 C.VC_NR_LEVEL):
        ctx.card.changed.emit(name)
w = MainWindow(ctx)
w.setWindowTitle("Sound Blaster Command (fake AE-7)")
w.resize(1180, 760)
w.show()
sys.exit(S.app.exec())
