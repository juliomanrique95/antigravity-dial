"""
Standalone TTS Voice Reader for Antigravity + ESP32-S3-Touch-LCD-1.46.

Features:
  1. Reads the latest assistant response from the active Antigravity chat via
     `<appDataDir>/brain/<conv_id>/.system_generated/logs/transcript.jsonl`
     (automatically falling back to `transcript_full.jsonl` when `content` is
     truncated), plus optional run-state lookup via ConversationService.
  2. Cleans Markdown, fenced code blocks, inline code, tables, alerts, URLs,
     Windows/POSIX file paths, UUIDs, HTML/XML tags, emojis, and technical
     symbols so Spanish speech sounds natural and fluent.
  3. Low-latency chunked synthesis with instant cancel/stop and pause/resume:
       - Primary backend: `edge-tts` neural Spanish voices (in-memory MP3,
         zero temp files, prefetches chunk N+1 while chunk N plays).
       - Offline fallback: Windows SAPI (`System.Speech` via PowerShell; uses
         an installed `es-*` voice when available, otherwise system default).
  4. Output modes:
       - `pc` (default): PC default speakers via `pygame.mixer`.
       - `esp32`: Streams 16 kHz mono int16 PCM over UDP port 18767 to the
         ESP32-S3 onboard PCM5101A speaker (`I2S_NUM_0`, DIN=47, WS=38, BCK=48).
       - `both`: Simultaneous PC playback and UDP 18767 PCM streaming.

Reserved vendor protocol range (for integration with antigravity_pad_bridge.py):
  ESP32 -> PC:
    0x30 CMD_TTS_TOGGLE     [0x30] or [0x30, mode] (mode: 0=stop_toggle, 1=pause_toggle)
    0x31 CMD_TTS_STOP       [0x31]
    0x32 CMD_TTS_PAUSE      [0x32]
    0x33 CMD_TTS_SET_OUTPUT [0x33, out_mode]       (0=pc, 1=esp32, 2=both)
    0x34 CMD_TTS_SET_VOICE  [0x34] (cycle) or [0x34, voice_idx]
    0x35 CMD_TTS_SET_TONE   [0x35] (cycle) or [0x35, tone_idx]
  PC -> ESP32:
    0x38 CMD_TTS_STATE      [0x38, state, out_mode, voice_idx, tone_idx]
         state: 0=IDLE, 1=LOADING, 2=PLAYING, 3=PAUSED, 4=ERROR
  UDP 18767 audio downlink (PC -> ESP32 PCM5101A):
    Header (6B): [0xA5, 0x5B, seq_lo, seq_hi, rate_code, flags]
    rate_code: 0 = 16000 Hz mono int16 LE (320 samples / 20 ms = 640 B payload)
    flags: bit0 = start-of-stream, bit1 = end-of-stream
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import inspect
import io
import json
import math
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from pathlib import Path
from typing import Callable, Optional

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    import numpy as np
except ImportError:
    np = None

try:
    from scipy.signal import resample_poly
except ImportError:
    resample_poly = None

try:
    import pygame
except ImportError:
    pygame = None


# ---------------------------------------------------------------------------
# Protocol constants (reserved TTS range: 0x30..0x3F, UDP port 18767)
# ---------------------------------------------------------------------------
CMD_TTS_TOGGLE = 0x30
CMD_TTS_STOP = 0x31
CMD_TTS_PAUSE = 0x32
CMD_TTS_SET_OUTPUT = 0x33
CMD_TTS_SET_VOICE = 0x34
CMD_TTS_SET_TONE = 0x35
CMD_TTS_STATE = 0x38

TTS_STATE_IDLE = 0
TTS_STATE_LOADING = 1
TTS_STATE_PLAYING = 2
TTS_STATE_PAUSED = 3
TTS_STATE_ERROR = 4

TTS_OUT_PC = 0
TTS_OUT_ESP32 = 1
TTS_OUT_BOTH = 2

OUT_NAME_TO_CODE = {
    "pc": TTS_OUT_PC,
    "esp32": TTS_OUT_ESP32,
    "both": TTS_OUT_BOTH,
}
OUT_CODE_TO_NAME = {v: k for k, v in OUT_NAME_TO_CODE.items()}

WIFI_TTS_AUDIO_PORT = 18767
TTS_AUDIO_MAGIC = b"\xA5\x5B"
TTS_PCM_RATE = 16000
TTS_PCM_FRAME_SAMPLES = 320  # 20 ms @ 16 kHz
TTS_RATE_CODE_16K = 0

SPANISH_VOICES = [
    "es-CO-SalomeNeural",
    "es-CO-GonzaloNeural",
    "es-MX-DaliaNeural",
    "es-MX-JorgeNeural",
    "es-ES-ElviraNeural",
    "es-ES-AlvaroNeural",
    "es-US-PalomaNeural",
    "es-US-AlonsoNeural",
]

DEFAULT_VOICE = os.environ.get("ANTIGRAVITY_TTS_VOICE", SPANISH_VOICES[0])
DEFAULT_RATE = os.environ.get("ANTIGRAVITY_TTS_RATE", "+0%")
DEFAULT_EQ_PRESET = os.environ.get("ANTIGRAVITY_TTS_EQ", "natural")
EQ_PRESETS = {
    "natural": {
        "hpf_hz": 105.0,
        "lpf_hz": 7600.0,
        "bands": [
            (260.0, 2.0, 0.8),
            (2700.0, -2.0, 1.3),
        ],
    },
    "calida": {
        "hpf_hz": 210.0,
        "lpf_hz": 6800.0,
        "bands": [
            (380.0, 3.0, 0.9),
            (2500.0, -4.0, 1.3),
            (5200.0, -1.5, 1.2),
        ],
    },
    "clara": {
        "hpf_hz": 240.0,
        "lpf_hz": 7200.0,
        "bands": [
            (420.0, 1.5, 0.9),
            (2400.0, -2.5, 1.4),
            (4000.0, 2.0, 1.2),
        ],
    },
    "suave": {
        "hpf_hz": 195.0,
        "lpf_hz": 5600.0,
        "bands": [
            (360.0, 2.5, 0.9),
            (2600.0, -5.0, 1.2),
        ],
    },
    "plana": {
        "hpf_hz": 120.0,
        "lpf_hz": 7500.0,
        "bands": [],
    },
}
TONE_PRESETS = [
    {"name": "natural", "pitch": "+0Hz", "eq": "natural"},
    {"name": "grave", "pitch": "-8Hz", "eq": "calida"},
    {"name": "suave", "pitch": "-4Hz", "eq": "suave"},
    {"name": "clara", "pitch": "+4Hz", "eq": "clara"},
]
TONE_NAME_TO_IDX = {p["name"]: i for i, p in enumerate(TONE_PRESETS)}
DEFAULT_TONE_IDX = 0
DEFAULT_MAX_CHARS = 4000
DEFAULT_SUMMARY_MAX_CHARS = 460
DEFAULT_SUMMARY_MAX_SENTENCES = 4

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_DIAL_SLOTS_PATH = SCRIPT_DIR / "dial_slots.json"
DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_CONV_ID_RE = re.compile(r"^[0-9a-fA-F-]+$")
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

_ALERT_MAP = {
    "NOTE": "Nota:",
    "TIP": "Consejo:",
    "IMPORTANT": "Importante:",
    "WARNING": "Advertencia:",
    "CAUTION": "Precaución:",
}

_KNOWN_EXT_RE = (
    r"(?:c|h|cc|cpp|hpp|py|js|ts|tsx|jsx|json|yaml|yml|toml|ini|cfg|cmake|txt|md|"
    r"bat|ps1|sh|csv|xml|html|css|bin|elf|map|wav|mp3|png|jpg|svg|stl|step|pdf|defaults)"
)


@dataclasses.dataclass
class AssistantMessage:
    conv_id: str
    step_index: int
    content: str
    status: str
    created_at: str
    is_after_last_user: bool
    has_tool_calls: bool
    from_full_log: bool = False


# ---------------------------------------------------------------------------
# Active conversation & transcript extraction
# ---------------------------------------------------------------------------
def _is_valid_conv_id(cid: str) -> bool:
    return bool(cid and len(cid) <= 80 and _CONV_ID_RE.match(cid))


def resolve_active_conv_id(
    explicit_id: Optional[str] = None,
    dial_slots_path: Optional[Path] = None,
    brain_dir: Optional[Path] = None,
) -> str:
    """Resolve the active Antigravity conversation ID."""
    if explicit_id and _is_valid_conv_id(explicit_id.strip()):
        return explicit_id.strip()

    slots_path = dial_slots_path or DEFAULT_DIAL_SLOTS_PATH
    if slots_path.exists():
        try:
            data = json.loads(slots_path.read_text(encoding="utf-8"))
            slots = data.get("slots") or []
            active = int(data.get("active", 0))
            if 0 <= active < len(slots) and isinstance(slots[active], dict):
                item = slots[active]
                cid = str(item.get("id") or "").strip()
                if not cid:
                    key = str(item.get("key") or "")
                    if key.startswith("conv:"):
                        cid = key[5:].strip()
                if _is_valid_conv_id(cid):
                    return cid
        except Exception:
            pass

    root = brain_dir or DEFAULT_BRAIN_DIR
    if root.exists():
        latest_path = None
        latest_mtime = -1.0
        for p in root.glob("*/.system_generated/logs/transcript.jsonl"):
            try:
                mt = p.stat().st_mtime
                if mt > latest_mtime:
                    latest_mtime = mt
                    latest_path = p
            except OSError:
                continue
        if latest_path is not None:
            cid = latest_path.parents[2].name
            if _is_valid_conv_id(cid):
                return cid

    return ""


def get_conv_run_state(conv_id: str, timeout: float = 0.6) -> str:
    """Query ConversationService/GetConversation for runState (best effort)."""
    if not _is_valid_conv_id(conv_id):
        return ""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if not addr or not csrf:
        return ""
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
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return str((data.get("state") or {}).get("runState") or "")
    except Exception:
        return ""


def _iter_jsonl_reverse(path: Path, chunk_size: int = 65536):
    """Yield parsed JSON dicts from a JSONL file starting at the last line."""
    if not path.exists():
        return
    with path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        carry = b""
        while pos > 0:
            read_len = min(chunk_size, pos)
            pos -= read_len
            f.seek(pos, os.SEEK_SET)
            buf = f.read(read_len) + carry
            lines = buf.split(b"\n")
            if pos > 0:
                carry = lines[0]
                lines = lines[1:]
            else:
                carry = b""
            for raw_line in reversed(lines):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    obj = json.loads(raw_line.decode("utf-8", errors="replace"))
                    if isinstance(obj, dict):
                        yield obj
                except json.JSONDecodeError:
                    continue


def _lookup_full_content(full_log_path: Path, step_index: int) -> Optional[str]:
    """Fetch untruncated `content` for `step_index` from transcript_full.jsonl."""
    if not full_log_path.exists():
        return None
    for obj in _iter_jsonl_reverse(full_log_path, chunk_size=131072):
        if obj.get("step_index") == step_index and obj.get("type") == "PLANNER_RESPONSE":
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                return content
            return None
    return None


def get_latest_assistant_message(
    conv_id: str,
    brain_dir: Optional[Path] = None,
) -> Optional[AssistantMessage]:
    """Return the latest non-empty MODEL PLANNER_RESPONSE from transcript.jsonl."""
    if not _is_valid_conv_id(conv_id):
        return None
    root = brain_dir or DEFAULT_BRAIN_DIR
    logs_dir = root / conv_id / ".system_generated" / "logs"
    compact_path = logs_dir / "transcript.jsonl"
    full_path = logs_dir / "transcript_full.jsonl"
    if not compact_path.exists():
        return None

    latest_user_step = -1
    found_msg: Optional[dict] = None

    for obj in _iter_jsonl_reverse(compact_path):
        entry_type = obj.get("type")
        step = obj.get("step_index")
        step_int = int(step) if isinstance(step, int) else -1

        if entry_type == "USER_INPUT" and latest_user_step < 0:
            latest_user_step = step_int
            if found_msg is not None:
                break
            continue

        if found_msg is None and entry_type == "PLANNER_RESPONSE" and obj.get("source") == "MODEL":
            content = obj.get("content")
            if isinstance(content, str) and content.strip():
                found_msg = obj
                if latest_user_step >= 0:
                    break

    if found_msg is None:
        return None

    step_idx = int(found_msg.get("step_index", -1))
    content = str(found_msg.get("content", ""))
    from_full = False
    truncated = found_msg.get("truncated_fields") or []
    if isinstance(truncated, list) and "content" in truncated:
        full_text = _lookup_full_content(full_path, step_idx)
        if full_text:
            content = full_text
            from_full = True

    is_after_user = latest_user_step < 0 or step_idx > latest_user_step
    return AssistantMessage(
        conv_id=conv_id,
        step_index=step_idx,
        content=content,
        status=str(found_msg.get("status") or ""),
        created_at=str(found_msg.get("created_at") or ""),
        is_after_last_user=is_after_user,
        has_tool_calls=bool(found_msg.get("tool_calls")),
        from_full_log=from_full,
    )


# ---------------------------------------------------------------------------
# Markdown / code / path / URL cleaner tuned for natural Spanish TTS
# ---------------------------------------------------------------------------
def _shorten_path_token(raw: str) -> str:
    """Convert a file path or file:// URI into a speakable basename."""
    s = raw.strip()
    s = re.sub(r"^file://+", "", s, flags=re.IGNORECASE)
    # Strip line anchors like #L10-L20
    s = re.sub(r"#L\d+(?:-L?\d+)?$", "", s)
    s = s.replace("\\", "/").rstrip("/")
    if not s:
        return ""
    base = s.rsplit("/", 1)[-1]
    return base or s


