"""
Magnetic-Snap Trackpad Engine for Windows (HID Vendor 0x20..0x2F).

Implements:
  - Directional magnetic preselection across cached UI Automation controls
    with smooth cubic ease-out cursor jumps.
  - Automatic rectification -> manual fine-control arrow cursor on:
      (a) Direction reversal / backtrack after a snap
      (b) Sharp low-speed turn mid-stroke
      (c) Post-snap dwell followed by slow micro-correction
  - Classic multi-touch gestures: 1F move/tap/drag, 2F scroll 2D / pinch-to-zoom / right-click.
  - Non-blocking background UIA target scanner (never stalls the mouse loop).
"""

import json
import math
import struct
import subprocess
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

# Protocol constants (must match main/USB_Composite/usb_composite.h)
CMD_TP_MODE = 0x20
CMD_TP_FRAME = 0x21
CMD_TP_GESTURE = 0x22
CMD_TP_FEEDBACK = 0x28

TP_FLAG_TOUCH_ACTIVE = 1 << 0
TP_FLAG_DRAGGING = 1 << 1
TP_FLAG_TWO_FINGER = 1 << 2
TP_FLAG_FIRST_FRAME = 1 << 3
TP_FLAG_LAST_FRAME = 1 << 4
TP_FLAG_MANUAL_REQ = 1 << 5

TP_GESTURE_TAP_LEFT = 1
TP_GESTURE_TAP_RIGHT = 2
TP_GESTURE_DOUBLE_TAP = 3
TP_GESTURE_DRAG_START = 4
TP_GESTURE_DRAG_END = 5
TP_GESTURE_RELEASE_ALL = 6

TP_CMODE_IDLE = 0
TP_CMODE_MAGNETIC = 1
TP_CMODE_MANUAL = 2
TP_CMODE_DRAG = 3
TP_CMODE_PINCH = 4
TP_CMODE_SCROLL = 5

FRAME_STRUCT = struct.Struct("<BBBBhhbbhHHBB")
CREATE_NO_WINDOW = 0x08000000

# Preference weight (lower = preferred) by UIA short type code
TYPE_WEIGHTS = {
    "B": 0.90,  # Button
    "L": 0.92,  # Hyperlink
    "T": 0.94,  # TabItem
    "S": 0.92,  # SplitButton
    "E": 0.95,  # Edit
    "C": 0.96,  # CheckBox
    "O": 0.96,  # RadioButton
    "X": 0.96,  # ComboBox
    "M": 0.95,  # MenuItem
    "I": 1.00,  # ListItem
    "R": 1.00,  # TreeItem
    "D": 1.02,  # Slider
}

TYPE_CODES_TO_ID = {
    "B": 1, "L": 2, "T": 3, "M": 4, "I": 5, "R": 6,
    "C": 7, "O": 8, "X": 9, "E": 10, "S": 11, "D": 12,
}


def sanitize_ascii(text: str, max_len: int = 23) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    clean = "".join(ch for ch in nfkd if 0x20 <= ord(ch) <= 0x7E)
    return " ".join(clean.split())[:max_len].strip()


@dataclass
class SnapTarget:
    cx: int
    cy: int
    w: int = 32
    h: int = 24
    t: str = "B"
    n: str = ""


@dataclass
class TpFrame:
    seq: int
    flags: int
    n_fingers: int
    dx: int
    dy: int
    sx: int
    sy: int
    pinch: int
    x0: int
    y0: int
    speed_u8: int
    angle_q8: int


def parse_tp_frame(data) -> Optional[TpFrame]:
    raw = bytes(data)
    if len(raw) < FRAME_STRUCT.size or raw[0] != CMD_TP_FRAME:
        return None
    (_cmd, seq, flags, n_f, dx, dy, sx, sy, pinch, x0, y0, spd, ang) = FRAME_STRUCT.unpack_from(raw, 0)
    return TpFrame(
        seq=seq, flags=flags, n_fingers=n_f,
        dx=dx, dy=dy, sx=sx, sy=sy, pinch=pinch,
        x0=x0, y0=y0, speed_u8=spd, angle_q8=ang,
    )


