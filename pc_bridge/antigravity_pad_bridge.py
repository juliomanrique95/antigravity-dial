"""
Antigravity Hybrid USB + Wi-Fi Dial Sync Bridge for Windows.

Supports simultaneous or seamless fallback operation over:
  - USB-C Composite (HID Vendor VID=0x303A, PID=0x4006, usage_page=0xFF00)
  - Wi-Fi UDP Control (0.0.0.0:18765) + Virtual Mic Audio (0.0.0.0:18766 ->
    VB-Audio Virtual Cable "CABLE Input", appearing in Windows as the real
    microphone "CABLE Output (VB-Audio Virtual Cable)").

Features:
  1. Dynamically mirrors the exact visual top-to-bottom order of the active
     project/section in the Antigravity sidebar (via persistent Windows UI
     Automation STA PowerShell worker).
  2. Pushes project/section name, chat count, active slot, short ASCII titles,
     and contextual UI state (agent working / composer has draft text) to BOTH
     USB HID (if connected) and the active Wi-Fi UDP peer.
  3. Handles chat switching (CMD_SELECT_SLOT), project cycling remembering last
     chat per section (CMD_SWITCH_PROJECT), agent stop (CMD_STOP_AGENT), and
     wireless keyboard shortcuts (CMD_KEY_COMBO).
"""

import atexit
import collections
import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

from magnetic_snap import (
    CMD_TP_FRAME,
    CMD_TP_GESTURE,
    CMD_TP_MODE,
    MagneticTrackpadEngine,
    UiaSnapProvider,
)
from tts_reader import (
    CMD_TTS_PAUSE,
    CMD_TTS_SET_OUTPUT,
    CMD_TTS_SET_TONE,
    CMD_TTS_SET_VOICE,
    CMD_TTS_STATE,
    CMD_TTS_STOP,
    CMD_TTS_TOGGLE,
    TtsReader,
)
from win_input import INPUT, INPUT_KEYBOARD, KEYBDINPUT, WinInputBackend

TTS_CMDS = (
    CMD_TTS_TOGGLE,
    CMD_TTS_STOP,
    CMD_TTS_PAUSE,
    CMD_TTS_SET_OUTPUT,
    CMD_TTS_SET_VOICE,
    CMD_TTS_SET_TONE,
)

try:
    import hid
except ImportError:
    print("ERROR: hidapi not installed. Run: pip install hidapi", flush=True)
    sys.exit(1)

try:
    import numpy as np
    import sounddevice as sd
except ImportError:
    np = None
    sd = None
    print("Warn: sounddevice/numpy missing; wireless virtual mic disabled", flush=True)

USB_VID = 0x303A
USB_PID = 0x4006
VENDOR_USAGE_PAGE = 0xFF00
REPORT_LEN = 64

WIFI_CTRL_PORT = 18765
WIFI_AUDIO_PORT = 18766
AUDIO_MAGIC = b"\xA5\x5A"
AUDIO_SRC_RATE = 16000

CMD_SET_SLOT = 0x01
CMD_SET_ACTIVE = 0x02
CMD_PING = 0x03
CMD_SET_SECTION = 0x04
CMD_SET_UI_STATE = 0x05
CMD_SET_WIFI_SSID = 0x06
CMD_SET_WIFI_PASS = 0x07
CMD_SET_WIFI_COMMIT = 0x08
CMD_SET_HOST_IP = 0x09
CMD_SELECT_SLOT = 0x10
CMD_SWITCH_PROJECT = 0x11
CMD_STOP_AGENT = 0x12
CMD_KEY_COMBO = 0x13
CMD_HELLO = 0x14
CMD_PAIR_REQUEST = 0x15

MAX_SLOTS = 8
NAME_MAX = 23

SCRIPT_DIR = Path(__file__).resolve().parent
SLOTS_FILE = SCRIPT_DIR / "dial_slots.json"
UIA_WORKER_SCRIPT = SCRIPT_DIR / "uia_sidebar_worker.ps1"
UIA_SNAP_WORKER_SCRIPT = SCRIPT_DIR / "uia_snap_worker.ps1"

CREATE_NO_WINDOW = 0x08000000

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

SW_RESTORE = 9
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12
VK_LSHIFT = 0xA0
VK_LCONTROL = 0xA2
VK_LMENU = 0xA4
VK_UP = 0x26
VK_DOWN = 0x28
VK_LBUTTON = 0x01
VK_D = 0x44
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
EXTENDED_VKS = {0x21, 0x22, 0x26, 0x28}  # PageUp, PageDown, Up, Down

HID_KEY_TO_VK = {
    0x04: 0x41,  # A
    0x06: 0x43,  # C
    0x07: 0x44,  # D
    0x10: 0x4D,  # M
    0x28: 0x0D,  # Enter
    0x29: 0x1B,  # Escape
    0x2A: 0x08,  # Backspace
    0x4B: 0x21,  # PageUp
    0x4E: 0x22,  # PageDown
    0x51: 0x28,  # Down
    0x52: 0x26,  # Up
}


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wt.LONG),
        ("top", wt.LONG),
        ("right", wt.LONG),
        ("bottom", wt.LONG),
    ]


def to_ascii_short(text: str, max_len: int = NAME_MAX) -> str:
    text = text.strip()
    for suffix in (" - Antigravity", " — Antigravity", " · Antigravity"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    nfkd = unicodedata.normalize("NFKD", text)
    ascii_str = "".join(ch for ch in nfkd if 0x20 <= ord(ch) <= 0x7E)
    ascii_str = " ".join(ascii_str.split())
    return ascii_str[:max_len].strip()


def enum_antigravity_windows():
    """Return list of dicts: {hwnd, title, short, left, pid} sorted left-to-right."""
    found = []

    def cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        if not title:
            return True
        if title in ("Antigravity Skydive Icon", "Antigravity Skydive Overlay"):
            return True

        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        proc_name = get_process_name(pid.value).lower()
        if "antigravity" in proc_name and "skydive" not in proc_name:
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            found.append({
                "hwnd": hwnd,
                "title": title,
                "short": to_ascii_short(title),
                "left": rect.left,
                "pid": pid.value,
            })
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    found.sort(key=lambda w: (w["left"], w["hwnd"]))
    return found


def get_process_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wt.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def fetch_ls_chats(limit: int = MAX_SLOTS):
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if not addr or not csrf:
        return []
    payload = {"pageSize": limit, "includeArchived": False}
    proj_id = os.environ.get("ANTIGRAVITY_PROJECT_ID", "")
    if proj_id:
        payload["projectId"] = proj_id
    try:
        url = f"http://{addr}/product.v1.ConversationService/ListConversations"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        out = []
        for conv in data.get("conversations", []):
            title = conv.get("annotations", {}).get("title") or conv.get("state", {}).get("summary") or ""
            cid = conv.get("id", "")
            if cid and title:
                out.append({
                    "key": f"conv:{cid}",
                    "id": cid,
                    "short": to_ascii_short(title),
                    "url": "",
                    "title": title,
                })
        return out[:limit]
    except Exception:
        return []


def fetch_conv_running(conv_id: str) -> bool:
    if not conv_id:
        return False
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if not addr or not csrf:
        return False
    try:
        url = f"http://{addr}/product.v1.ConversationService/GetConversation"
        req = urllib.request.Request(
            url,
            data=json.dumps({"conversationId": conv_id}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=0.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        run_state = (data.get("state") or {}).get("runState", "")
        return run_state in ("RUN_STATE_RUNNING", "RUN_STATE_CANCELLING")
    except Exception:
        return False


def focus_window(hwnd: int):
    if not user32.IsWindow(hwnd):
        return
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    fg = user32.GetForegroundWindow()
    if fg == hwnd:
        return
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    if fg_tid and fg_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, fg_tid, True)
    if tgt_tid and tgt_tid != cur_tid:
        user32.AttachThreadInput(cur_tid, tgt_tid, True)
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if tgt_tid and tgt_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, tgt_tid, False)
        if fg_tid and fg_tid != cur_tid:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def _send_vk_scancode(vk: int, key_up: bool = False):
    scan = int(user32.MapVirtualKeyW(vk, 0)) & 0xFF
    flags = 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP
    inp = INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(
            wVk=int(vk),
            wScan=scan,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        ),
    )
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def send_alt_arrow(delta: int):
    vk = VK_DOWN if delta > 0 else VK_UP
    steps = min(abs(delta), 6)
    for _ in range(steps):
        _send_vk_scancode(VK_LMENU, False)
        time.sleep(0.015)
        _send_vk_scancode(vk, False)
        time.sleep(0.025)
        _send_vk_scancode(vk, True)
        time.sleep(0.015)
        _send_vk_scancode(VK_LMENU, True)
        time.sleep(0.05)