def _humanize_identifier(text: str) -> str:
    """Replace underscores inside words with spaces so Spanish TTS flows smoothly."""
    return re.sub(r"(?<=[A-Za-z0-9])_+(?=[A-Za-z0-9])", " ", text)


def _clean_inline_code(match: re.Match) -> str:
    inner = match.group(1).strip()
    if not inner:
        return ""
    # URLs inside backticks
    if re.match(r"^(?:https?|sidecar|conversation)://", inner, flags=re.IGNORECASE):
        return "enlace"
    if re.match(r"^file://", inner, flags=re.IGNORECASE):
        return _humanize_identifier(_shorten_path_token(inner))
    # Windows paths or POSIX multi-segment paths (including spaces inside backticks)
    if re.match(r"^[A-Za-z]:[\\/]", inner) or inner.startswith(("/", "\\")):
        return _humanize_identifier(_shorten_path_token(inner))
    if "/" in inner or "\\" in inner:
        if re.search(rf"\.{_KNOWN_EXT_RE}(?:#L\d+.*)?$", inner, flags=re.IGNORECASE) or inner.count("/") + inner.count("\\") >= 2:
            return _humanize_identifier(_shorten_path_token(inner))
    # Ranges like 0x30..0x3F
    inner = re.sub(r"\b(0x[0-9A-Fa-f]+|\d+)\s*\.\.\s*(0x[0-9A-Fa-f]+|\d+)\b", r"\1 a \2", inner)
    # Host:port like 0.0.0.0:18765
    inner = re.sub(r"\b0\.0\.0\.0:(\d+)\b", r"puerto \1", inner)
    inner = _UUID_RE.sub("", inner)
    inner = inner.replace("×", " por ").replace("->", " a ").replace("→", " a ")
    inner = _humanize_identifier(inner)
    # Strip code punctuation that sounds robotic when read aloud
    inner = re.sub(r"[`*~^{}\[\]|<>\\]", " ", inner)
    return inner.strip()


def _clean_table_block(lines: list[str]) -> str:
    data_rows = []
    for ln in lines:
        stripped = ln.strip()
        # Skip separator rows such as |---|:---:|
        if re.fullmatch(r"\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?", stripped):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        cells = [c for c in cells if c]
        if cells:
            data_rows.append(", ".join(cells))
    if not data_rows:
        return ""
    if len(data_rows) > 10:
        return "Tabla de datos omitida."
    return ". ".join(data_rows) + "."


def clean_markdown_for_tts(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    """Transform Antigravity Markdown responses into natural spoken Spanish."""
    if not text or not text.strip():
        return ""

    s = text.replace("\r\n", "\n").replace("\r", "\n")

    # Detect whether the entire message is just code block(s)
    non_code_probe = re.sub(r"```.*?```|~~~.*?~~~", "", s, flags=re.DOTALL)
    only_code = bool(re.search(r"```|~~~", s)) and not non_code_probe.strip()

    # 1. Remove HTML comments and fenced code blocks
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.DOTALL)
    s = re.sub(r"```.*?```", "\n__CODE_BLOCK__\n", s, flags=re.DOTALL)
    s = re.sub(r"~~~.*?~~~", "\n__CODE_BLOCK__\n", s, flags=re.DOTALL)
    # Handle unclosed trailing code fence (streaming mid-response)
    s = re.sub(r"(?:```|~~~).*$", "\n__CODE_BLOCK__\n", s, flags=re.DOTALL)

    if only_code:
        return "La respuesta solo contiene un bloque de código."

    # Collapse consecutive code-block markers into one concise notice
    s = re.sub(r"(?:\s*__CODE_BLOCK__\s*)+", "\nBloque de código omitido.\n", s)

    # 2. Remove HTML/XML tags while keeping readable inner text
    s = re.sub(r"<\s*br\s*/?\s*>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"</?[A-Za-z][A-Za-z0-9_:-]*(?:\s+[^<>]*)?>", " ", s)

    # 3. Markdown images ![alt](url) and links [label](url)
    s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", lambda m: m.group(1).strip(), s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", lambda m: m.group(1).strip(), s)

    # 4. Inline code spans (handles paths with spaces & code symbols cleanly)
    s = re.sub(r"`([^`\n]+)`", _clean_inline_code, s)

    # 5. Bare URLs, file:// URIs, and UUIDs
    s = re.sub(r"file://+[^\s)>\]\"']+", lambda m: _humanize_identifier(_shorten_path_token(m.group(0))), s, flags=re.IGNORECASE)
    s = re.sub(r"\(\s*(?:https?|sidecar|conversation)://[^\s)]+\s*\)", "", s, flags=re.IGNORECASE)
    s = re.sub(r"(?:https?|sidecar|conversation)://[^\s)>\]\"']+", "enlace", s, flags=re.IGNORECASE)
    s = re.sub(r"\bwww\.[^\s)>\]\"']+", "enlace web", s, flags=re.IGNORECASE)
    s = _UUID_RE.sub("", s)

    # 6. Bare Windows / POSIX file paths outside backticks
    s = re.sub(
        r"\b[A-Za-z]:\\(?:[^\s\\/:*?\"<>|]+\\)*[^\s\\/:*?\"<>|]+",
        lambda m: _humanize_identifier(_shorten_path_token(m.group(0))),
        s,
    )
    s = re.sub(
        rf"(?<![\w:/])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.{_KNOWN_EXT_RE}(?:#L\d+(?:-L?\d+)?)?\b",
        lambda m: _humanize_identifier(_shorten_path_token(m.group(0))),
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"(?<![\w:/])(?:[A-Za-z0-9_.-]+\\)+[A-Za-z0-9_.-]+(?:#L\d+(?:-L?\d+)?)?\b",
        lambda m: _humanize_identifier(_shorten_path_token(m.group(0))),
        s,
    )

    # 7. Process line-by-line for headings, alerts, blockquotes, lists, tables
    raw_lines = s.split("\n")
    out_lines: list[str] = []
    table_buf: list[str] = []

    def flush_table():
        if table_buf:
            cleaned_tbl = _clean_table_block(table_buf)
            if cleaned_tbl:
                out_lines.append(cleaned_tbl)
            table_buf.clear()

    for ln in raw_lines:
        stripped = ln.strip()
        if not stripped:
            flush_table()
            continue

        # Markdown table row detection
        if stripped.count("|") >= 2 and (stripped.startswith("|") or re.search(r"\|\s*:?-{2,}", stripped)):
            table_buf.append(stripped)
            continue
        flush_table()

        # Horizontal rules
        if re.fullmatch(r"[-*_]{3,}", stripped):
            continue

        # GitHub-style alerts: > [!IMPORTANT]
        m_alert = re.match(r"^>+\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", stripped, flags=re.IGNORECASE)
        if m_alert:
            out_lines.append(_ALERT_MAP.get(m_alert.group(1).upper(), ""))
            continue

        # Blockquote marker
        stripped = re.sub(r"^>+\s*", "", stripped)

        # Headings
        m_head = re.match(r"^#{1,6}\s+(.*)$", stripped)
        if m_head:
            head_txt = m_head.group(1).strip().rstrip("#").strip()
            if head_txt and head_txt[-1] not in ".?!:":
                head_txt += "."
            out_lines.append(head_txt)
            continue

        # Checkboxes and bullet lists
        stripped = re.sub(r"^[-*+•▸▪]\s+\[[xX]\]\s+", "Completado: ", stripped)
        stripped = re.sub(r"^[-*+•▸▪]\s+\[\s\]\s+", "Pendiente: ", stripped)
        stripped = re.sub(r"^[-*+•▸▪]\s+", "", stripped)
        # Numbered list markers like "1. Texto" -> keep natural pause without "uno punto"
        stripped = re.sub(r"^(\d+)[.)]\s+", r"\1: ", stripped)

        if stripped and stripped[-1] not in ".?!:,;":
            stripped += "."
        out_lines.append(stripped)

    flush_table()
    s = " ".join(out_lines)

    # 8. Strip inline Markdown formatting (careful not to break snake_case words)
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", s)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", s)

    # 9. Natural Spanish replacements for common technical tokens & symbols
    s = re.sub(r"\b(0x[0-9A-Fa-f]+|\d+)\s*\.\.\s*(0x[0-9A-Fa-f]+|\d+)\b", r"\1 a \2", s)
    s = re.sub(r"\b0\.0\.0\.0:(\d+)\b", r"puerto \1", s)
    s = re.sub(
        r"\b([A-Za-zÁÉÍÓÚáéíóúñÑ]{3,})/([A-Za-zÁÉÍÓÚáéíóúñÑ]{3,})\b",
        r"\1 o \2",
        s,
    )
    replacements = [
        ("→", " a "),
        ("->", " a "),
        ("=>", " implica "),
        ("↔", " entre "),
        ("×", " por "),
        ("≥", " mayor o igual a "),
        ("≤", " menor o igual a "),
        ("!=", " distinto de "),
        ("==", " igual a "),
        ("±", " más o menos "),
        ("°", " grados "),
        ("—", ", "),
        ("–", ", "),
        ("…", "..."),
        ("&amp;", " y "),
        ("&lt;", " menor que "),
        ("&gt;", " mayor que "),
        ("&quot;", " "),
    ]
    for src, dst in replacements:
        s = s.replace(src, dst)

    s = _humanize_identifier(s)

    # 10. Remove remaining stray markdown symbols and emojis/pictographs
    s = re.sub(r"[`*~#|\\^{}\[\]<>]", " ", s)
    cleaned_chars = []
    for ch in s:
        cp = ord(ch)
        if cp < 0x20:
            cleaned_chars.append(" ")
        elif cp <= 0x7E:
            cleaned_chars.append(ch)
        elif 0x00A0 <= cp <= 0x024F or ch in "¿¡€":
            # Latin-1 Supplement (Spanish accents, ñ, ü, ¿, ¡) & Latin Extended
            cleaned_chars.append(ch)
        else:
            # Drop emojis, box-drawing, dingbats, and non-Latin glyphs
            cleaned_chars.append(" ")
    s = "".join(cleaned_chars)

    # 11. Cleanup empty parens, duplicate punctuation, and excess whitespace
    s = re.sub(r"\(\s*[,;:.]*\s*\)", " ", s)
    s = re.sub(r"\s+([.,;:?!])", r"\1", s)
    s = re.sub(r"([.,;:?!])\s*\1+", r"\1", s)
    s = re.sub(r":\s*\.", ".", s)
    s = re.sub(r",\s*\.", ".", s)
    s = re.sub(r"\.\s*,", ".", s)
    s = re.sub(r"\s{2,}", " ", s).strip()

    # Cap length cleanly at a sentence boundary
    if max_chars > 0 and len(s) > max_chars:
        cut = s[:max_chars]
        last_end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
        if last_end > max_chars // 2:
            s = cut[: last_end + 1].strip()
        else:
            s = cut.rsplit(" ", 1)[0].strip().rstrip(",;:") + "."
        s += " Fin del extracto."

    return s


