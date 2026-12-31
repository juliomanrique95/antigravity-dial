"""
DPI-aware Windows SendInput wrapper for Antigravity Trackpad (Magnetic-Snap).

Uses Per-Monitor V2 DPI awareness so UI Automation bounding rectangles match
SendInput virtual-desktop coordinates 1:1 across 125%-200% scaling and multi-monitor
setups. Safely tracks held mouse buttons / Ctrl key for guaranteed release on exit.
"""

import ctypes
import ctypes.wintypes as wt

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wt.DWORD),
        ("u", _INPUT_UNION),
    ]


class POINT(ctypes.Structure):
    _fields_ = [
        ("x", wt.LONG),
        ("y", wt.LONG),
    ]


def enable_per_monitor_dpi() -> bool:
    """Enable Per-Monitor V2 DPI awareness before reading coordinates or UIA rects."""
    user32 = ctypes.windll.user32
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wt.BOOL
        if fn(ctypes.c_void_p(-4)):  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
            return True
    except Exception:
        pass
    try:
        return bool(user32.SetProcessDPIAware())
    except Exception:
        return False


def pixel_to_abs_virtual(x: int, y: int, vleft: int, vtop: int, vwidth: int, vheight: int) -> tuple[int, int]:
    """Convert virtual-desktop pixel coordinates to SendInput 0..65535 normalized range."""
    w = max(vwidth - 1, 1)
    h = max(vheight - 1, 1)
    nx = int(round(((x - vleft) * 65535.0) / w))
    ny = int(round(((y - vtop) * 65535.0) / h))
    nx = max(0, min(65535, nx))
    ny = max(0, min(65535, ny))
    return (nx, ny)


class WinInputBackend:
    """Real Windows SendInput backend."""

    def __init__(self):
        enable_per_monitor_dpi()
        self._user32 = ctypes.windll.user32
        self._user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        self._user32.SendInput.restype = wt.UINT
        self._left_held = False
        self._right_held = False
        self._ctrl_held = False

    def _send_mouse(self, flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
        inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=int(dx),
                dy=int(dy),
                mouseData=int(data) & 0xFFFFFFFF,
                dwFlags=int(flags),
                time=0,
                dwExtraInfo=0,
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _send_key(self, vk: int, up: bool = False) -> None:
        inp = INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(
                wVk=int(vk),
                wScan=0,
                dwFlags=KEYEVENTF_KEYUP if up else 0,
                time=0,
                dwExtraInfo=0,
            ),
        )
        self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = POINT()
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
        return (0, 0)

    def get_virtual_screen_rect(self) -> tuple[int, int, int, int]:
        left = int(self._user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(self._user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = int(self._user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = int(self._user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        return (left, top, max(width, 1), max(height, 1))

    def get_foreground_hwnd(self) -> int:
        return int(self._user32.GetForegroundWindow() or 0)

    def move_relative(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        self._send_mouse(MOUSEEVENTF_MOVE, dx=dx, dy=dy)

    def move_absolute(self, x: int, y: int) -> None:
        vleft, vtop, vwidth, vheight = self.get_virtual_screen_rect()
        nx, ny = pixel_to_abs_virtual(x, y, vleft, vtop, vwidth, vheight)
        self._send_mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, dx=nx, dy=ny)

    def left_down(self) -> None:
        if not self._left_held:
            self._send_mouse(MOUSEEVENTF_LEFTDOWN)
            self._left_held = True

    def left_up(self) -> None:
        if self._left_held:
            self._send_mouse(MOUSEEVENTF_LEFTUP)
            self._left_held = False

    def left_click(self) -> None:
        self._send_mouse(MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_LEFTUP)
        self._left_held = False

    def right_click(self) -> None:
        self._send_mouse(MOUSEEVENTF_RIGHTDOWN | MOUSEEVENTF_RIGHTUP)
        self._right_held = False

    def scroll_2d(self, dx_wheel: int, dy_wheel: int) -> None:
        if dy_wheel:
            self._send_mouse(MOUSEEVENTF_WHEEL, data=dy_wheel)
        if dx_wheel:
            self._send_mouse(MOUSEEVENTF_HWHEEL, data=dx_wheel)

    def zoom_wheel(self, delta_wheel: int) -> None:
        if not delta_wheel:
            return
        try:
            if not self._ctrl_held:
                self._send_key(VK_CONTROL, up=False)
                self._ctrl_held = True
            self._send_mouse(MOUSEEVENTF_WHEEL, data=delta_wheel)
        finally:
            if self._ctrl_held:
                self._send_key(VK_CONTROL, up=True)
                self._ctrl_held = False

    def release_all_buttons(self) -> None:
        if self._left_held:
            self._send_mouse(MOUSEEVENTF_LEFTUP)
            self._left_held = False
        if self._right_held:
            self._send_mouse(MOUSEEVENTF_RIGHTUP)
            self._right_held = False
        if self._ctrl_held:
            self._send_key(VK_CONTROL, up=True)
            self._ctrl_held = False
