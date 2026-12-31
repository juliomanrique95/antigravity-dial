"""Antigravity — Emparejador e instalador para Samsung Galaxy Watch por ADB inalámbrico.

Aplicación de escritorio en Python 3.11 + Tkinter (sin dependencias externas).
"""

from __future__ import annotations

import ctypes
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# Constantes de configuración y tema visual Antigravity
# ---------------------------------------------------------------------------

APP_TITLE = "Antigravity — Emparejar Samsung Galaxy Watch"
DEFAULT_ADB_PATH = r"C:\Users\mecan\AppData\Local\Android\Sdk\platform-tools\adb.exe"
DEFAULT_APK_REL = Path("wear_watch6") / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
DEFAULT_PACKAGE = "com.antigravity.watchdial"
DEFAULT_COMPONENT = "com.antigravity.watchdial/.MainActivity"
RECORD_AUDIO_PERMISSION = "android.permission.RECORD_AUDIO"
BRIDGE_SCRIPT_NAME = "antigravity_pad_bridge.py"
BRIDGE_UDP_PORTS = (18765, 18766, 18767)

# Paleta Antigravity (tema oscuro)
THEME = {
    "bg": "#0B0F19",
    "card": "#131B2E",
    "card_alt": "#0F172A",
    "input_bg": "#0B1220",
    "border": "#334155",
    "border_focus": "#38BDF8",
    "accent": "#38BDF8",
    "accent_hover": "#7DD3FC",
    "accent_text": "#0B0F19",
    "secondary_bg": "#1E293B",
    "secondary_hover": "#334155",
    "green": "#34D399",
    "green_bg": "#064E3B",
    "amber": "#FCD34D",
    "amber_bg": "#451A03",
    "red": "#FCA5A5",
    "red_bg": "#450A0A",
    "text": "#F8FAFC",
    "text_muted": "#94A3B8",
    "text_dim": "#64748B",
    "log_bg": "#070B14",
}

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

_MDNS_PAIR_TOKEN = "_adb-tls-pairing._tcp"
_MDNS_CONNECT_TOKEN = "_adb-tls-connect._tcp"
_ENDPOINT_RE = re.compile(r"^(?P<ip>\d{1,3}(?:\.\d{1,3}){3}):(?P<port>\d{1,5})$")
_PAIR_CODE_RE = re.compile(r"^\d{6}$")
_BATTERY_LEVEL_RE = re.compile(r"^\s*level\s*:\s*(\d{1,3})\s*$", re.MULTILINE | re.IGNORECASE)
_KV_TOKEN_RE = re.compile(r"^([a-zA-Z0-9_]+):(.*)$")


# ---------------------------------------------------------------------------
# Funciones puras: validación, parseo y construcción de comandos ADB
# ---------------------------------------------------------------------------

def validate_ip(ip: str) -> tuple[bool, str]:
    """Valida una dirección IPv4 de reloj."""
    raw = (ip or "").strip()
    if not raw:
        return False, "La dirección IP no puede estar vacía."
    try:
        addr = ipaddress.IPv4Address(raw)
    except ValueError:
        return False, f"IP IPv4 inválida: '{raw}'."
    if addr.is_unspecified:
        return False, "La IP no puede ser 0.0.0.0."
    if addr.is_multicast:
        return False, "La IP no puede ser una dirección multicast."
    return True, ""


def validate_port(port: str | int) -> tuple[bool, str]:
    """Valida un puerto TCP/UDP (1..65535)."""
    if isinstance(port, bool):
        return False, "Puerto inválido."
    raw = str(port).strip() if port is not None else ""
    if not raw:
        return False, "El puerto no puede estar vacío."
    if not raw.isascii() or not raw.isdigit():
        return False, f"El puerto debe ser numérico: '{raw}'."
    value = int(raw)
    if value < 1 or value > 65535:
        return False, f"El puerto debe estar entre 1 y 65535: {value}."
    return True, ""


def validate_pair_code(code: str) -> tuple[bool, str]:
    """Valida el código de emparejamiento inalámbrico de exactamente 6 dígitos."""
    raw = (code or "").strip()
    if not raw:
        return False, "El código de emparejamiento no puede estar vacío."
    if not _PAIR_CODE_RE.fullmatch(raw):
        return False, "El código debe tener exactamente 6 dígitos numéricos."
    return True, ""


def validate_pair_inputs(ip: str, pair_port: str | int, code: str) -> tuple[bool, list[str]]:
    """Valida IP, puerto de emparejamiento y código de 6 dígitos en conjunto."""
    errors: list[str] = []
    ok_ip, err_ip = validate_ip(ip)
    if not ok_ip:
        errors.append(err_ip)
    ok_port, err_port = validate_port(pair_port)
    if not ok_port:
        errors.append(f"Puerto de emparejamiento inválido: {err_port}")
    ok_code, err_code = validate_pair_code(code)
    if not ok_code:
        errors.append(err_code)
    return (len(errors) == 0), errors


def parse_mdns_services(output: str) -> list[dict[str, Any]]:
    """Parsea la salida de `adb mdns services` para `_adb-tls-pairing._tcp` y `_adb-tls-connect._tcp`.

    Devuelve una lista de diccionarios con las claves:
    `name`, `service`, `kind` (`"pairing"` | `"connect"`), `ip`, `port` (int), `endpoint`.
    """
    services: list[dict[str, Any]] = []
    if not output:
        return services

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lower = line.lower()
        if lower.startswith("list of discovered") or line.startswith("*"):
            continue

        # Normalizar si viene pegado: `<name>._adb-tls-connect._tcp.\t192.168.1.10:44727`
        parts = line.split()
        if len(parts) < 2:
            continue

        endpoint_str = parts[-1].strip()
        ep_match = _ENDPOINT_RE.fullmatch(endpoint_str)
        if not ep_match:
            continue

        ip = ep_match.group("ip")
        ok_ip, _ = validate_ip(ip)
        port_str = ep_match.group("port")
        ok_port, _ = validate_port(port_str)
        if not ok_ip or not ok_port:
            continue
        port = int(port_str)

        service_token = ""
        name = ""
        if len(parts) >= 3:
            candidate_svc = parts[-2].rstrip(".")
            if _MDNS_PAIR_TOKEN in candidate_svc or _MDNS_CONNECT_TOKEN in candidate_svc:
                service_token = candidate_svc
                name = " ".join(parts[:-2]).strip()
        else:
            joined = parts[0].rstrip(".")
            for token in (_MDNS_PAIR_TOKEN, _MDNS_CONNECT_TOKEN):
                if joined.endswith(token):
                    service_token = token
                    name = joined[: -len(token)].rstrip(".")
                    break

        if not service_token:
            continue

        if _MDNS_PAIR_TOKEN in service_token:
            kind = "pairing"
            service_norm = _MDNS_PAIR_TOKEN
        elif _MDNS_CONNECT_TOKEN in service_token:
            kind = "connect"
            service_norm = _MDNS_CONNECT_TOKEN
        else:
            continue

        # Si el nombre también incluye el sufijo del servicio, limpiarlo.
        if name.endswith("." + service_norm):
            name = name[: -(len(service_norm) + 1)]

        services.append(
            {
                "name": name or ip,
                "service": service_norm,
                "kind": kind,
                "ip": ip,
                "port": port,
                "endpoint": f"{ip}:{port}",
            }
        )

    return services