def build_feedback_packet(
    cursor_mode: int,
    flags: int = 0,
    angle_deg_u8: int = 0,
    target_type: int = 0,
    pulse_seq: int = 0,
    label: str = "",
) -> bytes:
    lbl = sanitize_ascii(label, 23).encode("ascii", errors="ignore")[:23]
    hdr = bytes([
        CMD_TP_FEEDBACK,
        cursor_mode & 0xFF,
        flags & 0xFF,
        angle_deg_u8 & 0xFF,
        target_type & 0xFF,
        pulse_seq & 0xFF,
    ])
    return hdr + lbl


class UiaSnapProvider:
    """Asynchronous background UIA target scanner for the foreground window."""

    def __init__(self, script_path: Path, cache_ttl_s: float = 0.7):
        self.script_path = script_path
        self.cache_ttl_s = cache_ttl_s
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = False
        self._desired_hwnd = 0
        self._force_refresh = False
        self._cached_hwnd = 0
        self._cached_ts = 0.0
        self._cached_targets: list[SnapTarget] = []
        self._proc = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="uia_snap_bg", daemon=True)
        self._thread.start()

    def get_targets(self, hwnd: int) -> list[SnapTarget]:
        if not hwnd:
            return []
        now = time.monotonic()
        with self._lock:
            stale = (
                hwnd != self._cached_hwnd
                or self._force_refresh
                or (now - self._cached_ts) >= self.cache_ttl_s
            )
            if stale:
                self._desired_hwnd = hwnd
                self._event.set()
            if hwnd == self._cached_hwnd:
                return list(self._cached_targets)
            return []

    def invalidate(self, hwnd: int = 0) -> None:
        with self._lock:
            self._force_refresh = True
            if hwnd:
                self._desired_hwnd = hwnd
            self._event.set()

    def _ensure_proc(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_proc()
        if not self.script_path.exists():
            return False
        try:
            self._proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-Sta",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(self.script_path),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=CREATE_NO_WINDOW,
            )
            return True
        except Exception:
            self._proc = None
            return False

    def _scan_hwnd(self, hwnd: int) -> Optional[list[SnapTarget]]:
        if not self._ensure_proc():
            return None
        try:
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(f"SCAN {int(hwnd)}\n")
            self._proc.stdin.flush()
            while True:
                line = self._proc.stdout.readline()
                if line == "":
                    self._kill_proc()
                    return None
                line = line.strip()
                if line.startswith("{"):
                    data = json.loads(line)
                    if not data.get("ok"):
                        return []
                    out = []
                    for item in data.get("targets") or []:
                        out.append(SnapTarget(
                            cx=int(item.get("cx", 0)),
                            cy=int(item.get("cy", 0)),
                            w=int(item.get("w", 24)),
                            h=int(item.get("h", 24)),
                            t=str(item.get("t", "B")),
                            n=str(item.get("n", "")),
                        ))
                    return out
        except Exception:
            self._kill_proc()
            return None

    def _run(self) -> None:
        while not self._stop:
            self._event.wait(timeout=0.5)
            self._event.clear()
            if self._stop:
                break
            with self._lock:
                hwnd = self._desired_hwnd
                self._force_refresh = False
            if not hwnd:
                continue
            targets = self._scan_hwnd(hwnd)
            if targets is None:
                continue
            with self._lock:
                if hwnd == self._desired_hwnd:
                    self._cached_hwnd = hwnd
                    self._cached_targets = targets
                    self._cached_ts = time.monotonic()

    def _kill_proc(self) -> None:
        p = self._proc
        self._proc = None
        if p is None:
            return
        try:
            if p.poll() is None and p.stdin is not None:
                p.stdin.write("QUIT\n")
                p.stdin.flush()
        except Exception:
            pass
        try:
            p.terminate()
            p.wait(timeout=0.8)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass

    def close(self) -> None:
        self._stop = True
        self._event.set()
        self._kill_proc()