def send_ctrl_d():
    _send_vk_scancode(VK_LCONTROL, False)
    time.sleep(0.015)
    _send_vk_scancode(VK_D, False)
    time.sleep(0.025)
    _send_vk_scancode(VK_D, True)
    time.sleep(0.015)
    _send_vk_scancode(VK_LCONTROL, True)


def send_hid_key_combo(mod: int, hid_code: int):
    vk = HID_KEY_TO_VK.get(hid_code)
    if vk is None:
        return
    mods = []
    if mod & 0x11:
        mods.append(VK_LCONTROL)
    if mod & 0x22:
        mods.append(VK_LSHIFT)
    if mod & 0x44:
        mods.append(VK_LMENU)
    for m in mods:
        _send_vk_scancode(m, False)
        time.sleep(0.01)
    _send_vk_scancode(vk, False)
    time.sleep(0.025)
    _send_vk_scancode(vk, True)
    time.sleep(0.01)
    for m in reversed(mods):
        _send_vk_scancode(m, True)
        time.sleep(0.01)


class VirtualMicUdpReceiver:
    """Receives 16kHz 16-bit mono PCM over UDP and feeds VB-Audio Virtual Cable."""

    def __init__(self, port: int = WIFI_AUDIO_PORT):
        self.port = port
        self.sock = None
        self.stream = None
        self.out_rate = AUDIO_SRC_RATE
        self.out_channels = 1
        self.buf = collections.deque()
        self.lock = threading.Lock()
        self.last_rx = 0.0
        self.running = False
        self.thread = None
        self._stream_start_t = 0.0
        self._peak_logged_1s = False

    def _find_cable_candidates(self):
        if sd is None:
            return []
        primary = []
        fallback = []
        for idx, dev in enumerate(sd.query_devices()):
            if dev.get("max_output_channels", 0) < 1:
                continue
            name = (dev.get("name") or "").lower()
            if "cable input" in name or "speakers (vb-audio virtual cable)" in name:
                if "16ch" in name or "16 ch" in name:
                    fallback.append((idx, dev))
                else:
                    primary.append((idx, dev))
            elif "vb-audio" in name:
                fallback.append((idx, dev))

        def api_rank(item):
            api = sd.query_hostapis(item[1]["hostapi"])["name"].lower()
            if "wasapi" in api:
                return 0
            if "directsound" in api:
                return 1
            if "mme" in api:
                return 2
            return 3

        primary.sort(key=api_rank)
        fallback.sort(key=api_rank)
        return primary + fallback

    def _audio_cb(self, outdata, frames, _time_info, _status):
        now = time.monotonic()
        with self.lock:
            if (now - self.last_rx) > 0.08 or len(self.buf) == 0:
                outdata.fill(0)
                return
            needed = frames
            out_arr = np.zeros(needed, dtype=np.int16)
            filled = 0
            while filled < needed and len(self.buf) > 0:
                chunk = self.buf[0]
                take = min(needed - filled, len(chunk))
                out_arr[filled : filled + take] = chunk[:take]
                filled += take
                if take == len(chunk):
                    self.buf.popleft()
                else:
                    self.buf[0] = chunk[take:]
        if self.out_channels == 1:
            outdata[:, 0] = out_arr
        else:
            for ch in range(self.out_channels):
                outdata[:, ch] = out_arr

    def _rx_loop(self):
        while self.running:
            try:
                data, _addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(data) < 6 or data[:2] != AUDIO_MAGIC:
                continue
            pcm_bytes = data[4:]
            n_samples = len(pcm_bytes) // 2
            if n_samples <= 0:
                continue
            samples = np.frombuffer(pcm_bytes[: n_samples * 2], dtype=np.int16).copy()
            if self.out_rate != AUDIO_SRC_RATE:
                out_len = max(1, int(round(n_samples * self.out_rate / AUDIO_SRC_RATE)))
                x_old = np.linspace(0.0, 1.0, n_samples, endpoint=False)
                x_new = np.linspace(0.0, 1.0, out_len, endpoint=False)
                samples = np.interp(x_new, x_old, samples.astype(np.float32)).astype(np.int16)

            max_queued = int(self.out_rate * 0.08)  # Keep latency <= ~80ms
            now = time.monotonic()
            was_idle = (now - self.last_rx) > 2.0
            peak = int(np.max(np.abs(samples))) if samples.size > 0 else 0
            with self.lock:
                self.last_rx = now
                self.buf.append(samples)
                queued = sum(len(c) for c in self.buf)
                while queued > max_queued and len(self.buf) > 1:
                    dropped = self.buf.popleft()
                    queued -= len(dropped)
            if was_idle:
                self._stream_start_t = now
                self._peak_logged_1s = False
                print(
                    f"[WIFI AUDIO] Streaming PCM to CABLE Input (rate={self.out_rate}Hz, ch={self.out_channels}, peak={peak})",
                    flush=True,
                )
            elif not self._peak_logged_1s and (now - self._stream_start_t) >= 1.0:
                self._peak_logged_1s = True
                print(f"[WIFI AUDIO] 1s signal peak={peak}", flush=True)

    def is_streaming(self, window_s: float = 0.75) -> bool:
        with self.lock:
            return self.last_rx > 0.0 and (time.monotonic() - self.last_rx) < window_s

    def start(self):
        if sd is None or np is None:
            return False
        candidates = self._find_cable_candidates()
        if not candidates:
            print("Warn: VB-Audio Virtual Cable 'CABLE Input' not found", flush=True)
            return False

        opened = False
        for idx, dev in candidates:
            api = sd.query_hostapis(dev["hostapi"])["name"]
            def_rate = int(round(dev.get("default_samplerate") or 48000))
            max_ch = int(dev.get("max_output_channels") or 1)
            attempts = [
                (def_rate, 2 if max_ch >= 2 else 1),
                (def_rate, 1),
                (AUDIO_SRC_RATE, 1),
            ]
            for rate, ch in attempts:
                try:
                    blocksize = max(160, int(round(rate * 0.02)))
                    st = sd.OutputStream(
                        device=idx,
                        samplerate=rate,
                        channels=ch,
                        dtype="int16",
                        blocksize=blocksize,
                        callback=self._audio_cb,
                    )
                    st.start()
                    self.stream = st
                    self.out_rate = rate
                    self.out_channels = ch
                    print(
                        f"Virtual Mic active -> '{dev['name']}' ({api}, {rate}Hz, {ch}ch) on UDP 0.0.0.0:{self.port}",
                        flush=True,
                    )
                    opened = True
                    break
                except Exception:
                    continue
            if opened:
                break

        if not opened:
            print("Warn: Could not open any VB-Audio Virtual Cable OutputStream", flush=True)
            return False

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", self.port))
        self.sock.settimeout(0.25)
        self.running = True
        self.thread = threading.Thread(target=self._rx_loop, daemon=True)
        self.thread.start()
        return True

    def close(self):
        self.running = False
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None


class _COM_GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _COM_PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _COM_GUID), ("pid", wt.DWORD)]


class _COM_PROPVARIANT(ctypes.Structure):
    _fields_ = [
        ("vt", wt.WORD),
        ("r1", wt.WORD),
        ("r2", wt.WORD),
        ("r3", wt.WORD),
        ("val", ctypes.c_void_p),
        ("pad", ctypes.c_void_p),
    ]


