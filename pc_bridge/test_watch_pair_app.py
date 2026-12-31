"""Pruebas unitarias para pc_bridge/watch_pair_app.py."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

PC_BRIDGE_DIR = Path(__file__).resolve().parent
if str(PC_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(PC_BRIDGE_DIR))

import watch_pair_app as wpa  # noqa: E402


class TestValidation(unittest.TestCase):
    def test_validate_ip_valid(self) -> None:
        for ip in ("192.168.1.190", "10.0.0.5", "172.16.10.2", " 192.168.0.42 "):
            ok, err = wpa.validate_ip(ip)
            self.assertTrue(ok, f"{ip} debería ser válida: {err}")
            self.assertEqual(err, "")

    def test_validate_ip_invalid(self) -> None:
        for ip in ("", "   ", "0.0.0.0", "224.0.0.1", "999.1.1.1", "192.168.1", "abc.def.ghi.jkl", "192.168.1.1:5555"):
            ok, err = wpa.validate_ip(ip)
            self.assertFalse(ok, f"{ip} debería ser inválida")
            self.assertTrue(len(err) > 0)

    def test_validate_port_valid(self) -> None:
        for port in (1, 5555, 44727, 65535, "37421", " 8080 "):
            ok, err = wpa.validate_port(port)
            self.assertTrue(ok, f"{port} debería ser válido: {err}")
            self.assertEqual(err, "")

    def test_validate_port_invalid(self) -> None:
        for port in ("", "0", 0, -1, 65536, "70000", "abc", "5555a", True):
            ok, err = wpa.validate_port(port)
            self.assertFalse(ok, f"{port!r} debería ser inválido")
            self.assertTrue(len(err) > 0)

    def test_validate_pair_code_valid(self) -> None:
        for code in ("000000", "123456", " 654321 "):
            ok, err = wpa.validate_pair_code(code)
            self.assertTrue(ok, f"{code!r} debería ser válido: {err}")
            self.assertEqual(err, "")

    def test_validate_pair_code_invalid(self) -> None:
        for code in ("", "12345", "1234567", "12a456", "123 456", "abcdef"):
            ok, err = wpa.validate_pair_code(code)
            self.assertFalse(ok, f"{code!r} debería ser inválido")
            self.assertTrue(len(err) > 0)

    def test_validate_pair_inputs(self) -> None:
        ok, errs = wpa.validate_pair_inputs("192.168.1.50", "37123", "482910")
        self.assertTrue(ok)
        self.assertEqual(errs, [])

        ok, errs = wpa.validate_pair_inputs("bad-ip", "99999", "12")
        self.assertFalse(ok)
        self.assertEqual(len(errs), 3)


class TestParsers(unittest.TestCase):
    def test_parse_mdns_services_tabs_and_spaces(self) -> None:
        sample = """
List of discovered mdns services
adb-R3AX1234567-AbCdEf\t_adb-tls-pairing._tcp\t192.168.1.190:37421
adb-R3AX1234567-AbCdEf\t_adb-tls-connect._tcp\t192.168.1.190:44727
adb-OTHER99-XyZ._adb-tls-connect._tcp.   192.168.1.201:41234
* daemon started successfully
malformed line without endpoint
adb-BAD-SVC\t_http._tcp\t192.168.1.205:80
"""
        services = wpa.parse_mdns_services(sample)
        self.assertEqual(len(services), 3)

        self.assertEqual(services[0]["kind"], "pairing")
        self.assertEqual(services[0]["ip"], "192.168.1.190")
        self.assertEqual(services[0]["port"], 37421)
        self.assertEqual(services[0]["name"], "adb-R3AX1234567-AbCdEf")

        self.assertEqual(services[1]["kind"], "connect")
        self.assertEqual(services[1]["ip"], "192.168.1.190")
        self.assertEqual(services[1]["port"], 44727)

        self.assertEqual(services[2]["kind"], "connect")
        self.assertEqual(services[2]["ip"], "192.168.1.201")
        self.assertEqual(services[2]["port"], 41234)
        self.assertEqual(services[2]["name"], "adb-OTHER99-XyZ")

        groups = wpa.group_mdns_devices(services)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["ip"], "192.168.1.190")
        self.assertEqual(groups[0]["pair_port"], 37421)
        self.assertEqual(groups[0]["connect_port"], 44727)
        self.assertEqual(groups[1]["ip"], "192.168.1.201")
        self.assertIsNone(groups[1]["pair_port"])
        self.assertEqual(groups[1]["connect_port"], 41234)

    def test_parse_mdns_services_empty(self) -> None:
        self.assertEqual(wpa.parse_mdns_services(""), [])
        self.assertEqual(wpa.parse_mdns_services("List of discovered mdns services\n"), [])

    def test_parse_adb_devices(self) -> None:
        sample = """