class MagneticTrackpadEngine:
    """
    Pure, unit-testable trackpad & magnetic-snap state machine.

    States:
      - IDLE: no active contact
      - MAGNETIC: directional jumping between UIA interactive controls
      - MANUAL: free fine-control arrow cursor (after automatic rectification or forced manual)
      - DRAG: left button held down with relative movement
      - TWO_FINGER: disambiguated 2D scroll or pinch-to-zoom
    """

    # Tuning constants
    SNAP_TRIGGER_PX = 18.0
    SNAP_WIDE_TRIGGER_PX = 36.0
    SNAP_COOLDOWN_S = 0.15
    SNAP_CONE_COS = math.cos(math.radians(48.0))
    SNAP_WIDE_CONE_COS = math.cos(math.radians(65.0))
    SNAP_MIN_DIST_PX = 12.0
    SNAP_ANGLE_PENALTY = 2.5
    SNAP_ANIM_DURATION_S = 0.085

    RECTIFY_REVERSAL_WINDOW_S = 0.65
    RECTIFY_REVERSAL_DISP_PX = 10.0
    RECTIFY_REVERSAL_DOT = -0.35
    RECTIFY_TURN_COS = math.cos(math.radians(70.0))
    RECTIFY_TURN_MAX_SPEED = 0.45  # px/ms
    RECTIFY_DWELL_S = 0.18
    RECTIFY_CREEP_MAX_SPEED = 0.38  # px/ms
    RECTIFY_CREEP_DISP_PX = 10.0

    PINCH_LOCK_PX = 12.0
    SCROLL_LOCK_PX = 6.0
    PINCH_DOMINANCE = 1.3
    SCROLL_SCALE = 10.0   # HID wheel units per trackpad px (120 = 1 notch)
    PINCH_SCALE = 12.0    # Ctrl+Wheel units per trackpad pinch px

    FEEDBACK_MIN_INTERVAL_S = 0.04  # max 25 Hz

    def __init__(
        self,
        input_backend,
        target_provider,
        feedback_cb: Optional[Callable[[bytes], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.inp = input_backend
        self.targets = target_provider
        self.feedback_cb = feedback_cb
        self.clock = clock

        self.active = False
        self.submode = 0
        self.force_manual = False
        self.air_mouse = False
        self.state = "IDLE"
        self._pulse_seq = 0

        # Magnetic accumulation & history
        self._acc_vx = 0.0
        self._acc_vy = 0.0
        self._last_snap_ts = -10.0
        self._last_snap_dir: Optional[tuple[float, float]] = None
        self._locked_target: Optional[SnapTarget] = None
        self._last_move_ts = 0.0
        self._prev_vec: Optional[tuple[float, float]] = None
        self._sharp_turn_count = 0
        self._post_snap_rev_x = 0.0
        self._post_snap_rev_y = 0.0
        self._post_snap_creep_dist = 0.0

        # Smooth jump animation
        self._anim_active = False
        self._anim_start_ts = 0.0
        self._anim_from = (0, 0)
        self._anim_to = (0, 0)

        # Manual fractional remainder
        self._rem_x = 0.0
        self._rem_y = 0.0

        # 2-finger arbitration
        self._two_mode = ""  # "", "PINCH", "SCROLL"
        self._2f_acc_sx = 0.0
        self._2f_acc_sy = 0.0
        self._2f_acc_pinch = 0.0
        self._scroll_rem_x = 0.0
        self._scroll_rem_y = 0.0
        self._pinch_rem = 0.0

        # Feedback throttling
        self._last_fb_ts = -10.0
        self._last_fb_sig = None

    def set_mode(self, active: bool, submode: int = 0, _flags: int = 0) -> None:
        self.active = bool(active)
        self.submode = int(submode)
        self.air_mouse = bool(self.submode == 2)
        # submode 0 = AUTO MAGNETIC, 1 = SOLO MANUAL, 2 = AIR MOUSE (direct relative)
        self.force_manual = bool(self.submode in (1, 2))
        if not self.active:
            self._cancel_anim()
            self.inp.release_all_buttons()
            self._reset_stroke()
            self.state = "IDLE"
            return
        self._reset_stroke()
        cmode = TP_CMODE_MANUAL if self.force_manual else TP_CMODE_IDLE
        label = "Air Mouse" if self.air_mouse else ""
        self._emit_feedback(cmode, label=label, force=True)

    def on_disconnect(self) -> None:
        self.active = False
        self._cancel_anim()
        self.inp.release_all_buttons()
        self._reset_stroke()
        self.state = "IDLE"

    def handle_packet(self, data) -> None:
        if not data:
            return
        cmd = int(data[0])
        if cmd == CMD_TP_MODE:
            active = int(data[1]) != 0 if len(data) >= 2 else False
            submode = int(data[2]) if len(data) >= 3 else 0
            flags = int(data[3]) if len(data) >= 4 else 0
            self.set_mode(active, submode, flags)
        elif cmd == CMD_TP_GESTURE and len(data) >= 3:
            self.handle_gesture(int(data[2]))
        elif cmd == CMD_TP_FRAME:
            frame = parse_tp_frame(data)
            if frame is not None:
                self.handle_frame(frame)

    def handle_gesture(self, gesture_id: int) -> None:
        if not self.active and gesture_id != TP_GESTURE_RELEASE_ALL:
            return
        now = self.clock()

        if gesture_id == TP_GESTURE_RELEASE_ALL:
            self._cancel_anim()
            self.inp.release_all_buttons()
            self._reset_stroke()
            self.state = "IDLE"
            return

        if gesture_id == TP_GESTURE_TAP_LEFT:
            # Ensure pending magnetic snap finishes landing at target center before clicking!
            self._finish_anim_immediately()
            self.inp.left_click()
            self.targets.invalidate(self.inp.get_foreground_hwnd())
            self._pulse_seq = (self._pulse_seq + 1) & 0xFF
            cmode = TP_CMODE_MANUAL if (self.state == "MANUAL" or self.force_manual) else TP_CMODE_MAGNETIC
            lbl = self._locked_target.n if (cmode == TP_CMODE_MAGNETIC and self._locked_target) else ""
            self._emit_feedback(cmode, flags=1, label=lbl, force=True)
        elif gesture_id == TP_GESTURE_TAP_RIGHT:
            self._finish_anim_immediately()
            self.inp.right_click()
            self.targets.invalidate(self.inp.get_foreground_hwnd())
            self._pulse_seq = (self._pulse_seq + 1) & 0xFF
            self._emit_feedback(TP_CMODE_MANUAL, flags=2, label="Clic der.", force=True)
        elif gesture_id == TP_GESTURE_DOUBLE_TAP:
            self._finish_anim_immediately()
            self.inp.left_click()
            self.inp.left_click()
            self.targets.invalidate(self.inp.get_foreground_hwnd())
        elif gesture_id == TP_GESTURE_DRAG_START:
            self._finish_anim_immediately()
            self.inp.left_down()
            self.state = "DRAG"
            self._emit_feedback(TP_CMODE_DRAG, label="Arrastre", force=True)
        elif gesture_id == TP_GESTURE_DRAG_END:
            self.inp.left_up()
            self.targets.invalidate(self.inp.get_foreground_hwnd())
            if self.state == "DRAG":
                self.state = "IDLE"
            self._emit_feedback(TP_CMODE_MANUAL if self.force_manual else TP_CMODE_IDLE, force=True)
        self._last_move_ts = now

    def handle_frame(self, f: TpFrame) -> None:
        if not self.active:
            return
        now = self.clock()
        manual_req = self.force_manual or bool(f.flags & TP_FLAG_MANUAL_REQ)

        if f.flags & TP_FLAG_LAST_FRAME or f.n_fingers == 0:
            self._reset_stroke()
            if self.state != "DRAG":
                self.state = "IDLE"
            return

        if f.flags & TP_FLAG_FIRST_FRAME:
            self._reset_stroke()
            self._last_move_ts = now

        # Two-finger scroll / pinch-to-zoom path
        if (f.flags & TP_FLAG_TWO_FINGER) or f.n_fingers >= 2:
            self._cancel_anim()
            self.state = "TWO_FINGER"
            self._handle_two_finger(f)
            return

        # Drag path: always smooth relative arrow movement
        if (f.flags & TP_FLAG_DRAGGING) or self.state == "DRAG":
            self._cancel_anim()
            self.state = "DRAG"
            self._apply_manual_delta(f.dx, f.dy, f.speed_u8)
            self._emit_feedback(TP_CMODE_DRAG, label="Arrastre")
            return

        # Transition to fresh 1-finger stroke
        if self.state in ("IDLE", "TWO_FINGER"):
            self._two_mode = ""
            self.state = "MANUAL" if manual_req else "MAGNETIC"
            self._emit_feedback(TP_CMODE_MANUAL if manual_req else TP_CMODE_IDLE)

        if f.dx == 0 and f.dy == 0:
            return

        if manual_req:
            self.state = "MANUAL"

        if self.state == "MANUAL":
            self._cancel_anim()
            self._apply_manual_delta(f.dx, f.dy, f.speed_u8)
            self._emit_feedback(TP_CMODE_MANUAL, label=("Air Mouse" if self.air_mouse else ""))
            self._last_move_ts = now
            return

        # MAGNETIC state: check automatic rectification triggers BEFORE attempting another snap
        if self._check_rectification(f, now):
            self._enter_manual(f)
            self._last_move_ts = now
            return

        self._acc_vx += f.dx
        self._acc_vy += f.dy
        self._last_move_ts = now

        mag = math.hypot(self._acc_vx, self._acc_vy)
        if mag < self.SNAP_TRIGGER_PX:
            return
        if (now - self._last_snap_ts) < self.SNAP_COOLDOWN_S:
            return

        hwnd = self.inp.get_foreground_hwnd()
        target_list = self.targets.get_targets(hwnd)
        if not target_list:
            # No UIA targets available -> gracefully fall back to free manual arrow
            self._enter_manual(f)
            return

        ux = self._acc_vx / mag
        uy = self._acc_vy / mag
        anchor = self._anim_to if self._anim_active else self.inp.get_cursor_pos()

        best = self._pick_target(anchor, (ux, uy), target_list, wide=(mag >= self.SNAP_WIDE_TRIGGER_PX))
        self._acc_vx = 0.0
        self._acc_vy = 0.0
        if best is None:
            # Nothing in that direction -> gently switch to manual so the user isn't stuck
            self._enter_manual(f)
            return

        self._start_snap_anim(best, (ux, uy), now)

    def tick(self) -> None:
        """Advance smooth cursor snap interpolation; call frequently from main loop."""
        if not self._anim_active:
            return
        now = self.clock()
        t = (now - self._anim_start_ts) / self.SNAP_ANIM_DURATION_S
        if t >= 1.0:
            self._finish_anim_immediately()
            return
        if t <= 0.0:
            return
        # Cubic ease-out
        ease = 1.0 - (1.0 - t) ** 3
        nx = int(round(self._anim_from[0] + (self._anim_to[0] - self._anim_from[0]) * ease))
        ny = int(round(self._anim_from[1] + (self._anim_to[1] - self._anim_from[1]) * ease))
        self.inp.move_absolute(nx, ny)

    def _pick_target(
        self,
        anchor: tuple[int, int],
        u_dir: tuple[float, float],
        candidates: list[SnapTarget],
        wide: bool = False,
    ) -> Optional[SnapTarget]:
        ax, ay = anchor
        ux, uy = u_dir

        def score_cone(min_cos: float) -> Optional[SnapTarget]:
            best_t = None
            best_score = float("inf")
            for t in candidates:
                if self._locked_target is not None and abs(t.cx - self._locked_target.cx) <= 4 and abs(t.cy - self._locked_target.cy) <= 4:
                    continue
                dx = t.cx - ax
                dy = t.cy - ay
                r = math.hypot(dx, dy)
                if r < self.SNAP_MIN_DIST_PX:
                    continue
                cos_th = (dx * ux + dy * uy) / r
                if cos_th < min_cos:
                    continue
                w = TYPE_WEIGHTS.get(t.t, 1.0)
                score = r * (1.0 + self.SNAP_ANGLE_PENALTY * (1.0 - cos_th)) * w
                if score < best_score:
                    best_score = score
                    best_t = t
            return best_t

        found = score_cone(self.SNAP_CONE_COS)
        if found is None and wide:
            found = score_cone(self.SNAP_WIDE_CONE_COS)
        return found

    def _start_snap_anim(self, target: SnapTarget, snap_dir: tuple[float, float], now: float) -> None:
        cur = self.inp.get_cursor_pos()
        self._anim_from = cur
        self._anim_to = (target.cx, target.cy)
        self._anim_start_ts = now
        self._anim_active = True
        self._last_snap_ts = now
        self._last_snap_dir = snap_dir
        self._locked_target = target
        self._post_snap_rev_x = 0.0
        self._post_snap_rev_y = 0.0
        self._post_snap_creep_dist = 0.0
        self._sharp_turn_count = 0
        self._pulse_seq = (self._pulse_seq + 1) & 0xFF

        ang_deg = math.degrees(math.atan2(target.cy - cur[1], target.cx - cur[0]))
        if ang_deg < 0.0:
            ang_deg += 360.0
        ang_u8 = int(round((ang_deg / 360.0) * 255.0)) & 0xFF
        tid = TYPE_CODES_TO_ID.get(target.t, 1)
        self._emit_feedback(TP_CMODE_MAGNETIC, angle_deg_u8=ang_u8, target_type=tid, label=target.n, force=True)

    def _finish_anim_immediately(self) -> None:
        if not self._anim_active:
            return
        tx, ty = self._anim_to
        self._anim_active = False
        self.inp.move_absolute(tx, ty)

    def _cancel_anim(self) -> None:
        self._anim_active = False

    def _check_rectification(self, f: TpFrame, now: float) -> bool:
        step = math.hypot(f.dx, f.dy)
        speed = f.speed_u8 / 100.0  # px/ms
        if step < 0.5:
            return False

        # (a) Direction reversal / backtrack within window after a snap
        if self._last_snap_dir is not None and (now - self._last_snap_ts) <= self.RECTIFY_REVERSAL_WINDOW_S:
            self._post_snap_rev_x += f.dx
            self._post_snap_rev_y += f.dy
            rev_mag = math.hypot(self._post_snap_rev_x, self._post_snap_rev_y)
            if rev_mag >= self.RECTIFY_REVERSAL_DISP_PX:
                dot = (self._post_snap_rev_x / rev_mag) * self._last_snap_dir[0] + (
                    self._post_snap_rev_y / rev_mag
                ) * self._last_snap_dir[1]
                if dot < self.RECTIFY_REVERSAL_DOT:
                    return True

        # (b) Sharp turn at low speed across consecutive frames
        vx, vy = f.dx / step, f.dy / step
        if self._prev_vec is not None and speed < self.RECTIFY_TURN_MAX_SPEED:
            dot_turn = vx * self._prev_vec[0] + vy * self._prev_vec[1]
            if dot_turn < self.RECTIFY_TURN_COS:
                self._sharp_turn_count += 1
                if self._sharp_turn_count >= 2:
                    return True
            else:
                self._sharp_turn_count = 0
        else:
            self._sharp_turn_count = 0
        self._prev_vec = (vx, vy)

        # (c) Post-snap dwell followed by slow micro-correction
        if self._last_snap_dir is not None:
            dt_since_snap = now - self._last_snap_ts
            if dt_since_snap >= self.RECTIFY_DWELL_S and speed <= self.RECTIFY_CREEP_MAX_SPEED:
                self._post_snap_creep_dist += step
                if self._post_snap_creep_dist >= self.RECTIFY_CREEP_DISP_PX:
                    return True

        return False

    def _enter_manual(self, f: TpFrame) -> None:
        self._cancel_anim()
        self.state = "MANUAL"
        self._acc_vx = 0.0
        self._acc_vy = 0.0
        self._sharp_turn_count = 0
        self._emit_feedback(TP_CMODE_MANUAL, label="Flechita libre", force=True)
        self._apply_manual_delta(f.dx, f.dy, f.speed_u8)

    def _apply_manual_delta(self, dx: int, dy: int, speed_u8: int) -> None:
        # Smooth precision gain: 0.85x fine control -> up to 2.6x fast flick
        speed = speed_u8 / 100.0
        gain = 0.85 + min(1.75, max(0.0, speed) * 1.4)
        fx = dx * gain + self._rem_x
        fy = dy * gain + self._rem_y
        ix = int(fx)
        iy = int(fy)
        self._rem_x = fx - ix
        self._rem_y = fy - iy
        if ix != 0 or iy != 0:
            self.inp.move_relative(ix, iy)

    def _handle_two_finger(self, f: TpFrame) -> None:
        self._2f_acc_sx += f.sx
        self._2f_acc_sy += f.sy
        self._2f_acc_pinch += f.pinch
        c_mag = math.hypot(self._2f_acc_sx, self._2f_acc_sy)
        p_mag = abs(self._2f_acc_pinch)

        if not self._two_mode:
            if p_mag >= self.PINCH_LOCK_PX and p_mag > self.PINCH_DOMINANCE * c_mag:
                self._two_mode = "PINCH"
                self._emit_feedback(TP_CMODE_PINCH, label="Zoom", force=True)
            elif c_mag >= self.SCROLL_LOCK_PX:
                self._two_mode = "SCROLL"
                self._emit_feedback(TP_CMODE_SCROLL, label="Scroll 2D", force=True)
            else:
                return

        if self._two_mode == "PINCH":
            if f.pinch:
                raw = f.pinch * self.PINCH_SCALE + self._pinch_rem
                send_val = int(raw)
                self._pinch_rem = raw - send_val
                if send_val:
                    self.inp.zoom_wheel(send_val)
                    self._emit_feedback(TP_CMODE_PINCH, label="Zoom")
        elif self._two_mode == "SCROLL":
            rx = f.sx * self.SCROLL_SCALE + self._scroll_rem_x
            ry = f.sy * self.SCROLL_SCALE + self._scroll_rem_y
            ix = int(rx)
            iy = int(ry)
            self._scroll_rem_x = rx - ix
            self._scroll_rem_y = ry - iy
            if ix or iy:
                # Natural-feeling vertical scroll (drag down scrolls up/positive wheel)
                self.inp.scroll_2d(ix, iy)
                self.targets.invalidate(self.inp.get_foreground_hwnd())
                self._emit_feedback(TP_CMODE_SCROLL, label="Scroll 2D")

    def _reset_stroke(self) -> None:
        self._acc_vx = 0.0
        self._acc_vy = 0.0
        self._prev_vec = None
        self._sharp_turn_count = 0
        self._post_snap_rev_x = 0.0
        self._post_snap_rev_y = 0.0
        self._post_snap_creep_dist = 0.0
        self._two_mode = ""
        self._2f_acc_sx = 0.0
        self._2f_acc_sy = 0.0
        self._2f_acc_pinch = 0.0
        self._rem_x = 0.0
        self._rem_y = 0.0
        self._scroll_rem_x = 0.0
        self._scroll_rem_y = 0.0
        self._pinch_rem = 0.0

    def _emit_feedback(
        self,
        cursor_mode: int,
        flags: int = 0,
        angle_deg_u8: int = 0,
        target_type: int = 0,
        label: str = "",
        force: bool = False,
    ) -> None:
        if self.feedback_cb is None:
            return
        now = self.clock()
        sig = (cursor_mode, flags, angle_deg_u8, target_type, label)
        if not force and sig == self._last_fb_sig and (now - self._last_fb_ts) < 0.25:
            return
        if not force and (now - self._last_fb_ts) < self.FEEDBACK_MIN_INTERVAL_S:
            return
        self._last_fb_ts = now
        self._last_fb_sig = sig
        pkt = build_feedback_packet(
            cursor_mode=cursor_mode,
            flags=flags,
            angle_deg_u8=angle_deg_u8,
            target_type=target_type,
            pulse_seq=self._pulse_seq,
            label=label,
        )
        self.feedback_cb(pkt)