class WindowsMicSwitcher:
    """Automatically switches Windows default capture device between USB, Wi-Fi Cable, and laptop mic."""

    def __init__(self):
        self._last_mode = None
        self._last_check_t = 0.0
        self._ole32 = ctypes.windll.ole32
        self._ole32.CoInitializeEx(None, 0)
        self._clsid_enum = self._guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
        self._iid_enum = self._guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
        self._clsid_pol = self._guid("{870af99c-171d-4f9e-af0d-e63df40c2bc9}")
        self._iid_pol = self._guid("{f8679f50-850a-41cf-9c72-430f290290c8}")
        self._pkey_name = _COM_PROPERTYKEY(
            self._guid("{A45C254E-DF1C-4EFD-8020-67D146A850E0}"), 14
        )

    def _guid(self, s: str) -> _COM_GUID:
        g = _COM_GUID()
        self._ole32.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
        return g

    @staticmethod
    def _vtbl(ptr, idx: int, restype, *argtypes):
        vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[idx])

    def _release(self, ptr):
        if ptr and getattr(ptr, "value", None):
            try:
                self._vtbl(ptr, 2, wt.ULONG)(ptr)
            except Exception:
                pass

    def _dev_info(self, p_dev):
        dev_id = ""
        name = ""
        pid = ctypes.c_wchar_p()
        if self._vtbl(p_dev, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_wchar_p))(
            p_dev, ctypes.byref(pid)
        ) == 0 and pid.value:
            dev_id = pid.value
            self._ole32.CoTaskMemFree(pid)
        p_store = ctypes.c_void_p()
        if self._vtbl(p_dev, 4, ctypes.c_long, wt.DWORD, ctypes.POINTER(ctypes.c_void_p))(
            p_dev, 0, ctypes.byref(p_store)
        ) == 0 and p_store.value:
            pv = _COM_PROPVARIANT()
            try:
                if self._vtbl(
                    p_store,
                    5,
                    ctypes.c_long,
                    ctypes.POINTER(_COM_PROPERTYKEY),
                    ctypes.POINTER(_COM_PROPVARIANT),
                )(p_store, ctypes.byref(self._pkey_name), ctypes.byref(pv)) == 0:
                    if pv.vt == 31 and pv.val:
                        name = ctypes.wstring_at(pv.val)
            finally:
                try:
                    self._ole32.PropVariantClear(ctypes.byref(pv))
                except Exception:
                    pass
                self._release(p_store)
        return dev_id, name

    def _pick_target(self, endpoints, mode: str):
        if mode == "usb":
            for did, name in endpoints:
                if "antigravity audio control" in name.lower():
                    return did, name
        elif mode == "wifi":
            for did, name in endpoints:
                if "cable output" in name.lower():
                    return did, name
        elif mode == "laptop":
            for did, name in endpoints:
                if "realtek" in name.lower():
                    return did, name
            for did, name in endpoints:
                nl = name.lower()
                if "antigravity audio control" not in nl and "cable output" not in nl:
                    return did, name
        return None, None

    def switch_to(self, mode: str, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and mode == self._last_mode and (now - self._last_check_t) < 3.0:
            return False
        self._last_check_t = now

        p_enum = ctypes.c_void_p()
        p_col = ctypes.c_void_p()
        p_def = ctypes.c_void_p()
        p_pol = ctypes.c_void_p()
        try:
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(self._clsid_enum), None, 23,
                ctypes.byref(self._iid_enum), ctypes.byref(p_enum),
            )
            if hr != 0 or not p_enum.value:
                return False

            cur_id = ""
            if self._vtbl(
                p_enum, 4, ctypes.c_long, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)
            )(p_enum, 1, 0, ctypes.byref(p_def)) == 0 and p_def.value:
                cur_id, _cur_name = self._dev_info(p_def)
                self._release(p_def)
                p_def = ctypes.c_void_p()

            if self._vtbl(
                p_enum, 3, ctypes.c_long, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_void_p)
            )(p_enum, 1, 1, ctypes.byref(p_col)) != 0 or not p_col.value:
                return False

            cnt = wt.UINT(0)
            self._vtbl(p_col, 3, ctypes.c_long, ctypes.POINTER(wt.UINT))(p_col, ctypes.byref(cnt))
            item_fn = self._vtbl(p_col, 4, ctypes.c_long, wt.UINT, ctypes.POINTER(ctypes.c_void_p))
            endpoints = []
            for i in range(cnt.value):
                pd = ctypes.c_void_p()
                if item_fn(p_col, i, ctypes.byref(pd)) == 0 and pd.value:
                    did, name = self._dev_info(pd)
                    self._release(pd)
                    if did:
                        endpoints.append((did, name))

            tgt_id, tgt_name = self._pick_target(endpoints, mode)
            if not tgt_id:
                return False
            if cur_id.lower() == tgt_id.lower():
                self._last_mode = mode
                return False

            if self._ole32.CoCreateInstance(
                ctypes.byref(self._clsid_pol), None, 23,
                ctypes.byref(self._iid_pol), ctypes.byref(p_pol),
            ) != 0 or not p_pol.value:
                return False

            set_def = self._vtbl(p_pol, 13, ctypes.c_long, ctypes.c_wchar_p, wt.DWORD)
            ok_any = False
            for role in (0, 1, 2):  # Console, Multimedia, Communications
                if set_def(p_pol, ctypes.c_wchar_p(tgt_id), role) == 0:
                    ok_any = True
            if ok_any:
                self._last_mode = mode
                print(f"[AUDIO] Default mic -> {tgt_name} (mode={mode})", flush=True)
            return ok_any
        except Exception as e:
            print(f"Warn: default mic switch failed ({mode}): {e}", flush=True)
            return False
        finally:
            self._release(p_pol)
            self._release(p_def)
            self._release(p_col)
            self._release(p_enum)


class UdpControlServer:
    """Non-blocking UDP control server on 0.0.0.0:18765 for wireless ESP32-S3."""

    def __init__(self, port: int = WIFI_CTRL_PORT):
        self.port = port
        self._lock = threading.Lock()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", port))
        self.sock.setblocking(False)
        self.peer_addr = None
        self.last_rx = 0.0
        self.bat_pct = None
        self.remote_audio_streaming = False
        self.last_audio_flag_t = 0.0
        print(f"UDP Control listening on 0.0.0.0:{port}", flush=True)

    def is_online(self) -> bool:
        with self._lock:
            return self.peer_addr is not None and (time.monotonic() - self.last_rx) < 10.0

    def is_remote_recording(self) -> bool:
        with self._lock:
            online = self.peer_addr is not None and (time.monotonic() - self.last_rx) < 10.0
            return online and self.remote_audio_streaming

    def clear_remote_recording(self) -> None:
        with self._lock:
            self.remote_audio_streaming = False

    def read_all_with_addr(self):
        packets = []
        while True:
            try:
                data, addr = self.sock.recvfrom(256)
            except BlockingIOError:
                break
            except OSError:
                break
            if not data:
                continue
            with self._lock:
                was_online = self.peer_addr is not None and (time.monotonic() - self.last_rx) < 10.0
                self.peer_addr = addr
                self.last_rx = time.monotonic()
            if data[0] == CMD_HELLO:
                if len(data) >= 2:
                    self.bat_pct = int(data[1])
                if len(data) >= 3:
                    streaming = bool(int(data[2]) & 0x02)
                    with self._lock:
                        self.remote_audio_streaming = streaming
                        if streaming:
                            self.last_audio_flag_t = time.monotonic()
                if not was_online:
                    print(f"[WIFI] ESP32-S3/Watch connected from {addr[0]}:{addr[1]} (bat={self.bat_pct}%)", flush=True)
                self.send_to(addr, bytes([CMD_PING]))
                continue
            packets.append((list(data), addr))
        return packets

    def read_all(self):
        return [data for data, _addr in self.read_all_with_addr()]

    def send_to(self, addr, payload: bytes):
        if addr is None:
            return
        try:
            self.sock.sendto(payload, addr)
        except OSError:
            pass

    def send(self, payload: bytes):
        with self._lock:
            peer = self.peer_addr
        self.send_to(peer, payload)

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