def group_mdns_devices(services: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa servicios mDNS por IP para rellenar automáticamente pairing y connect."""
    grouped: dict[str, dict[str, Any]] = {}
    for svc in services:
        ip = str(svc.get("ip", "")).strip()
        if not ip:
            continue
        entry = grouped.setdefault(
            ip,
            {
                "ip": ip,
                "name": str(svc.get("name", ip)),
                "pair_port": None,
                "connect_port": None,
            },
        )
        name = str(svc.get("name", "")).strip()
        if name and entry["name"] == ip:
            entry["name"] = name
        kind = svc.get("kind")
        port = svc.get("port")
        if kind == "pairing":
            entry["pair_port"] = port
        elif kind == "connect":
            entry["connect_port"] = port
    return list(grouped.values())


def parse_adb_devices(output: str) -> list[dict[str, str]]:
    """Parsea la salida de `adb devices -l`."""
    devices: list[dict[str, str]] = []
    if not output:
        return devices

    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith("list of devices") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue

        serial = parts[0]
        state = parts[1]
        info: dict[str, str] = {
            "serial": serial,
            "state": state,
            "product": "",
            "model": "",
            "device": "",
            "transport_id": "",
        }
        for token in parts[2:]:
            m = _KV_TOKEN_RE.match(token)
            if m:
                key, value = m.group(1), m.group(2)
                if key in info:
                    info[key] = value
        devices.append(info)

    return devices


def parse_battery_level(output: str) -> int | None:
    """Extrae el nivel de batería (%) desde la salida de `dumpsys battery`."""
    if not output:
        return None
    m = _BATTERY_LEVEL_RE.search(output)
    if not m:
        return None
    value = int(m.group(1))
    if 0 <= value <= 100:
        return value
    return None


def _clean_adb_path(adb_path: str) -> str:
    adb = (adb_path or "").strip()
    if not adb:
        raise ValueError("La ruta de adb no puede estar vacía.")
    return adb


def build_pair_cmd(adb_path: str, ip: str, pair_port: str | int, code: str) -> list[str]:
    """Construye el comando `adb pair <ip>:<pair_port> <codigo>`."""
    adb = _clean_adb_path(adb_path)
    ok, errors = validate_pair_inputs(ip, pair_port, code)
    if not ok:
        raise ValueError("; ".join(errors))
    return [adb, "pair", f"{ip.strip()}:{int(str(pair_port).strip())}", code.strip()]


def build_connect_cmd(adb_path: str, ip: str, conn_port: str | int) -> list[str]:
    """Construye el comando `adb connect <ip>:<conn_port>`."""
    adb = _clean_adb_path(adb_path)
    ok_ip, err_ip = validate_ip(ip)
    if not ok_ip:
        raise ValueError(err_ip)
    ok_port, err_port = validate_port(conn_port)
    if not ok_port:
        raise ValueError(f"Puerto de conexión inválido: {err_port}")
    return [adb, "connect", f"{ip.strip()}:{int(str(conn_port).strip())}"]


def build_install_cmd(adb_path: str, serial: str, apk_path: str) -> list[str]:
    """Construye el comando `adb -s <serial> install -r -g <apk>`."""
    adb = _clean_adb_path(adb_path)
    clean_serial = (serial or "").strip()
    clean_apk = (apk_path or "").strip()
    if not clean_serial:
        raise ValueError("El serial del reloj no puede estar vacío.")
    if not clean_apk:
        raise ValueError("La ruta del APK no puede estar vacía.")
    return [adb, "-s", clean_serial, "install", "-r", "-g", clean_apk]


def build_grant_audio_cmd(
    adb_path: str,
    serial: str,
    package: str = DEFAULT_PACKAGE,
) -> list[str]:
    """Construye el comando para conceder `android.permission.RECORD_AUDIO`."""
    adb = _clean_adb_path(adb_path)
    clean_serial = (serial or "").strip()
    clean_pkg = (package or "").strip()
    if not clean_serial:
        raise ValueError("El serial del reloj no puede estar vacío.")
    if not clean_pkg:
        raise ValueError("El nombre de paquete no puede estar vacío.")
    return [adb, "-s", clean_serial, "shell", "pm", "grant", clean_pkg, RECORD_AUDIO_PERMISSION]


def build_launch_cmd(
    adb_path: str,
    serial: str,
    component: str = DEFAULT_COMPONENT,
) -> list[str]:
    """Construye el comando para abrir la actividad principal de Antigravity."""
    adb = _clean_adb_path(adb_path)
    clean_serial = (serial or "").strip()
    clean_comp = (component or "").strip()
    if not clean_serial:
        raise ValueError("El serial del reloj no puede estar vacío.")
    if not clean_comp:
        raise ValueError("El componente de lanzamiento no puede estar vacío.")
    return [adb, "-s", clean_serial, "shell", "am", "start", "-n", clean_comp]


# ---------------------------------------------------------------------------
# Autodetección de entorno y chequeo de solo lectura del puente/firewall
# ---------------------------------------------------------------------------

def get_repo_root(base_dir: Path | None = None) -> Path:
    """Devuelve la raíz del repositorio (`S3 circular touch`)."""
    if base_dir is not None:
        return Path(base_dir).resolve()
    return Path(__file__).resolve().parent.parent


def detect_adb_path() -> str:
    """Detecta la ruta de `adb.exe` en el SDK por defecto o en PATH."""
    if os.path.isfile(DEFAULT_ADB_PATH):
        return DEFAULT_ADB_PATH
    found = shutil.which("adb")
    return found or ""


def detect_lan_ip() -> str:
    """Detecta la IP LAN activa de la PC sin enviar tráfico."""
    sock: socket.socket | None = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        ok, _ = validate_ip(ip)
        if ok:
            return ip
    except OSError:
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        ok, _ = validate_ip(ip)
        if ok:
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def detect_default_apk(base_dir: Path | None = None) -> str:
    """Devuelve la ruta del APK debug por defecto si existe, o la ruta esperada si no."""
    repo_root = get_repo_root(base_dir)
    apk = repo_root / DEFAULT_APK_REL
    return str(apk)


def _run_subprocess(cmd: list[str], timeout: float = 30.0) -> tuple[int, str, str]:
    """Ejecuta un comando sin abrir ventana de consola en Windows."""
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "shell": False,
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = subprocess.run(cmd, **kwargs)
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except subprocess.TimeoutExpired:
        return -1, "", f"Tiempo de espera agotado ({timeout:.0f}s)."
    except FileNotFoundError as exc:
        return -1, "", f"Ejecutable no encontrado: {exc}"
    except OSError as exc:
        return -1, "", f"Error del sistema: {exc}"


def check_bridge_and_firewall(ports: tuple[int, ...] = BRIDGE_UDP_PORTS) -> dict[str, Any]:
    """Chequeo de SOLO LECTURA: verifica `antigravity_pad_bridge.py`, listeners UDP y reglas de firewall.

    NO inicia, reinicia ni detiene ningún proceso ni modifica reglas.
    """
    result: dict[str, Any] = {
        "bridge_running": False,
        "bridge_pids": [],
        "bridge_cmdlines": [],
        "udp_listeners": {p: False for p in ports},
        "udp_details": {},
        "firewall_rules": [],
        "errors": [],
    }
    if os.name != "nt":
        result["errors"].append("El chequeo de Windows Firewall/CIM solo aplica en Windows.")
        return result

    ports_ps = ",".join(str(int(p)) for p in ports)
    ps_script = f"""
$ErrorActionPreference = 'SilentlyContinue'
$procs = @(Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object {{ $_.CommandLine -like '*{BRIDGE_SCRIPT_NAME}*' }} |
    ForEach-Object {{ [PSCustomObject]@{{ pid = $_.ProcessId; cmd = $_.CommandLine }} }})

$targetPorts = @({ports_ps})
$udp = @(Get-NetUDPEndpoint |
    Where-Object {{ $targetPorts -contains $_.LocalPort }} |
    ForEach-Object {{ [PSCustomObject]@{{ port = $_.LocalPort; addr = $_.LocalAddress; pid = $_.OwningProcess }} }})

$fw = @()
$portStrs = $targetPorts | ForEach-Object {{ "$_" }}
$filters = @(Get-NetFirewallPortFilter -Protocol UDP | Where-Object {{
    $lp = @($_.LocalPort)
    $match = $false
    foreach ($val in $lp) {{
        if ($portStrs -contains "$val") {{ $match = $true; break }}
        if ("$val" -match '^(\\d+)-(\\d+)$') {{
            $lo = [int]$Matches[1]; $hi = [int]$Matches[2]
            foreach ($tp in $targetPorts) {{ if ($tp -ge $lo -and $tp -le $hi) {{ $match = $true; break }} }}
        }}
    }}
    $match
}})
foreach ($f in $filters) {{
    $r = Get-NetFirewallRule -AssociatedNetFirewallPortFilter $f | Select-Object -First 1
    if ($r) {{
        $fw += [PSCustomObject]@{{
            name = $r.DisplayName
            enabled = "$($r.Enabled)"
            action = "$($r.Action)"
            direction = "$($r.Direction)"
            profile = "$($r.Profile)"
            port = ($f.LocalPort -join ',')
        }}
    }}
}}

[PSCustomObject]@{{
    procs = $procs
    udp = $udp
    fw = $fw
}} | ConvertTo-Json -Depth 4 -Compress
"""
    rc, out, err = _run_subprocess(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        timeout=35.0,
    )
    if rc != 0 and not out:
        result["errors"].append(err or f"PowerShell terminó con código {rc}")
        return result

    try:
        payload = json.loads(out) if out else {}
    except json.JSONDecodeError as exc:
        result["errors"].append(f"No se pudo interpretar salida de PowerShell: {exc}")
        return result

    procs = payload.get("procs") or []
    if isinstance(procs, dict):
        procs = [procs]
    for p in procs:
        pid = p.get("pid")
        cmd = p.get("cmd", "")
        if pid is not None:
            result["bridge_pids"].append(int(pid))
            result["bridge_cmdlines"].append(str(cmd))
    result["bridge_running"] = len(result["bridge_pids"]) > 0

    udp_items = payload.get("udp") or []
    if isinstance(udp_items, dict):
        udp_items = [udp_items]
    for item in udp_items:
        port = item.get("port")
        if port in result["udp_listeners"]:
            result["udp_listeners"][port] = True
            detail_list = result["udp_details"].setdefault(port, [])
            detail_list.append(f"{item.get('addr', '*')} (PID {item.get('pid', '?')})")

    fw_items = payload.get("fw") or []
    if isinstance(fw_items, dict):
        fw_items = [fw_items]
    result["firewall_rules"] = fw_items

    return result


# ---------------------------------------------------------------------------
# DPI Awareness en Windows
# ---------------------------------------------------------------------------

def enable_windows_dpi_awareness() -> None:
    """Activa DPI awareness en Windows para evitar ventanas borrosas o recortadas."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Aplicación Tkinter
# ---------------------------------------------------------------------------

def launch_app() -> None:
    """Inicializa DPI awareness y abre la ventana principal."""
    enable_windows_dpi_awareness()
    import tkinter as tk
    from tkinter import filedialog, ttk

    class FlatButton(tk.Button):
        """Botón plano estilizado compatible con tema oscuro en Windows."""

        def __init__(
            self,
            parent: tk.Misc,
            text: str,
            command: Callable[[], None] | None = None,
            variant: str = "primary",
            **kwargs: Any,
        ) -> None:
            self._variant = variant
            bg, fg, hover, active_fg = self._colors(variant)
            self._normal_bg = bg
            self._hover_bg = hover
            self._normal_fg = fg
            super().__init__(
                parent,
                text=text,
                command=command,
                bg=bg,
                fg=fg,
                activebackground=hover,
                activeforeground=active_fg,
                disabledforeground=THEME["text_dim"],
                relief="flat",
                bd=0,
                highlightthickness=1,
                highlightbackground=THEME["accent"] if variant == "primary" else THEME["border"],
                highlightcolor=THEME["accent"],
                cursor="hand2",
                padx=kwargs.pop("padx", 14),
                pady=kwargs.pop("pady", 7),
                font=kwargs.pop("font", ("Segoe UI", 9, "bold")),
                **kwargs,
            )
            self.bind("<Enter>", self._on_enter)
            self.bind("<Leave>", self._on_leave)

        @staticmethod
        def _colors(variant: str) -> tuple[str, str, str, str]:
            if variant == "primary":
                return THEME["accent"], THEME["accent_text"], THEME["accent_hover"], THEME["accent_text"]
            if variant == "success":
                return THEME["green"], THEME["accent_text"], "#6EE7B7", THEME["accent_text"]
            return THEME["secondary_bg"], THEME["text"], THEME["secondary_hover"], THEME["text"]

        def _on_enter(self, _event: tk.Event[Any]) -> None:
            if str(self["state"]) != "disabled":
                self.configure(bg=self._hover_bg)

        def _on_leave(self, _event: tk.Event[Any]) -> None:
            if str(self["state"]) != "disabled":
                self.configure(bg=self._normal_bg)
            else:
                self.configure(bg=THEME["card_alt"])

        def set_enabled(self, enabled: bool) -> None:
            if enabled:
                self.configure(
                    state="normal",
                    bg=self._normal_bg,
                    fg=self._normal_fg,
                    cursor="hand2",
                )
            else:
                self.configure(
                    state="disabled",
                    bg=THEME["card_alt"],
                    fg=THEME["text_dim"],
                    cursor="arrow",
                )

    class WatchPairApp:
        """Interfaz gráfica guiada en 3 pasos para emparejar e instalar en Galaxy Watch."""

        def __init__(self, root: tk.Tk) -> None:
            self.root = root
            self.root.title(APP_TITLE)
            self.root.configure(bg=THEME["bg"])

            # Calcular escala DPI y tamaño inicial seguro para pantallas 100%-200%
            try:
                dpi = float(self.root.winfo_fpixels("1i"))
            except Exception:
                dpi = 96.0
            self.scale = max(1.0, min(dpi / 96.0, 2.25))

            scr_w = self.root.winfo_screenwidth()
            scr_h = self.root.winfo_screenheight()
            win_w = min(int(980 * self.scale), int(scr_w * 0.94))
            win_h = min(int(860 * self.scale), int(scr_h * 0.90))
            pos_x = max(0, (scr_w - win_w) // 2)
            pos_y = max(0, (scr_h - win_h) // 2)
            self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
            self.root.minsize(min(720, scr_w - 40), min(520, scr_h - 60))

            # Cola thread-safe para actualizar la UI desde hilos secundarios
            self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
            self._busy = False
            self._action_buttons: list[FlatButton] = []
            self._mdns_groups: list[dict[str, Any]] = []
            self._connected_devices: list[dict[str, str]] = []

            # Variables Tkinter
            self.adb_var = tk.StringVar(value=detect_adb_path())
            self.apk_var = tk.StringVar(value=detect_default_apk())
            self.lan_ip_var = tk.StringVar(value=detect_lan_ip())

            self.ip_var = tk.StringVar()
            self.pair_port_var = tk.StringVar()
            self.pair_code_var = tk.StringVar()
            self.conn_port_var = tk.StringVar()

            self.mdns_choice_var = tk.StringVar()
            self.device_choice_var = tk.StringVar()

            self.info_model_var = tk.StringVar(value="—")
            self.info_android_var = tk.StringVar(value="—")
            self.info_battery_var = tk.StringVar(value="—")
            self.info_serial_var = tk.StringVar(value="—")

            self.step1_status_var = tk.StringVar(value="Esperando datos de emparejamiento")
            self.step2_status_var = tk.StringVar(value="Sin conectar")
            self.step3_status_var = tk.StringVar(value="Listo para instalar")
            self.mdns_status_var = tk.StringVar(value="Pulsa 'Buscar relojes en la red' para autodetectar.")
            self.fw_status_var = tk.StringVar(value="Chequeo solo lectura (no reinicia ni mata procesos).")

            self._configure_ttk_styles()
            self._build_layout()
            self._update_env_badges()

            self.log("Aplicación iniciada (modo seguro: no altera el puente PC ni relojes activos).", "cyan")
            adb_p = self.adb_var.get()
            if adb_p:
                self.log(f"ADB detectado: {adb_p}", "ok")
            else:
                self.log("ADB no encontrado automáticamente. Selecciónalo con 'Examinar'.", "warn")
            self.log(f"IP LAN de la PC detectada: {self.lan_ip_var.get()}", "info")
            apk_p = self.apk_var.get()
            if apk_p and os.path.isfile(apk_p):
                size_mb = os.path.getsize(apk_p) / (1024 * 1024)
                self.log(f"APK detectado ({size_mb:.2f} MB): {apk_p}", "ok")
            else:
                self.log(f"APK por defecto no encontrado aún: {apk_p}", "warn")

            # Iniciar polling de cola de UI
            self.root.after(70, self._drain_ui_queue)

            # Verificar dispositivos ya conectados de forma solo lectura al abrir
            if adb_p and os.path.isfile(adb_p):
                self._run_bg("Refrescar dispositivos inicial", self._worker_refresh_devices, lock_ui=False)

        def _s(self, px: int) -> int:
            """Escala un valor en píxeles de forma proporcional al DPI (suave)."""
            return int(round(px * (1.0 + (self.scale - 1.0) * 0.5)))

        def _configure_ttk_styles(self) -> None:
            style = ttk.Style(self.root)
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
            style.configure(
                "Dark.TCombobox",
                fieldbackground=THEME["input_bg"],
                background=THEME["secondary_bg"],
                foreground=THEME["text"],
                arrowcolor=THEME["accent"],
                bordercolor=THEME["border"],
                lightcolor=THEME["border"],
                darkcolor=THEME["border"],
                padding=5,
            )
            style.map(
                "Dark.TCombobox",
                fieldbackground=[("readonly", THEME["input_bg"]), ("disabled", THEME["card_alt"])],
                foreground=[("readonly", THEME["text"]), ("disabled", THEME["text_dim"])],
                selectbackground=[("readonly", THEME["input_bg"])],
                selectforeground=[("readonly", THEME["text"])],
            )
            self.root.option_add("*TCombobox*Listbox.background", THEME["card"])
            self.root.option_add("*TCombobox*Listbox.foreground", THEME["text"])
            self.root.option_add("*TCombobox*Listbox.selectBackground", THEME["accent"])
            self.root.option_add("*TCombobox*Listbox.selectForeground", THEME["accent_text"])

            style.configure(
                "Dark.Vertical.TScrollbar",
                background=THEME["secondary_bg"],
                troughcolor=THEME["bg"],
                bordercolor=THEME["bg"],
                arrowcolor=THEME["text_muted"],
            )

        # ---- Construcción de widgets ----

        def _build_layout(self) -> None:
            # Contenedor desplazable para pantallas pequeñas / escalado 150%-200%
            outer = tk.Frame(self.root, bg=THEME["bg"])
            outer.pack(fill="both", expand=True)

            self._canvas = tk.Canvas(outer, bg=THEME["bg"], highlightthickness=0, bd=0)
            self._vscroll = ttk.Scrollbar(
                outer, orient="vertical", command=self._canvas.yview, style="Dark.Vertical.TScrollbar"
            )
            self._canvas.configure(yscrollcommand=self._vscroll.set)

            self._vscroll.pack(side="right", fill="y")
            self._canvas.pack(side="left", fill="both", expand=True)

            self._content = tk.Frame(self._canvas, bg=THEME["bg"])
            self._canvas_win = self._canvas.create_window((0, 0), window=self._content, anchor="nw")

            self._content.bind("<Configure>", self._on_content_configure)
            self._canvas.bind("<Configure>", self._on_canvas_configure)
            self.root.bind_all("<MouseWheel>", self._on_mousewheel)

            pad = self._s(16)
            wrap = tk.Frame(self._content, bg=THEME["bg"])
            wrap.pack(fill="both", expand=True, padx=pad, pady=pad)

            self._build_header(wrap)
            self._build_env_card(wrap)
            self._build_step1_card(wrap)
            self._build_step2_card(wrap)
            self._build_step3_card(wrap)
            self._build_log_card(wrap)

        def _on_content_configure(self, _event: tk.Event[Any]) -> None:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))

        def _on_canvas_configure(self, event: tk.Event[Any]) -> None:
            self._canvas.itemconfigure(self._canvas_win, width=event.width)

        def _on_mousewheel(self, event: tk.Event[Any]) -> None:
            # Si el cursor está sobre la consola de logs, dejar que haga scroll interno
            widget = self.root.winfo_containing(event.x_root, event.y_root)
            if widget is not None and (widget is self.log_text or str(widget).startswith(str(self.log_text))):
                return
            if self._content.winfo_reqheight() > self._canvas.winfo_height():
                self._canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        def _make_card(self, parent: tk.Misc, title: str, badge_text: str = "", badge_color: str = "") -> tk.Frame:
            card = tk.Frame(
                parent,
                bg=THEME["card"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
                bd=0,
            )
            card.pack(fill="x", pady=(0, self._s(10)))

            header = tk.Frame(card, bg=THEME["card"])
            header.pack(fill="x", padx=self._s(14), pady=(self._s(11), self._s(6)))

            if badge_text:
                bcolor = badge_color or THEME["accent"]
                badge = tk.Label(
                    header,
                    text=badge_text,
                    bg=bcolor,
                    fg=THEME["accent_text"],
                    font=("Segoe UI", 9, "bold"),
                    padx=8,
                    pady=2,
                )
                badge.pack(side="left", padx=(0, 8))

            tk.Label(
                header,
                text=title,
                bg=THEME["card"],
                fg=THEME["text"],
                font=("Segoe UI", 11, "bold"),
            ).pack(side="left")

            body = tk.Frame(card, bg=THEME["card"])
            body.pack(fill="x", padx=self._s(14), pady=(0, self._s(12)))
            return body

        def _make_entry(self, parent: tk.Misc, textvariable: tk.StringVar, width: int = 18) -> tk.Entry:
            entry = tk.Entry(
                parent,
                textvariable=textvariable,
                bg=THEME["input_bg"],
                fg=THEME["text"],
                insertbackground=THEME["accent"],
                disabledbackground=THEME["card_alt"],
                disabledforeground=THEME["text_dim"],
                relief="flat",
                bd=0,
                highlightthickness=1,
                highlightbackground=THEME["border"],
                highlightcolor=THEME["accent"],
                font=("Consolas", 10),
                width=width,
            )
            return entry

        def _make_pill(self, parent: tk.Misc, label: str, value: str, fg: str) -> tk.Label:
            pill = tk.Frame(
                parent,
                bg=THEME["card"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
            )
            pill.pack(side="left", padx=(0, 8))
            tk.Label(
                pill,
                text=f"{label}: ",
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8, "bold"),
                padx=6,
                pady=3,
            ).pack(side="left")
            val_lbl = tk.Label(
                pill,
                text=value,
                bg=THEME["card"],
                fg=fg,
                font=("Consolas", 8, "bold"),
                padx=6,
                pady=3,
            )
            val_lbl.pack(side="left")
            return val_lbl

        def _build_header(self, parent: tk.Misc) -> None:
            top = tk.Frame(parent, bg=THEME["bg"])
            top.pack(fill="x", pady=(0, self._s(12)))

            title_box = tk.Frame(top, bg=THEME["bg"])
            title_box.pack(side="left", fill="x", expand=True)

            tk.Label(
                title_box,
                text="Antigravity · Samsung Galaxy Watch",
                bg=THEME["bg"],
                fg=THEME["text"],
                font=("Segoe UI", 16, "bold"),
                anchor="w",
            ).pack(anchor="w")

            tk.Label(
                title_box,
                text="Emparejamiento e instalación guiada por ADB inalámbrico (Wear OS)",
                bg=THEME["bg"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 9),
                anchor="w",
            ).pack(anchor="w", pady=(2, 0))

            badges = tk.Frame(top, bg=THEME["bg"])
            badges.pack(side="right", anchor="ne", pady=(4, 0))

            self.pill_adb = self._make_pill(badges, "ADB", "...", THEME["text_muted"])
            self.pill_apk = self._make_pill(badges, "APK", "...", THEME["text_muted"])
            self.pill_lan = self._make_pill(badges, "PC LAN", self.lan_ip_var.get(), THEME["accent"])

            self.busy_label = tk.Label(
                parent,
                text="",
                bg=THEME["bg"],
                fg=THEME["amber"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )
            self.busy_label.pack(fill="x", pady=(0, self._s(6)))

        def _build_env_card(self, parent: tk.Misc) -> None:
            body = self._make_card(parent, "Entorno y descubrimiento en red", "RED", THEME["accent"])
            body.columnconfigure(1, weight=1)

            # Fila ADB
            tk.Label(body, text="adb.exe", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 9)).grid(
                row=0, column=0, sticky="w", padx=(0, 8), pady=3
            )
            adb_entry = self._make_entry(body, self.adb_var, width=40)
            adb_entry.grid(row=0, column=1, sticky="ew", ipady=5, pady=3)
            self.btn_browse_adb = FlatButton(
                body, text="Examinar...", command=self._browse_adb, variant="secondary", padx=10, pady=4
            )
            self.btn_browse_adb.grid(row=0, column=2, padx=(8, 0), pady=3)

            # Fila APK
            tk.Label(body, text="APK", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 9)).grid(
                row=1, column=0, sticky="w", padx=(0, 8), pady=3
            )
            apk_entry = self._make_entry(body, self.apk_var, width=40)
            apk_entry.grid(row=1, column=1, sticky="ew", ipady=5, pady=3)
            self.btn_browse_apk = FlatButton(
                body, text="Examinar...", command=self._browse_apk, variant="secondary", padx=10, pady=4
            )
            self.btn_browse_apk.grid(row=1, column=2, padx=(8, 0), pady=3)

            # Botones de descubrimiento y firewall
            actions = tk.Frame(body, bg=THEME["card"])
            actions.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(10, 4))

            self.btn_mdns = FlatButton(
                actions, text="Buscar relojes en la red", command=self._on_scan_mdns, variant="primary"
            )
            self.btn_mdns.pack(side="left")
            self._action_buttons.append(self.btn_mdns)

            self.btn_fw = FlatButton(
                actions,
                text="Verificar Firewall / Puente PC",
                command=self._on_check_firewall,
                variant="secondary",
            )
            self.btn_fw.pack(side="left", padx=(8, 0))
            self._action_buttons.append(self.btn_fw)

            self.mdns_combo = ttk.Combobox(
                actions,
                textvariable=self.mdns_choice_var,
                state="readonly",
                style="Dark.TCombobox",
                width=30,
            )
            self.mdns_combo.pack(side="left", padx=(10, 0), fill="x", expand=True)
            self.mdns_combo.bind("<<ComboboxSelected>>", self._on_mdns_selected)

            status_row = tk.Frame(body, bg=THEME["card"])
            status_row.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(4, 0))
            self.lbl_mdns_status = tk.Label(
                status_row,
                textvariable=self.mdns_status_var,
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8),
                anchor="w",
            )
            self.lbl_mdns_status.pack(side="left", fill="x", expand=True)

            self.lbl_fw_status = tk.Label(
                status_row,
                textvariable=self.fw_status_var,
                bg=THEME["card"],
                fg=THEME["text_dim"],
                font=("Segoe UI", 8),
                anchor="e",
            )
            self.lbl_fw_status.pack(side="right", padx=(10, 0))

            self.adb_var.trace_add("write", lambda *_: self._update_env_badges())
            self.apk_var.trace_add("write", lambda *_: self._update_env_badges())

        def _build_step1_card(self, parent: tk.Misc) -> None:
            body = self._make_card(parent, "Emparejar reloj por código", "PASO 1", THEME["accent"])
            tk.Label(
                body,
                text="En el reloj: Ajustes → Opciones de desarrollador → Depuración inalámbrica → Vincular nuevo dispositivo",
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            row = tk.Frame(body, bg=THEME["card"])
            row.pack(fill="x")

            f_ip = tk.Frame(row, bg=THEME["card"])
            f_ip.pack(side="left", padx=(0, 10))
            tk.Label(f_ip, text="IP del reloj", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 8)).pack(
                anchor="w"
            )
            e_ip = self._make_entry(f_ip, self.ip_var, width=18)
            e_ip.pack(ipady=5, pady=(2, 0))

            f_pp = tk.Frame(row, bg=THEME["card"])
            f_pp.pack(side="left", padx=(0, 10))
            tk.Label(
                f_pp, text="Puerto de emparejamiento", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 8)
            ).pack(anchor="w")
            e_pp = self._make_entry(f_pp, self.pair_port_var, width=14)
            e_pp.pack(ipady=5, pady=(2, 0))

            f_code = tk.Frame(row, bg=THEME["card"])
            f_code.pack(side="left", padx=(0, 12))
            tk.Label(f_code, text="Código (6 dígitos)", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 8)).pack(
                anchor="w"
            )
            e_code = self._make_entry(f_code, self.pair_code_var, width=12)
            e_code.pack(ipady=5, pady=(2, 0))
            e_code.bind("<Return>", lambda _e: self._on_pair())

            self.btn_pair = FlatButton(row, text="Emparejar", command=self._on_pair, variant="primary")
            self.btn_pair.pack(side="left", anchor="s", pady=(14, 0))
            self._action_buttons.append(self.btn_pair)

            self.lbl_step1 = tk.Label(
                body,
                textvariable=self.step1_status_var,
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )
            self.lbl_step1.pack(fill="x", pady=(8, 0))

        def _build_step2_card(self, parent: tk.Misc) -> None:
            body = self._make_card(parent, "Conectar y leer estado del reloj", "PASO 2", THEME["accent"])
            tk.Label(
                body,
                text="Usa el puerto principal de 'Depuración inalámbrica' (suele ser distinto al de emparejamiento).",
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8),
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            row = tk.Frame(body, bg=THEME["card"])
            row.pack(fill="x")

            f_cp = tk.Frame(row, bg=THEME["card"])
            f_cp.pack(side="left", padx=(0, 10))
            tk.Label(
                f_cp, text="Puerto de conexión", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 8)
            ).pack(anchor="w")
            e_cp = self._make_entry(f_cp, self.conn_port_var, width=14)
            e_cp.pack(ipady=5, pady=(2, 0))
            e_cp.bind("<Return>", lambda _e: self._on_connect())

            self.btn_connect = FlatButton(row, text="Conectar reloj", command=self._on_connect, variant="primary")
            self.btn_connect.pack(side="left", anchor="s", pady=(14, 0))
            self._action_buttons.append(self.btn_connect)

            self.btn_refresh = FlatButton(
                row, text="Refrescar lista", command=self._on_refresh_devices, variant="secondary"
            )
            self.btn_refresh.pack(side="left", anchor="s", padx=(8, 12), pady=(14, 0))
            self._action_buttons.append(self.btn_refresh)

            f_dev = tk.Frame(row, bg=THEME["card"])
            f_dev.pack(side="left", fill="x", expand=True)
            tk.Label(
                f_dev, text="Relojes conectados (adb devices -l)", bg=THEME["card"], fg=THEME["text_muted"], font=("Segoe UI", 8)
            ).pack(anchor="w")
            self.device_combo = ttk.Combobox(
                f_dev,
                textvariable=self.device_choice_var,
                state="readonly",
                style="Dark.TCombobox",
            )
            self.device_combo.pack(fill="x", pady=(2, 0))
            self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)

            # Panel de información del dispositivo seleccionado
            info = tk.Frame(
                body,
                bg=THEME["card_alt"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
            )
            info.pack(fill="x", pady=(10, 0))
            for col in range(4):
                info.columnconfigure(col, weight=1)

            self._build_metric(info, 0, "MODELO", self.info_model_var)
            self._build_metric(info, 1, "ANDROID / WEAR OS", self.info_android_var)
            self._build_metric(info, 2, "BATERÍA", self.info_battery_var)
            self._build_metric(info, 3, "SERIAL ACTIVO", self.info_serial_var)

            self.lbl_step2 = tk.Label(
                body,
                textvariable=self.step2_status_var,
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )
            self.lbl_step2.pack(fill="x", pady=(8, 0))

        def _build_metric(self, parent: tk.Misc, col: int, title: str, var: tk.StringVar) -> None:
            box = tk.Frame(parent, bg=THEME["card_alt"], padx=10, pady=7)
            box.grid(row=0, column=col, sticky="ew")
            tk.Label(box, text=title, bg=THEME["card_alt"], fg=THEME["text_dim"], font=("Segoe UI", 7, "bold")).pack(
                anchor="w"
            )
            tk.Label(box, textvariable=var, bg=THEME["card_alt"], fg=THEME["text"], font=("Consolas", 9, "bold")).pack(
                anchor="w", pady=(2, 0)
            )

        def _build_step3_card(self, parent: tk.Misc) -> None:
            body = self._make_card(parent, "Instalar y abrir App Antigravity", "PASO 3", THEME["green"])

            row = tk.Frame(body, bg=THEME["card"])
            row.pack(fill="x")

            self.btn_install = FlatButton(
                row,
                text="Instalar y abrir App Antigravity",
                command=self._on_install_and_launch,
                variant="success",
            )
            self.btn_install.pack(side="left")
            self._action_buttons.append(self.btn_install)

            lan_box = tk.Frame(
                row,
                bg=THEME["card_alt"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
                padx=10,
                pady=5,
            )
            lan_box.pack(side="left", padx=(14, 0))
            tk.Label(
                lan_box,
                text="IP LAN de la PC para configurar en el reloj: ",
                bg=THEME["card_alt"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8),
            ).pack(side="left")
            tk.Label(
                lan_box,
                textvariable=self.lan_ip_var,
                bg=THEME["card_alt"],
                fg=THEME["accent"],
                font=("Consolas", 10, "bold"),
            ).pack(side="left")

            FlatButton(
                row, text="Copiar IP PC", command=self._copy_lan_ip, variant="secondary", padx=10, pady=5
            ).pack(side="left", padx=(8, 0))

            # Checklist de pasos de instalación
            checks = tk.Frame(body, bg=THEME["card"])
            checks.pack(fill="x", pady=(10, 0))
            self.chk_install = self._make_step_label(checks, "○  Instalar APK (adb install -r -g)")
            self.chk_audio = self._make_step_label(checks, "○  Conceder permiso RECORD_AUDIO")
            self.chk_launch = self._make_step_label(checks, f"○  Abrir {DEFAULT_COMPONENT}")

            self.lbl_step3 = tk.Label(
                body,
                textvariable=self.step3_status_var,
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Segoe UI", 8, "bold"),
                anchor="w",
            )
            self.lbl_step3.pack(fill="x", pady=(8, 0))

        def _make_step_label(self, parent: tk.Misc, text: str) -> tk.Label:
            lbl = tk.Label(
                parent,
                text=text,
                bg=THEME["card"],
                fg=THEME["text_muted"],
                font=("Consolas", 8),
                anchor="w",
            )
            lbl.pack(anchor="w", pady=1)
            return lbl

        def _build_log_card(self, parent: tk.Misc) -> None:
            card = tk.Frame(
                parent,
                bg=THEME["card"],
                highlightthickness=1,
                highlightbackground=THEME["border"],
            )
            card.pack(fill="both", expand=True)

            hdr = tk.Frame(card, bg=THEME["card"])
            hdr.pack(fill="x", padx=self._s(14), pady=(self._s(9), self._s(6)))

            tk.Label(
                hdr,
                text="Consola en vivo",
                bg=THEME["card"],
                fg=THEME["text"],
                font=("Segoe UI", 10, "bold"),
            ).pack(side="left")

            FlatButton(
                hdr, text="Limpiar", command=self._clear_log, variant="secondary", padx=10, pady=3, font=("Segoe UI", 8)
            ).pack(side="right")
            FlatButton(
                hdr,
                text="Copiar log",
                command=self._copy_log,
                variant="secondary",
                padx=10,
                pady=3,
                font=("Segoe UI", 8),
            ).pack(side="right", padx=(0, 6))

            log_wrap = tk.Frame(card, bg=THEME["log_bg"])
            log_wrap.pack(fill="both", expand=True, padx=self._s(14), pady=(0, self._s(12)))

            self.log_text = tk.Text(
                log_wrap,
                bg=THEME["log_bg"],
                fg=THEME["text"],
                insertbackground=THEME["accent"],
                selectbackground=THEME["border"],
                relief="flat",
                bd=0,
                height=11,
                wrap="word",
                font=("Consolas", 9),
                state="disabled",
                padx=8,
                pady=6,
            )
            log_scroll = ttk.Scrollbar(
                log_wrap, orient="vertical", command=self.log_text.yview, style="Dark.Vertical.TScrollbar"
            )
            self.log_text.configure(yscrollcommand=log_scroll.set)
            log_scroll.pack(side="right", fill="y")
            self.log_text.pack(side="left", fill="both", expand=True)

            self.log_text.tag_configure("dim", foreground=THEME["text_dim"])
            self.log_text.tag_configure("info", foreground=THEME["text"])
            self.log_text.tag_configure("cyan", foreground=THEME["accent"])
            self.log_text.tag_configure("cmd", foreground="#93C5FD")
            self.log_text.tag_configure("ok", foreground=THEME["green"])
            self.log_text.tag_configure("warn", foreground=THEME["amber"])
            self.log_text.tag_configure("err", foreground=THEME["red"])

        # ---- Utilidades de UI thread-safe ----

        def _post_ui(self, fn: Callable[[], None]) -> None:
            self._ui_queue.put(fn)

        def _drain_ui_queue(self) -> None:
            try:
                while True:
                    fn = self._ui_queue.get_nowait()
                    try:
                        fn()
                    except Exception as exc:
                        print(f"[UI error] {exc}", file=sys.stderr)
            except queue.Empty:
                pass
            self.root.after(70, self._drain_ui_queue)

        def log(self, message: str, tag: str = "info") -> None:
            ts = datetime.now().strftime("%H:%M:%S")

            def _append() -> None:
                self.log_text.configure(state="normal")
                self.log_text.insert("end", f"[{ts}] ", "dim")
                self.log_text.insert("end", f"{message}\n", tag)
                self.log_text.see("end")
                self.log_text.configure(state="disabled")

            if threading.current_thread() is threading.main_thread():
                _append()
            else:
                self._post_ui(_append)

        def _clear_log(self) -> None:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")

        def _copy_log(self) -> None:
            content = self.log_text.get("1.0", "end").strip()
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self.log("Log copiado al portapapeles.", "cyan")

        def _copy_lan_ip(self) -> None:
            ip = self.lan_ip_var.get().strip()
            self.root.clipboard_clear()
            self.root.clipboard_append(ip)
            self.log(f"IP LAN de la PC copiada: {ip}", "cyan")

        def _set_busy(self, busy: bool, label: str = "") -> None:
            self._busy = busy
            for btn in self._action_buttons:
                btn.set_enabled(not busy)
            self.busy_label.configure(text=f"⏳ {label}..." if busy and label else "")

        def _update_env_badges(self) -> None:
            adb_p = self.adb_var.get().strip()
            if adb_p and (os.path.isfile(adb_p) or shutil.which(adb_p)):
                self.pill_adb.configure(text="OK", fg=THEME["green"])
            else:
                self.pill_adb.configure(text="FALTA", fg=THEME["red"])

            apk_p = self.apk_var.get().strip()
            if apk_p and os.path.isfile(apk_p):
                size_mb = os.path.getsize(apk_p) / (1024 * 1024)
                self.pill_apk.configure(text=f"OK ({size_mb:.1f} MB)", fg=THEME["green"])
            else:
                self.pill_apk.configure(text="NO ENCONTRADO", fg=THEME["amber"])

        def _set_status(self, var: tk.StringVar, label: tk.Label, text: str, color: str) -> None:
            def _apply() -> None:
                var.set(text)
                label.configure(fg=color)

            self._post_ui(_apply)

        def _set_step_check(self, label: tk.Label, done: bool | None, text: str) -> None:
            def _apply() -> None:
                if done is True:
                    label.configure(text=f"✓  {text}", fg=THEME["green"])
                elif done is False:
                    label.configure(text=f"✕  {text}", fg=THEME["red"])
                else:
                    label.configure(text=f"○  {text}", fg=THEME["text_muted"])

            self._post_ui(_apply)

        def _run_bg(self, label: str, target: Callable[[], None], lock_ui: bool = True) -> None:
            if lock_ui and self._busy:
                self.log("Espera a que termine la operación actual.", "warn")
                return
            if lock_ui:
                self._set_busy(True, label)

            def _runner() -> None:
                try:
                    target()
                except Exception as exc:
                    self.log(f"Error inesperado en '{label}': {exc}", "err")
                finally:
                    if lock_ui:
                        self._post_ui(lambda: self._set_busy(False))

            threading.Thread(target=_runner, name=f"watch-pair-{label}", daemon=True).start()

        def _require_adb(self) -> str | None:
            adb_p = self.adb_var.get().strip()
            if not adb_p:
                self.log("Configura la ruta de adb.exe primero.", "err")
                return None
            if not os.path.isfile(adb_p) and not shutil.which(adb_p):
                self.log(f"No se encontró adb en: {adb_p}", "err")
                return None
            return adb_p

        def _selected_serial(self) -> str:
            choice = self.device_choice_var.get().strip()
            if not choice:
                return ""
            return choice.split()[0].strip()

        # ---- Acciones de selección de archivos ----

        def _browse_adb(self) -> None:
            path = filedialog.askopenfilename(
                title="Seleccionar adb.exe",
                filetypes=[("ADB Executable", "adb.exe"), ("Ejecutables", "*.exe"), ("Todos", "*.*")],
            )
            if path:
                self.adb_var.set(path)
                self.log(f"ADB seleccionado: {path}", "info")

        def _browse_apk(self) -> None:
            initial = str(Path(self.apk_var.get()).parent) if self.apk_var.get() else str(get_repo_root())
            if not os.path.isdir(initial):
                initial = str(get_repo_root())
            path = filedialog.askopenfilename(
                title="Seleccionar APK de Antigravity",
                initialdir=initial,
                filetypes=[("Android Package (*.apk)", "*.apk"), ("Todos", "*.*")],
            )
            if path:
                self.apk_var.set(path)
                self.log(f"APK seleccionado: {path}", "info")

        # ---- Acciones ADB / mDNS / Firewall (en hilos secundarios) ----

        def _on_scan_mdns(self) -> None:
            adb = self._require_adb()
            if not adb:
                return
            self._set_status(self.mdns_status_var, self.lbl_mdns_status, "Escaneando mDNS en la red...", THEME["amber"])
            self._run_bg("Buscar relojes mDNS", lambda: self._worker_scan_mdns(adb))

        def _worker_scan_mdns(self, adb: str) -> None:
            cmd = [adb, "mdns", "services"]
            self.log(f"$ {' '.join(cmd)}", "cmd")
            rc, out, err = _run_subprocess(cmd, timeout=15.0)
            if out:
                for line in out.splitlines():
                    self.log(f"  {line}", "dim")
            if err:
                self.log(err, "warn" if rc == 0 else "err")
            if rc != 0:
                self._set_status(
                    self.mdns_status_var, self.lbl_mdns_status, "Error ejecutando adb mdns services.", THEME["red"]
                )
                return

            services = parse_mdns_services(out)
            groups = group_mdns_devices(services)
            if not groups:
                self._post_ui(lambda: self.mdns_combo.configure(values=[]))
                self._post_ui(lambda: self.mdns_choice_var.set(""))
                self._set_status(
                    self.mdns_status_var,
                    self.lbl_mdns_status,
                    "No se detectaron relojes. Abre 'Depuración inalámbrica' en el reloj.",
                    THEME["amber"],
                )
                self.log("No se encontraron servicios _adb-tls-pairing/_adb-tls-connect.", "warn")
                return

            self.log(f"Servicios detectados: {len(services)} ({len(groups)} dispositivo(s)).", "ok")

            def _apply() -> None:
                self._mdns_groups = groups
                labels = []
                for g in groups:
                    pp = g["pair_port"] if g["pair_port"] is not None else "—"
                    cp = g["connect_port"] if g["connect_port"] is not None else "—"
                    labels.append(f"{g['ip']}  (pair:{pp} | conn:{cp})  {g['name']}")
                self.mdns_combo.configure(values=labels)
                self.mdns_combo.current(0)
                self._apply_mdns_group(groups[0])
                self.mdns_status_var.set(f"{len(groups)} dispositivo(s) encontrado(s). Campos rellenados automáticamente.")
                self.lbl_mdns_status.configure(fg=THEME["green"])

            self._post_ui(_apply)

        def _on_mdns_selected(self, _event: tk.Event[Any]) -> None:
            idx = self.mdns_combo.current()
            if 0 <= idx < len(self._mdns_groups):
                self._apply_mdns_group(self._mdns_groups[idx])

        def _apply_mdns_group(self, group: dict[str, Any]) -> None:
            self.ip_var.set(str(group["ip"]))
            if group["pair_port"] is not None:
                self.pair_port_var.set(str(group["pair_port"]))
            if group["connect_port"] is not None:
                self.conn_port_var.set(str(group["connect_port"]))
            self.log(
                f"Seleccionado {group['ip']} (pair={group['pair_port'] or '—'}, connect={group['connect_port'] or '—'}).",
                "cyan",
            )

        def _on_check_firewall(self) -> None:
            self._set_status(
                self.fw_status_var, self.lbl_fw_status, "Comprobando puente PC y Firewall...", THEME["amber"]
            )
            self._run_bg("Verificar Firewall y Puente PC", self._worker_check_firewall)

        def _worker_check_firewall(self) -> None:
            self.log("Ejecutando chequeo de solo lectura: proceso puente y puertos UDP 18765/18766/18767...", "cyan")
            report = check_bridge_and_firewall(BRIDGE_UDP_PORTS)

            for err in report["errors"]:
                self.log(f"Aviso en chequeo: {err}", "warn")

            if report["bridge_running"]:
                pids = ", ".join(str(p) for p in report["bridge_pids"])
                self.log(f"Puente PC ({BRIDGE_SCRIPT_NAME}): ACTIVO (PID {pids})", "ok")
            else:
                self.log(f"Puente PC ({BRIDGE_SCRIPT_NAME}): NO detectado en ejecución.", "warn")

            listeners = report["udp_listeners"]
            details = report["udp_details"]
            active_ports = 0
            for port in BRIDGE_UDP_PORTS:
                if listeners.get(port):
                    active_ports += 1
                    info = ", ".join(details.get(port, []))
                    self.log(f"  UDP {port}: ESCUCHANDO ({info})", "ok")
                else:
                    self.log(f"  UDP {port}: sin listener activo", "warn")

            fw_rules = report["firewall_rules"]
            if fw_rules:
                self.log(f"Reglas de Firewall encontradas para puertos UDP {BRIDGE_UDP_PORTS}:", "info")
                for rule in fw_rules:
                    tag = "ok" if str(rule.get("action")).lower() == "allow" and str(rule.get("enabled")).lower() == "true" else "warn"
                    self.log(
                        f"  • {rule.get('name')} | {rule.get('direction')} {rule.get('action')} "
                        f"| habilitada={rule.get('enabled')} | perfil={rule.get('profile')} | puerto={rule.get('port')}",
                        tag,
                    )
            else:
                self.log(
                    "No se encontraron reglas de Firewall explícitas para UDP 18765-18767 (puede existir regla por ejecutable Python).",
                    "warn",
                )

            bridge_txt = "Puente ON" if report["bridge_running"] else "Puente OFF"
            color = THEME["green"] if (report["bridge_running"] and active_ports == len(BRIDGE_UDP_PORTS)) else THEME["amber"]
            self._set_status(
                self.fw_status_var,
                self.lbl_fw_status,
                f"{bridge_txt} · UDP {active_ports}/{len(BRIDGE_UDP_PORTS)} · Reglas FW: {len(fw_rules)}",
                color,
            )

        def _on_pair(self) -> None:
            adb = self._require_adb()
            if not adb:
                return
            ip = self.ip_var.get().strip()
            pair_port = self.pair_port_var.get().strip()
            code = self.pair_code_var.get().strip()

            ok, errors = validate_pair_inputs(ip, pair_port, code)
            if not ok:
                msg = " | ".join(errors)
                self._set_status(self.step1_status_var, self.lbl_step1, msg, THEME["red"])
                self.log(f"Validación Paso 1 fallida: {msg}", "err")
                return

            cmd = build_pair_cmd(adb, ip, pair_port, code)
            self._set_status(self.step1_status_var, self.lbl_step1, f"Emparejando con {ip}:{pair_port}...", THEME["amber"])
            self._run_bg("Emparejar reloj", lambda: self._worker_pair(cmd))

        def _worker_pair(self, cmd: list[str]) -> None:
            # No registrar el código de 6 dígitos en caso de compartir el log; mostrar máscara
            masked = list(cmd)
            if len(masked) >= 4:
                masked[-1] = "******"
            self.log(f"$ {' '.join(masked)}", "cmd")
            rc, out, err = _run_subprocess(cmd, timeout=30.0)
            combined = "\n".join(x for x in (out, err) if x).strip()
            if combined:
                self.log(combined, "ok" if (rc == 0 and "successfully paired" in combined.lower()) else "info")

            if rc == 0 and "successfully paired" in combined.lower():
                self._set_status(
                    self.step1_status_var,
                    self.lbl_step1,
                    "Emparejamiento exitoso. Continúa al Paso 2 (puerto de conexión).",
                    THEME["green"],
                )
            else:
                reason = combined or f"Código de salida {rc}"
                self._set_status(self.step1_status_var, self.lbl_step1, f"Falló emparejamiento: {reason}", THEME["red"])

        def _on_connect(self) -> None:
            adb = self._require_adb()
            if not adb:
                return
            ip = self.ip_var.get().strip()
            conn_port = self.conn_port_var.get().strip()

            try:
                cmd = build_connect_cmd(adb, ip, conn_port)
            except ValueError as exc:
                self._set_status(self.step2_status_var, self.lbl_step2, str(exc), THEME["red"])
                self.log(f"Validación Paso 2 fallida: {exc}", "err")
                return

            self._set_status(self.step2_status_var, self.lbl_step2, f"Conectando a {ip}:{conn_port}...", THEME["amber"])
            self._run_bg("Conectar reloj", lambda: self._worker_connect(adb, cmd, f"{ip}:{int(conn_port)}"))

        def _worker_connect(self, adb: str, cmd: list[str], target_serial: str) -> None:
            self.log(f"$ {' '.join(cmd)}", "cmd")
            rc, out, err = _run_subprocess(cmd, timeout=25.0)
            combined = "\n".join(x for x in (out, err) if x).strip()
            lower = combined.lower()
            ok = rc == 0 and ("connected to" in lower or "already connected" in lower)
            if combined:
                self.log(combined, "ok" if ok else "err")

            if ok:
                self._set_status(
                    self.step2_status_var, self.lbl_step2, f"Conectado a {target_serial}. Leyendo info...", THEME["green"]
                )
            else:
                self._set_status(
                    self.step2_status_var,
                    self.lbl_step2,
                    f"No se pudo conectar: {combined or f'exit {rc}'}",
                    THEME["red"],
                )

            self._worker_refresh_devices(prefer_serial=target_serial)

        def _on_refresh_devices(self) -> None:
            adb = self._require_adb()
            if not adb:
                return
            self._run_bg("Refrescar dispositivos", lambda: self._worker_refresh_devices())

        def _worker_refresh_devices(self, prefer_serial: str = "") -> None:
            adb = self.adb_var.get().strip()
            if not adb:
                return
            cmd = [adb, "devices", "-l"]
            self.log(f"$ {' '.join(cmd)}", "cmd")
            rc, out, err = _run_subprocess(cmd, timeout=15.0)
            if rc != 0:
                self.log(err or f"adb devices falló ({rc})", "err")
                return

            devices = parse_adb_devices(out)
            self.log(f"Dispositivos ADB detectados: {len(devices)}", "info")

            def _apply() -> None:
                self._connected_devices = devices
                if not devices:
                    self.device_combo.configure(values=[])
                    self.device_choice_var.set("")
                    self.info_model_var.set("—")
                    self.info_android_var.set("—")
                    self.info_battery_var.set("—")
                    self.info_serial_var.set("—")
                    self.step2_status_var.set("No hay relojes conectados todavía.")
                    self.lbl_step2.configure(fg=THEME["text_muted"])
                    return

                labels = []
                select_idx = 0
                current_serial = prefer_serial or self._selected_serial()
                for idx, dev in enumerate(devices):
                    model = dev.get("model") or dev.get("device") or "desconocido"
                    labels.append(f"{dev['serial']}  —  {model} ({dev['state']})")
                    if current_serial and dev["serial"] == current_serial:
                        select_idx = idx
                self.device_combo.configure(values=labels)
                self.device_combo.current(select_idx)
                chosen = devices[select_idx]
                self.info_serial_var.set(chosen["serial"])
                if chosen["state"] == "device":
                    self.step2_status_var.set(f"Reloj activo: {chosen['serial']}")
                    self.lbl_step2.configure(fg=THEME["green"])
                    self._run_bg(
                        "Leer info del reloj",
                        lambda s=chosen["serial"]: self._worker_query_device_info(adb, s),
                        lock_ui=False,
                    )
                else:
                    self.step2_status_var.set(f"Dispositivo en estado '{chosen['state']}': {chosen['serial']}")
                    self.lbl_step2.configure(fg=THEME["amber"])

            self._post_ui(_apply)

        def _on_device_selected(self, _event: tk.Event[Any]) -> None:
            idx = self.device_combo.current()
            if 0 <= idx < len(self._connected_devices):
                dev = self._connected_devices[idx]
                self.info_serial_var.set(dev["serial"])
                adb = self.adb_var.get().strip()
                if dev["state"] == "device" and adb:
                    self._run_bg(
                        "Leer info del reloj",
                        lambda s=dev["serial"]: self._worker_query_device_info(adb, s),
                        lock_ui=False,
                    )

        def _worker_query_device_info(self, adb: str, serial: str) -> None:
            _, model, _ = _run_subprocess([adb, "-s", serial, "shell", "getprop", "ro.product.model"], timeout=10.0)
            _, android_ver, _ = _run_subprocess(
                [adb, "-s", serial, "shell", "getprop", "ro.build.version.release"], timeout=10.0
            )
            _, batt_out, _ = _run_subprocess([adb, "-s", serial, "shell", "dumpsys", "battery"], timeout=10.0)
            level = parse_battery_level(batt_out)

            model_txt = model or "—"
            ver_txt = f"Android {android_ver}" if android_ver else "—"
            batt_txt = f"{level}%" if level is not None else "—"

            def _apply() -> None:
                if self.info_serial_var.get() == serial:
                    self.info_model_var.set(model_txt)
                    self.info_android_var.set(ver_txt)
                    self.info_battery_var.set(batt_txt)

            self._post_ui(_apply)
            self.log(f"Info {serial}: modelo={model_txt} | {ver_txt} | batería={batt_txt}", "ok")

        def _on_install_and_launch(self) -> None:
            adb = self._require_adb()
            if not adb:
                return
            serial = self._selected_serial()
            if not serial:
                self._set_status(
                    self.step3_status_var,
                    self.lbl_step3,
                    "Primero conecta y selecciona un reloj en el Paso 2.",
                    THEME["red"],
                )
                self.log("No hay reloj seleccionado para instalar.", "err")
                return

            apk = self.apk_var.get().strip()
            if not apk or not os.path.isfile(apk):
                self._set_status(
                    self.step3_status_var, self.lbl_step3, f"APK no encontrado: {apk}", THEME["red"]
                )
                self.log(f"No se encontró el APK: {apk}", "err")
                return

            self._set_step_check(self.chk_install, None, "Instalar APK (adb install -r -g)")
            self._set_step_check(self.chk_audio, None, "Conceder permiso RECORD_AUDIO")
            self._set_step_check(self.chk_launch, None, f"Abrir {DEFAULT_COMPONENT}")
            self._set_status(self.step3_status_var, self.lbl_step3, f"Instalando en {serial}...", THEME["amber"])

            self._run_bg(
                "Instalar y abrir App Antigravity",
                lambda: self._worker_install_and_launch(adb, serial, apk),
            )

        def _worker_install_and_launch(self, adb: str, serial: str, apk: str) -> None:
            # 1) Instalar APK
            install_cmd = build_install_cmd(adb, serial, apk)
            self.log(f"$ {' '.join(install_cmd)}", "cmd")
            rc, out, err = _run_subprocess(install_cmd, timeout=180.0)
            combined = "\n".join(x for x in (out, err) if x).strip()
            if combined:
                self.log(combined, "ok" if rc == 0 else "err")
            if rc != 0 or "success" not in combined.lower():
                self._set_step_check(self.chk_install, False, "Instalar APK (falló)")
                self._set_status(
                    self.step3_status_var,
                    self.lbl_step3,
                    f"Falló la instalación: {combined or f'exit {rc}'}",
                    THEME["red"],
                )
                return
            self._set_step_check(self.chk_install, True, "Instalar APK (adb install -r -g)")

            # 2) Conceder RECORD_AUDIO
            grant_cmd = build_grant_audio_cmd(adb, serial)
            self.log(f"$ {' '.join(grant_cmd)}", "cmd")
            rc_g, out_g, err_g = _run_subprocess(grant_cmd, timeout=20.0)
            combined_g = "\n".join(x for x in (out_g, err_g) if x).strip()
            if combined_g:
                self.log(combined_g, "info" if rc_g == 0 else "warn")
            if rc_g == 0:
                self._set_step_check(self.chk_audio, True, "Conceder permiso RECORD_AUDIO")
            else:
                self._set_step_check(self.chk_audio, False, "Conceder permiso RECORD_AUDIO (revisar log)")

            # 3) Lanzar MainActivity
            launch_cmd = build_launch_cmd(adb, serial)
            self.log(f"$ {' '.join(launch_cmd)}", "cmd")
            rc_l, out_l, err_l = _run_subprocess(launch_cmd, timeout=20.0)
            combined_l = "\n".join(x for x in (out_l, err_l) if x).strip()
            if combined_l:
                self.log(combined_l, "ok" if rc_l == 0 else "err")
            if rc_l != 0 or "error:" in combined_l.lower():
                self._set_step_check(self.chk_launch, False, f"Abrir {DEFAULT_COMPONENT} (falló)")
                self._set_status(
                    self.step3_status_var,
                    self.lbl_step3,
                    "APK instalado, pero falló al abrir la actividad.",
                    THEME["amber"],
                )
                return

            self._set_step_check(self.chk_launch, True, f"Abrir {DEFAULT_COMPONENT}")
            lan_ip = self.lan_ip_var.get().strip()
            self._set_status(
                self.step3_status_var,
                self.lbl_step3,
                f"Listo. Confirma la IP de la PC ({lan_ip}) en la app del reloj.",
                THEME["green"],
            )
            self.log(f"Instalación completa en {serial}. Configura IP PC = {lan_ip} en el reloj.", "ok")

    root = tk.Tk()
    WatchPairApp(root)
    root.mainloop()


__all__ = [
    "APP_TITLE",
    "BRIDGE_SCRIPT_NAME",
    "BRIDGE_UDP_PORTS",
    "DEFAULT_ADB_PATH",
    "DEFAULT_APK_REL",
    "DEFAULT_COMPONENT",
    "DEFAULT_PACKAGE",
    "RECORD_AUDIO_PERMISSION",
    "THEME",
    "build_connect_cmd",
    "build_grant_audio_cmd",
    "build_install_cmd",
    "build_launch_cmd",
    "build_pair_cmd",
    "check_bridge_and_firewall",
    "detect_adb_path",
    "detect_default_apk",
    "detect_lan_ip",
    "enable_windows_dpi_awareness",
    "get_repo_root",
    "group_mdns_devices",
    "launch_app",
    "parse_adb_devices",
    "parse_battery_level",
    "parse_mdns_services",
    "validate_ip",
    "validate_pair_code",
    "validate_pair_inputs",
    "validate_port",
]


if __name__ == "__main__":
    launch_app()
