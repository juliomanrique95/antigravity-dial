"""
Prototipo 2D v2 (escala real 1:1 mm) — Estilo "Squircle / Cushion" tipo Galaxy Watch Ultra
adaptado para impresión en RESINA UV (SLA/MSLA) y placa Waveshare ESP32-S3-Touch-LCD-1.46
con manilla Apple Watch Ocean Band (familia grande 44/45/46/49 mm).

Orientación mecánica: rotación 90° CCW  (x', y') = (-y, x)
  -> USB-C libre en 3:00 (recto hacia los nudillos en muñeca izquierda, sin chocar con la correa)
  -> Manilla Apple Watch integrada al ras en 12:00 / 6:00
  -> Botones PWR (~10:50) y BOOT (~1:10) al ras en los chaflanes superiores del squircle
  -> Rejilla acústica microperforada (resina UV) en 4:40 para el micrófono I2S + altavoz en 12:00
  -> Bisel interior circular con estriado radial fino (knurling 72 muescas)

NO modifica ningún archivo del firmware ESP-IDF.
"""

from __future__ import annotations

import math
import os
from typing import Tuple, List

import ezdxf
from ezdxf import units
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Rectangle, FancyBboxPatch, Polygon, PathPatch
from matplotlib.path import Path as MplPath
import numpy as np


# ==============================================================================
# 1. PARÁMETROS GEOMÉTRICOS (mm) — STEP OFICIAL + ESTILO SQUIRCLE UV
# ==============================================================================

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\2d_prototype"

# Placa Waveshare ESP32-S3-Touch-LCD-1.46 (variante estándar con vidrio)
GLASS_OD = 44.77
GLASS_R = GLASS_OD / 2.0
GLASS_THICK = 1.60
AA_DIAM = 36.96
AA_R = AA_DIAM / 2.0

# Contornos nativos STEP (USB-C a las 6:00, Z=0 cara frontal vidrio)
NATIVE_COMPONENTS = {
    "LCD_ASSY":    (-17.99,  19.68, -21.85,  19.68,  -6.20, -3.40),
    "PCB":         (-19.59,  19.59, -21.71,  19.64,  -7.40, -6.20),
    "USB_C":       ( -4.47,   4.47, -23.00, -15.40, -10.64, -6.58),
    "HEADER_2x10": (-17.02, -11.52,  -6.10,   6.33, -12.95, -7.40),
    "SPEAKER":     (  3.85,  18.50,  -5.00,   5.00, -10.10, -6.90),
    "BAT_MX125":   (  3.67,  11.32,  12.00,  17.20, -10.80, -7.40),
    "RTC_SH10":    (-11.21,  -6.86, -14.08,  -8.88, -10.45, -7.35),
    "PWR_BTN":     ( 11.97,  16.67,   7.43,  12.40,  -9.20, -7.00),
    "BOOT_BTN":    ( 12.37,  17.08, -12.68,  -7.72,  -9.20, -7.00),
    "MIC":         (-16.56, -11.84, -14.54,  -9.55,  -8.60, -7.40),
    "VOL_TRIM":    (  6.16,   9.44, -13.31,  -9.88,  -9.30, -7.65),
    "ANT_CER":     (-12.17,  -5.04,  13.13,  18.15,  -8.40, -7.40),
}
NATIVE_STANDOFFS = [
    ("M2_TOP",   0.00,  17.75),
    ("M2_BR",   12.00, -14.95),
    ("M2_BL",  -11.54, -15.45),
]
STANDOFF_OD = 3.50
STANDOFF_Z_END = -10.90

def rot90_ccw_pt(x: float, y: float) -> Tuple[float, float]:
    return (-y, x)

def rot90_ccw_box(b):
    x0, x1, y0, y1, z0, z1 = b
    return (-y1, -y0, x0, x1, z0, z1)

ROT_COMP = {k: rot90_ccw_box(v) for k, v in NATIVE_COMPONENTS.items()}
ROT_STANDOFFS = [(n, *rot90_ccw_pt(x, y)) for n, x, y in NATIVE_STANDOFFS]

# --- Geometría Squircle / Cushion (estilo Galaxy Watch Ultra) ---
SQ_W = 50.60            # Ancho total X (lados planos en ±25.30 mm)
SQ_H = 51.60            # Alto total Y (hombros en ±25.80 mm)
SQ_N = 3.15             # Exponente superelipse (cushion orgánico entre círculo y cuadrado)
SQ_WALL = 2.00          # Pared mínima estructural en resina UV
SQ_IN_W = SQ_W - 2 * SQ_WALL   # 46.60 mm cavidad interna
SQ_IN_H = SQ_H - 2 * SQ_WALL   # 47.60 mm cavidad interna

# Bisel circular estriado interior (knurling UV)
BEZEL_OUT_R = 23.00     # Diámetro exterior del anillo biselado 46.0 mm
KNURL_R_OUT = 21.85
KNURL_R_IN = 20.65
KNURL_COUNT = 72        # 72 muescas radiales finas (cada 5°) — nítidas en SLA/MSLA
BEZEL_OPEN_R = AA_R + 0.55  # 19.03 mm (abre Ø 38.06 mm dejando AA Ø 36.96 con margen)
UV_GLASS_CLEAR = 0.12   # Holgura UV por lado (mucho más precisa que FDM 0.215!)

# Manilla Apple Watch grande (44/45/46/49 mm) integrada en los hombros 12:00 y 6:00
LUG_WIDTH = 32.50       # Canal Apple Watch familia grande
LUG_SHROUD_W = 34.40    # Guardas laterales al ras que funden la correa al squircle
LUG_Y_IN = 24.60        # Comienzo del bolsillo del riel
LUG_Y_OUT = 29.60       # Borde externo -> lug-to-lug = 59.2 mm
LUG_TO_LUG = LUG_Y_OUT * 2.0
LATCH_NOTCH_W = 2.40

# USB-C (3:00, plano derecho X = +25.30 mm, hacia nudillos)
USB_SLOT_W = 12.60      # Ancho recorte biselado para cabezal USB-C trenzado
USB_SLOT_H = 6.80
USB_RECESS_DEPTH = 1.10 # Chaflán exterior entrada cable

# Rejilla acústica microperforada (resina UV) para MIC I2S (~4:40)
MIC_GRID_ANGLE_DEG = -48.0   # Alineado directo con el MEMS MIC (4:40 ≈ -49.7°)
MIC_HOLE_D = 0.85            # 0.85 mm -> fácil de lavar/drenar en resina UV sin taparse

# Baterías LiPo 3.7 V comparadas (todas con PCM/BMS y MX1.25 2P)
LIPO_402030 = (-15.0, 15.0, -10.0, 10.0)   # 30 × 20 × 4.0 mm (~250 mAh)
LIPO_403030 = (-15.0, 15.0, -15.0, 15.0)   # 30 × 30 × 4.0 mm (~400 mAh)
LIPO_503035 = (-15.0, 15.0, -17.5, 17.5)   # 30 × 35 × 5.0 mm (~600 mAh) — AHORA CABE EN EL SQUIRCLE!

# Stack-up Z (mm, Z=0 vidrio frontal)
BEZEL_LIP = 0.85        # Labio/bisel estriado protector sobre el vidrio
BACK_COVER_T = 1.60     # Tapa trasera en resina tough + sellado transparente skin-safe
LIPO_40_T = 4.00
LIPO_50_T = 5.00
HEADER_Z_END = -12.95