# ---------------------------------------------------------------------------
# Natural summarized Spanish speech (no raw filenames, code, or jargon)
# ---------------------------------------------------------------------------
_FILENAME_RE = re.compile(rf"\b[A-Za-z0-9_.-]+\.{_KNOWN_EXT_RE}(?:#L\d+(?:-L?\d+)?)?\b", re.IGNORECASE)
_VOICE_ID_RE = re.compile(r"\bes-[A-Z]{2}-[A-Za-z]+Neural\b")
_ALL_CAPS_CODE_RE = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b")
_SNAKE_CODE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?:\(\))?\b")
_CAMEL_CODE_RE = re.compile(r"\b[a-z]+[A-Z][A-Za-z0-9]*(?:\(\))?\b")
_HEX_RE = re.compile(r"\b(?:PID\s+)?0x[0-9A-Fa-f]+(?:\s*(?:\.\.|a|-)\s*0x[0-9A-Fa-f]+)?\b", re.IGNORECASE)
_CLI_FLAG_RE = re.compile(r"(?<!\w)--[A-Za-z0-9][A-Za-z0-9_-]*\b")
_KV_METRIC_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9_]*\s*=\s*[^\s,;)]+")
_NUM_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:ms|kHz|Hz|kbps|Mbps|bytes?|B/datagrama|B/paquete|B|KB|MB|px)\b",
    re.IGNORECASE,
)
_FILE_NOUN_RE = (
    r"(?:el\s+|la\s+|los\s+|las\s+|un\s+|una\s+|este\s+|esta\s+|estos\s+|estas\s+)?"
    r"(?:archivos?|m[oó]dulos?|scripts?|documentos?|puente|c[oó]digo|firmware|nota|gu[ií]a|carpeta|driver|archivo de configuraci[oó]n)"
)
_TECHNICAL_PAREN_RE = re.compile(
    rf"\.(?:{_KNOWN_EXT_RE})\b|0x[0-9A-Fa-f]+|\b(?:GPIO|I2S|HID|UDP|TCP|MI_|PID|LV_SYMBOL|PASS|FAIL|DRY-RUN|TTFA|COM\d+)\b|"
    r"\b\d+\s*(?:ms|kHz|Hz|px|B|bytes?)\b|[=<>\\]|->|file://|https?://|[0-9a-fA-F]{8}-[0-9a-fA-F]{4}",
    re.IGNORECASE,
)
_SKIP_LINE_PREFIX_RE = re.compile(
    r"^(?:creados?|modificados?|no modificados?|dependencia(?:s)?(?:\s+a[ñn]adida)?|"
    r"archivos?\s+(?:creados?|modificados?|tocados?)|comando(?:s)?|uso|nota exacta|ruta(?:s)?)\s*:",
    re.IGNORECASE,
)
_SKIP_LINE_CONTENT_RE = re.compile(
    r"\b(?:PASS|FAIL|DRY-RUN|EOF|Traceback|Command exited|idf\.py|esptool)\b|\[(?:PASS|FAIL)\]",
    re.IGNORECASE,
)
_LOW_VALUE_SECTION_RE = re.compile(
    r"\b(?:confirmaci[oó]n|referencia|protocolo|archivos|pruebas?\s+verificadas?|resultados?\s+de\s+verificaci[oó]n|"
    r"comandos?|nota\s+exacta|detalles?\s+t[eé]cnicos?|integraci[oó]n\s+y\s+coordinaci[oó]n)\b",
    re.IGNORECASE,
)
_OPENING_CUE_RE = re.compile(
    r"\b(?:listo|complet\w*|implement\w*|ya qued[oó]|ya est[aá]|funciona\w*|resumen|solucion\w*|"
    r"correg\w*|encontr\w*|confirm\w*|agreg\w*|mejor\w*|integr\w*|actualiz\w*|configur\w*)\b",
    re.IGNORECASE,
)
_NEXT_STEP_CUE_RE = re.compile(
    r"\b(?:ahora|puedes|siguiente paso|recomiendo|propongo|en resumen|queda listo|cuando quieras|quedo atento)\b",
    re.IGNORECASE,
)
_SPANISH_STOPWORDS = {
    "de", "la", "el", "en", "y", "a", "los", "del", "se", "las", "por", "un", "para", "con",
    "no", "una", "su", "al", "lo", "como", "más", "pero", "sus", "le", "ya", "o", "este",
    "esta", "sin", "sobre", "entre", "también", "me", "hasta", "hay", "donde", "que", "es",
}


