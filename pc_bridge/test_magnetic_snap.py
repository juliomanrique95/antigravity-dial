"""Unit tests for Magnetic-Snap trackpad engine and Windows SendInput structs."""

import ctypes
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import magnetic_snap as ms
import win_input as wi


class FakeClock:
    def __init__(self, start: float = 10.0):
        self.t = start

    def __call__(self) -> float:
        return self.t

    def advance(self, dt: float) -> None:
        self.t += dt


class FakeInput:
    def __init__(self, x: int = 500, y: int = 500, hwnd: int = 1001):
        self.x = x
        self.y = y
        self.hwnd = hwnd
        self.events = []
        self.left_held = False

    def get_cursor_pos(self):
        return (self.x, self.y)

    def get_foreground_hwnd(self):
        return self.hwnd

    def move_relative(self, dx: int, dy: int):
        self.x += dx
        self.y += dy
        self.events.append(("rel", dx, dy))

    def move_absolute(self, x: int, y: int):
        self.x = x
        self.y = y
        self.events.append(("abs", x, y))

    def left_down(self):
        self.left_held = True
        self.events.append(("left_down", self.x, self.y))

    def left_up(self):
        self.left_held = False
        self.events.append(("left_up", self.x, self.y))

    def left_click(self):
        self.events.append(("left_click", self.x, self.y))

    def right_click(self):
        self.events.append(("right_click", self.x, self.y))

    def scroll_2d(self, dx: int, dy: int):
        self.events.append(("scroll", dx, dy))

    def zoom_wheel(self, delta: int):
        self.events.append(("zoom", delta))

    def release_all_buttons(self):
        self.left_held = False
        self.events.append(("release_all",))


class FakeTargets:
    def __init__(self, targets):
        self.targets = list(targets)
        self.invalidations = 0

    def get_targets(self, hwnd: int):
        return list(self.targets)

    def invalidate(self, hwnd: int = 0):
        self.invalidations += 1


def make_frame(dx=0, dy=0, sx=0, sy=0, pinch=0, n=1, flags=ms.TP_FLAG_TOUCH_ACTIVE, speed_u8=80, seq=1):
    return ms.TpFrame(seq=seq, flags=flags, n_fingers=n, dx=dx, dy=dy, sx=sx, sy=sy, pinch=pinch, x0=200, y0=200, speed_u8=speed_u8, angle_q8=0)


class TestWinInputStructs(unittest.TestCase):
    def test_input_struct_size_64bit(self):
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(wi.INPUT), 40)

    def test_virtual_screen_normalization(self):
        self.assertEqual(wi.pixel_to_abs_virtual(0, 0, 0, 0, 1920, 1080), (0, 0))
        self.assertEqual(wi.pixel_to_abs_virtual(1919, 1079, 0, 0, 1920, 1080), (65535, 65535))
        # Multi-monitor negative origin
        nx, ny = wi.pixel_to_abs_virtual(-1920, 0, -1920, 0, 3840, 1080)
        self.assertEqual((nx, ny), (0, 0))