TOTAL_Z_A = BEZEL_LIP + 11.10 + LIPO_40_T + BACK_COVER_T      # 17.55 mm (402030 sin pisar pines)
TOTAL_Z_B = BEZEL_LIP + 13.20 + LIPO_40_T + BACK_COVER_T      # 19.65 mm (403030 sobre pines intactos)
TOTAL_Z_C = BEZEL_LIP + 13.20 + LIPO_50_T + BACK_COVER_T      # 20.65 mm (503035 600 mAh sobre pines)
TOTAL_Z_SLIM = BEZEL_LIP + 11.10 + 3.00 + BACK_COVER_T        # 16.55 mm (303030 3 mm sin pines)

# Perfil transversal riel Apple Watch para RESINA UV (tolerancias más cerradas)
UV_SLOT_CLEAR = 0.10    # +0.10 mm (resina UV Tough/ABS-like curada)
UV_INTERNAL_H = 3.15    # Altura interior bulbo (vs 3.30 en FDM)
UV_MOUTH_H = 1.98       # Boca exterior del cuello (vs 2.10 en FDM)


# ==============================================================================
# 2. UTILIDADES DE GEOMETRÍA SQUIRCLE Y DIBUJO
# ==============================================================================

def squircle_pts(w: float, h: float, n: float = SQ_N, num: int = 240, mirror_x: bool = False) -> np.ndarray:
    """Superelipse tipo cushion/squircle (Galaxy Watch Ultra)."""
    a, b = w / 2.0, h / 2.0
    t = np.linspace(0, 2 * np.pi, num, endpoint=True)
    ct, st = np.cos(t), np.sin(t)
    x = np.sign(ct) * (np.abs(ct) ** (2.0 / n)) * a
    y = np.sign(st) * (np.abs(st) ** (2.0 / n)) * b
    if mirror_x:
        x = -x
    return np.column_stack([x, y])

def squircle_radius_at(w: float, h: float, angle_rad: float, n: float = SQ_N) -> float:
    """Encuentra el punto radial en el borde del squircle para un ángulo dado."""
    a, b = w / 2.0, h / 2.0
    c, s = abs(math.cos(angle_rad)), abs(math.sin(angle_rad))
    denom = ((c / a) ** n + (s / b) ** n) ** (1.0 / n)
    return 1.0 / denom

def box_center(b):
    return ((b[0] + b[1]) / 2.0, (b[2] + b[3]) / 2.0)

def check_squircle_fit(rect, w_in=SQ_IN_W, h_in=SQ_IN_H, n=SQ_N):
    """Devuelve el mínimo margen radial (mm) de las 4 esquinas de rect dentro de la cavidad squircle."""
    x0, x1, y0, y1 = rect
    a, b = w_in / 2.0, h_in / 2.0
    min_margin = 999.0
    for cx in (x0, x1):
        for cy in (y0, y1):
            ang = math.atan2(cy, cx)
            r_pt = math.hypot(cx, cy)
            r_wall = squircle_radius_at(w_in, h_in, ang, n)
            min_margin = min(min_margin, r_wall - r_pt)
    return min_margin

def print_report():
    print("=== REPORTE SQUIRCLE UV v2 (ROTACIÓN 90° CCW, USB-C 3:00) ===")
    print(f"  Exterior squircle: {SQ_W:.1f} × {SQ_H:.1f} mm (n={SQ_N}) | Cavidad int.: {SQ_IN_W:.1f} × {SQ_IN_H:.1f} mm")
    for name, rect in [("LiPo 402030", LIPO_402030), ("LiPo 403030", LIPO_403030), ("LiPo 503035", LIPO_503035)]:
        m = check_squircle_fit(rect)
        print(f"  Margen esquina {name:11s} dentro de cavidad squircle: {m:+.2f} mm")
    for bname, ang_d in (("PWR_BTN", 137.0), ("BOOT_BTN", 43.0)):
        cx, cy = box_center(ROT_COMP[bname])
        ang = math.radians(ang_d)
        r_out = squircle_radius_at(SQ_W, SQ_H, ang)
        px, py = r_out * math.cos(ang), r_out * math.sin(ang)
        print(f"  {bname:9s} cap al ras ({ang_d:.0f}°): ({px:6.2f}, {py:6.2f}) | holgura Y a riel (24.6): {LUG_Y_IN - py:.2f} mm | largo empujador UV: {math.hypot(px - cx, py - cy):.2f} mm")
    # Margen de esquina de las tapas LiPo respecto al riel Y
    print(f"  Total lug-to-lug: {LUG_TO_LUG:.1f} mm | Ancho riel Apple Watch: {LUG_WIDTH:.1f} mm | Guarda shroud: {LUG_SHROUD_W:.1f} mm")
    print(f"  Espesor total Z: Slim(303030 sin pines)={TOTAL_Z_SLIM:.2f} | A(402030 sin pisar pines)={TOTAL_Z_A:.2f} | B(403030 sobre pines)={TOTAL_Z_B:.2f} | C(503035 sobre pines)={TOTAL_Z_C:.2f} mm")


