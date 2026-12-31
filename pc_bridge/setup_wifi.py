"""
Send Wi-Fi credentials (SSID, password, PC IP) directly to the
ESP32-S3-Touch-LCD-1.46 NVS over USB HID Vendor (PID 0x4006 MI_03).

Nothing is printed or written to disk; credentials travel directly over USB
into the device's NVS flash namespace "wifi_cfg".
"""

import getpass
import socket
import sys
import time

try:
    import hid
except ImportError:
    print("ERROR: hidapi no instalado. Ejecuta: pip install hidapi")
    sys.exit(1)

USB_VID = 0x303A
USB_PID = 0x4006
VENDOR_USAGE_PAGE = 0xFF00
REPORT_LEN = 64

CMD_SET_WIFI_SSID = 0x06
CMD_SET_WIFI_PASS = 0x07
CMD_SET_WIFI_COMMIT = 0x08


def detect_pc_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.1.199"


def send_vendor(dev, payload: bytes):
    pkt = bytearray(REPORT_LEN + 1)
    pkt[0] = 0x00
    n = min(len(payload), REPORT_LEN)
    pkt[1 : 1 + n] = payload[:n]
    dev.write(bytes(pkt))


def main():
    print("=== Configurar Wi-Fi en ESP32-S3-Touch-LCD-1.46 (via USB) ===")
    default_ip = detect_pc_ip()

    ssid = input("Nombre de red Wi-Fi (SSID) [casa julio]: ").strip() or "casa julio"
    password = getpass.getpass("Contrasena Wi-Fi (no se muestra al escribir): ")
    host_ip = input(f"IP de esta PC en Wi-Fi [{default_ip}]: ").strip() or default_ip

    target = None
    for info in hid.enumerate(USB_VID, USB_PID):
        if info.get("usage_page") == VENDOR_USAGE_PAGE:
            target = info
            break

    if target is None:
        print("ERROR: No se encontro la pantalla por USB (VID_303A PID_4006 MI_03).")
        print("Conectala por cable USB-C y vuelve a intentarlo.")
        sys.exit(1)

    dev = hid.device()
    dev.open_path(target["path"])
    try:
        send_vendor(dev, bytes([CMD_SET_WIFI_SSID]) + ssid.encode("utf-8")[:32])
        time.sleep(0.08)
        send_vendor(dev, bytes([CMD_SET_WIFI_PASS]) + password.encode("utf-8")[:63])
        time.sleep(0.08)
        send_vendor(dev, bytes([CMD_SET_WIFI_COMMIT]) + host_ip.encode("ascii", errors="ignore")[:31])
        time.sleep(0.2)
    finally:
        dev.close()

    print(f"\nListo! Credenciales guardadas en la memoria NVS de la pantalla:")
    print(f"  SSID : {ssid}")
    print(f"  PC IP: {host_ip}")
    print("Al desconectar el USB (o en cuanto se conecte a tu red), pasara a modo Wi-Fi.")


if __name__ == "__main__":
    main()