def _summarize_with_gemini(text: str, timeout: float = 4.0) -> Optional[str]:
    """Optional LLM spoken summary when GEMINI_API_KEY/GOOGLE_API_KEY is present."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
    if not api_key:
        return None
    model = os.environ.get("ANTIGRAVITY_TTS_SUMMARY_MODEL", "gemini-2.5-flash")
    prompt = (
        "Resume en español natural y conversacional la siguiente respuesta de un asistente técnico "
        "para leerla en voz alta por un altavoz.\n"
        "Reglas estrictas:\n"
        "- Máximo 3 a 5 frases cortas (60 a 90 palabras).\n"
        "- NO menciones nombres de archivos (como main.c), rutas, código, símbolos, comandos, "
        "códigos hexadecimales, tablas ni métricas técnicas.\n"
        "- Di solo qué se hizo o respondió, el resultado principal y si hay una pregunta o siguiente paso para el usuario.\n"
        "- Devuelve únicamente el texto listo para leer en voz alta, sin viñetas ni markdown.\n\n"
        f"{text[:6000]}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.25, "maxOutputTokens": 220},
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        cands = data.get("candidates") or []
        if not cands:
            return None
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        out = " ".join(str(p.get("text") or "") for p in parts).strip()
        if not out:
            return None
        out = re.sub(r"[`*_#]+", "", out)
        out = re.sub(r"\s{2,}", " ", out).strip()
        return out
    except Exception:
        return None


def _compute_raw_tech_ratio(raw_line: str) -> float:
    """Estimate how dense a raw markdown line is with code/files/hex/metrics."""
    tokens = raw_line.split()
    if not tokens:
        return 0.0
    tech = 0
    for tok in tokens:
        if (
            "`" in tok
            or _FILENAME_RE.search(tok)
            or _HEX_RE.search(tok)
            or _ALL_CAPS_CODE_RE.search(tok)
            or _CLI_FLAG_RE.search(tok)
            or "file://" in tok
            or "http://" in tok
            or "https://" in tok
            or "=" in tok
            or "\\" in tok
            or (tok.count("/") >= 2)
            or bool(re.search(r"\d", tok) and re.search(r"[A-Za-z]", tok))
        ):
            tech += 1
    return tech / float(len(tokens))


def _naturalize_sentence_for_speech(raw: str) -> str:
    """Strip filenames, paths, hex codes, metrics, and code jargon for fluid Spanish."""
    s = raw.strip()
    if not s:
        return ""

    # 1. Markdown links/images: keep human label unless label itself is a filename/path/URL
    def _link_repl(m: re.Match) -> str:
        label = m.group(1).strip()
        if (
            _FILENAME_RE.fullmatch(label)
            or re.match(r"^(?:https?|file|sidecar|conversation)://", label, re.IGNORECASE)
            or "/" in label
            or "\\" in label
            or _SNAKE_CODE_RE.fullmatch(label)
        ):
            return " __FILE__ "
        return label

    s = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", _link_repl, s)

    # 2. Drop parenthetical technical dumps (keep natural prose parens)
    def _paren_repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        if not inner:
            return " "
        if _TECHNICAL_PAREN_RE.search(inner):
            return " "
        code_hits = (
            len(_ALL_CAPS_CODE_RE.findall(inner))
            + len(_SNAKE_CODE_RE.findall(inner))
            + len(_FILENAME_RE.findall(inner))
        )
        if code_hits >= 2 or re.search(r"\bx\s*=\s*\d|\by\s*=\s*\d", inner, re.IGNORECASE):
            return " "
        return f"({inner})"

    s = re.sub(r"\(([^()]{1,220})\)", _paren_repl, s)

    # 3. Replace backticked technical spans with placeholders or clean short words
    def _bt_repl(m: re.Match) -> str:
        inner = m.group(1).strip()
        if not inner:
            return " "
        if (
            _FILENAME_RE.search(inner)
            or re.match(r"^[A-Za-z]:[\\/]", inner)
            or re.match(r"^(?:file|https?|sidecar|conversation)://", inner, re.IGNORECASE)
            or "/" in inner
            or "\\" in inner
        ):
            return " __FILE__ "
        if (
            _HEX_RE.search(inner)
            or _CLI_FLAG_RE.search(inner)
            or _ALL_CAPS_CODE_RE.search(inner)
            or _KV_METRIC_RE.search(inner)
            or _VOICE_ID_RE.search(inner)
            or re.search(r"[()\[\]{}=<>]", inner)
        ):
            return " "
        if re.fullmatch(r"[A-Za-z0-9_.-]+", inner) and ("_" in inner or "." in inner):
            return " "
        # Natural short phrases like `esp32` or `pc` or `botón de lectura`
        return inner

    s = re.sub(r"`([^`\n]+)`", _bt_repl, s)

    # 4. Strip URLs, file:// URIs, UUIDs, Windows/POSIX paths, bare filenames
    s = re.sub(r"file://+[^\s)>\]\"']+", " __FILE__ ", s, flags=re.IGNORECASE)
    s = re.sub(r"(?:https?|sidecar|conversation)://[^\s)>\]\"']+", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\bwww\.[^\s)>\]\"']+", " ", s, flags=re.IGNORECASE)
    s = _UUID_RE.sub(" ", s)
    s = re.sub(r"\b[A-Za-z]:\\(?:[^\s\\/:*?\"<>|]+\\)*[^\s\\/:*?\"<>|]+", " __FILE__ ", s)
    s = re.sub(
        rf"(?<![\w:/])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.{_KNOWN_EXT_RE}(?:#L\d+(?:-L?\d+)?)?\b",
        " __FILE__ ",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(r"(?<![\w:/])(?:[A-Za-z0-9_.-]+\\)+[A-Za-z0-9_.-]+(?:#L\d+(?:-L?\d+)?)?\b", " __FILE__ ", s)
    s = _FILENAME_RE.sub(" __FILE__ ", s)

    # 5. Strip raw identifiers, voice IDs, CLI flags, metrics, and hex literals
    s = _VOICE_ID_RE.sub(" ", s)
    s = _CLI_FLAG_RE.sub(" ", s)
    s = _KV_METRIC_RE.sub(" ", s)
    s = _HEX_RE.sub(" ", s)
    s = _ALL_CAPS_CODE_RE.sub(" ", s)
    s = re.sub(r"\b[A-Za-z]+:\d+\b", " ", s)
    s = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", " ", s)
    s = _NUM_UNIT_RE.sub(" ", s)
    s = _SNAKE_CODE_RE.sub(" ", s)
    s = _CAMEL_CODE_RE.sub(" ", s)
    s = re.sub(r"\b\d{1,4}\s*[×x]\s*\d{1,4}\b", " ", s)

    # Collapse chained file placeholders like "__FILE__, __FILE__ y __FILE__"
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"__FILE__(?:\s*(?:,|;|y|o|ni)\s*__FILE__)+", "__FILE__", s)

    # "el módulo __FILE__" / "los archivos __FILE__" -> drop __FILE__ silently
    s = re.sub(rf"({_FILE_NOUN_RE})\s+__FILE__\b", r"\1", s, flags=re.IGNORECASE)
    # "en __FILE__" / "de __FILE__" / "del __FILE__" -> natural generic reference
    s = re.sub(r"\ben\s+__FILE__\b", "en el código", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:de|del|desde)\s+__FILE__\b", "del proyecto", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:a|hacia|sobre|para|con|ni)\s+__FILE__\b", "", s, flags=re.IGNORECASE)
    s = s.replace("__FILE__", " ")

    # 6. Strip inline markdown markers & technical symbols
    s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
    s = re.sub(r"__(.+?)__", r"\1", s)
    s = re.sub(r"~~(.+?)~~", r"\1", s)
    s = re.sub(r"(?<!\w)\*(?!\s)(.+?)(?<!\s)\*(?!\w)", r"\1", s)
    s = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", s)
    s = re.sub(
        r"\b([A-Za-zÁÉÍÓÚáéíóúñÑ]{3,})/([A-Za-zÁÉÍÓÚáéíóúñÑ]{3,})\b",
        r"\1 o \2",
        s,
    )
    for src, dst in (
        ("→", " a "),
        ("->", " a "),
        ("=>", " "),
        ("↔", " entre "),
        ("×", " por "),
        ("—", ", "),
        ("–", ", "),
        ("…", "..."),
        ("&amp;", " y "),
    ):
        s = s.replace(src, dst)
    s = re.sub(r"[`*~#|\\^{}\[\]<>+/=]", " ", s)

    # Keep only Latin/Spanish letters, numbers, and clean punctuation
    chars = []
    for ch in s:
        cp = ord(ch)
        if cp < 0x20:
            chars.append(" ")
        elif cp <= 0x7E or (0x00A0 <= cp <= 0x024F) or ch in "¿¡€":
            chars.append(ch)
        else:
            chars.append(" ")
    s = "".join(chars)

    # 7. Clean dangling prepositions/conjunctions/punctuation left behind by removals
    s = re.sub(r"\(\s*[,;:.]*\s*\)", " ", s)
    s = re.sub(r"\s+([.,;:?!])", r"\1", s)
    s = re.sub(r"([,;:])\s*(?:[,;:]\s*)+", r"\1 ", s)
    for _ in range(3):
        s = re.sub(
            r"\b(?:sin\s+(?:tocar|modificar|editar|cambiar|alterar)|en|de|del|con|por|para|sobre|entre|hacia|desde|ni|y|o|sin|al|a|el|la|los|las|un|una)\s*(?=[.,;:?!]|$)",
            "",
            s,
            flags=re.IGNORECASE,
        )
        s = re.sub(r"^[.,;:\s-]+", "", s)
        s = re.sub(r"\s+([.,;:?!])", r"\1", s)
        s = re.sub(r"([,:;])\s*\.", ".", s)
        s = re.sub(r"\.\s*,", ".", s)
        s = re.sub(r"([.,;:?!])\s*\1+", r"\1", s)
        s = re.sub(r"\s{2,}", " ", s).strip()

    # Remove awkward "el código y el código" / repeated generic words
    s = re.sub(r"\ben el c[oó]digo\s+(?:y|o|ni|,)\s+en el c[oó]digo\b", "en el código", s, flags=re.IGNORECASE)
    s = re.sub(r"\bdel proyecto\s+(?:y|o|ni|,)\s+del proyecto\b", "del proyecto", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:de|en|con|por|para)\s*:\s*", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s{2,}", " ", s).strip()
    if s and s[0].islower() and not s.startswith("¿"):
        s = s[0].upper() + s[1:]
    return s


def _jaccard_similarity(a: str, b: str) -> float:
    wa = {w for w in re.findall(r"[a-záéíóúñü0-9]+", a.lower()) if len(w) > 2 and w not in _SPANISH_STOPWORDS}
    wb = {w for w in re.findall(r"[a-záéíóúñü0-9]+", b.lower()) if len(w) > 2 and w not in _SPANISH_STOPWORDS}
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / float(len(wa | wb))


def summarize_for_natural_tts(
    text: str,
    *,
    max_sentences: int = DEFAULT_SUMMARY_MAX_SENTENCES,
    max_chars: int = DEFAULT_SUMMARY_MAX_CHARS,
    allow_llm: bool = True,
) -> str:
    """Distill a technical Antigravity response into a brief, natural Spanish spoken summary."""
    if not text or not text.strip():
        return ""

    if allow_llm:
        llm_out = _summarize_with_gemini(text)
        if llm_out:
            return llm_out

    s = text.replace("\r\n", "\n").replace("\r", "\n")

    # Detect code-only message before stripping
    non_code_probe = re.sub(r"```.*?```|~~~.*?~~~", "", s, flags=re.DOTALL)
    if re.search(r"```|~~~", s) and not non_code_probe.strip():
        return "Te dejé un bloque de código en pantalla para que lo revises."

    # Silently strip HTML comments and fenced code blocks (including unclosed trailing fence)
    s = re.sub(r"<!--.*?-->", " ", s, flags=re.DOTALL)
    s = re.sub(r"```.*?```", "\n", s, flags=re.DOTALL)
    s = re.sub(r"~~~.*?~~~", "\n", s, flags=re.DOTALL)
    s = re.sub(r"(?:```|~~~).*$", "\n", s, flags=re.DOTALL)

    # Walk lines tracking section title and skipping tables, headings, rules, and raw logs
    candidates: list[tuple[int, float, str, bool]] = []  # (order, score, sentence, is_question)
    current_section = ""
    order_idx = 0

    for raw_ln in s.split("\n"):
        stripped = raw_ln.strip()
        if not stripped:
            continue
        # Skip markdown tables and horizontal rules
        if stripped.count("|") >= 2 and (stripped.startswith("|") or re.search(r"\|\s*:?-{2,}", stripped)):
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            continue
        # Track headings without reading them aloud
        m_head = re.match(r"^#{1,6}\s+(.*)$", stripped)
        if m_head:
            current_section = re.sub(r"[`*_#]", "", m_head.group(1)).strip()
            continue
        # GitHub alert tag line
        m_alert = re.match(r"^>+\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*$", stripped, flags=re.IGNORECASE)
        if m_alert:
            continue
        # Remove blockquote & list markers
        content_ln = re.sub(r"^>+\s*", "", stripped)
        content_ln = re.sub(r"^[-*+•▸▪]\s+\[[xX ]\]\s+", "", content_ln)
        content_ln = re.sub(r"^[-*+•▸▪]\s+", "", content_ln)
        content_ln = re.sub(r"^\d+[.)]\s+", "", content_ln).strip()
        if not content_ln:
            continue
        if _SKIP_LINE_PREFIX_RE.match(content_ln) or _SKIP_LINE_CONTENT_RE.search(content_ln):
            continue

        raw_tech_ratio = _compute_raw_tech_ratio(content_ln)
        if raw_tech_ratio > 0.45 and "¿" not in content_ln:
            continue

        cleaned_ln = _naturalize_sentence_for_speech(content_ln)
        if not cleaned_ln:
            continue
        cleaned_ln = cleaned_ln.rstrip(" ,;:")
        if not cleaned_ln:
            continue
        if cleaned_ln[-1] not in ".?!":
            cleaned_ln += "."

        for sent in re.split(r"(?<=[.?!])\s+", cleaned_ln):
            sent = sent.strip()
            if not sent:
                continue
            # Ensure proper ending punctuation
            if sent[-1] not in ".?!":
                sent += "."
            is_q = sent.endswith("?") or "¿" in sent
            letters = sum(1 for ch in sent if ch.isalpha())
            if letters < 12 and not is_q:
                continue
            if len(sent) < 22 and not is_q:
                continue
            alpha_ratio = letters / float(max(len(sent), 1))
            if alpha_ratio < 0.62 and not is_q:
                continue

            # Score sentence suitability for a concise natural spoken summary
            score = 0.0
            if order_idx == 0:
                score += 4.5
            elif order_idx == 1:
                score += 2.6
            elif order_idx == 2:
                score += 1.2

            if _OPENING_CUE_RE.search(sent):
                score += 2.0
            if _NEXT_STEP_CUE_RE.search(sent):
                score += 1.8
            if is_q:
                score += 3.5

            if 35 <= len(sent) <= 185:
                score += 1.6
            elif len(sent) > 220:
                score -= 1.2

            if current_section and _LOW_VALUE_SECTION_RE.search(current_section) and not is_q:
                score -= 2.8
            if raw_tech_ratio > 0.25 and not is_q:
                score -= 2.0
            elif raw_tech_ratio > 0.40 and not is_q:
                score -= 3.5
            # Penalize sentences that still look like raw labels ("Opción 1:", "Puerto:")
            if ":" in sent and len(sent.split(":", 1)[0]) <= 24 and not is_q:
                score -= 0.4
            if re.search(r"\b(?:aviso|fase\s+\d+|resumen)\s*:", sent, re.IGNORECASE):
                score += 0.2

            candidates.append((order_idx, score, sent, is_q))
            order_idx += 1

    if not candidates:
        return "Te dejé los detalles técnicos y el código en pantalla para que los revises."

    # Short, conversational reply -> keep it intact naturally
    joined_all = " ".join(c[2] for c in candidates)
    if len(candidates) <= 3 and len(joined_all) <= 280:
        return joined_all

    # Pick top-scoring sentences (deduplicated) within budget, always keeping final question if present
    selected: list[tuple[int, float, str, bool]] = []
    used_chars = 0

    def _try_add(cand: tuple[int, float, str, bool], force_reserve: bool = False) -> bool:
        nonlocal used_chars
        if any(sel[0] == cand[0] for sel in selected):
            return False
        if any(_jaccard_similarity(sel[2], cand[2]) >= 0.60 for sel in selected):
            return False
        add_len = len(cand[2]) + (1 if selected else 0)
        if not force_reserve and (used_chars + add_len) > max_chars:
            return False
        selected.append(cand)
        used_chars += add_len
        return True

    questions = [c for c in candidates if c[3]]
    last_question = questions[-1] if questions else None

    if last_question is not None and last_question[0] >= max(0, len(candidates) - 4):
        _try_add(last_question, force_reserve=(len(last_question[2]) <= max_chars))

    for cand in sorted(candidates, key=lambda c: (-c[1], c[0])):
        if len(selected) >= max_sentences:
            break
        if cand[1] < -1.5 and selected:
            continue
        _try_add(cand)

    if not selected:
        first_clean = candidates[0][2]
        if len(first_clean) > max_chars:
            cut = first_clean[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + "."
            return cut
        return first_clean

    selected.sort(key=lambda c: c[0])
    out = " ".join(c[2] for c in selected)
    return re.sub(r"\s{2,}", " ", out).strip()


# ---------------------------------------------------------------------------
# Chunking for low first-audio latency
# ---------------------------------------------------------------------------
def split_into_chunks(
    text: str,
    first_chunk_chars: int = 110,
    chunk_chars: int = 260,
) -> list[str]:
    """Split cleaned text into natural chunks (short first chunk for fast start)."""
    t = " ".join(text.split())
    if not t:
        return []

    sentences = re.split(r"(?<=[.?!])\s+", t)
    chunks: list[str] = []
    cur = ""
    limit = first_chunk_chars

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
                limit = chunk_chars
            # Split very long sentences on commas/semicolons/spaces
            clauses = re.split(r"(?<=[,;:])\s+", sent)
            for cl in clauses:
                cl = cl.strip()
                if not cl:
                    continue
                if len(cur) + len(cl) + 1 <= limit:
                    cur = f"{cur} {cl}".strip()
                elif len(cl) <= limit:
                    if cur:
                        chunks.append(cur)
                        limit = chunk_chars
                    cur = cl
                else:
                    words = cl.split(" ")
                    for w in words:
                        if not cur:
                            cur = w
                        elif len(cur) + len(w) + 1 <= limit:
                            cur = f"{cur} {w}"
                        else:
                            chunks.append(cur)
                            limit = chunk_chars
                            cur = w
            continue

        if not cur:
            cur = sent
        elif len(cur) + len(sent) + 1 <= limit:
            cur = f"{cur} {sent}"
        else:
            chunks.append(cur)
            limit = chunk_chars
            cur = sent

    if cur:
        chunks.append(cur)
    return chunks


# ---------------------------------------------------------------------------
# Synthesis helpers (edge-tts in-memory MP3 & Windows SAPI fallback WAV)
# ---------------------------------------------------------------------------
def list_sapi_voices() -> list[dict]:
    """Return installed Windows System.Speech voices (Windows only)."""
    if os.name != "nt":
        return []
    ps_cmd = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { "
        "$v = $_.VoiceInfo; "
        "[PSCustomObject]@{ name=$v.Name; culture=$v.Culture.Name; gender=[string]$v.Gender } "
        "} | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.check_output(
            ["powershell.exe", "-NoProfile", "-Command", ps_cmd],
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=CREATE_NO_WINDOW,
        ).strip()
        if not out:
            return []
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            return [parsed]
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def apply_micro_speaker_eq(
    arr_f32: "np.ndarray",
    sample_rate: int = TTS_PCM_RATE,
    preset: str = DEFAULT_EQ_PRESET,
) -> "np.ndarray":
    """Zero-phase parametric EQ, active-RMS leveling, and soft-limiter tuned for micro-speakers."""
    if arr_f32.size < 16:
        return arr_f32
    cfg = EQ_PRESETS.get((preset or DEFAULT_EQ_PRESET).lower(), EQ_PRESETS["natural"])
    x = arr_f32.astype(np.float32) - float(np.mean(arr_f32))
    n = x.size

    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
    gain = np.zeros_like(freqs, dtype=np.float32)
    nz = freqs > 0.0
    if np.any(nz):
        f = freqs[nz].astype(np.float32)
        hpf_hz = float(cfg["hpf_hz"])
        lpf_hz = float(cfg["lpf_hz"])
        hp = 1.0 / np.sqrt(1.0 + np.minimum(hpf_hz / f, 1e4) ** 8)
        lp = 1.0 / np.sqrt(1.0 + np.minimum(f / lpf_hz, 1e4) ** 8)
        db_curve = np.zeros_like(f, dtype=np.float32)
        for f0, db, q in cfg.get("bands", []):
            sigma_oct = max(0.15, 0.5 / float(q))
            db_curve += float(db) * np.exp(-0.5 * ((np.log2(f / float(f0))) / sigma_oct) ** 2)
        gain[nz] = (hp * lp * (10.0 ** (db_curve / 20.0))).astype(np.float32)

    y = np.fft.irfft(spec * gain, n=n).astype(np.float32)

    # Smooth active-speech RMS normalization (-35 dB gate ~= 0.0178)
    frame_n = max(1, int(sample_rate * 0.02))
    n_frames = n // frame_n
    if n_frames >= 1:
        framed = y[: n_frames * frame_n].reshape(n_frames, frame_n)
        rms_frames = np.sqrt(np.mean(framed * framed, axis=1))
        active = rms_frames[rms_frames > 0.0178]
        if active.size > 0:
            active_rms = float(np.sqrt(np.mean(active * active)))
            if active_rms > 1e-5:
                norm_gain = float(np.clip(0.25 / active_rms, 0.5, 2.4))
                y *= norm_gain

    # Transparent soft-knee limiter: linear below 0.85, smooth peak compression above 0.85
    knee = 0.85
    headroom = 0.13
    ay = np.abs(y)
    over = ay > knee
    if np.any(over):
        y = y.copy()
        y[over] = np.sign(y[over]) * (knee + headroom * np.tanh((ay[over] - knee) / headroom))
    y = y.astype(np.float32)

    # Short fades prevent inter-chunk clicks (3 ms in, 5 ms out)
    fade_in = min(n, max(1, int(sample_rate * 0.003)))
    fade_out = min(n, max(1, int(sample_rate * 0.005)))
    if fade_in > 1:
        y[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)
    if fade_out > 1:
        y[-fade_out:] *= np.linspace(1.0, 0.0, fade_out, dtype=np.float32)

    return np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)


def _resample_fft_fallback(arr_f32: "np.ndarray", src_rate: int, dst_rate: int) -> "np.ndarray":
    """Bandlimited FFT resampling fallback when scipy is unavailable."""
    out_len = max(1, int(round(arr_f32.size * dst_rate / float(src_rate))))
    spec = np.fft.rfft(arr_f32)
    out_spec = np.zeros(out_len // 2 + 1, dtype=np.complex64)
    copy_n = min(spec.size, out_spec.size)
    out_spec[:copy_n] = spec[:copy_n]
    scale = float(out_len) / float(arr_f32.size)
    return (np.fft.irfft(out_spec, n=out_len) * scale).astype(np.float32)


def resample_to_pcm16_mono(
    samples: "np.ndarray",
    src_rate: int,
    dst_rate: int = TTS_PCM_RATE,
    eq_preset: Optional[str] = DEFAULT_EQ_PRESET,
) -> "np.ndarray":
    """Convert int16/float mono or multichannel array to anti-aliased EQ'd mono int16."""
    arr = samples
    if arr.ndim == 2:
        arr = arr.astype(np.float32).mean(axis=1)
    else:
        arr = arr.astype(np.float32)

    if arr.size == 0:
        return np.zeros(0, dtype=np.int16)

    if np.issubdtype(samples.dtype, np.integer):
        arr = arr / 32768.0

    if src_rate != dst_rate:
        if resample_poly is not None:
            g = math.gcd(int(src_rate), int(dst_rate))
            up = int(dst_rate) // g
            down = int(src_rate) // g
            arr = resample_poly(arr, up, down).astype(np.float32)
        else:
            arr = _resample_fft_fallback(arr, int(src_rate), int(dst_rate))

    if eq_preset:
        arr = apply_micro_speaker_eq(arr, sample_rate=int(dst_rate), preset=eq_preset)

    scaled = np.clip(arr * 32767.0, -32768.0, 32767.0)
    return scaled.astype(np.int16)