def draw_dim_h(ax, x1, x2, y, text, ext_y=None, color="#1e293b", fs=7.2, text_offset=0.85, lw=0.8):
    if ext_y is not None:
        for xp in (x1, x2):
            sg = 1 if y > ext_y else -1
            ax.plot([xp, xp], [ext_y, y + sg * 0.7], color="#64748b", lw=0.55)
    ax.annotate("", xy=(x2, y), xytext=(x1, y),
                arrowprops=dict(arrowstyle="<->", color=color, lw=lw, shrinkA=0, shrinkB=0, mutation_scale=8))
    ax.text((x1 + x2) / 2.0, y + text_offset, text, color=color, fontsize=fs,
            ha="center", va="bottom" if text_offset >= 0 else "top", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.12", fc="#f8fafc", ec="none", alpha=0.9))

def draw_dim_v(ax, y1, y2, x, text, ext_x=None, color="#1e293b", fs=7.2, text_offset=0.85, lw=0.8, rot=90):
    if ext_x is not None:
        for yp in (y1, y2):
            sg = 1 if x > ext_x else -1
            ax.plot([ext_x, x + sg * 0.7], [yp, yp], color="#64748b", lw=0.55)
    ax.annotate("", xy=(x, y2), xytext=(x, y1),
                arrowprops=dict(arrowstyle="<->", color=color, lw=lw, shrinkA=0, shrinkB=0, mutation_scale=8))
    ax.text(x + text_offset, (y1 + y2) / 2.0, text, color=color, fontsize=fs,
            ha="left" if text_offset >= 0 else "right", va="center", rotation=rot, fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.12", fc="#f8fafc", ec="none", alpha=0.9))

def draw_callout(ax, xy, xytext, text, color="#0f172a", ec="#334155", fs=6.7, ha="left", va="center"):
    ax.annotate(
        text, xy=xy, xytext=xytext,
        fontsize=fs, color=color, fontweight="bold", ha=ha, va=va,
        bbox=dict(boxstyle="round,pad=0.22", fc="#ffffff", ec=ec, lw=0.72, alpha=0.95),
        arrowprops=dict(arrowstyle="->", color=ec, lw=0.78, shrinkA=2, shrinkB=1)
    )

def setup_ax(ax, title, subtitle=""):
    ax.set_facecolor("#f8fafc")
    ax.set_aspect("equal")
    ax.grid(True, which="major", color="#cbd5e1", lw=0.45, alpha=0.6)
    ax.minorticks_on()
    ax.grid(True, which="minor", color="#e2e8f0", lw=0.25, ls=":", alpha=0.55)
    for sp in ax.spines.values():
        sp.set_edgecolor("#475569")
        sp.set_linewidth(1.0)
    ax.set_title(f"{title}\n{subtitle}" if subtitle else title, fontsize=10.2, fontweight="bold", color="#0f172a", pad=7)
    ax.tick_params(labelsize=6.8, colors="#475569")


def draw_ocean_band_stubs(ax, zorder=1.0):
    """Dibuja tramos simbólicos de la correa naranja tipo Apple Watch Ocean Band en 12:00 / 6:00."""
    for sy in (1.0, -1.0):
        y_start = sy * (LUG_Y_OUT - 1.2)
        h_seg = 9.0
        y0 = y_start if sy > 0 else y_start - h_seg
        # Cuerpo principal corrugado naranja
        ax.add_patch(FancyBboxPatch((-13.2, y0), 26.4, h_seg,
                                    boxstyle="round,pad=0,rounding_size=1.2",
                                    fc="#f97316", ec="#c2410c", lw=1.0, alpha=0.88, zorder=zorder))
        # Canales transversales tipo Ocean Band
        for k in range(3):
            ry = y0 + (2.0 + k * 2.5) if sy > 0 else y0 + (1.5 + k * 2.5)
            ax.plot([-12.0, 12.0], [ry, ry], color="#ea580c", lw=1.3, alpha=0.75, zorder=zorder + 0.1)
            ax.plot([-11.6, 11.6], [ry + 0.55, ry + 0.55], color="#fdba74", lw=0.6, alpha=0.7, zorder=zorder + 0.1)


def draw_squircle_lugs(ax, fc_shroud="#3f4652", ec="#0f172a", zorder=2.0):
    """Guardas integradas al ras (estilo Galaxy Watch Ultra) que alojan el riel Apple Watch."""
    for sy in (1.0, -1.0):
        y_in = LUG_Y_IN - 2.2 if sy > 0 else -LUG_Y_OUT
        h_tot = (LUG_Y_OUT - (LUG_Y_IN - 2.2))
        ax.add_patch(FancyBboxPatch(
            (-LUG_SHROUD_W / 2.0, y_in), LUG_SHROUD_W, h_tot,
            boxstyle="round,pad=0,rounding_size=2.2",
            fc=fc_shroud, ec=ec, lw=1.2, zorder=zorder
        ))
        # Canal deslizable punteado (32.5 mm)
        y_rail = sy * (LUG_Y_IN + (LUG_Y_OUT - LUG_Y_IN) * 0.52)
        ax.plot([-LUG_WIDTH / 2.0, LUG_WIDTH / 2.0], [y_rail, y_rail],
                color="#38bdf8", lw=0.9, ls="--", zorder=zorder + 0.3)
        # Muesca central pestillo
        ax.add_patch(Rectangle((-LATCH_NOTCH_W / 2.0, y_rail - 0.55), LATCH_NOTCH_W, 1.1,
                               fc="#38bdf8", ec="none", alpha=0.9, zorder=zorder + 0.4))


def draw_acoustic_dot_grid(ax, center_angle_deg: float, r_mid: float, rows: int = 2, cols: int = 7, color="#0f172a", zorder=5.0):
    """Dibuja matriz curva de micro-orificios acústicos (estilo referencia, ideal para resina UV)."""
    d_ang = math.degrees(1.55 / r_mid)  # paso angular ~1.55 mm entre centros
    d_rad = 1.28
    for r_i in range(rows):
        rr = r_mid + (r_i - (rows - 1) / 2.0) * d_rad
        for c_i in range(cols):
            ang = math.radians(center_angle_deg + (c_i - (cols - 1) / 2.0) * d_ang)
            ax.add_patch(Circle((rr * math.cos(ang), rr * math.sin(ang)),
                                MIC_HOLE_D / 2.0, fc=color, ec="#64748b", lw=0.25, zorder=zorder))


# ==============================================================================
# 3. GENERACIÓN DEL PLANO 2D v2 (PNG / SVG)
# ==============================================================================

def generate_blueprint_v2():
    os.makedirs(OUT_DIR, exist_ok=True)
    print_report()

    fig = plt.figure(figsize=(18.4, 12.8), dpi=300, facecolor="#e9eff5")
    gs = fig.add_gridspec(2, 2, left=0.042, right=0.978, top=0.855, bottom=0.105, wspace=0.13, hspace=0.28)

    fig.text(
        0.5, 0.964,
        "PROTOTIPO 2D v2 — ESTILO SQUIRCLE / CUSHION PARA IMPRESORA UV (SLA/MSLA) + MANILLA APPLE WATCH",
        ha="center", va="center", fontsize=13.5, fontweight="bold", color="#0f172a"
    )
    fig.text(
        0.5, 0.934,
        "Waveshare ESP32-S3-Touch-LCD-1.46  •  Bisel estriado 72 muescas  •  USB-C libre en 3:00 (hacia nudillos)  •  Microperforación acústica UV  •  Unidades: mm",
        ha="center", va="center", fontsize=9.0, color="#334155"
    )

    # ------------------------------------------------------------------
    # PANEL 1: VISTA FRONTAL ESTILO GALAXY WATCH ULTRA (Escala 1:1)
    # ------------------------------------------------------------------
    ax1 = fig.add_subplot(gs[0, 0])
    setup_ax(ax1, "1. VISTA FRONTAL ESTILO SQUIRCLE (ESC. 1:1)", "Acabado titanio oscuro mate + correa Ocean Band naranja 44/45/49 mm + USB-C 3:00")

    ax1.axhline(0, color="#64748b", lw=0.55, ls="-.", zorder=0.5)
    ax1.axvline(0, color="#64748b", lw=0.55, ls="-.", zorder=0.5)

    # Correa naranja Ocean Band (12:00 / 6:00)
    draw_ocean_band_stubs(ax1, zorder=1.0)
    # Guardas/shrouds del riel Apple Watch
    draw_squircle_lugs(ax1, fc_shroud="#374151", ec="#0f172a", zorder=1.8)

    # Cuerpo principal squircle (doble contorno para simular el chaflán titanio!)
    sq_out = squircle_pts(SQ_W, SQ_H, SQ_N)
    sq_chf = squircle_pts(SQ_W - 2.2, SQ_H - 2.2, SQ_N)
    ax1.add_patch(Polygon(sq_out, closed=True, fc="#4b5563", ec="#0f172a", lw=1.6, zorder=2.2))
    ax1.add_patch(Polygon(sq_chf, closed=True, fc="#374151", ec="#6b7280", lw=0.9, zorder=2.4))

    # Bisel circular exterior + estriado radial (72 muescas UV!)
    ax1.add_patch(Circle((0, 0), BEZEL_OUT_R, fc="#2d333b", ec="#111827", lw=1.0, zorder=2.6))
    for k in range(KNURL_COUNT):
        ang = math.radians(k * (360.0 / KNURL_COUNT))
        ax1.plot([KNURL_R_IN * math.cos(ang), KNURL_R_OUT * math.cos(ang)],
                 [KNURL_R_IN * math.sin(ang), KNURL_R_OUT * math.sin(ang)],
                 color="#9ca3af" if k % 2 == 0 else "#111827", lw=0.55, zorder=2.8)
    ax1.add_patch(Circle((0, 0), KNURL_R_IN, fc="#111827", ec="#4b5563", lw=0.8, zorder=3.0))

    # Área activa circular 1.46" + mock de la UI real (referencia "GRABAR / PARAR" del usuario!)
    ax1.add_patch(Circle((0, 0), AA_R, fc="#0b3b75", ec="#38bdf8", lw=0.95, zorder=3.3))
    ax1.add_patch(Circle((0, 0), AA_R - 2.0, fc="#0a2540", ec="#1d4ed8", lw=0.6, alpha=0.85, zorder=3.4))
    # Arco progreso superior
    t_arc = np.linspace(math.radians(52), math.radians(128), 60)
    ax1.plot((AA_R - 1.2) * np.cos(t_arc), (AA_R - 1.2) * np.sin(t_arc), color="#2dd4bf", lw=2.0, zorder=3.6)
    # Botón central GRABAR
    ax1.add_patch(Circle((0, 0.8), 5.6, fc="#38bdf8", ec="#e0f2fe", lw=0.8, alpha=0.92, zorder=3.7))
    ax1.text(0, 0.8, "GRABAR", color="#082f49", fontsize=5.2, fontweight="bold", ha="center", va="center", zorder=3.8)
    # Botón inferior PARAR
    ax1.add_patch(FancyBboxPatch((-5.8, -11.2), 11.6, 4.2, boxstyle="round,pad=0,rounding_size=2.0",
                                 fc="#ef4444", ec="#fecaca", lw=0.6, zorder=3.7))
    ax1.text(0, -9.1, "■ PARAR", color="#ffffff", fontsize=4.8, fontweight="bold", ha="center", va="center", zorder=3.8)
    # Botón lateral izquierdo deslizante + círculo derecho verde
    ax1.add_patch(FancyBboxPatch((-13.2, -5.0), 4.8, 10.6, boxstyle="round,pad=0,rounding_size=2.2",
                                 fc="#0c4a6e", ec="#7dd3fc", lw=0.5, zorder=3.6))
    ax1.add_patch(Circle((10.4, 3.0), 3.6, fc="#2dd4bf", ec="#ccfbf1", lw=0.5, zorder=3.6))
    ax1.text(0, 10.5, "ESP32-S3 • LISTO", color="#e0f2fe", fontsize=4.4, fontweight="bold", ha="center", va="center", zorder=3.7)

    # Rejilla acústica microperforada UV:
    # 1) REAL para MIC I2S en ~4:40 (-48°) -> canal directo al MSM261S4030H0R
    draw_acoustic_dot_grid(ax1, -48.0, 23.85, rows=2, cols=7, color="#090d16", zorder=4.2)
    # 2) Simétrica superior-izquierda ~132° (salida acústica / ventilación altavoz)
    draw_acoustic_dot_grid(ax1, 132.0, 23.85, rows=2, cols=7, color="#090d16", zorder=4.2)

    # Botones al ras en chaflanes diagonales (~10:25 PWR / ~1:35 BOOT, 6+ mm libres de la correa!)
    # Internamente se conectan mediante un empujador angular corto en resina UV Tough.
    btn_specs = [
        ("PWR_BTN",  137.0, "#16a34a", "Botón PWR\nal ras (~10:25)\n(empujador UV)"),
        ("BOOT_BTN",  43.0, "#0ea5e9", "Botón BOOT\nal ras (~1:35)\n(empujador UV)"),
    ]
    btn_pts = {}
    for bname, ang_deg, col, _lbl in btn_specs:
        ang = math.radians(ang_deg)
        r_out = squircle_radius_at(SQ_W, SQ_H, ang)
        px, py = (r_out + 0.35) * math.cos(ang), (r_out + 0.35) * math.sin(ang)
        btn_pts[bname] = (r_out * math.cos(ang), r_out * math.sin(ang))
        # Guía punteada interna del empujador desde el switch real hasta la tecla al ras
        sx, sy = box_center(ROT_COMP[bname])
        ax1.plot([sx, px], [sy, py], color=col, lw=0.75, ls=":", alpha=0.85, zorder=4.0)
        btn = FancyBboxPatch((-3.2, -0.85), 6.4, 1.7, boxstyle="round,pad=0,rounding_size=0.45",
                             fc="#1f2937", ec=col, lw=1.25, zorder=4.5)
        t = matplotlib.transforms.Affine2D().rotate_deg(ang_deg - 90).translate(px, py) + ax1.transData
        btn.set_transform(t)
        ax1.add_patch(btn)

    # USB-C libre en 3:00 (plano derecho X = +25.30 mm) + representación plug trenzado
    ax1.add_patch(Rectangle((SQ_W / 2.0 - 1.8, -USB_SLOT_H / 2.0), 2.2, USB_SLOT_H,
                            fc="#f8fafc", ec="#ea580c", lw=1.2, zorder=4.6))
    # Conector USB-C macho simbólico enchufado (para validar estética y clearance real!)
    ax1.add_patch(Rectangle((SQ_W / 2.0 + 0.2, -3.9), 2.0, 7.8, fc="#94a3b8", ec="#0f172a", lw=0.7, zorder=4.4))
    ax1.add_patch(FancyBboxPatch((SQ_W / 2.0 + 2.2, -5.6), 10.5, 11.2, boxstyle="round,pad=0,rounding_size=1.0",
                                 fc="#1e293b", ec="#0f172a", lw=0.9, alpha=0.88, zorder=4.4))
    ax1.text(SQ_W / 2.0 + 7.4, 0.0, "USB-C\nlibre", color="#fdba74", fontsize=5.6, fontweight="bold", ha="center", va="center", zorder=4.6)

    # Callouts limpios (sin solape con cota Lug-to-lug a la izquierda)
    draw_callout(ax1, btn_pts["PWR_BTN"],
                 (-47.5, 31.0), "Botón PWR\nal ras (~10:25)\n+ empujador UV", ec="#16a34a", color="#14532d")

    draw_callout(ax1, btn_pts["BOOT_BTN"],
                 (25.5, 31.5), "Botón BOOT\nal ras (~1:35)\n+ empujador UV", ec="#0284c7", color="#0c4a6e")

    draw_callout(ax1, (23.85 * math.cos(math.radians(-48)), 23.85 * math.sin(math.radians(-48))),
                 (23.5, -24.5), "Rejilla MIC UV\n14× Ø0.85 mm\n(directo a I2S)", ec="#dc2626", color="#7f1d1d")

    draw_callout(ax1, (23.85 * math.cos(math.radians(132)), 23.85 * math.sin(math.radians(132))),
                 (-47.5, 11.5), "Rejilla altavoz\n(estética simétrica\n+ salida audio)", ec="#7c3aed", color="#4c1d95")

    draw_callout(ax1, (-21.3, -1.0), (-47.5, -11.5),
                 f"Bisel estriado\n{KNURL_COUNT} muescas radiales\n(alta def. SLA)", ec="#334155", color="#0f172a")

    draw_callout(ax1, (25.4, 3.3), (27.5, 16.5),
                 f"Hueco USB-C\n{USB_SLOT_W:.1f} × {USB_SLOT_H:.1f} mm\nhacia nudillos", ec="#ea580c", color="#7c2d12")

    # Cotas principales
    draw_dim_h(ax1, -SQ_W / 2.0, SQ_W / 2.0, -44.2, f"Ancho squircle: {SQ_W:.1f} mm", ext_y=-12.0)
    draw_dim_v(ax1, -LUG_Y_OUT, LUG_Y_OUT, -50.8, f"Lug-to-lug: {LUG_TO_LUG:.1f} mm", ext_x=-LUG_SHROUD_W / 2.0, text_offset=-1.2)
    draw_dim_h(ax1, -LUG_WIDTH / 2.0, LUG_WIDTH / 2.0, 41.2, f"Riel Apple Watch: {LUG_WIDTH:.1f} mm", ext_y=LUG_Y_OUT, color="#1d4ed8", text_offset=0.8)

    ax1.set_xlim(-58.5, 48.0)
    ax1.set_ylim(-48.5, 47.0)
    ax1.set_xlabel("X' (mm) — muñeca izquierda (→ nudillos)", fontsize=7.2, color="#475569")
    ax1.set_ylabel("Y' (mm)", fontsize=7.2, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 2: CAVIDAD TRASERA SQUIRCLE & BATERÍAS (Escala 1:1)
    # ------------------------------------------------------------------
    ax2 = fig.add_subplot(gs[0, 1])
    setup_ax(ax2, "2. CAVIDAD TRASERA SQUIRCLE & BATERÍAS (ESC. 1:1)", "Las esquinas del squircle liberan espacio: ¡ahora hasta LiPo 503035 (600 mAh) cabe!")

    ax2.axhline(0, color="#64748b", lw=0.55, ls="-.", zorder=0.5)
    ax2.axvline(0, color="#64748b", lw=0.55, ls="-.", zorder=0.5)

    draw_squircle_lugs(ax2, fc_shroud="#475569", ec="#0f172a", zorder=1.5)
    ax2.add_patch(Polygon(squircle_pts(SQ_W, SQ_H, SQ_N, mirror_x=True), closed=True, fc="#cbd5e1", ec="#0f172a", lw=1.5, zorder=2.0))
    ax2.add_patch(Polygon(squircle_pts(SQ_IN_W, SQ_IN_H, SQ_N, mirror_x=True), closed=True, fc="#f1f5f9", ec="#334155", lw=0.9, ls="--", zorder=2.3))

    # PCB (espejado X)
    pb = ROT_COMP["PCB"]
    ax2.add_patch(Rectangle((-pb[1], pb[2]), pb[1] - pb[0], pb[3] - pb[2],
                            fc="#0b4f6c", ec="#082f49", lw=1.0, alpha=0.80, zorder=2.8))

    comp_styles = [
        ("USB_C",       "#cbd5e1", "#0f172a", "USB-C\n(3:00)",    5.2, "#0f172a"),
        ("HEADER_2x10", "#334155", "#ef4444", "Header 2×10\n-12.95", 5.0, "#fef2f2"),
        ("SPEAKER",     "#a8a29e", "#44403c", "Altavoz\n12×10",   5.2, "#1c1917"),
        ("BAT_MX125",   "#fef3c7", "#b45309", "BAT\nMX1.25",      4.6, "#78350f"),
        ("RTC_SH10",    "#fef9c3", "#a16207", "RTC",              4.6, "#713f12"),
        ("PWR_BTN",     "#86efac", "#166534", "PWR",              4.5, "#14532d"),
        ("BOOT_BTN",    "#7dd3fc", "#075985", "BOOT",             4.5, "#0c4a6e"),
        ("MIC",         "#fca5a5", "#991b1b", "MIC",              4.5, "#7f1d1d"),
        ("VOL_TRIM",    "#fde68a", "#92400e", "VOL",              4.3, "#78350f"),
        ("ANT_CER",     "#fecaca", "#b91c1c", "ANT",              4.5, "#7f1d1d"),
    ]
    for k, fc, ec, lbl, fs, tc in comp_styles:
        b = ROT_COMP[k]
        x0, x1, y0, y1 = -b[1], -b[0], b[2], b[3]
        ax2.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=fc, ec=ec, lw=0.8, zorder=3.3, alpha=0.92))
        ax2.text((x0 + x1) / 2.0, (y0 + y1) / 2.0, lbl, color=tc, fontsize=fs, fontweight="bold", ha="center", va="center", zorder=3.5)

    for n, x, y in ROT_STANDOFFS:
        ax2.add_patch(Circle((-x, y), STANDOFF_OD / 2.0, fc="#f59e0b", ec="#78350f", lw=0.85, zorder=3.7))
        ax2.add_patch(Circle((-x, y), 1.0, fc="#1e293b", ec="none", zorder=3.8))

    # Superposición baterías LiPo seguras (espejadas X)
    # 503035 (30 x 35 x 5.0 mm, ~600 mAh) — morado
    ax2.add_patch(Rectangle((-LIPO_503035[1], LIPO_503035[2]), 30.0, 35.0,
                            fc="#a855f7", ec="#7e22ce", lw=1.6, ls="--", alpha=0.13, zorder=4.2))
    ax2.add_patch(Rectangle((-LIPO_503035[1], LIPO_503035[2]), 30.0, 35.0,
                            fc="none", ec="#7e22ce", lw=1.45, ls="--", zorder=4.3))
    # 403030 (30 x 30 x 4.0 mm, ~400 mAh) — azul
    ax2.add_patch(Rectangle((-LIPO_403030[1], LIPO_403030[2]), 30.0, 30.0,
                            fc="#3b82f6", ec="#1d4ed8", lw=1.5, ls="-", alpha=0.14, zorder=4.4))
    ax2.add_patch(Rectangle((-LIPO_403030[1], LIPO_403030[2]), 30.0, 30.0,
                            fc="none", ec="#1d4ed8", lw=1.4, ls="-", zorder=4.5))
    # 402030 (30 x 20 x 4.0 mm, ~250 mAh) — verde
    ax2.add_patch(Rectangle((-LIPO_402030[1], LIPO_402030[2]), 30.0, 20.0,
                            fc="#22c55e", ec="#15803d", lw=1.6, alpha=0.16, zorder=4.6))
    ax2.add_patch(Rectangle((-LIPO_402030[1], LIPO_402030[2]), 30.0, 20.0,
                            fc="none", ec="#15803d", lw=1.5, zorder=4.7))

    # Callouts limpios
    m50 = check_squircle_fit(LIPO_503035)
    draw_callout(ax2, (-14.5, 17.0), (-45.0, 24.5),
                 f"LiPo 503035 (morado)\n30 × 35 × 5 mm (~600 mAh)\nMargen cavidad: {m50:+.1f} mm", ec="#7e22ce", color="#581c87")
    draw_callout(ax2, (-14.8, 9.8), (-45.0, 9.5),
                 "LiPo 402030 (verde)\n30 × 20 × 4 mm (~250 mAh)\nNo pisa pines 2×10", ec="#15803d", color="#14532d")
    draw_callout(ax2, (14.8, -14.8), (22.5, -24.0),
                 "LiPo 403030 (azul)\n30 × 30 × 4 mm (~400 mAh)\nEquilibrio ideal", ec="#1d4ed8", color="#1e3a8a")
    draw_callout(ax2, (17.75, 0.0), (24.0, 12.0),
                 "3× M2 (H3.5)\nZ = -10.90 mm\n(tornillos inox)", ec="#b45309", color="#78350f")
    draw_callout(ax2, (14.8, 7.8), (23.0, 24.5),
                 "Conector BAT\nMX1.25 2P", ec="#b45309", color="#78350f")
    draw_callout(ax2, (-2.5, -16.8), (-45.0, -23.0),
                 "Header 2×10\n(Z = -12.95 mm)\nSi se recorta: -2.1 mm", ec="#dc2626", color="#7f1d1d")

    draw_dim_h(ax2, -15.0, 15.0, -35.8, "Ancho LiPo: 30.0 mm", ext_y=-17.5, color="#1d4ed8", text_offset=-1.0)
    draw_dim_h(ax2, -SQ_IN_W / 2.0, SQ_IN_W / 2.0, -42.2, f"Cavidad int. squircle: {SQ_IN_W:.1f} × {SQ_IN_H:.1f} mm", ext_y=-12.0, text_offset=-1.0)

    ax2.set_xlim(-47.5, 47.0)
    ax2.set_ylim(-47.0, 38.5)
    ax2.set_xlabel("-X' trasera (mm)", fontsize=7.2, color="#475569")
    ax2.set_ylabel("Y' (mm)", fontsize=7.2, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 3: CORTE LATERAL / STACK-UP EN Z (Eje 9:00 – 3:00, Esc. 1:1)
    # ------------------------------------------------------------------
    ax3 = fig.add_subplot(gs[1, 0])
    setup_ax(ax3, "3. CORTE LATERAL / STACK-UP EN Z (EJE 9:00 – 3:00)", "Comparación de espesor según batería LiPo y presencia del header 2×10")

    ax3.axhline(0, color="#0284c7", lw=0.7, ls="--", zorder=1)
    ax3.text(-38.0, 0.35, "Z = 0.0 (vidrio)", color="#0369a1", fontsize=5.8, va="bottom")

    z_top = BEZEL_LIP              # +0.85
    z_a_lipo_bot = -11.10 - 4.00   # -15.10
    z_a_cov_bot = z_a_lipo_bot - BACK_COVER_T  # -16.70
    z_b_cov_bot = -13.20 - 4.00 - BACK_COVER_T # -18.80
    z_c_cov_bot = -13.20 - 5.00 - BACK_COVER_T # -19.80

    # Cuerpo squircle + bisel estriado
    ax3.add_patch(Rectangle((-SQ_W / 2.0, z_a_cov_bot), SQ_WALL, z_top - z_a_cov_bot,
                            fc="#4b5563", ec="#0f172a", lw=1.2, zorder=2))
    # Bisel izquierdo y derecho
    ax3.add_patch(Rectangle((-SQ_W / 2.0, 0.0), SQ_W / 2.0 - BEZEL_OPEN_R, z_top,
                            fc="#374151", ec="#0f172a", lw=1.0, zorder=2.5))
    ax3.add_patch(Rectangle((BEZEL_OPEN_R, 0.0), SQ_W / 2.0 - BEZEL_OPEN_R, z_top,
                            fc="#374151", ec="#0f172a", lw=1.0, zorder=2.5))
    # Pared derecha (3:00) con recorte USB-C (-11.3 .. -5.3)
    ax3.add_patch(Rectangle((SQ_W / 2.0 - SQ_WALL, -5.3), SQ_WALL, 5.3, fc="#4b5563", ec="#0f172a", lw=1.2, zorder=2))
    ax3.add_patch(Rectangle((SQ_W / 2.0 - SQ_WALL, z_a_cov_bot), SQ_WALL, -11.3 - z_a_cov_bot, fc="#4b5563", ec="#0f172a", lw=1.2, zorder=2))
    ax3.add_patch(Rectangle((SQ_W / 2.0 - SQ_WALL - 0.1, -11.3), SQ_WALL + 0.2, 6.0, fc="#fff7ed", ec="#ea580c", lw=1.0, ls="--", zorder=2.2))

    # Vidrio + LCD + PCB
    ax3.add_patch(Rectangle((-GLASS_R, -GLASS_THICK), GLASS_OD, GLASS_THICK, fc="#1e293b", ec="#0f172a", lw=0.9, zorder=3))
    ax3.add_patch(Rectangle((-19.68, -6.20), 41.53, 4.60, fc="#475569", ec="#0f172a", lw=0.8, zorder=2.8))
    ax3.text(-0.5, -3.9, "LCD + Chasis", color="#f8fafc", fontsize=6.0, ha="center", va="center", fontweight="bold", zorder=3.5)
    ax3.add_patch(Rectangle((-19.64, -7.40), 41.35, 1.20, fc="#0b4f6c", ec="#082f49", lw=0.9, zorder=3.2))
    ax3.text(-0.5, -6.8, "PCB 1.20 mm", color="#e0f2fe", fontsize=5.5, ha="center", va="center", fontweight="bold", zorder=3.6)

    # USB-C, BAT, separador M2, Header 2x10
    ax3.add_patch(Rectangle((15.40, -10.64), 7.60, 4.06, fc="#94a3b8", ec="#0f172a", lw=0.9, zorder=3.5))
    ax3.text(19.2, -8.61, "USB-C", color="#0f172a", fontsize=5.2, ha="center", va="center", fontweight="bold", zorder=3.7)
    ax3.add_patch(Rectangle((-17.20, -10.80), 5.20, 3.40, fc="#fef3c7", ec="#b45309", lw=0.8, zorder=3.3))
    ax3.text(-14.6, -9.1, "BAT", color="#78350f", fontsize=5.1, ha="center", va="center", fontweight="bold", zorder=3.5)
    ax3.add_patch(Rectangle((-19.50, -10.90), 3.50, 3.50, fc="#f59e0b", ec="#78350f", lw=0.85, zorder=3.4))
    ax3.add_patch(Rectangle((-5.0, -10.10), 10.0, 2.70, fc="#d6d3d1", ec="#57514e", lw=0.75, ls="--", zorder=3.1))
    ax3.text(0.0, -8.75, "Altavoz / comp.", color="#292524", fontsize=5.0, ha="center", va="center", zorder=3.5)

    # Header 2x10 proyectado
    ax3.add_patch(Rectangle((-6.33, -12.95), 12.43, 5.55, fc="#fecaca", ec="#dc2626", lw=0.95, ls="--", alpha=0.55, zorder=3.0))
    ax3.text(0.0, -11.90, "Proy. pines 2×10 (-12.95)", color="#7f1d1d", fontsize=4.8, ha="center", va="center", fontweight="bold", zorder=3.6)

    # LiPo 402030 (Config. A)
    ax3.add_patch(Rectangle((-15.0, z_a_lipo_bot), 30.0, 4.00, fc="#22c55e", ec="#15803d", lw=1.2, alpha=0.38, zorder=3.4))
    ax3.text(0.0, -13.95, "LiPo 402030 (4.0 mm, Config. A — no pisa pines)", color="#14532d", fontsize=4.9, ha="center", va="center", fontweight="bold", zorder=3.8)
    # Tapa trasera A
    ax3.add_patch(Rectangle((-SQ_W / 2.0, z_a_cov_bot), SQ_W, BACK_COVER_T, fc="#64748b", ec="#0f172a", lw=1.1, zorder=2.6))
    ax3.text(0.0, z_a_cov_bot + BACK_COVER_T / 2.0, "Tapa UV Tough 1.6 mm + barniz skin-safe", color="#f8fafc", fontsize=5.2, ha="center", va="center", fontweight="bold", zorder=3.8)

    # Extensiones Config B (403030) y Config C (503035 600 mAh)
    ax3.add_patch(Rectangle((-SQ_W / 2.0, z_b_cov_bot), SQ_W, z_a_cov_bot - z_b_cov_bot,
                            fc="#dbeafe", ec="#1d4ed8", lw=1.1, ls="--", alpha=0.5, zorder=1.8))
    ax3.text(0.0, (z_b_cov_bot + z_a_cov_bot) / 2.0, "Config. B (+2.1 mm): LiPo 403030 (400 mAh) bajo pines intactos", color="#1e3a8a", fontsize=4.9, ha="center", va="center", fontweight="bold", zorder=3.8)
    ax3.add_patch(Rectangle((-SQ_W / 2.0, z_c_cov_bot), SQ_W, z_b_cov_bot - z_c_cov_bot,
                            fc="#f3e8ff", ec="#7e22ce", lw=1.0, ls=":", alpha=0.55, zorder=1.6))

    # Cotas Z
    draw_dim_v(ax3, z_a_cov_bot, z_top, 29.0, f"A: {TOTAL_Z_A:.1f} mm\n(250 mAh)", ext_x=SQ_W / 2.0, color="#15803d", fs=6.3, text_offset=0.8, rot=0)
    draw_dim_v(ax3, z_b_cov_bot, z_top, -29.5, f"B: {TOTAL_Z_B:.1f} mm\n(400 mAh)", ext_x=-SQ_W / 2.0, color="#1d4ed8", fs=6.3, text_offset=-0.8, rot=0)
    draw_dim_v(ax3, z_c_cov_bot, z_top, -36.5, f"C: {TOTAL_Z_C:.1f}\n(600)", ext_x=-SQ_W / 2.0, color="#7e22ce", fs=5.8, text_offset=-0.6, rot=0)
    draw_dim_h(ax3, -SQ_W / 2.0, SQ_W / 2.0, 3.8, f"Ancho exterior squircle: {SQ_W:.1f} mm", ext_y=z_top, text_offset=0.55)

    ax3.text(0.0, -22.9, "Con LiPo 3 mm (303030) sin pines 2×10: 16.6 mm  •  Con LiPo 4 mm (403030) sin pines: 17.6 mm  •  Tornillos M2 inox al separador original",
             ha="center", va="center", fontsize=6.1, color="#334155",
             bbox=dict(boxstyle="round,pad=0.22", fc="#ffffff", ec="#94a3b8", lw=0.7))

    ax3.set_xlim(-44.0, 42.5)
    ax3.set_ylim(-25.5, 7.8)
    ax3.set_xlabel("X' (mm) — corte 9:00 ↔ 3:00 (USB-C)", fontsize=7.2, color="#475569")
    ax3.set_ylabel("Z (mm)", fontsize=7.2, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 4: DETALLE RIEL APPLE WATCH + PARÁMETROS RESINA UV (SLA/MSLA)
    # ------------------------------------------------------------------
    ax4 = fig.add_subplot(gs[1, 1])
    setup_ax(ax4, "4. RIEL APPLE WATCH 44/45/49 mm — TOLERANCIAS RESINA UV", "Ajuste de precisión SLA/MSLA (+0.10 mm) • Mucho más fino y suave que FDM")

    # Perfil en C para resina UV (más preciso: boca 1.98 mm, cavidad 3.15 mm)
    lug_uv = [
        (0.00, -4.60),
        (5.00, -4.60),
        (5.00, -2.50),
        (3.80, -2.50),
        (3.80, -3.08),
        (1.65, -3.08),
        (1.65,  0.07),
        (3.80,  0.07),
        (3.80, -0.52),
        (5.00, -0.52),
        (5.00,  1.60),
        (0.00,  1.60),
    ]
    ax4.add_patch(Polygon(lug_uv, closed=True, fc="#64748b", ec="#0f172a", lw=1.5, hatch="///", alpha=0.82, zorder=2))

    # Conector metálico de la correa Apple Watch
    band = [
        (1.80, -2.93),
        (3.65, -2.93),
        (3.65, -2.35),
        (6.70, -2.35),
        (6.70, -0.67),
        (3.65, -0.67),
        (3.65, -0.08),
        (1.80, -0.08),
    ]
    ax4.add_patch(Polygon(band, closed=True, fc="#94a3b8", ec="#0f172a", lw=1.0, alpha=0.85, zorder=3))
    ax4.add_patch(FancyBboxPatch((6.70, -2.55), 3.0, 2.08, boxstyle="round,pad=0,rounding_size=0.45",
                                 fc="#f97316", ec="#c2410c", lw=1.0, alpha=0.88, zorder=2.8))
    ax4.text(8.20, -1.51, "Ocean\nBand", color="#ffffff", fontsize=6.2, fontweight="bold", ha="center", va="center", zorder=3.5)
    ax4.text(2.72, -1.51, "Lug\nmetal", color="#0f172a", fontsize=5.2, fontweight="bold", ha="center", va="center", zorder=3.5)

    # Muesca central pestillo
    ax4.add_patch(Rectangle((2.15, -3.48), 1.15, 0.40, fc="#dc2626", ec="#7f1d1d", lw=0.8, zorder=3.4))

    draw_dim_h(ax4, 0.0, 5.00, 2.40, "5.00 mm", ext_y=1.60, color="#0f172a", fs=7.0, text_offset=0.20)
    draw_dim_h(ax4, 1.65, 3.80, -5.50, "2.15", ext_y=-3.08, color="#1d4ed8", fs=6.6, text_offset=-0.20)
    draw_dim_v(ax4, -4.60, 1.60, -0.95, "6.20\nmm", ext_x=0.0, color="#0f172a", fs=6.8, text_offset=-0.22, rot=0)
    draw_dim_v(ax4, -3.08, 0.07, 0.72, "3.15", ext_x=1.65, color="#0369a1", fs=6.1, text_offset=0.09, rot=0)
    draw_dim_v(ax4, -2.50, -0.52, 5.70, "1.98\n(boca)", ext_x=5.00, color="#c2410c", fs=5.9, text_offset=0.16, rot=0)

    draw_callout(ax4, (2.72, -3.48), (4.55, -5.85),
                 "Muesca pestillo + drenaje IPA\n2.4 × 0.85 mm (evita resina atrapada)", ec="#dc2626", color="#7f1d1d", fs=6.2)
    draw_callout(ax4, (1.72, -0.05), (5.20, 1.85),
                 "Holgura SLA/MSLA:\n+0.10 mm (test cupón\nprevio por contracción)", ec="#0369a1", color="#0c4a6e", fs=6.1)

    ax4.text(
        4.20, 3.92,
        "Guía IMPRESORA UV (SLA/MSLA): usar resina Tough / ABS-Like (NO estándar frágil).\n"
        "Capas 0.025–0.05 mm • lavado IPA completo en rejilla MIC y riel • curado UV total + laca mate skin-safe en tapa.",
        ha="center", va="center", fontsize=6.15, color="#1e293b",
        bbox=dict(boxstyle="round,pad=0.25", fc="#fefce8", ec="#ca8a04", lw=0.8)
    )

    ax4.set_xlim(-2.4, 10.9)
    ax4.set_ylim(-7.3, 5.1)
    ax4.set_xlabel("Profundidad radial desde borde squircle (mm)", fontsize=7.2, color="#475569")
    ax4.set_ylabel("Altura / eje Z (mm)", fontsize=7.2, color="#475569")

    # Banner inferior (seguridad + nota piel UV)
    fig.text(
        0.5, 0.044,
        "SEGURIDAD ELÉCTRICA Y DE PIEL: El cargador U1 (ETA6098, R8=82 kΩ) entrega hasta ~2 A → usar SOLO LiPo 3.7 V con PCM/BMS y MX1.25 (NO CR2032 ni LIR2032/LIR2450).\n"
        "En impresora UV, usar resina Tough/ABS-Like, lavar bien ranuras y curar 100 % antes de contacto con la muñeca (aplicar sellador/barniz acrílico mate en la tapa trasera).",
        ha="center", va="center", fontsize=7.7, color="#991b1b", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.36", fc="#fef2f2", ec="#dc2626", lw=1.0)
    )

    fig.text(
        0.978, 0.011,
        "Archivos v2: watch_case_2d_v2_squircle.png • .svg • watch_case_2d_v2_squircle_1to1.dxf (escala 1:1 mm)  |  Firmware ESP-IDF sin modificar  |  Rev. 0.2 UV Squircle",
        ha="right", va="center", fontsize=7.0, color="#475569"
    )

    png_path = os.path.join(OUT_DIR, "watch_case_2d_v2_squircle.png")
    svg_path = os.path.join(OUT_DIR, "watch_case_2d_v2_squircle.svg")
    fig.savefig(png_path, dpi=300)
    fig.savefig(svg_path)
    plt.close(fig)
    print(f"OK PNG: {png_path} ({os.path.getsize(png_path):,} bytes)")
    print(f"OK SVG: {svg_path} ({os.path.getsize(svg_path):,} bytes)")


# ==============================================================================
# 4. EXPORTACIÓN DXF 1:1 REAL (mm) v2
# ==============================================================================

def add_rect(msp, x0, y0, x1, y1, layer):
    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": layer})

def generate_dxf_v2():
    doc = ezdxf.new("R2010")
    doc.units = units.MM
    for name, color in [
        ("SQUIRCLE_OUTER", 7), ("SQUIRCLE_INNER", 8), ("BEZEL_KNURL", 9),
        ("APPLE_LUGS", 5), ("GLASS_AND_AA", 4), ("PCB_ROTATED", 2),
        ("COMPONENTS", 1), ("M2_STANDOFFS", 30), ("BATTERY_OPTIONS", 3),
        ("ACOUSTIC_GRILLE", 6), ("SECTION_Z", 6), ("ANNOTATIONS", 8),
    ]:
        doc.layers.add(name, color=color)

    msp = doc.modelspace()

    # Vista 1: Frontal (0, 0)
    msp.add_lwpolyline([tuple(p) for p in squircle_pts(SQ_W, SQ_H, SQ_N)[:-1]], close=True, dxfattribs={"layer": "SQUIRCLE_OUTER"})
    msp.add_lwpolyline([tuple(p) for p in squircle_pts(SQ_IN_W, SQ_IN_H, SQ_N)[:-1]], close=True, dxfattribs={"layer": "SQUIRCLE_INNER"})
    msp.add_circle((0, 0), radius=BEZEL_OUT_R, dxfattribs={"layer": "BEZEL_KNURL"})
    msp.add_circle((0, 0), radius=KNURL_R_OUT, dxfattribs={"layer": "BEZEL_KNURL"})
    msp.add_circle((0, 0), radius=KNURL_R_IN, dxfattribs={"layer": "BEZEL_KNURL"})
    for k in range(KNURL_COUNT):
        ang = math.radians(k * (360.0 / KNURL_COUNT))
        msp.add_line((KNURL_R_IN * math.cos(ang), KNURL_R_IN * math.sin(ang)),
                     (KNURL_R_OUT * math.cos(ang), KNURL_R_OUT * math.sin(ang)),
                     dxfattribs={"layer": "BEZEL_KNURL"})
    msp.add_circle((0, 0), radius=GLASS_R + UV_GLASS_CLEAR, dxfattribs={"layer": "GLASS_AND_AA"})
    msp.add_circle((0, 0), radius=GLASS_R, dxfattribs={"layer": "GLASS_AND_AA"})
    msp.add_circle((0, 0), radius=AA_R, dxfattribs={"layer": "GLASS_AND_AA"})

    for sy in (1.0, -1.0):
        y0 = LUG_Y_IN if sy > 0 else -LUG_Y_OUT
        y1 = LUG_Y_OUT if sy > 0 else -LUG_Y_IN
        add_rect(msp, -LUG_SHROUD_W / 2.0, y0, LUG_SHROUD_W / 2.0, y1, "APPLE_LUGS")
        yr = sy * (LUG_Y_IN + (LUG_Y_OUT - LUG_Y_IN) * 0.52)
        add_rect(msp, -LATCH_NOTCH_W / 2.0, yr - 0.55, LATCH_NOTCH_W / 2.0, yr + 0.55, "APPLE_LUGS")

    # Microperforaciones UV (MIC 4:40 y simétrica altavoz)
    for c_ang in (-48.0, 132.0):
        d_ang = math.degrees(1.55 / 23.85)
        for ri in range(2):
            rr = 23.85 + (ri - 0.5) * 1.28
            for ci in range(7):
                a = math.radians(c_ang + (ci - 3.0) * d_ang)
                msp.add_circle((rr * math.cos(a), rr * math.sin(a)), radius=MIC_HOLE_D / 2.0, dxfattribs={"layer": "ACOUSTIC_GRILLE"})

    # USB-C slot 3:00
    add_rect(msp, SQ_W / 2.0 - 2.0, -USB_SLOT_H / 2.0, SQ_W / 2.0 + 0.4, USB_SLOT_H / 2.0, "COMPONENTS")
    pb = ROT_COMP["PCB"]
    add_rect(msp, pb[0], pb[2], pb[1], pb[3], "PCB_ROTATED")
    for k, b in ROT_COMP.items():
        if k in ("PCB", "LCD_ASSY"):
            continue
        add_rect(msp, b[0], b[2], b[1], b[3], "COMPONENTS")
    for n, x, y in ROT_STANDOFFS:
        msp.add_circle((x, y), radius=STANDOFF_OD / 2.0, dxfattribs={"layer": "M2_STANDOFFS"})
    msp.add_text("V2 FRONTAL SQUIRCLE UV 1:1 (USB-C 3:00)", height=2.0, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((-25, 36))

    # Vista 2: Trasera + baterías (offset X = +80)
    ox2 = 80.0
    msp.add_lwpolyline([(ox2 + p[0], p[1]) for p in squircle_pts(SQ_W, SQ_H, SQ_N, mirror_x=True)[:-1]], close=True, dxfattribs={"layer": "SQUIRCLE_OUTER"})
    msp.add_lwpolyline([(ox2 + p[0], p[1]) for p in squircle_pts(SQ_IN_W, SQ_IN_H, SQ_N, mirror_x=True)[:-1]], close=True, dxfattribs={"layer": "SQUIRCLE_INNER"})
    add_rect(msp, ox2 - pb[1], pb[2], ox2 - pb[0], pb[3], "PCB_ROTATED")
    for k, rect in [(1, LIPO_402030), (2, LIPO_403030), (3, LIPO_503035)]:
        add_rect(msp, ox2 - rect[1], rect[2], ox2 - rect[0], rect[3], "BATTERY_OPTIONS")
    for n, x, y in ROT_STANDOFFS:
        msp.add_circle((ox2 - x, y), radius=STANDOFF_OD / 2.0, dxfattribs={"layer": "M2_STANDOFFS"})
    msp.add_text("V2 TRASERA + BATERIAS 1:1", height=2.0, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((ox2 - 22, 36))

    # Vista 3: Corte lateral Z (offset X = +160)
    ox3 = 160.0
    add_rect(msp, ox3 - SQ_W / 2.0, -16.70, ox3 + SQ_W / 2.0, BEZEL_LIP, "SECTION_Z")
    add_rect(msp, ox3 - SQ_W / 2.0, -18.80, ox3 + SQ_W / 2.0, -16.70, "SECTION_Z")
    add_rect(msp, ox3 - SQ_W / 2.0, -19.80, ox3 + SQ_W / 2.0, -18.80, "SECTION_Z")
    add_rect(msp, ox3 - GLASS_R, -GLASS_THICK, ox3 + GLASS_R, 0.0, "GLASS_AND_AA")
    add_rect(msp, ox3 - 15.0, -15.10, ox3 + 15.0, -11.10, "BATTERY_OPTIONS")
    msp.add_text("V2 CORTE Z 1:1 (A=17.6 / B=19.7 / C=20.7)", height=2.0, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((ox3 - 26, 6))

    dxf_path = os.path.join(OUT_DIR, "watch_case_2d_v2_squircle_1to1.dxf")
    doc.saveas(dxf_path)
    print(f"OK DXF: {dxf_path} ({os.path.getsize(dxf_path):,} bytes)")


if __name__ == "__main__":
    generate_blueprint_v2()
    generate_dxf_v2()