* daemon not running; starting now at tcp:5037
* daemon started successfully
List of devices attached
192.168.1.190:44727    device product:freshbl model:SM_R930 device:freshbl transport_id:1
adb-R3AX9999-abc._adb-tls-connect._tcp device product:heartl model:SM_R960 device:heartl transport_id:2
192.168.1.205:5555     offline transport_id:3
emulator-5554          unauthorized transport_id:4

"""
        devices = wpa.parse_adb_devices(sample)
        self.assertEqual(len(devices), 4)
        self.assertEqual(devices[0]["serial"], "192.168.1.190:44727")
        self.assertEqual(devices[0]["state"], "device")
        self.assertEqual(devices[0]["model"], "SM_R930")
        self.assertEqual(devices[0]["transport_id"], "1")
        self.assertEqual(devices[1]["model"], "SM_R960")
        self.assertEqual(devices[2]["state"], "offline")
        self.assertEqual(devices[3]["state"], "unauthorized")

    def test_parse_adb_devices_empty(self) -> None:
        self.assertEqual(wpa.parse_adb_devices("List of devices attached\n\n"), [])

    def test_parse_battery_level(self) -> None:
        sample = """
Current Battery Service state:
  AC powered: false
  level: 83
  scale: 100
"""
        self.assertEqual(wpa.parse_battery_level(sample), 83)
        self.assertIsNone(wpa.parse_battery_level("no battery info"))
        self.assertIsNone(wpa.parse_battery_level("level: 150"))


class TestCommandBuilders(unittest.TestCase):
    def test_build_pair_cmd(self) -> None:
        self.assertEqual(
            wpa.build_pair_cmd("adb.exe", "192.168.1.50", "37421", "123456"),
            ["adb.exe", "pair", "192.168.1.50:37421", "123456"],
        )
        with self.assertRaises(ValueError):
            wpa.build_pair_cmd("adb.exe", "bad", "37421", "123456")
        with self.assertRaises(ValueError):
            wpa.build_pair_cmd("adb.exe", "192.168.1.50", "37421", "123")

    def test_build_connect_cmd(self) -> None:
        self.assertEqual(
            wpa.build_connect_cmd("adb.exe", "192.168.1.50", 44727),
            ["adb.exe", "connect", "192.168.1.50:44727"],
        )
        with self.assertRaises(ValueError):
            wpa.build_connect_cmd("adb.exe", "192.168.1.50", 0)

    def test_build_install_cmd(self) -> None:
        self.assertEqual(
            wpa.build_install_cmd("adb.exe", "192.168.1.50:44727", r"C:\app-debug.apk"),
            ["adb.exe", "-s", "192.168.1.50:44727", "install", "-r", "-g", r"C:\app-debug.apk"],
        )
        with self.assertRaises(ValueError):
            wpa.build_install_cmd("adb.exe", "", r"C:\app-debug.apk")
        with self.assertRaises(ValueError):
            wpa.build_install_cmd("adb.exe", "192.168.1.50:44727", "")

    def test_build_grant_audio_cmd(self) -> None:
        self.assertEqual(
            wpa.build_grant_audio_cmd("adb.exe", "192.168.1.50:44727"),
            [
                "adb.exe",
                "-s",
                "192.168.1.50:44727",
                "shell",
                "pm",
                "grant",
                "com.antigravity.watchdial",
                "android.permission.RECORD_AUDIO",
            ],
        )

    def test_build_launch_cmd(self) -> None:
        self.assertEqual(
            wpa.build_launch_cmd("adb.exe", "192.168.1.50:44727"),
            [
                "adb.exe",
                "-s",
                "192.168.1.50:44727",
                "shell",
                "am",
                "start",
                "-n",
                "com.antigravity.watchdial/.MainActivity",
            ],
        )


class TestHeadlessAndAutodetect(unittest.TestCase):
    def test_exports_and_headless_import(self) -> None:
        required_symbols = (
            "build_pair_cmd",
            "build_connect_cmd",
            "build_install_cmd",
            "build_grant_audio_cmd",
            "build_launch_cmd",
            "parse_mdns_services",
            "parse_adb_devices",
            "validate_ip",
            "validate_port",
            "validate_pair_code",
            "validate_pair_inputs",
            "check_bridge_and_firewall",
            "enable_windows_dpi_awareness",
            "launch_app",
        )
        for name in required_symbols:
            self.assertTrue(hasattr(wpa, name), f"Falta símbolo exportado: {name}")

    def test_autodetect_helpers_non_blocking(self) -> None:
        lan_ip = wpa.detect_lan_ip()
        ok, _ = wpa.validate_ip(lan_ip)
        self.assertTrue(ok, f"LAN IP detectada inválida: {lan_ip}")

        apk_path = wpa.detect_default_apk()
        self.assertTrue(apk_path.endswith(os.path.join("wear_watch6", "app", "build", "outputs", "apk", "debug", "app-debug.apk")))

        adb_path = wpa.detect_adb_path()
        self.assertIsInstance(adb_path, str)

    def test_tkinter_stdlib_importable(self) -> None:
        import tkinter  # noqa: F401
        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