def _decode_audio_bytes_to_pcm16(
    audio_bytes: bytes,
    fmt: str,
    eq_preset: Optional[str] = DEFAULT_EQ_PRESET,
) -> tuple["np.ndarray", int]:
    """Decode WAV natively or MP3 via pygame.mixer.Sound into anti-aliased EQ'd mono int16 PCM."""
    if np is None:
        raise RuntimeError("numpy is required for PCM decoding")

    if fmt == "wav":
        with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
            rate = wf.getframerate()
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            raw = wf.readframes(wf.getnframes())
        if sw != 2:
            raise RuntimeError(f"Unsupported WAV sample width: {sw}")
        arr = np.frombuffer(raw, dtype=np.int16)
        if ch > 1:
            arr = arr.reshape(-1, ch)
        return resample_to_pcm16_mono(arr, rate, TTS_PCM_RATE, eq_preset=eq_preset), TTS_PCM_RATE

    if pygame is None:
        raise RuntimeError("pygame is required to decode MP3 without ffmpeg")
    init_info = pygame.mixer.get_init()
    if init_info is None:
        pygame.mixer.init(frequency=24000, size=-16, channels=2)
        init_info = pygame.mixer.get_init()
    actual_freq = int(init_info[0]) if init_info else 24000
    snd = pygame.mixer.Sound(io.BytesIO(audio_bytes))
    arr = pygame.sndarray.array(snd)
    return resample_to_pcm16_mono(arr, actual_freq, TTS_PCM_RATE, eq_preset=eq_preset), TTS_PCM_RATE


def _resolve_tone_idx(tone_or_idx: int | str | None) -> int:
    if tone_or_idx is None:
        return DEFAULT_TONE_IDX
    if isinstance(tone_or_idx, int):
        return tone_or_idx % len(TONE_PRESETS)
    key = str(tone_or_idx).strip().lower()
    if key.isdigit() or (key.startswith("-") and key[1:].isdigit()):
        return int(key) % len(TONE_PRESETS)
    return TONE_NAME_TO_IDX.get(key, DEFAULT_TONE_IDX)