class UiaSidebarClient:
    """Persistent STA PowerShell client for fast Antigravity sidebar reads & invokes."""

    def __init__(self, script_path: Path):
        self.script_path = script_path
        self.proc = None
        self._lock = threading.RLock()

    def _ensure_started(self) -> bool:
        if self.proc is not None and self.proc.poll() is None:
            return True
        self.close()
        if not self.script_path.exists():
            print(f"Warn: UIA worker script missing: {self.script_path}", flush=True)
            return False
        try:
            self.proc = subprocess.Popen(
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
        except Exception as e:
            print(f"Warn: failed to start UIA worker: {e}", flush=True)
            self.proc = None
            return False

    def _request(self, cmd: str):
        with self._lock:
            if not self._ensure_started():
                return None
            try:
                assert self.proc is not None and self.proc.stdin is not None and self.proc.stdout is not None
                self.proc.stdin.write(cmd + "\n")
                self.proc.stdin.flush()
                while True:
                    line = self.proc.stdout.readline()
                    if line == "":
                        self.close()
                        return None
                    line = line.strip()
                    if not line:
                        continue
                    if line.startswith("{"):
                        return json.loads(line)
            except Exception as e:
                print(f"Warn: UIA worker I/O error: {e}", flush=True)
                self.close()
                return None

    def poll(self, hwnd: int):
        res = self._request(f"POLL {int(hwnd)}")
        if isinstance(res, dict) and res.get("ok"):
            return res
        return None

    def invoke(self, hwnd: int, url: str) -> bool:
        res = self._request(f"INVOKE {int(hwnd)} {url}")
        return bool(isinstance(res, dict) and res.get("ok"))

    def stop_agent(self, hwnd: int) -> bool:
        res = self._request(f"STOP {int(hwnd)}")
        return bool(isinstance(res, dict) and res.get("ok"))

    def close(self):
        with self._lock:
            p = self.proc
            self.proc = None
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
            p.wait(timeout=1.0)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass


def build_section_window(section_items: list, active_idx: int, max_slots: int = MAX_SLOTS):
    if not section_items:
        return ([], 0)
    if active_idx < 0 or active_idx >= len(section_items):
        active_idx = 0
    if len(section_items) > max_slots:
        if active_idx < max_slots:
            window = section_items[:max_slots]
            dial_active = active_idx
        else:
            start = active_idx - max_slots + 1
            window = section_items[start : start + max_slots]
            dial_active = active_idx - start
    else:
        window = section_items
        dial_active = active_idx

    slots_list = []
    for it in window:
        title = (it.get("title") or "").strip()
        cid = it.get("id") or ""
        slots_list.append({
            "key": f"conv:{cid}",
            "id": cid,
            "short": to_ascii_short(title),
            "url": it.get("url") or "",
            "title": title,
        })
    return (slots_list, dial_active)


def format_section_display(raw_sec: str) -> str:
    return "FIJADOS" if raw_sec == "__PINNED__" else raw_sec


def resolve_live_slots(uia_data: dict, win_title: str, max_slots: int = MAX_SLOTS):
    items = uia_data.get("items") or []
    if not items:
        return ("", "", [], 0, [], {})

    doc_title = (uia_data.get("doc_title") or "").strip()
    doc_body = doc_title
    for suffix in (" - Antigravity", " — Antigravity", " · Antigravity"):
        if doc_body.endswith(suffix):
            doc_body = doc_body[: -len(suffix)].strip()
            break

    sections_order = []
    items_by_section = {}
    for it in items:
        s = it.get("section") or "__PINNED__"
        if s not in items_by_section:
            sections_order.append(s)
            items_by_section[s] = []
        items_by_section[s].append(it)

    active_item = None
    best_len = -1
    for it in items:
        t = (it.get("title") or "").strip()
        if not t:
            continue
        if doc_body == t or doc_body.startswith(t + " - ") or doc_body.startswith(t + " — "):
            if len(t) > best_len:
                best_len = len(t)
                active_item = it

    if active_item is None and win_title:
        wt_clean = win_title.strip()
        for ell in ("...", "…"):
            if wt_clean.endswith(ell):
                wt_clean = wt_clean[: -len(ell)].strip()
                break
        if len(wt_clean) >= 4:
            for it in items:
                t = (it.get("title") or "").strip()
                if t.startswith(wt_clean) or wt_clean.startswith(t):
                    active_item = it
                    break

    if active_item is not None:
        sec = active_item.get("section") or "__PINNED__"
    else:
        sec = None
        for s in sections_order:
            if s != "__PINNED__" and (doc_body.endswith(" - " + s) or doc_body.endswith(" — " + s)):
                sec = s
                break
        if sec is None:
            non_pinned = [s for s in sections_order if s != "__PINNED__"]
            sec = non_pinned[0] if non_pinned else "__PINNED__"

    section_items = items_by_section.get(sec) or []
    active_idx = 0
    if active_item is not None:
        active_id = active_item.get("id")
        for idx, it in enumerate(section_items):
            if it.get("id") == active_id:
                active_idx = idx
                break

    slots_list, dial_active = build_section_window(section_items, active_idx, max_slots)
    return (format_section_display(sec), sec, slots_list, dial_active, sections_order, items_by_section)


class SlotMemory:
    def __init__(self, path: Path):
        self.path = path
        self.slots = [None] * MAX_SLOTS
        self.active = 0
        self.section = ""
        self.last_by_section = {}
        self.load()

    def load(self):
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            raw = data.get("slots", [])
            for i in range(min(len(raw), MAX_SLOTS)):
                item = raw[i]
                if isinstance(item, dict) and item.get("key") and item.get("short"):
                    cid = item.get("id") or ""
                    if not cid and item["key"].startswith("conv:"):
                        cid = item["key"][5:]
                    self.slots[i] = {
                        "key": item["key"],
                        "id": cid,
                        "short": item["short"][:NAME_MAX],
                        "url": item.get("url", ""),
                        "title": item.get("title", item["short"]),
                    }
            act = int(data.get("active", 0))
            if 0 <= act < MAX_SLOTS:
                self.active = act
            self.section = str(data.get("section", ""))
            lbs = data.get("last_by_section")
            if isinstance(lbs, dict):
                self.last_by_section = {str(k): str(v) for k, v in lbs.items() if v}
        except Exception as e:
            print(f"Warn: failed to load {self.path}: {e}", flush=True)

    def save(self):
        try:
            self.path.write_text(
                json.dumps(
                    {
                        "section": self.section,
                        "active": self.active,
                        "last_by_section": self.last_by_section,
                        "slots": self.slots,
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception as e:
            print(f"Warn: failed to save {self.path}: {e}", flush=True)

    def set_slots(self, new_slots):
        padded = [None] * MAX_SLOTS
        for i in range(min(len(new_slots), MAX_SLOTS)):
            padded[i] = new_slots[i]
        self.slots = padded

    def count(self) -> int:
        used = max((i + 1 for i, s in enumerate(self.slots) if s is not None), default=1)
        return max(min(used, MAX_SLOTS), 1)

    def active_conv_id(self) -> str:
        if 0 <= self.active < MAX_SLOTS and self.slots[self.active]:
            item = self.slots[self.active]
            if item.get("id"):
                return str(item["id"])
            key = item.get("key", "")
            if key.startswith("conv:"):
                return key[5:]
        return ""


def open_vendor_hid():
    for info in hid.enumerate(USB_VID, USB_PID):
        if info.get("usage_page") == VENDOR_USAGE_PAGE:
            dev = hid.device()
            dev.open_path(info["path"])
            dev.set_nonblocking(True)
            print(f"Connected to USB Dial Sync ({info['path']})", flush=True)
            return dev
    return None


_usb_write_lock = threading.Lock()
_pair_dialog_lock = threading.Lock()


def detect_pc_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.1.187"


def detect_wifi_ssids():
    """Return (active_ssid, unique_ssid_list) using Windows netsh."""
    active = ""
    found = []
    try:
        out = subprocess.check_output(
            ["netsh", "wlan", "show", "interfaces"],
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=3,
        ).decode("utf-8", errors="ignore")
        for line in out.splitlines():
            s = line.strip()
            if s.lower().startswith("ssid") and "bssid" not in s.lower() and ":" in s:
                val = s.split(":", 1)[1].strip()
                if val:
                    active = val
                    break
    except Exception:
        pass
    try:
        out = subprocess.check_output(
            ["netsh", "wlan", "show", "networks"],
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=3,
        ).decode("utf-8", errors="ignore")
        for line in out.splitlines():
            s = line.strip()
            if s.lower().startswith("ssid ") and ":" in s:
                val = s.split(":", 1)[1].strip()
                if val and val not in found:
                    found.append(val)
    except Exception:
        pass
    ordered = []
    if active:
        ordered.append(active)
    for item in found:
        if item != active and item not in ordered:
            ordered.append(item)
    return active, ordered


def launch_pairing_dialog(dev_holder: dict, dev_lock: threading.Lock):
    """Open a topmost Tkinter dialog to push Wi-Fi credentials directly over USB HID."""
    if not _pair_dialog_lock.acquire(blocking=False):
        return

    def _run():
        try:
            import tkinter as tk
            from tkinter import ttk

            active_ssid, ssids = detect_wifi_ssids()
            pc_ip = detect_pc_ip()

            root = tk.Tk()
            root.title("Emparejar Pantalla ESP32-S3 - Wi-Fi")
            root.configure(bg="#0B0F19")
            root.resizable(True, True)
            root.attributes("-topmost", True)

            dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)

            title = tk.Label(
                root,
                text="Emparejar ESP32-S3 con esta Laptop",
                bg="#0B0F19",
                fg="#38BDF8",
                font=("Segoe UI", 13, "bold"),
            )
            title.pack(pady=(16, 4))

            note = tk.Label(
                root,
                text="La pantalla usa Wi-Fi 2.4 GHz (redes dual-band con el mismo nombre funcionan).",
                bg="#0B0F19",
                fg="#94A3B8",
                font=("Segoe UI", 8),
                wraplength=int(380 * dpi_scale),
            )
            note.pack(pady=(0, 12))

            frame = tk.Frame(root, bg="#0B0F19")
            frame.pack(fill="x", padx=int(24 * dpi_scale))

            tk.Label(frame, text="Red Wi-Fi (SSID):", bg="#0B0F19", fg="#F8FAFC", font=("Segoe UI", 10)).pack(anchor="w")
            ssid_var = tk.StringVar(value=active_ssid or (ssids[0] if ssids else ""))
            ssid_cb = ttk.Combobox(frame, textvariable=ssid_var, values=ssids, font=("Segoe UI", 10))
            ssid_cb.pack(fill="x", pady=(2, 10))

            tk.Label(frame, text="Contrasena Wi-Fi:", bg="#0B0F19", fg="#F8FAFC", font=("Segoe UI", 10)).pack(anchor="w")
            pass_var = tk.StringVar(value="")
            pass_entry = tk.Entry(frame, textvariable=pass_var, show="*", font=("Segoe UI", 10), bg="#1E293B", fg="#F8FAFC", insertbackground="#F8FAFC")
            pass_entry.pack(fill="x", pady=(2, 4))

            show_var = tk.BooleanVar(value=False)
            def _toggle_show():
                pass_entry.configure(show="" if show_var.get() else "*")
            tk.Checkbutton(
                frame,
                text="Mostrar contrasena",
                variable=show_var,
                command=_toggle_show,
                bg="#0B0F19",
                fg="#94A3B8",
                selectcolor="#1E293B",
                activebackground="#0B0F19",
                activeforeground="#F8FAFC",
                font=("Segoe UI", 9),
            ).pack(anchor="w", pady=(0, 8))

            tk.Label(frame, text="IP de esta Laptop:", bg="#0B0F19", fg="#F8FAFC", font=("Segoe UI", 10)).pack(anchor="w")
            ip_var = tk.StringVar(value=pc_ip)
            ip_entry = tk.Entry(frame, textvariable=ip_var, font=("Segoe UI", 10), bg="#1E293B", fg="#F8FAFC", insertbackground="#F8FAFC")
            ip_entry.pack(fill="x", pady=(2, 10))

            status_lbl = tk.Label(root, text="", bg="#0B0F19", fg="#34D399", font=("Segoe UI", 9, "bold"))
            status_lbl.pack(pady=(0, 6))

            def _send():
                ssid = ssid_var.get().strip()
                pwd = pass_var.get()
                host_ip = ip_var.get().strip() or pc_ip
                if not ssid:
                    status_lbl.configure(text="Escribe un nombre de red (SSID).", fg="#F87171")
                    return
                with dev_lock:
                    cur = dev_holder.get("dev")
                if cur is None:
                    status_lbl.configure(text="Pantalla USB desconectada. Conectala primero.", fg="#F87171")
                    return
                try:
                    send_usb_packet(cur, bytes([CMD_SET_WIFI_SSID]) + ssid.encode("utf-8")[:32])
                    time.sleep(0.08)
                    send_usb_packet(cur, bytes([CMD_SET_WIFI_PASS]) + pwd.encode("utf-8")[:63])
                    time.sleep(0.08)
                    send_usb_packet(cur, bytes([CMD_SET_WIFI_COMMIT]) + host_ip.encode("ascii", errors="ignore")[:31])
                    print(f"[PC->ESP USB] Sent Wi-Fi pairing config: ssid='{ssid}' host='{host_ip}'", flush=True)
                    status_lbl.configure(text="Enviado! Mira la pantalla circular (se conecta en ~5s).", fg="#34D399")
                    root.after(1800, root.destroy)
                except Exception as exc:
                    status_lbl.configure(text=f"Error USB: {exc}", fg="#F87171")

            btn_row = tk.Frame(root, bg="#0B0F19")
            btn_row.pack(pady=(2, 10))
            tk.Button(
                btn_row,
                text="Emparejar pantalla",
                command=_send,
                bg="#0284C7",
                fg="#F8FAFC",
                activebackground="#0369A1",
                relief="flat",
                font=("Segoe UI", 10, "bold"),
                padx=16,
                pady=6,
            ).pack(side="left", padx=6)
            tk.Button(
                btn_row,
                text="Cancelar",
                command=root.destroy,
                bg="#1E293B",
                fg="#94A3B8",
                activebackground="#334155",
                relief="flat",
                font=("Segoe UI", 10),
                padx=14,
                pady=6,
            ).pack(side="left", padx=6)

            root.update_idletasks()
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            req_w = max(root.winfo_reqwidth() + int(32 * dpi_scale), int(440 * dpi_scale))
            req_h = root.winfo_reqheight() + int(24 * dpi_scale)
            w = min(req_w, max(320, sw - 40))
            h = min(req_h, max(260, sh - 80))
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
            root.minsize(w, h)
            root.geometry(f"{w}x{h}+{x}+{y}")
            root.lift()
            root.after(150, lambda: (root.focus_force(), pass_entry.focus_set()))
            root.bind("<Return>", lambda _e: _send())
            root.mainloop()
        except Exception as e:
            print(f"Warn: pairing dialog error: {e}", flush=True)
        finally:
            _pair_dialog_lock.release()

    threading.Thread(target=_run, name="wifi_pair_ui", daemon=True).start()


def send_usb_packet(dev, payload: bytes):
    pkt = bytearray(REPORT_LEN + 1)
    pkt[0] = 0x00
    n = min(len(payload), REPORT_LEN)
    pkt[1 : 1 + n] = payload[:n]
    with _usb_write_lock:
        dev.write(bytes(pkt))


def send_both(dev, udp_ctrl: UdpControlServer, payload: bytes):
    """Mirror outbound sync packet to USB HID (if connected) and Wi-Fi UDP (if online)."""
    usb_err = None
    if dev is not None:
        try:
            send_usb_packet(dev, payload)
        except Exception as e:
            usb_err = e
    if udp_ctrl.is_online():
        udp_ctrl.send(payload)
    if usb_err is not None:
        raise usb_err


def push_slots_both(dev, udp_ctrl: UdpControlServer, mem: SlotMemory, total: int):
    sec_bytes = to_ascii_short(mem.section, NAME_MAX).encode("ascii", errors="ignore")[:NAME_MAX]
    send_both(dev, udp_ctrl, bytes([CMD_SET_SECTION]) + sec_bytes)
    time.sleep(0.01)
    for i in range(total):
        slot_item = mem.slots[i]
        name = slot_item["short"] if slot_item else f"CHAT {i + 1}"
        flags = 1 if (slot_item and slot_item.get("url")) else 0
        name_bytes = name.encode("ascii", errors="ignore")[:NAME_MAX]
        send_both(dev, udp_ctrl, bytes([CMD_SET_SLOT, i, total, mem.active, flags]) + name_bytes)
        time.sleep(0.01)
    send_both(dev, udp_ctrl, bytes([CMD_SET_ACTIVE, mem.active, total]))


class SidebarPoller:
    """Background thread polling Antigravity sidebar + composer so HID trackpad loop never stalls."""

    def __init__(self, uia: UiaSidebarClient, interval_s: float = 0.6):
        self.uia = uia
        self.interval_s = interval_s
        self._lock = threading.Lock()
        self._stop = False
        self._thread = None
        self._snapshot = None
        self._seq = 0
        self._active_conv_id = ""
        self._active_ag_hwnd = None

    def is_streaming(self, window_s: float = 0.75) -> bool:
        with self.lock:
            return self.last_rx > 0.0 and (time.monotonic() - self.last_rx) < window_s

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop = False
        self._thread = threading.Thread(target=self._run, name="sidebar_poller", daemon=True)
        self._thread.start()

    def set_hints(self, active_conv_id: str, active_ag_hwnd):
        with self._lock:
            self._active_conv_id = active_conv_id or ""
            self._active_ag_hwnd = active_ag_hwnd

    def get_latest(self, last_seq: int):
        with self._lock:
            if self._seq == last_seq or self._snapshot is None:
                return (last_seq, None)
            return (self._seq, self._snapshot)

    def _run(self):
        while not self._stop:
            t0 = time.monotonic()
            try:
                win_list = enum_antigravity_windows()
                with self._lock:
                    cur_ag_hwnd = self._active_ag_hwnd
                    active_cid = self._active_conv_id

                if win_list:
                    fg = user32.GetForegroundWindow()
                    win_hwnds = {w["hwnd"] for w in win_list}
                    if fg in win_hwnds:
                        cur_ag_hwnd = fg
                    elif cur_ag_hwnd not in win_hwnds:
                        cur_ag_hwnd = win_list[0]["hwnd"]
                else:
                    cur_ag_hwnd = None

                win_title = ""
                if cur_ag_hwnd:
                    for w in win_list:
                        if w["hwnd"] == cur_ag_hwnd:
                            win_title = w["title"]
                            break

                uia_data = self.uia.poll(cur_ag_hwnd) if cur_ag_hwnd else None
                ls_chats = [] if (uia_data and uia_data.get("items")) else fetch_ls_chats(MAX_SLOTS)
                ls_running = fetch_conv_running(active_cid) if active_cid else False

                snap = {
                    "win_list": win_list,
                    "active_ag_hwnd": cur_ag_hwnd,
                    "win_title": win_title,
                    "uia_data": uia_data,
                    "ls_chats": ls_chats,
                    "ls_running": ls_running,
                }
                with self._lock:
                    self._snapshot = snap
                    self._seq += 1
            except Exception as e:
                print(f"Warn: sidebar poller error: {e}", flush=True)

            elapsed = time.monotonic() - t0
            wait_s = max(0.05, self.interval_s - elapsed)
            time.sleep(wait_s)

    def close(self):
        self._stop = True


def main():
    print("Antigravity Hybrid USB + Wi-Fi Dial Sync + Trackpad Bridge starting...", flush=True)
    mem = SlotMemory(SLOTS_FILE)
    uia = UiaSidebarClient(UIA_WORKER_SCRIPT)
    poller = SidebarPoller(uia, interval_s=0.6)
    udp_ctrl = UdpControlServer(WIFI_CTRL_PORT)
    vmic = VirtualMicUdpReceiver(WIFI_AUDIO_PORT)
    vmic.start()
    mic_switcher = WindowsMicSwitcher()
    poller.start()

    dev_holder = {"dev": None}
    dev_lock = threading.Lock()
    tp_route = {"source": "", "addr": None}
    tp_route_lock = threading.Lock()
    ctrl_queue: "queue.Queue[list[int]]" = queue.Queue(maxsize=128)
    io_stop = threading.Event()

    def send_tp_feedback(pkt: bytes):
        with tp_route_lock:
            src = tp_route["source"]
            addr = tp_route["addr"]
        if src == "udp" and addr is not None:
            udp_ctrl.send_to(addr, pkt)
            return
        with dev_lock:
            d = dev_holder["dev"]
        if src == "usb" and d is not None:
            try:
                send_usb_packet(d, pkt)
            except Exception:
                pass
            return
        try:
            send_both(d, udp_ctrl, pkt)
        except Exception:
            pass

    def close_usb_dev():
        with dev_lock:
            d = dev_holder["dev"]
            dev_holder["dev"] = None
        if d is not None:
            try:
                d.close()
            except Exception:
                pass

    win_backend = WinInputBackend()
    snap_provider = UiaSnapProvider(UIA_SNAP_WORKER_SCRIPT, cache_ttl_s=0.7)
    snap_provider.start()
    trackpad = MagneticTrackpadEngine(win_backend, snap_provider, feedback_cb=send_tp_feedback)

    def send_tts_state(state: int, out_mode: int, voice_idx: int, tone_idx: int = 0):
        with dev_lock:
            d = dev_holder["dev"]
        try:
            send_both(d, udp_ctrl, bytes([CMD_TTS_STATE, state, out_mode, voice_idx, tone_idx]))
        except Exception:
            pass

    tts = TtsReader(
        output_mode="esp32",
        summary_mode=True,
        dial_slots_path=SLOTS_FILE,
        esp_online_cb=udp_ctrl.is_online,
        on_state=send_tts_state,
        on_log=lambda m: print(f"[TTS] {m}", flush=True),
    )

    def trackpad_io_loop():
        """Dedicated 125 Hz (8 ms) RX + SendInput thread completely decoupled from UIA/sidebar."""
        period_active = 0.008  # 125 Hz
        period_idle = 0.010    # 100 Hz light idle poll
        next_t = time.monotonic()

        while not io_stop.is_set():
            # Drain USB HID non-blocking (single reader thread -> hidapi thread-safe)
            with dev_lock:
                d = dev_holder["dev"]
            if d is not None:
                try:
                    while True:
                        rx = d.read(REPORT_LEN + 1)
                        if not rx:
                            break
                        data = rx[1:] if len(rx) == REPORT_LEN + 1 and rx[0] == 0x00 else rx
                        if not data:
                            continue
                        cmd = int(data[0])
                        if cmd in (CMD_TP_MODE, CMD_TP_FRAME, CMD_TP_GESTURE):
                            with tp_route_lock:
                                tp_route["source"] = "usb"
                                tp_route["addr"] = None
                            trackpad.handle_packet(data)
                        else:
                            try:
                                ctrl_queue.put_nowait(list(data))
                            except queue.Full:
                                pass
                except Exception as e:
                    print(f"USB HID read error (continuing on Wi-Fi if active): {e}", flush=True)
                    with tp_route_lock:
                        usb_owned_tp = (tp_route["source"] == "usb")
                        if usb_owned_tp:
                            tp_route["source"] = ""
                            tp_route["addr"] = None
                    if usb_owned_tp or not udp_ctrl.is_online():
                        trackpad.on_disconnect()
                    close_usb_dev()

            # Drain Wi-Fi UDP non-blocking (routes feedback specifically to Watch 6 or ESP32-S3)
            for data, addr in udp_ctrl.read_all_with_addr():
                cmd = int(data[0])
                if cmd in (CMD_TP_MODE, CMD_TP_FRAME, CMD_TP_GESTURE):
                    with tp_route_lock:
                        tp_route["source"] = "udp"
                        tp_route["addr"] = addr
                    trackpad.handle_packet(data)
                else:
                    try:
                        ctrl_queue.put_nowait(data)
                    except queue.Full:
                        pass

            # Advance smooth magnetic-snap interpolation at fixed 125 Hz cadence
            trackpad.tick()

            step = period_active if trackpad.active else period_idle
            next_t += step
            now_t = time.monotonic()
            sleep_s = next_t - now_t
            if sleep_s > 0.0:
                time.sleep(sleep_s)
            elif sleep_s < -0.05:
                next_t = now_t

    io_thread = threading.Thread(target=trackpad_io_loop, name="trackpad_125hz", daemon=True)
    io_thread.start()

    def _cleanup():
        io_stop.set()
        poller.close()
        tts.close()
        trackpad.on_disconnect()
        snap_provider.close()
        uia.close()
        udp_ctrl.close()
        vmic.close()
        close_usb_dev()

    atexit.register(_cleanup)

    last_usb_try = 0.0
    last_poll_seq = -1
    last_ping = 0.0
    last_sent_sig = None
    last_sent_section = None
    last_sent_ui_state = None
    last_wifi_online = False
    last_any_online_t = time.monotonic()
    last_remote_rec_stop_t = 0.0
    was_remote_wifi_rec = False
    local_pc_mic_until = 0.0
    prev_lbtn_down = False
    win_list = []
    active_ag_hwnd = None
    suppress_active_until = 0.0
    sections_order = []
    items_by_section = {}
    current_raw_sec = ""

    while True:
        now = time.monotonic()

        # Non-blocking USB attach/reconnect check (never blocks Wi-Fi mode)
        with dev_lock:
            cur_dev = dev_holder["dev"]
        if cur_dev is None and (now - last_usb_try) >= 2.0:
            last_usb_try = now
            try:
                opened = open_vendor_hid()
                if opened is not None:
                    with dev_lock:
                        dev_holder["dev"] = opened
                    cur_dev = opened
                    try:
                        host_ip = detect_pc_ip()
                        send_usb_packet(cur_dev, bytes([CMD_SET_HOST_IP]) + host_ip.encode("ascii", errors="ignore")[:31])
                        print(f"[PC->ESP USB] Synced host IP -> {host_ip}", flush=True)
                    except Exception:
                        pass
                    try:
                        send_both(cur_dev, udp_ctrl, tts.state_packet())
                    except Exception:
                        pass
                    last_sent_sig = None
                    last_sent_section = None
                    last_sent_ui_state = None
            except Exception as e:
                print(f"HID open failed: {e}", flush=True)
                close_usb_dev()
                cur_dev = None

        wifi_online = udp_ctrl.is_online()
        if wifi_online and udp_ctrl.peer_addr is not None:
            tts.set_esp_ip(udp_ctrl.peer_addr[0])
        if wifi_online and not last_wifi_online:
            try:
                send_both(cur_dev, udp_ctrl, tts.state_packet())
            except Exception:
                pass
            last_sent_sig = None
            last_sent_section = None
            last_sent_ui_state = None
        last_wifi_online = wifi_online

        remote_wifi_rec = udp_ctrl.is_remote_recording() or vmic.is_streaming(window_s=0.75)

        lbtn_down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        if lbtn_down and not prev_lbtn_down and not trackpad.active:
            if not vmic.is_streaming(window_s=0.5):
                udp_ctrl.clear_remote_recording()
                local_pc_mic_until = now + 20.0
                mic_switcher.switch_to("laptop")
        prev_lbtn_down = lbtn_down

        if remote_wifi_rec:
            mic_switcher.switch_to("wifi")
            was_remote_wifi_rec = True
            last_any_online_t = now
        else:
            if was_remote_wifi_rec:
                last_remote_rec_stop_t = now
                was_remote_wifi_rec = False
            if (now - last_remote_rec_stop_t) >= 0.6:
                if cur_dev is not None and now >= local_pc_mic_until:
                    mic_switcher.switch_to("usb")
                else:
                    mic_switcher.switch_to("laptop")

        # 1. Drain non-trackpad commands forwarded from the 125 Hz IO thread
        latest_select = None
        switch_dirs = []
        stop_requested = False
        key_combos = []

        while True:
            try:
                data = ctrl_queue.get_nowait()
            except queue.Empty:
                break
            cmd = int(data[0])
            if cmd == CMD_SELECT_SLOT and len(data) >= 2:
                target = int(data[1])
                mode = int(data[2]) if len(data) >= 3 else 0
                latest_select = (target, mode)
            elif cmd == CMD_SWITCH_PROJECT:
                direction = int(data[1]) if len(data) >= 2 else 1
                switch_dirs.append(1 if direction else 0)
            elif cmd == CMD_STOP_AGENT:
                stop_requested = True
            elif cmd == CMD_PAIR_REQUEST:
                print("[ESP->PC] PAIR REQUEST -> opening laptop pairing dialog", flush=True)
                launch_pairing_dialog(dev_holder, dev_lock)
            elif cmd in TTS_CMDS:
                if udp_ctrl.peer_addr is not None:
                    tts.set_esp_ip(udp_ctrl.peer_addr[0])
                tts.handle_cmd(data, active_conv_id=mem.active_conv_id())
            elif cmd == CMD_KEY_COMBO and len(data) >= 3:
                key_combos.append((int(data[1]), int(data[2])))

        # Handle wireless keyboard shortcuts
        for mod, hid_code in key_combos:
            if mod == 0x01 and hid_code == 0x10:  # Ctrl+M (record toggle)
                if udp_ctrl.is_remote_recording() or vmic.is_streaming(window_s=0.8):
                    local_pc_mic_until = 0.0
                    switched = mic_switcher.switch_to("wifi", force=True)
                    if switched:
                        time.sleep(0.14)
                    if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                        focus_window(active_ag_hwnd)
                    send_hid_key_combo(mod, hid_code)
                    print(f"[WIFI->PC] KEY Ctrl+M (START watch/wifi mic)", flush=True)
                else:
                    if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                        focus_window(active_ag_hwnd)
                    send_hid_key_combo(mod, hid_code)
                    last_remote_rec_stop_t = time.monotonic()
                    print(f"[WIFI->PC] KEY Ctrl+M (STOP watch/wifi mic -> laptop in 0.6s)", flush=True)
            else:
                if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                    focus_window(active_ag_hwnd)
                send_hid_key_combo(mod, hid_code)
                print(f"[WIFI->PC] KEY mod=0x{mod:02X} hid=0x{hid_code:02X}", flush=True)

        # Handle project switching (top arrows)
        for direction in switch_dirs:
            if not sections_order or not items_by_section:
                print("[ESP->PC] PROJECT ignored: no sections loaded", flush=True)
                break
            cur_idx = sections_order.index(current_raw_sec) if current_raw_sec in sections_order else 0
            step = 1 if direction == 1 else -1
            next_sec = sections_order[(cur_idx + step) % len(sections_order)]
            next_items = items_by_section.get(next_sec) or []
            if not next_items:
                continue

            last_cid = mem.last_by_section.get(next_sec, "")
            target_idx = 0
            if last_cid:
                for idx, it in enumerate(next_items):
                    if it.get("id") == last_cid:
                        target_idx = idx
                        break

            target_it = next_items[target_idx]
            new_slots, dial_active = build_section_window(next_items, target_idx, MAX_SLOTS)
            display_sec = format_section_display(next_sec)

            current_raw_sec = next_sec
            mem.section = display_sec
            mem.set_slots(new_slots)
            mem.active = dial_active
            mem.last_by_section[next_sec] = str(target_it.get("id") or "")
            suppress_active_until = time.monotonic() + 1.8
            total = max(len(new_slots), 1)
            mem.save()

            if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                focus_window(active_ag_hwnd)
            elif win_list:
                active_ag_hwnd = win_list[0]["hwnd"]
                focus_window(active_ag_hwnd)

            url = target_it.get("url") or ""
            ok = False
            if active_ag_hwnd and url:
                ok = uia.invoke(active_ag_hwnd, url)

            try:
                push_slots_both(cur_dev, udp_ctrl, mem, total)
                last_sent_section = mem.section
                last_sent_sig = (
                    mem.section,
                    total,
                    mem.active,
                    tuple((s["key"], s["short"]) if s else ("", "") for s in mem.slots[:total]),
                )
            except Exception:
                if not udp_ctrl.is_online():
                    trackpad.on_disconnect()
                close_usb_dev()
                cur_dev = None
            target_short = to_ascii_short(target_it.get("title") or "")
            print(
                f"[ESP->PC] PROJECT -> {display_sec} ({target_short}) invoke={'ok' if ok else 'fail'}",
                flush=True,
            )

        # Handle direct chat selection (rotary dial release)
        if latest_select is not None and not switch_dirs:
            target, mode = latest_select
            if 0 <= target < MAX_SLOTS:
                prev_active = mem.active
                suppress_active_until = time.monotonic() + 1.8
                mem.active = target

                slot_info = mem.slots[target]
                if current_raw_sec and slot_info and slot_info.get("id"):
                    mem.last_by_section[current_raw_sec] = str(slot_info["id"])
                mem.save()

                name_str = slot_info["short"] if slot_info else f"SLOT {target + 1}"
                print(f"[ESP->PC] SELECT slot={target} mode={mode} ({name_str})", flush=True)

                if mode == 1 and len(win_list) >= 2:
                    focus_window(win_list[target % len(win_list)]["hwnd"])
                else:
                    if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                        focus_window(active_ag_hwnd)
                    elif win_list:
                        active_ag_hwnd = win_list[0]["hwnd"]
                        focus_window(active_ag_hwnd)

                    invoked = False
                    url = slot_info.get("url", "") if slot_info else ""
                    if active_ag_hwnd and url:
                        invoked = uia.invoke(active_ag_hwnd, url)
                        print(f"[ESP->PC] INVOKE {'ok' if invoked else 'fail'} ({name_str})", flush=True)

                    if not invoked and active_ag_hwnd:
                        diff = target - prev_active
                        if diff != 0:
                            send_alt_arrow(diff)

        # Handle stop agent button
        if stop_requested:
            if active_ag_hwnd and user32.IsWindow(active_ag_hwnd):
                focus_window(active_ag_hwnd)
            elif win_list:
                active_ag_hwnd = win_list[0]["hwnd"]
                focus_window(active_ag_hwnd)

            ok = False
            if active_ag_hwnd:
                ok = uia.stop_agent(active_ag_hwnd)
            if not ok:
                send_ctrl_d()
            print(f"[ESP->PC] STOP AGENT (uia={'ok' if ok else 'ctrl+d'})", flush=True)

        # 2. Consume latest background sidebar poll snapshot (non-blocking)
        poller.set_hints(mem.active_conv_id(), active_ag_hwnd)
        new_poll_seq, snap = poller.get_latest(last_poll_seq)
        if snap is not None:
            last_poll_seq = new_poll_seq
            win_list = snap["win_list"]
            active_ag_hwnd = snap["active_ag_hwnd"]
            win_title = snap["win_title"]
            uia_data = snap["uia_data"]

            new_section = ""
            new_raw_sec = ""
            new_slots = []
            new_active = 0
            source_ok = False
            ui_working = False
            has_text = False

            if uia_data:
                ui_working = bool(uia_data.get("ui_working"))
                has_text = bool(uia_data.get("has_text"))
                if uia_data.get("items"):
                    (
                        new_section,
                        new_raw_sec,
                        new_slots,
                        new_active,
                        polled_sections,
                        polled_by_sec,
                    ) = resolve_live_slots(uia_data, win_title, MAX_SLOTS)
                    sections_order = polled_sections
                    items_by_section = polled_by_sec
                    if new_slots:
                        source_ok = True

            if not source_ok:
                if len(win_list) >= 2:
                    new_section = "MONITOR"
                    new_raw_sec = "MONITOR"
                    for w in win_list[:MAX_SLOTS]:
                        new_slots.append({
                            "key": f"win:{w['hwnd']}",
                            "id": "",
                            "short": w["short"],
                            "url": "",
                            "title": w["title"],
                        })
                    fg = user32.GetForegroundWindow()
                    for idx, w in enumerate(win_list[:MAX_SLOTS]):
                        if w["hwnd"] == fg:
                            new_active = idx
                            break
                    source_ok = True
                else:
                    ls_chats = snap["ls_chats"]
                    if ls_chats:
                        new_section = "CHATS"
                        new_raw_sec = "CHATS"
                        new_slots = ls_chats
                        new_active = mem.active if mem.active < len(ls_chats) else 0
                        source_ok = True
                    elif win_list:
                        w = win_list[0]
                        new_section = "VENTANA"
                        new_raw_sec = "VENTANA"
                        new_slots = [{
                            "key": f"win:{w['hwnd']}",
                            "id": "",
                            "short": w["short"],
                            "url": "",
                            "title": w["title"],
                        }]
                        new_active = 0
                        source_ok = True

            if source_ok and now >= suppress_active_until:
                current_raw_sec = new_raw_sec
                mem.section = new_section
                mem.set_slots(new_slots)
                total = max(len(new_slots), 1)
                mem.active = new_active
                if mem.active >= total:
                    mem.active = total - 1
                act_cid = mem.active_conv_id()
                if current_raw_sec and act_cid:
                    mem.last_by_section[current_raw_sec] = act_cid
            else:
                total = max(mem.count(), 1)
                if mem.active >= total:
                    mem.active = 0

            agent_working = ui_working or bool(snap["ls_running"])

            sig = (
                mem.section,
                total,
                mem.active,
                tuple((s["key"], s["short"]) if s else ("", "") for s in mem.slots[:total]),
            )
            ui_state = (agent_working, has_text)

            if cur_dev is not None or udp_ctrl.is_online():
                try:
                    if sig != last_sent_sig:
                        push_slots_both(cur_dev, udp_ctrl, mem, total)
                        last_sent_sig = sig
                        last_sent_section = mem.section
                        mem.save()
                        summary = " | ".join(
                            f"{i + 1}:{mem.slots[i]['short']}" if mem.slots[i] else f"{i + 1}:-"
                            for i in range(total)
                        )
                        link_lbl = "USB+WIFI" if (cur_dev is not None and udp_ctrl.is_online()) else ("USB" if cur_dev is not None else "WIFI")
                        print(
                            f"[PC->ESP {link_lbl}] Synced {total} slots [{mem.section}], active={mem.active + 1}: {summary}",
                            flush=True,
                        )
                    elif mem.section != last_sent_section:
                        sec_bytes = to_ascii_short(mem.section, NAME_MAX).encode("ascii", errors="ignore")[:NAME_MAX]
                        send_both(cur_dev, udp_ctrl, bytes([CMD_SET_SECTION]) + sec_bytes)
                        last_sent_section = mem.section

                    if ui_state != last_sent_ui_state:
                        flags = (0x01 if agent_working else 0) | (0x02 if has_text else 0)
                        send_both(cur_dev, udp_ctrl, bytes([CMD_SET_UI_STATE, flags]))
                        last_sent_ui_state = ui_state
                        print(
                            f"[PC->ESP] UI state: working={int(agent_working)} has_text={int(has_text)}",
                            flush=True,
                        )
                except Exception as e:
                    print(f"USB HID write error: {e}", flush=True)
                    if not udp_ctrl.is_online():
                        trackpad.on_disconnect()
                    close_usb_dev()
                    cur_dev = None

        # 3. Heartbeat every 4s
        if (cur_dev is not None or udp_ctrl.is_online()) and (now - last_ping) >= 4.0:
            last_ping = now
            try:
                send_both(cur_dev, udp_ctrl, bytes([CMD_PING]))
            except Exception:
                if not udp_ctrl.is_online():
                    trackpad.on_disconnect()
                close_usb_dev()
                cur_dev = None

        time.sleep(0.025)


if __name__ == "__main__":
    main()