class TestMagneticSnapEngine(unittest.TestCase):
    def _make_engine(self, targets=None, start_xy=(500, 500)):
        clock = FakeClock()
        inp = FakeInput(x=start_xy[0], y=start_xy[1])
        tgts = FakeTargets(targets or [
            ms.SnapTarget(cx=700, cy=500, t="B", n="Enviar"),
            ms.SnapTarget(cx=500, cy=300, t="T", n="Tab 2"),
            ms.SnapTarget(cx=320, cy=510, t="B", n="Atras"),
            ms.SnapTarget(cx=900, cy=700, t="L", n="Lejano"),
        ])
        fb = []
        eng = ms.MagneticTrackpadEngine(inp, tgts, feedback_cb=fb.append, clock=clock)
        eng.set_mode(True, 0, 0)
        return eng, inp, tgts, fb, clock

    def test_directional_snap_and_smooth_interpolation(self):
        eng, inp, _tgts, fb, clock = self._make_engine()
        eng.handle_frame(make_frame(dx=20, dy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        # Not jumped immediately until tick advances
        clock.advance(0.04)
        eng.tick()
        self.assertGreater(inp.x, 500)
        self.assertLess(inp.x, 700)
        clock.advance(0.06)
        eng.tick()
        self.assertEqual((inp.x, inp.y), (700, 500))
        self.assertEqual(fb[-1][0], ms.CMD_TP_FEEDBACK)
        self.assertEqual(fb[-1][1], ms.TP_CMODE_MAGNETIC)
        self.assertTrue(fb[-1].endswith(b"Enviar"))

    def test_tap_finishes_pending_snap_before_clicking(self):
        eng, inp, tgts, _fb, clock = self._make_engine()
        eng.handle_frame(make_frame(dx=22, dy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        clock.advance(0.02)
        eng.handle_gesture(ms.TP_GESTURE_TAP_LEFT)
        self.assertIn(("left_click", 700, 500), inp.events)
        self.assertEqual(tgts.invalidations, 1)

    def test_rectification_by_reversal_switches_to_manual(self):
        eng, inp, _tgts, fb, clock = self._make_engine()
        eng.handle_frame(make_frame(dx=22, dy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        clock.advance(0.09)
        eng.tick()
        self.assertEqual((inp.x, inp.y), (700, 500))
        # User overshot and pulls back left >= 10 px within 650 ms
        clock.advance(0.05)
        eng.handle_frame(make_frame(dx=-12, dy=0, speed_u8=40))
        self.assertEqual(eng.state, "MANUAL")
        self.assertLess(inp.x, 700)
        self.assertTrue(any(p[1] == ms.TP_CMODE_MANUAL for p in fb))

    def test_rectification_by_sharp_low_speed_turn(self):
        eng, _inp, _tgts, _fb, clock = self._make_engine()
        eng.handle_frame(make_frame(dx=10, dy=0, speed_u8=30, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        clock.advance(0.02)
        eng.handle_frame(make_frame(dx=0, dy=6, speed_u8=25))
        clock.advance(0.02)
        eng.handle_frame(make_frame(dx=-6, dy=0, speed_u8=25))
        self.assertEqual(eng.state, "MANUAL")

    def test_rectification_by_dwell_and_slow_creep(self):
        eng, _inp, _tgts, _fb, clock = self._make_engine()
        eng.handle_frame(make_frame(dx=22, dy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        clock.advance(0.22)
        eng.tick()
        eng.handle_frame(make_frame(dx=6, dy=0, speed_u8=20))
        self.assertEqual(eng.state, "MAGNETIC")
        clock.advance(0.02)
        eng.handle_frame(make_frame(dx=6, dy=0, speed_u8=20))
        self.assertEqual(eng.state, "MANUAL")

    def test_manual_fractional_precision_and_rearm_on_lift(self):
        eng, inp, _tgts, _fb, clock = self._make_engine()
        eng.state = "MANUAL"
        # Small 1 px deltas with 0.85 gain should accumulate and eventually move
        eng.handle_frame(make_frame(dx=1, dy=0, speed_u8=0))
        eng.handle_frame(make_frame(dx=1, dy=0, speed_u8=0))
        self.assertGreater(inp.x, 500)
        # Lift rearms magnetic on next touch
        eng.handle_frame(make_frame(n=0, flags=ms.TP_FLAG_LAST_FRAME))
        self.assertEqual(eng.state, "IDLE")
        clock.advance(0.2)
        eng.handle_frame(make_frame(dx=22, dy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_FIRST_FRAME))
        self.assertEqual(eng.state, "MAGNETIC")

    def test_two_finger_pinch_and_scroll_and_right_click(self):
        eng, inp, _tgts, _fb, clock = self._make_engine()
        # Pinch
        eng.handle_frame(make_frame(n=2, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_TWO_FINGER | ms.TP_FLAG_FIRST_FRAME))
        eng.handle_frame(make_frame(n=2, pinch=15, sx=1, sy=0, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_TWO_FINGER))
        self.assertTrue(any(e[0] == "zoom" and e[1] > 0 for e in inp.events))
        eng.handle_frame(make_frame(n=0, flags=ms.TP_FLAG_LAST_FRAME))
        # Scroll
        clock.advance(0.1)
        eng.handle_frame(make_frame(n=2, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_TWO_FINGER | ms.TP_FLAG_FIRST_FRAME))
        eng.handle_frame(make_frame(n=2, sx=0, sy=-10, pinch=1, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_TWO_FINGER))
        self.assertTrue(any(e[0] == "scroll" and e[2] < 0 for e in inp.events))
        # Right click
        eng.handle_gesture(ms.TP_GESTURE_TAP_RIGHT)
        self.assertTrue(any(e[0] == "right_click" for e in inp.events))

    def test_drag_lifecycle_and_disconnect_release(self):
        eng, inp, _tgts, _fb, _clock = self._make_engine()
        eng.handle_gesture(ms.TP_GESTURE_DRAG_START)
        self.assertTrue(inp.left_held)
        eng.handle_frame(make_frame(dx=10, dy=5, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_DRAGGING))
        self.assertTrue(any(e[0] == "rel" for e in inp.events))
        eng.on_disconnect()
        self.assertFalse(inp.left_held)
        self.assertEqual(eng.state, "IDLE")

    def test_frame_binary_unpack(self):
        raw = ms.FRAME_STRUCT.pack(
            ms.CMD_TP_FRAME, 7, ms.TP_FLAG_TOUCH_ACTIVE, 1, -15, 22, 0, 0, -5, 206, 300, 120, 64
        )
        f = ms.parse_tp_frame(raw)
        self.assertIsNotNone(f)
        self.assertEqual((f.seq, f.dx, f.dy, f.pinch, f.x0, f.y0), (7, -15, 22, -5, 206, 300))

    def test_air_mouse_submode_2_relative_no_snap(self):
        eng, inp, _tgts, fb, _clock = self._make_engine()
        eng.set_mode(True, 2, 0)
        self.assertTrue(eng.air_mouse)
        self.assertTrue(eng.force_manual)
        self.assertEqual(fb[-1][1], ms.TP_CMODE_MANUAL)
        self.assertTrue(fb[-1].endswith(b"Air Mouse"))
        eng.handle_frame(make_frame(dx=25, dy=-10, flags=ms.TP_FLAG_TOUCH_ACTIVE | ms.TP_FLAG_MANUAL_REQ, speed_u8=70))
        self.assertTrue(any(e[0] == "rel" for e in inp.events))
        self.assertFalse(any(e[0] == "abs" for e in inp.events))
        self.assertEqual(eng.state, "MANUAL")


if __name__ == "__main__":
    unittest.main()