class TtsReader:
    """Thread-safe controller for reading active Antigravity chat replies aloud."""

    def __init__(
        self,
        *,
        voice: str = DEFAULT_VOICE,
        rate: str = DEFAULT_RATE,
        output_mode: str = "esp32",
        backend: str = "auto",
        eq_preset: Optional[str] = None,
        tone: int | str | None = None,
        pitch: Optional[str] = None,
        esp_ip: Optional[str] = None,
        esp_audio_port: int = WIFI_TTS_AUDIO_PORT,
        max_chars: int = DEFAULT_MAX_CHARS,
        summary_mode: bool = True,
        dial_slots_path: Optional[Path] = None,
        brain_dir: Optional[Path] = None,
        esp_online_cb: Optional[Callable[[], bool]] = None,
        on_state: Optional[Callable[..., None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ):
        self.voice = voice if voice in SPANISH_VOICES else voice
        self.rate = rate
        self.output_code = OUT_NAME_TO_CODE.get(output_mode.lower(), TTS_OUT_ESP32)
        self.backend = backend.lower()
        self.tone_idx = _resolve_tone_idx(tone)
        tone_cfg = TONE_PRESETS[self.tone_idx]
        self.pitch = pitch if pitch is not None else tone_cfg["pitch"]
        if eq_preset is not None and eq_preset.lower() in EQ_PRESETS:
            self.eq_preset = eq_preset.lower()
        elif tone is not None:
            self.eq_preset = tone_cfg["eq"]
        else:
            self.eq_preset = DEFAULT_EQ_PRESET.lower() if DEFAULT_EQ_PRESET.lower() in EQ_PRESETS else "natural"
        self.esp_ip = esp_ip
        self.esp_audio_port = esp_audio_port
        self.max_chars = max_chars
        self.summary_mode = summary_mode
        self.dial_slots_path = dial_slots_path or DEFAULT_DIAL_SLOTS_PATH
        self.brain_dir = brain_dir or DEFAULT_BRAIN_DIR
        self._esp_online_cb = esp_online_cb
        self._on_state = on_state
        self._on_state_accepts_tone = self._callback_accepts_4_args(on_state)
        self._on_log = on_log

        self._lock = threading.Lock()
        self._mixer_lock = threading.Lock()
        self._state = TTS_STATE_IDLE
        self._gen = 0
        self._paused = False
        self._udp_streaming_ip: Optional[str] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._synth_loop: Optional[asyncio.AbstractEventLoop] = None
        self._synth_task: Optional[asyncio.Task] = None
        self._sapi_proc: Optional[subprocess.Popen] = None
        self._active_channel = None
        self._active_music_buf: Optional[io.BytesIO] = None
        self._udp_sock: Optional[socket.socket] = None
        self._udp_seq = 0
        self._mixer_ready = False
        self._last_error = ""
        self._last_message: Optional[AssistantMessage] = None

    def _log(self, msg: str):
        if self._on_log:
            try:
                self._on_log(msg)
            except Exception:
                pass

    @staticmethod
    def _callback_accepts_4_args(cb: Optional[Callable[..., None]]) -> bool:
        if cb is None:
            return False
        try:
            sig = inspect.signature(cb)
        except (TypeError, ValueError):
            return False
        params = list(sig.parameters.values())
        if any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params):
            return True
        pos = [p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)]
        return len(pos) >= 4

    def _emit_state(self, state: int, out_code: int, v_idx: int, t_idx: int):
        if not self._on_state:
            return
        try:
            if self._on_state_accepts_tone:
                self._on_state(state, out_code, v_idx, t_idx)
            else:
                self._on_state(state, out_code, v_idx)
        except Exception:
            pass

    def _voice_index(self) -> int:
        try:
            return SPANISH_VOICES.index(self.voice)
        except ValueError:
            return 0

    def _set_state(self, state: int, err: str = ""):
        with self._lock:
            self._state = state
            if err:
                self._last_error = err
            elif state != TTS_STATE_ERROR:
                self._last_error = ""
            out_code = self.output_code
            v_idx = self._voice_index()
            t_idx = self.tone_idx
        self._emit_state(state, out_code, v_idx, t_idx)

    @property
    def state(self) -> int:
        with self._lock:
            return self._state

    @property
    def state_name(self) -> str:
        return {
            TTS_STATE_IDLE: "IDLE",
            TTS_STATE_LOADING: "LOADING",
            TTS_STATE_PLAYING: "PLAYING",
            TTS_STATE_PAUSED: "PAUSED",
            TTS_STATE_ERROR: "ERROR",
        }.get(self.state, "UNKNOWN")

    @property
    def output_mode(self) -> str:
        with self._lock:
            return OUT_CODE_TO_NAME.get(self.output_code, "pc")

    @property
    def tone_name(self) -> str:
        with self._lock:
            return TONE_PRESETS[self.tone_idx % len(TONE_PRESETS)]["name"]

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    @property
    def last_message(self) -> Optional[AssistantMessage]:
        with self._lock:
            return self._last_message

    def set_esp_ip(self, ip: Optional[str]):
        with self._lock:
            self.esp_ip = ip

    def set_output_mode(self, mode: int | str):
        if isinstance(mode, str):
            code = OUT_NAME_TO_CODE.get(mode.lower(), TTS_OUT_PC)
        else:
            code = int(mode) if int(mode) in OUT_CODE_TO_NAME else TTS_OUT_PC
        with self._lock:
            self.output_code = code
            st = self._state
            v_idx = self._voice_index()
            t_idx = self.tone_idx
        self._log(f"TTS output -> {OUT_CODE_TO_NAME[code]}")
        self._emit_state(st, code, v_idx, t_idx)

    def set_voice(self, voice_or_idx: int | str | None = None):
        if voice_or_idx is None:
            idx = (self._voice_index() + 1) % len(SPANISH_VOICES)
            new_voice = SPANISH_VOICES[idx]
        elif isinstance(voice_or_idx, int):
            new_voice = SPANISH_VOICES[voice_or_idx % len(SPANISH_VOICES)]
        else:
            new_voice = str(voice_or_idx)
        with self._lock:
            self.voice = new_voice
            st = self._state
            out_code = self.output_code
            v_idx = self._voice_index()
            t_idx = self.tone_idx
        self._log(f"TTS voice -> {new_voice}")
        self._emit_state(st, out_code, v_idx, t_idx)

    def set_tone(self, tone_or_idx: int | str | None = None):
        with self._lock:
            if tone_or_idx is None:
                idx = (self.tone_idx + 1) % len(TONE_PRESETS)
            else:
                idx = _resolve_tone_idx(tone_or_idx)
            preset = TONE_PRESETS[idx]
            self.tone_idx = idx
            self.pitch = preset["pitch"]
            self.eq_preset = preset["eq"]
            st = self._state
            out_code = self.output_code
            v_idx = self._voice_index()
        self._log(f"TTS tone -> [{idx}] {preset['name']} (pitch={preset['pitch']}, eq={preset['eq']})")
        self._emit_state(st, out_code, v_idx, idx)

    def set_eq_preset(self, preset: str):
        key = (preset or "").lower()
        if key not in EQ_PRESETS:
            return
        with self._lock:
            self.eq_preset = key
        self._log(f"TTS EQ -> {key}")

    def state_packet(self) -> bytes:
        with self._lock:
            return bytes([CMD_TTS_STATE, self._state, self.output_code, self._voice_index(), self.tone_idx])

    def _ensure_mixer(self) -> bool:
        if pygame is None:
            return False
        with self._mixer_lock:
            if self._mixer_ready and pygame.mixer.get_init() is not None:
                return True
            try:
                pygame.mixer.init(frequency=24000, size=-16, channels=2, buffer=1024)
                self._mixer_ready = True
                return True
            except Exception as e:
                self._log(f"pygame.mixer.init failed: {e}")
                return False

    def _stop_audio_backends_now(self):
        # Cancel in-flight edge-tts coroutine immediately
        with self._lock:
            loop = self._synth_loop
            task = self._synth_task
            proc = self._sapi_proc
            ch = self._active_channel
            udp_ip = self._udp_streaming_ip
            self._synth_task = None
            self._sapi_proc = None
            self._active_channel = None
            self._udp_streaming_ip = None

        if udp_ip:
            self._send_udp_eos_silence(udp_ip)

        if loop is not None and task is not None and not task.done():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except Exception:
                pass

        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

        if ch is not None:
            try:
                ch.stop()
            except Exception:
                pass

        if pygame is not None and self._mixer_ready:
            with self._mixer_lock:
                try:
                    if pygame.mixer.get_init() is not None:
                        pygame.mixer.music.stop()
                        try:
                            pygame.mixer.music.unload()
                        except Exception:
                            pass
                except Exception:
                    pass
                self._active_music_buf = None

    def stop(self):
        """Immediately stop synthesis and audio playback."""
        with self._lock:
            self._gen += 1
            self._paused = False
        self._stop_audio_backends_now()
        self._set_state(TTS_STATE_IDLE)

    def pause_resume(self) -> str:
        """Toggle between PLAYING and PAUSED without discarding position."""
        with self._lock:
            st = self._state
            ch = self._active_channel
            if st == TTS_STATE_PLAYING:
                self._paused = True
                new_st = TTS_STATE_PAUSED
            elif st == TTS_STATE_PAUSED:
                self._paused = False
                new_st = TTS_STATE_PLAYING
            else:
                return self.state_name

        if pygame is not None and self._mixer_ready:
            with self._mixer_lock:
                try:
                    if ch is not None:
                        ch.pause() if new_st == TTS_STATE_PAUSED else ch.unpause()
                    elif pygame.mixer.get_init() is not None:
                        pygame.mixer.music.pause() if new_st == TTS_STATE_PAUSED else pygame.mixer.music.unpause()
                except Exception:
                    pass
        self._set_state(new_st)
        return self.state_name

    def toggle_read(self, conv_id: Optional[str] = None, pause_mode: bool = False) -> str:
        """
        Primary button handler:
          - If IDLE or ERROR: read latest assistant message from active chat.
          - If LOADING/PLAYING/PAUSED: stop immediately (or pause/resume when pause_mode=True).
        """
        cur = self.state
        if pause_mode and cur in (TTS_STATE_PLAYING, TTS_STATE_PAUSED):
            return self.pause_resume()
        if cur in (TTS_STATE_LOADING, TTS_STATE_PLAYING, TTS_STATE_PAUSED):
            self.stop()
            return "STOPPED"
        ok = self.read_active_chat(conv_id=conv_id)
        return "STARTED" if ok else "ERROR"

    def read_active_chat(self, conv_id: Optional[str] = None) -> bool:
        """Locate the latest assistant reply of the active chat and read it aloud."""
        cid = resolve_active_conv_id(
            explicit_id=conv_id,
            dial_slots_path=self.dial_slots_path,
            brain_dir=self.brain_dir,
        )
        if not cid:
            self._log("No active Antigravity conversation found")
            self._set_state(TTS_STATE_ERROR, "no_active_conv")
            return False

        msg = get_latest_assistant_message(cid, brain_dir=self.brain_dir)
        if msg is None:
            self._log(f"No assistant message found in transcript for {cid}")
            self._set_state(TTS_STATE_ERROR, "no_assistant_msg")
            return False

        with self._lock:
            self._last_message = msg

        if self.summary_mode:
            cleaned = summarize_for_natural_tts(msg.content, max_chars=min(self.max_chars, DEFAULT_SUMMARY_MAX_CHARS))
        else:
            cleaned = clean_markdown_for_tts(msg.content, max_chars=self.max_chars)
        if not cleaned:
            self._set_state(TTS_STATE_ERROR, "empty_cleaned_text")
            return False

        run_state = get_conv_run_state(cid)
        if run_state == "RUN_STATE_RUNNING" and not msg.is_after_last_user:
            cleaned = f"El agente sigue trabajando. Hasta ahora, {cleaned[0].lower() + cleaned[1:] if len(cleaned) > 1 and not cleaned.startswith('¿') else cleaned}"

        self._log(
            f"Reading conv={cid[:8]} step={msg.step_index} "
            f"(summary={self.summary_mode}, full={msg.from_full_log}, run={run_state or '?'}, chars={len(cleaned)})"
        )
        return self.read_text(cleaned)

    def read_text(self, text: str, already_clean: bool = True) -> bool:
        """Start reading arbitrary text in background worker threads."""
        if already_clean:
            cleaned = text.strip()
        elif self.summary_mode:
            cleaned = summarize_for_natural_tts(text, max_chars=min(self.max_chars, DEFAULT_SUMMARY_MAX_CHARS))
        else:
            cleaned = clean_markdown_for_tts(text, max_chars=self.max_chars)
        chunks = split_into_chunks(cleaned)
        if not chunks:
            self._set_state(TTS_STATE_ERROR, "empty_text")
            return False

        with self._lock:
            self._gen += 1
            my_gen = self._gen
            self._paused = False
            out_code = self.output_code
            voice = self.voice
            rate = self.rate
            pitch = self.pitch
            eq_preset = self.eq_preset
            esp_ip = self.esp_ip

        self._stop_audio_backends_now()
        self._set_state(TTS_STATE_LOADING)

        t = threading.Thread(
            target=self._run_pipeline,
            args=(my_gen, chunks, out_code, voice, rate, pitch, eq_preset, esp_ip),
            daemon=True,
            name=f"tts-play-{my_gen}",
        )
        with self._lock:
            self._worker_thread = t
        t.start()
        return True

    def handle_cmd(self, data: list[int] | bytes, active_conv_id: Optional[str] = None) -> bool:
        """Dispatch a vendor HID/UDP packet in the reserved 0x30..0x3F range."""
        if not data:
            return False
        cmd = int(data[0])
        if cmd == CMD_TTS_TOGGLE:
            pause_mode = len(data) >= 2 and int(data[1]) == 1
            self.toggle_read(conv_id=active_conv_id, pause_mode=pause_mode)
            return True
        if cmd == CMD_TTS_STOP:
            self.stop()
            return True
        if cmd == CMD_TTS_PAUSE:
            self.pause_resume()
            return True
        if cmd == CMD_TTS_SET_OUTPUT:
            if len(data) < 2 or int(data[1]) == 0xFF:
                self.set_output_mode((self.output_code + 1) % 3)
            else:
                self.set_output_mode(int(data[1]))
            return True
        if cmd == CMD_TTS_SET_VOICE:
            if len(data) < 2 or int(data[1]) == 0xFF:
                self.set_voice(None)
            else:
                self.set_voice(int(data[1]))
            return True
        if cmd == CMD_TTS_SET_TONE:
            if len(data) < 2 or int(data[1]) == 0xFF:
                self.set_tone(None)
            else:
                self.set_tone(int(data[1]))
            return True
        return False

    def close(self):
        self.stop()
        with self._lock:
            sock = self._udp_sock
            self._udp_sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        if pygame is not None and self._mixer_ready:
            with self._mixer_lock:
                try:
                    pygame.mixer.quit()
                except Exception:
                    pass
                self._mixer_ready = False

    # ------------------------------------------------------------------
    # Internal synthesis & playback pipeline
    # ------------------------------------------------------------------
    def _is_active_gen(self, gen: int) -> bool:
        with self._lock:
            return self._gen == gen

    def _synth_edge_bytes(self, gen: int, text: str, voice: str, rate: str, pitch: str = "+0Hz") -> bytes:
        if edge_tts is None:
            raise RuntimeError("edge-tts not installed")

        async def _collect() -> bytes:
            buf = bytearray()
            comm = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
            async for chunk in comm.stream():
                if not self._is_active_gen(gen):
                    raise asyncio.CancelledError()
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        loop = asyncio.new_event_loop()
        with self._lock:
            if self._gen != gen:
                loop.close()
                raise asyncio.CancelledError()
            self._synth_loop = loop
            task = loop.create_task(_collect())
            self._synth_task = task
        try:
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(task)
        finally:
            with self._lock:
                if self._synth_loop is loop:
                    self._synth_loop = None
                    self._synth_task = None
            try:
                loop.close()
            except Exception:
                pass

    def _synth_sapi_wav_bytes(self, gen: int, text: str) -> bytes:
        if os.name != "nt":
            raise RuntimeError("Windows SAPI fallback is only available on Windows")
        if not self._is_active_gen(gen):
            raise RuntimeError("cancelled")

        fd_txt, txt_path = tempfile.mkstemp(prefix="agy_tts_", suffix=".txt")
        fd_wav, wav_path = tempfile.mkstemp(prefix="agy_tts_", suffix=".wav")
        os.close(fd_txt)
        os.close(fd_wav)
        try:
            Path(txt_path).write_text(text, encoding="utf-8")
            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "$es = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1; "
                "if ($null -ne $es) { $s.SelectVoice($es.VoiceInfo.Name) }; "
                "$s.Rate = 1; "
                f"$txt = Get-Content -Raw -Encoding UTF8 -LiteralPath '{txt_path}'; "
                "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo("
                "16000, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
                f"$s.SetOutputToWaveFile('{wav_path}', $fmt); "
                "$s.Speak($txt); "
                "$s.Dispose()"
            )
            proc = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-Command", ps_script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            with self._lock:
                if self._gen != gen:
                    proc.kill()
                    raise RuntimeError("cancelled")
                self._sapi_proc = proc
            proc.wait(timeout=25)
            with self._lock:
                if self._sapi_proc is proc:
                    self._sapi_proc = None
            if proc.returncode != 0 or not self._is_active_gen(gen):
                raise RuntimeError("SAPI synthesis interrupted or failed")
            return Path(wav_path).read_bytes()
        finally:
            for p in (txt_path, wav_path):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _synthesize_chunk(self, gen: int, text: str, voice: str, rate: str, pitch: str = "+0Hz") -> tuple[bytes, str]:
        if self.backend == "sapi":
            return self._synth_sapi_wav_bytes(gen, text), "wav"
        if self.backend == "edge":
            return self._synth_edge_bytes(gen, text, voice, rate, pitch=pitch), "mp3"
        # auto: edge-tts primary, SAPI offline fallback
        try:
            return self._synth_edge_bytes(gen, text, voice, rate, pitch=pitch), "mp3"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if not self._is_active_gen(gen):
                raise
            self._log(f"edge-tts failed ({e}); falling back to Windows SAPI")
            return self._synth_sapi_wav_bytes(gen, text), "wav"

    def _ensure_udp_sock(self) -> socket.socket:
        with self._lock:
            if self._udp_sock is None:
                self._udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            return self._udp_sock

    def _send_udp_eos_silence(self, esp_ip: str):
        """Send one silence frame with flags=0x02 so PCM5101A mutes immediately on stop."""
        try:
            sock = self._ensure_udp_sock()
            with self._lock:
                seq = self._udp_seq & 0xFFFF
                self._udp_seq += 1
            pkt = (
                TTS_AUDIO_MAGIC
                + struct.pack("<HBB", seq, TTS_RATE_CODE_16K, 0x02)
                + (b"\x00" * (TTS_PCM_FRAME_SAMPLES * 2))
            )
            sock.sendto(pkt, (esp_ip, self.esp_audio_port))
        except OSError:
            pass

    def _is_esp_available(self, esp_ip: Optional[str]) -> bool:
        if not esp_ip:
            return False
        if self._esp_online_cb is not None:
            try:
                return bool(self._esp_online_cb())
            except Exception:
                return False
        return True

    def _play_chunk_pc_only(self, gen: int, audio_bytes: bytes, fmt: str):
        if not self._ensure_mixer():
            raise RuntimeError("PC audio mixer unavailable")
        buf = io.BytesIO(audio_bytes)
        with self._mixer_lock:
            if not self._is_active_gen(gen):
                return
            self._active_music_buf = buf
            pygame.mixer.music.load(buf, fmt)
            pygame.mixer.music.play()
        self._set_state(TTS_STATE_PLAYING)

        while self._is_active_gen(gen):
            with self._lock:
                paused = self._paused
            if paused:
                time.sleep(0.03)
                continue
            with self._mixer_lock:
                busy = pygame.mixer.music.get_busy()
            if not busy:
                break
            time.sleep(0.025)

    def _play_chunk_udp(
        self,
        gen: int,
        audio_bytes: bytes,
        fmt: str,
        esp_ip: str,
        also_play_pc: bool,
        is_first: bool,
        is_last: bool,
        eq_preset: Optional[str] = None,
    ):
        preset = eq_preset if eq_preset is not None else self.eq_preset
        pcm, rate = _decode_audio_bytes_to_pcm16(audio_bytes, fmt, eq_preset=preset)
        if pcm.size == 0:
            return

        sock = self._ensure_udp_sock()
        ch = None
        if also_play_pc and self._ensure_mixer():
            snd = pygame.mixer.Sound(io.BytesIO(audio_bytes))
            with self._mixer_lock:
                if not self._is_active_gen(gen):
                    return
                ch = snd.play()
            with self._lock:
                self._active_channel = ch

        self._set_state(TTS_STATE_PLAYING)

        frame_n = TTS_PCM_FRAME_SAMPLES
        frame_dur = frame_n / float(rate)
        prefill_frames = 3  # Burst first 60 ms on start-of-stream so ring buffer fills immediately
        total = pcm.size
        offset = 0
        sent_idx = 0
        next_deadline = time.monotonic()

        with self._lock:
            self._udp_streaming_ip = esp_ip

        try:
            while offset < total and self._is_active_gen(gen):
                with self._lock:
                    paused = self._paused
                if paused:
                    time.sleep(0.03)
                    next_deadline = time.monotonic()
                    continue

                end = min(offset + frame_n, total)
                chunk_pcm = pcm[offset:end]
                if chunk_pcm.size < frame_n:
                    chunk_pcm = np.pad(chunk_pcm, (0, frame_n - chunk_pcm.size), mode="constant")
                flags = 0
                if is_first and offset == 0:
                    flags |= 0x01
                if is_last and end >= total:
                    flags |= 0x02

                with self._lock:
                    seq = self._udp_seq & 0xFFFF
                    self._udp_seq += 1

                pkt = TTS_AUDIO_MAGIC + struct.pack("<HBB", seq, TTS_RATE_CODE_16K, flags) + chunk_pcm.tobytes()
                try:
                    sock.sendto(pkt, (esp_ip, self.esp_audio_port))
                except OSError as e:
                    self._log(f"UDP {self.esp_audio_port} send error: {e}")

                offset = end
                sent_idx += 1
                if is_first and sent_idx < prefill_frames:
                    next_deadline = time.monotonic()
                    continue
                next_deadline += frame_dur
                sleep_s = next_deadline - time.monotonic()
                if sleep_s > 0.002:
                    time.sleep(sleep_s)
                elif sleep_s < -0.1:
                    next_deadline = time.monotonic()

            if ch is not None:
                while self._is_active_gen(gen):
                    with self._lock:
                        paused = self._paused
                    if paused:
                        time.sleep(0.03)
                        continue
                    if not ch.get_busy():
                        break
                    time.sleep(0.025)
        finally:
            if is_last:
                with self._lock:
                    if self._udp_streaming_ip == esp_ip:
                        self._udp_streaming_ip = None
            if ch is not None:
                with self._lock:
                    if self._active_channel is ch:
                        self._active_channel = None
                try:
                    if not self._is_active_gen(gen):
                        ch.stop()
                except Exception:
                    pass

    def _run_pipeline(
        self,
        gen: int,
        chunks: list[str],
        out_code: int,
        voice: str,
        rate: str,
        pitch: str,
        eq_preset: str,
        esp_ip: Optional[str],
    ):
        audio_q: "queue.Queue[Optional[tuple[str, bytes, str] | Exception]]" = queue.Queue(maxsize=2)

        def producer():
            try:
                for idx, chunk in enumerate(chunks):
                    if not self._is_active_gen(gen):
                        break
                    audio_bytes, fmt = self._synthesize_chunk(gen, chunk, voice, rate, pitch=pitch)
                    if not self._is_active_gen(gen):
                        break
                    audio_q.put((chunk, audio_bytes, fmt))
            except asyncio.CancelledError:
                pass
            except Exception as e:
                if self._is_active_gen(gen):
                    audio_q.put(e)
            finally:
                audio_q.put(None)

        prod = threading.Thread(target=producer, daemon=True, name=f"tts-synth-{gen}")
        prod.start()

        try:
            idx = 0
            while self._is_active_gen(gen):
                try:
                    item = audio_q.get(timeout=0.1)
                except queue.Empty:
                    continue
                if item is None:
                    break
                if isinstance(item, Exception):
                    self._log(f"TTS error: {item}")
                    self._set_state(TTS_STATE_ERROR, str(item))
                    return

                _chunk_txt, audio_bytes, fmt = item
                is_first = idx == 0
                is_last = idx == len(chunks) - 1
                idx += 1

                if out_code == TTS_OUT_PC:
                    self._play_chunk_pc_only(gen, audio_bytes, fmt)
                elif out_code == TTS_OUT_ESP32:
                    if self._is_esp_available(esp_ip):
                        self._play_chunk_udp(gen, audio_bytes, fmt, str(esp_ip), False, is_first, is_last, eq_preset=eq_preset)
                    else:
                        if is_first:
                            self._log("ESP32 Wi-Fi offline; fallback temporal a altavoz PC")
                        self._play_chunk_pc_only(gen, audio_bytes, fmt)
                elif out_code == TTS_OUT_BOTH:
                    if self._is_esp_available(esp_ip):
                        self._play_chunk_udp(gen, audio_bytes, fmt, str(esp_ip), True, is_first, is_last, eq_preset=eq_preset)
                    else:
                        self._play_chunk_pc_only(gen, audio_bytes, fmt)
        except Exception as e:
            if self._is_active_gen(gen):
                self._log(f"TTS playback error: {e}")
                self._set_state(TTS_STATE_ERROR, str(e))
                return
        finally:
            if self._is_active_gen(gen):
                self._set_state(TTS_STATE_IDLE)


# ---------------------------------------------------------------------------
# CLI self-test & diagnostics
# ---------------------------------------------------------------------------
def _run_clean_tests() -> int:
    cases = [
        (
            "Markdown básico y enlaces",
            "### Resumen\n**Listo**: revisa [tts_reader.py](file:///c:/Users/mecan/OneDrive/Documents/S3%20circular%20touch/pc_bridge/tts_reader.py#L10-L20) y `main/LVGL_UI/antigravity_ui.c`.",
            lambda out: (
                "*" not in out
                and "`" not in out
                and "file:///" not in out
                and "###" not in out
                and "main/LVGL_UI" not in out
                and "Resumen." in out
                and "tts reader.py" in out
                and "antigravity ui.c" in out
            ),
        ),
        (
            "Bloque de código omitido",
            "Primero aplica esto:\n```c\nint x = 1; // foo\n```\nLuego compila.",
            lambda out: "int x" not in out and "```" not in out and "Bloque de código omitido." in out and "compila." in out,
        ),
        (
            "Solo bloque de código",
            "```python\nprint('hola')\n```",
            lambda out: out == "La respuesta solo contiene un bloque de código.",
        ),
        (
            "Alertas, listas, rutas Windows, UUID y URLs",
            "> [!IMPORTANT]\n> No cambies `PID 0x4006` ni `c:\\Users\\mecan\\OneDrive\\Documents\\S3 circular touch\\sdkconfig.defaults`.\n- [x] Canal 0x30..0x3F (ce2215c7-2c6d-41d6-ab6f-c5c4e18f6851)\n- Ver https://example.com/docs para más detalles.",
            lambda out: (
                "Importante:" in out
                and "0x4006" in out
                and "sdkconfig.defaults" in out
                and "Users" not in out
                and "ce2215c7" not in out
                and "https://" not in out
                and "0x30 a 0x3F" in out
            ),
        ),
        (
            "Tabla y símbolos técnicos",
            "| Puerto | Uso |\n|---|---|\n| 18765 | Control |\n| 18766 | Mic |\nPantalla 412×412, botón/control, detiene/pausa.",
            lambda out: (
                "|" not in out
                and "---" not in out
                and "412 por 412" in out
                and "botón o control" in out
                and "detiene o pausa" in out
                and "18765, Control" in out
            ),
        ),
    ]

    failed = 0
    for name, raw, check in cases:
        out = clean_markdown_for_tts(raw)
        ok = bool(check(out))
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {name}\n  -> {out}")
        if not ok:
            failed += 1

    # Chunking test
    long_txt = " ".join([f"Esta es la oración número {i} para probar la división natural." for i in range(1, 14)])
    chunks = split_into_chunks(long_txt)
    chunk_ok = len(chunks) >= 2 and len(chunks[0]) <= 110
    print(f"[{'PASS' if chunk_ok else 'FAIL'}] Chunking ({len(chunks)} chunks, first={len(chunks[0])} chars)")
    if not chunk_ok:
        failed += 1

    # Natural summary tests (no raw filenames, hex opcodes, metrics, or code dumps)
    tech_report = (
        "### 1. Implementación lista\n"
        "Ya implementé el lector de voz en `main/LVGL_UI/antigravity_ui.c`, `main/USB_Composite/usb_composite.c` y `pc_bridge/tts_reader.py`. "
        "También ajusté la configuración en [main.c](file:///c:/proj/main/main.c#L10-L20) sin tocar `sdkconfig.defaults` ni `PID 0x4006`.\n\n"
        "```c\n"
        "usb_composite_send_tts_cmd(CMD_TTS_TOGGLE, 0);\n"
        "```\n\n"
        "| Comando | Código |\n|---|---|\n| Toggle | 0x30 |\n| Stop | 0x31 |\n\n"
        "### 2. Pruebas verificadas\n"
        "- `--clean-test`: 6/6 PASS\n"
        "- E2E silencioso: TTFA=2593 ms, `es-CO-SalomeNeural`, I2S_NUM_0 en `GPIO 47`.\n"
        "- Creados: `pc_bridge/tts_reader.py`, `pc_bridge/TTS_INTEGRATION.md`\n\n"
        "### 3. Siguiente paso\n"
        "Ahora solo falta compilar y reiniciar el puente para probarlo en la pantalla. "
        "¿Prefieres que el toque largo cambie la voz o alterne entre el altavoz del PC y el de la placa?"
    )
    sum_out = summarize_for_natural_tts(tech_report, allow_llm=False)
    forbidden = (
        "main.c",
        "antigravity_ui.c",
        "usb_composite.c",
        "tts_reader.py",
        "TTS_INTEGRATION.md",
        "sdkconfig.defaults",
        "0x30",
        "0x4006",
        "CMD_TTS_TOGGLE",
        "I2S_NUM_0",
        "TTFA",
        "2593",
        "PASS",
        "es-CO-SalomeNeural",
        "GPIO 47",
    )
    bad_hits = [tok for tok in forbidden if tok.lower() in sum_out.lower()]
    sum_ok = not bad_hits and len(sum_out) <= DEFAULT_SUMMARY_MAX_CHARS and "¿" in sum_out
    print(f"[{'PASS' if sum_ok else 'FAIL'}] Resumen natural reporte técnico ({len(sum_out)} chars, bad={bad_hits})\n  -> {sum_out}")
    if not sum_ok:
        failed += 1

    # Short conversational message stays natural and intact
    short_msg = "Listo, ya quedó corregido el problema del botón y ahora responde al instante. ¿Quieres que probemos otra función?"
    short_out = summarize_for_natural_tts(short_msg, allow_llm=False)
    short_ok = "corregido" in short_out and "¿Quieres" in short_out
    print(f"[{'PASS' if short_ok else 'FAIL'}] Resumen mensaje corto ({len(short_out)} chars)\n  -> {short_out}")
    if not short_ok:
        failed += 1

    # Code-only reply produces natural fallback
    code_only_sum = summarize_for_natural_tts("```c\nint x = 1;\n```", allow_llm=False)
    co_ok = code_only_sum == "Te dejé un bloque de código en pantalla para que lo revises."
    print(f"[{'PASS' if co_ok else 'FAIL'}] Resumen solo código\n  -> {code_only_sum}")
    if not co_ok:
        failed += 1

    # EQ preset 'natural', soft-knee limiter transparency, and CMD_TTS_SET_TONE (0x35)
    nat = EQ_PRESETS.get("natural") or {}
    eq_ok = (
        DEFAULT_EQ_PRESET == "natural"
        and nat.get("hpf_hz") == 105.0
        and nat.get("lpf_hz") == 7600.0
        and (260.0, 2.0, 0.8) in nat.get("bands", [])
        and (2700.0, -2.0, 1.3) in nat.get("bands", [])
    )
    print(f"[{'PASS' if eq_ok else 'FAIL'}] EQ preset natural por defecto ({DEFAULT_EQ_PRESET})")
    if not eq_ok:
        failed += 1

    if np is not None:
        t_arr = np.arange(TTS_PCM_RATE, dtype=np.float32) / float(TTS_PCM_RATE)
        mid_tone = 0.25 * np.sqrt(2.0) * np.sin(2.0 * np.pi * 1000.0 * t_arr)
        eq_mid = apply_micro_speaker_eq(mid_tone, TTS_PCM_RATE, preset="natural")
        mid_body = eq_mid[1600:-1600]
        mid_ref = mid_tone[1600:-1600]
        mid_err = float(np.max(np.abs(mid_body - mid_ref)))
        peak_burst = mid_tone.copy()
        peak_burst[4000:4080] = 2.0
        peak_burst[4080:4160] = -2.0
        eq_burst = apply_micro_speaker_eq(peak_burst, TTS_PCM_RATE, preset="natural")
        burst_max = float(np.max(np.abs(eq_burst)))
        lim_ok = mid_err < 0.02 and 0.85 < burst_max < 0.99
        print(f"[{'PASS' if lim_ok else 'FAIL'}] Limitador soft-knee transparente (err_lineal={mid_err:.4f}, pico_limitado={burst_max:.4f})")
        if not lim_ok:
            failed += 1

    cb3 = []
    cb4 = []
    r3 = TtsReader(on_state=lambda s, o, v: cb3.append((s, o, v)))
    r4 = TtsReader(on_state=lambda s, o, v, t: cb4.append((s, o, v, t)))
    try:
        tone_ok = (
            CMD_TTS_SET_TONE == 0x35
            and len(TONE_PRESETS) == 4
            and r4.tone_idx == 0
            and r4.tone_name == "natural"
            and r4.pitch == "+0Hz"
            and r4.eq_preset == "natural"
            and r4.state_packet() == bytes([CMD_TTS_STATE, TTS_STATE_IDLE, TTS_OUT_ESP32, 0, 0])
            and r4.handle_cmd([CMD_TTS_SET_TONE])
            and r4.tone_idx == 1
            and r4.tone_name == "grave"
            and r4.pitch == "-8Hz"
            and r4.eq_preset == "calida"
            and r4.handle_cmd([CMD_TTS_SET_TONE, 0xFF])
            and r4.tone_idx == 2
            and r4.handle_cmd([CMD_TTS_SET_TONE, 3])
            and r4.tone_idx == 3
            and r4.pitch == "+4Hz"
            and r4.eq_preset == "clara"
            and r4.handle_cmd([CMD_TTS_SET_TONE, 0xFF])
            and r4.tone_idx == 0
            and r4.handle_cmd([CMD_TTS_SET_TONE, 1])
            and r4.state_packet() == bytes([CMD_TTS_STATE, TTS_STATE_IDLE, TTS_OUT_ESP32, 0, 1])
            and r3.handle_cmd([CMD_TTS_SET_TONE, 2])
            and r3.tone_idx == 2
            and len(cb3) == 1
            and len(cb4) >= 5
            and cb4[-1][3] == 1
        )
    finally:
        r3.close()
        r4.close()
    print(f"[{'PASS' if tone_ok else 'FAIL'}] CMD_TTS_SET_TONE (0x35), TONE_PRESETS, state_packet 5B y callbacks 3/4 args")
    if not tone_ok:
        failed += 1

    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Antigravity ESP32-S3 TTS Reader")
    ap.add_argument("--clean-test", action="store_true", help="Run markdown cleaner, summarizer & chunker tests")
    ap.add_argument("--inspect", action="store_true", help="Inspect active chat latest assistant reply (no audio)")
    ap.add_argument("--dry-run", action="store_true", help="Synthesize first chunk in memory and print latency/PCM info")
    ap.add_argument("--speak", action="store_true", help="Read latest assistant reply aloud")
    ap.add_argument("--full", action="store_true", help="Disable natural summary mode and read cleaned full text")
    ap.add_argument("--text", type=str, default=None, help="Speak custom text instead of active chat")
    ap.add_argument("--conv-id", type=str, default=None, help="Override active conversation ID")
    ap.add_argument("--output", choices=["pc", "esp32", "both"], default="esp32")
    ap.add_argument("--esp-ip", type=str, default=None, help="Target ESP32-S3 IP for UDP 18767")
    ap.add_argument("--backend", choices=["auto", "edge", "sapi"], default="auto")
    ap.add_argument("--voice", type=str, default=DEFAULT_VOICE)
    ap.add_argument("--rate", type=str, default=DEFAULT_RATE)
    tone_choices = [p["name"] for p in TONE_PRESETS] + [str(i) for i in range(len(TONE_PRESETS))]
    ap.add_argument("--tone", choices=tone_choices, default=None, help="Tone profile (sets edge-tts pitch & EQ preset)")
    ap.add_argument("--eq", choices=sorted(EQ_PRESETS.keys()), default=None, help="Override EQ preset explicitly")
    ap.add_argument("--stop-after", type=float, default=None, help="Cancel playback after N seconds (test instant stop)")
    ap.add_argument("--list-voices", action="store_true", help="Print configured ES neural voices & local SAPI voices")
    args = ap.parse_args()

    if args.clean_test:
        return _run_clean_tests()

    if args.list_voices:
        print("Neural Spanish voices (edge-tts):")
        for i, v in enumerate(SPANISH_VOICES):
            mark = " *" if v == args.voice else ""
            print(f"  [{i}] {v}{mark}")
        print("\nLocal Windows SAPI voices:")
        for v in list_sapi_voices():
            print(f"  - {v.get('name')} ({v.get('culture')}, {v.get('gender')})")
        return 0

    summary_mode = not args.full

    if args.inspect:
        cid = resolve_active_conv_id(explicit_id=args.conv_id)
        print(f"active_conv_id: {cid or '(none)'}")
        if not cid:
            return 1
        print(f"run_state: {get_conv_run_state(cid) or '(unavailable)'}")
        msg = get_latest_assistant_message(cid)
        if not msg:
            print("latest_message: (none)")
            return 1
        full_clean = clean_markdown_for_tts(msg.content)
        spoken = summarize_for_natural_tts(msg.content) if summary_mode else full_clean
        chunks = split_into_chunks(spoken)
        print(f"step_index: {msg.step_index} | status: {msg.status} | after_last_user: {msg.is_after_last_user} | full_log: {msg.from_full_log}")
        print(f"raw_chars: {len(msg.content)} | full_clean_chars: {len(full_clean)} | spoken_chars: {len(spoken)} | mode: {'summary' if summary_mode else 'full'} | chunks: {len(chunks)}")
        print(f"spoken: {spoken}")
        return 0

    reader = TtsReader(
        voice=args.voice,
        rate=args.rate,
        output_mode=args.output,
        backend=args.backend,
        eq_preset=args.eq,
        tone=args.tone,
        esp_ip=args.esp_ip,
        summary_mode=summary_mode,
        on_state=lambda st, out, vi, ti: print(
            f"[TTS STATE] state={st} out={OUT_CODE_TO_NAME.get(out)} voice_idx={vi} tone_idx={ti}",
            flush=True,
        ),
        on_log=lambda m: print(f"[TTS] {m}", flush=True),
    )

    try:
        if args.dry_run:
            if args.text:
                cleaned = summarize_for_natural_tts(args.text) if summary_mode else clean_markdown_for_tts(args.text)
            else:
                cid = resolve_active_conv_id(explicit_id=args.conv_id)
                msg = get_latest_assistant_message(cid)
                if not msg:
                    print("No assistant message found")
                    return 1
                cleaned = summarize_for_natural_tts(msg.content) if summary_mode else clean_markdown_for_tts(msg.content)
            chunks = split_into_chunks(cleaned)
            if not chunks:
                print("Nothing to synthesize after cleaning")
                return 1
            t0 = time.monotonic()
            audio_bytes, fmt = reader._synthesize_chunk(reader._gen, chunks[0], reader.voice, reader.rate, pitch=reader.pitch)
            dt_ms = (time.monotonic() - t0) * 1000.0
            pcm, rate = _decode_audio_bytes_to_pcm16(audio_bytes, fmt, eq_preset=reader.eq_preset)
            dur_s = pcm.size / float(rate)
            print(
                f"[DRY-RUN OK] fmt={fmt} bytes={len(audio_bytes)} synth={dt_ms:.0f}ms "
                f"pcm={pcm.shape}@{rate}Hz dur={dur_s:.2f}s tone={reader.tone_name} pitch={reader.pitch} eq={reader.eq_preset}"
            )
            print(f"  chunk[0] ({len(chunks[0])} chars): {chunks[0]}")
            return 0

        if args.speak or args.text is not None:
            ok = reader.read_text(args.text, already_clean=False) if args.text is not None else reader.read_active_chat(conv_id=args.conv_id)
            if not ok:
                return 1
            t0 = time.monotonic()
            while reader.state in (TTS_STATE_LOADING, TTS_STATE_PLAYING, TTS_STATE_PAUSED):
                if args.stop_after is not None and (time.monotonic() - t0) >= args.stop_after:
                    ts = time.monotonic()
                    reader.stop()
                    cancel_ms = (time.monotonic() - ts) * 1000.0
                    print(f"[CANCEL TEST] stop() completed in {cancel_ms:.1f} ms -> state={reader.state_name}", flush=True)
                    break
                time.sleep(0.05)
            return 0 if reader.state != TTS_STATE_ERROR else 1

        ap.print_help()
        return 0
    finally:
        reader.close()


if __name__ == "__main__":
    raise SystemExit(main())
