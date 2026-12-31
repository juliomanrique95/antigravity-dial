"""
Generador del prototipo 2D a escala real (PNG, SVG y DXF 1:1)
para el case tipo reloj de pulsera de la placa Waveshare ESP32-S3-Touch-LCD-1.46
compatible con manillas de Apple Watch (familia grande 44/45/46/49 mm).

Coordenadas base de la placa extraídas del STEP oficial:
  ESP32-S3-Touch-LCD-1_46.stp (vista frontal mirando la pantalla, Z=0 vidrio frontal).
Rotación aplicada: 90° antihorario (CCW): (x', y') = (-y, x)
  -> USB-C queda a las 3:00 (hacia los nudillos en muñeca izquierda).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Tuple

import ezdxf
from ezdxf import units
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.patches import Circle, Rectangle, FancyBboxPatch, Polygon, Arc, Wedge
import numpy as np


# ==============================================================================
# 1. PARÁMETROS GEOMÉTRICOS (mm) — VERIFICADOS DEL STEP OFICIAL
# ==============================================================================

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\2d_prototype"

# --- Placa Waveshare ESP32-S3-Touch-LCD-1.46 (orientación nativa, USB-C 6:00) ---
GLASS_OD = 44.77          # Lente/vidrio estándar (variante 1.46)
GLASS_R = GLASS_OD / 2.0
GLASS_THICK = 1.60
AA_DIAM = 36.96           # Área activa circular 1.46"
AA_R = AA_DIAM / 2.0

# Contornos nativos (x_min, x_max, y_min, y_max, z_min, z_max)
NATIVE_COMPONENTS = {
    "LCD_ASSY":  (-17.99,  19.68, -21.85,  19.68,  -6.20, -3.40),
    "PCB":       (-19.59,  19.59, -21.71,  19.64,  -7.40, -6.20),
    "USB_C":     ( -4.47,   4.47, -23.00, -15.40, -10.64, -6.58),
    "HEADER_2x10": (-17.02, -11.52, -6.10,   6.33, -12.95, -7.40),
    "SPEAKER":   (  3.85,  18.50,  -5.00,   5.00, -10.10, -6.90),
    "BAT_MX125": (  3.67,  11.32,  12.00,  17.20, -10.80, -7.40),
    "RTC_SH10":  (-11.21,  -6.86, -14.08,  -8.88, -10.45, -7.35),
    "PWR_BTN":   ( 11.97,  16.67,   7.43,  12.40,  -9.20, -7.00),
    "BOOT_BTN":  ( 12.37,  17.08, -12.68,  -7.72,  -9.20, -7.00),
    "MIC":       (-16.56, -11.84, -14.54,  -9.55,  -8.60, -7.40),
    "VOL_TRIM":  (  6.16,   9.44, -13.31,  -9.88,  -9.30, -7.65),
    "ANT_CER":   (-12.17,  -5.04,  13.13,  18.15,  -8.40, -7.40),
}

# 3 separadores M2 (Ø 3.5 mm, H 3.5 mm, cara trasera en Z = -10.90)
NATIVE_STANDOFFS = [
    ("M2_TOP",   0.00,  17.75),
    ("M2_BR",   12.00, -14.95),
    ("M2_BL",  -11.54, -15.45),
]
STANDOFF_OD = 3.50
STANDOFF_Z_END = -10.90

# --- Rotación 90° antihorario (CCW): USB-C pasa de 6:00 a 3:00 ---
def rot90_ccw_pt(x: float, y: float) -> Tuple[float, float]:
    return (-y, x)

def rot90_ccw_box(b: Tuple[float, float, float, float, float, float]):
    x0, x1, y0, y1, z0, z1 = b
    return (-y1, -y0, x0, x1, z0, z1)

ROT_COMP = {k: rot90_ccw_box(v) for k, v in NATIVE_COMPONENTS.items()}
ROT_STANDOFFS = [(n, *rot90_ccw_pt(x, y)) for n, x, y in NATIVE_STANDOFFS]

# --- Case prototipo v1 (familia Apple Watch grande 44/45/46/49 mm) ---
CASE_OD = 48.60           # Pared radial 1.70 mm + holgura 0.215 mm por lado al vidrio
CASE_R = CASE_OD / 2.0
GLASS_CLEARANCE = 0.215
WALL_RADIAL = CASE_R - (GLASS_R + GLASS_CLEARANCE)  # 1.70 mm

LUG_WIDTH = 32.50         # Canal Apple Watch familia grande (44/45/46/49 mm)
LUG_NECK_W = 22.00        # Puente de unión despejando botones PWR (10:50) y BOOT (1:10)
LUG_BAR_Y_IN = 24.80      # Borde interno de la barra de riel
LUG_BAR_Y_OUT = 29.50     # Borde externo -> lug-to-lug = 59.0 mm
LUG_TO_LUG = LUG_BAR_Y_OUT * 2.0

USB_SLOT_W = 12.00        # Ancho apertura biselada USB-C (3:00)
USB_SLOT_H = 6.80         # Alto apertura biselada USB-C
MIC_HOLE_D = 2.20         # Conducto acústico micrófono (~4:40)

# Stack-up Z (mm, relativo a Z=0 cara frontal vidrio)
BEZEL_LIP = 0.60          # Labio frontal protector sobre el vidrio (+Z)
BACK_COVER_T = 1.60       # Espesor tapa trasera
HEADER_Z_END = -12.95     # Punta pines header 2x10
LIPO_40_T = 4.00          # Batería LiPo 4 mm (402030 / 403030)
LIPO_30_T = 3.00          # Batería LiPo 3 mm (303030)

# Opciones de batería (coordenadas en vista FRONTAL rotada CCW)
# 1) LIR2032 (Ø20 x 3.2 mm) — solo referencia comparativa (NO segura)
LIR2032_CENTER = (0.0, -0.5)
LIR2032_R = 10.0

# 2) LiPo 402030 (30 x 20 x 4.0 mm, ~250 mAh) — colocada SIN pisar header 2x10
LIPO_402030 = (-15.0, 15.0, -10.0, 10.0)   # (x0, x1, y0, y1) -> se verifica holgura real abajo

# 3) LiPo 403030 (30 x 30 x 4.0 mm, ~400 mAh) — sobre la placa sin header 2x10 o apilada atrás
LIPO_403030 = (-15.0, 15.0, -15.0, 15.0)

# Espesores totales
TOTAL_Z_CONFIG_A = BEZEL_LIP + 11.10 + LIPO_40_T + BACK_COVER_T    # 17.3 mm (sin apilar sobre pines)
TOTAL_Z_CONFIG_A_3MM = BEZEL_LIP + 11.10 + LIPO_30_T + BACK_COVER_T  # 16.3 mm (LiPo 3 mm)
TOTAL_Z_CONFIG_B = BEZEL_LIP + 13.20 + LIPO_40_T + BACK_COVER_T    # 19.4 mm (apilada sobre pines 2x10)

# Detalle transversal riel Apple Watch (FDM Bambu Lab X1C, boquilla 0.4 mm)
RAIL_SLOT_GAP = 3.30      # Luz interior del canal para el bulbo del lug
RAIL_OPENING_GAP = 2.10   # Boca exterior de inserción del cuello del conector
RAIL_DEPTH = 3.20         # Profundidad radial del canal de inserción
RAIL_WALL_TOP = 1.45      # Pared superior sobre el riel
RAIL_WALL_BOT = 1.45      # Pared inferior hacia la muñeca
LATCH_NOTCH_W = 2.40      # Muesca central para pestillo de la correa
LATCH_NOTCH_D = 0.85


# ==============================================================================
# 2. UTILIDADES DE VERIFICACIÓN Y COTAS
# ==============================================================================

def box_center(b):
    return ((b[0] + b[1]) / 2.0, (b[2] + b[3]) / 2.0)

def rect_circle_min_dist(rect, cx, cy, cr):
    x0, x1, y0, y1 = rect
    nx = max(x0, min(cx, x1))
    ny = max(y0, min(cy, y1))
    return math.hypot(cx - nx, cy - ny) - cr

def print_geometry_report():
    print("=== REPORTE GEOMÉTRICO ROTADO 90° CCW (FRENTE, USB-C 3:00) ===")
    for k in ["USB_C", "PWR_BTN", "BOOT_BTN", "MIC", "SPEAKER", "HEADER_2x10", "BAT_MX125", "RTC_SH10", "VOL_TRIM", "ANT_CER"]:
        b = ROT_COMP[k]
        cx, cy = box_center(b)
        ang = math.degrees(math.atan2(cy, cx))
        print(f"  {k:12s}: X[{b[0]:6.2f},{b[1]:6.2f}] Y[{b[2]:6.2f},{b[3]:6.2f}] Z[{b[4]:6.2f},{b[5]:6.2f}]  centro=({cx:6.2f},{cy:6.2f}) ang={ang:6.1f}°")
    print("  Separadores M2:")
    for n, x, y in ROT_STANDOFFS:
        print(f"    {n:8s}: ({x:6.2f}, {y:6.2f}) R_radial={math.hypot(x, y):.2f} mm")
    print("  Verificación LiPo 402030 (-15..15, -10..10):")
    hdr = ROT_COMP["HEADER_2x10"]
    gap_hdr = LIPO_402030[2] - hdr[3]
    print(f"    Gap Y a Header 2x10: {gap_hdr:.2f} mm")
    for n, x, y in ROT_STANDOFFS:
        d_st = rect_circle_min_dist(LIPO_402030, x, y, STANDOFF_OD / 2.0)
        d_scr = rect_circle_min_dist(LIPO_402030, x, y, 1.10)  # tornillo M2 Ø2.2
        print(f"    Dist a {n}: borde separador={d_st:.2f} mm | tornillo M2={d_scr:.2f} mm (nota: LiPo en Z<-10.90 pasa por DETRÁS de separador)")
    corners = [(LIPO_402030[0], LIPO_402030[2]), (LIPO_402030[1], LIPO_402030[2]),
               (LIPO_402030[0], LIPO_402030[3]), (LIPO_402030[1], LIPO_402030[3])]
    max_r = max(math.hypot(cx, cy) for cx, cy in corners)
    print(f"    Radio máx esquina 402030: {max_r:.2f} mm (pared interna caja R={CASE_R - WALL_RADIAL:.2f} mm)")
    # Distancia de botones al cuello del asa (y=+-21.67, x=+-11)
    y_neck_join = math.sqrt(CASE_R**2 - (LUG_NECK_W / 2.0)**2)
    print(f"  Cuello asa W={LUG_NECK_W:.1f} mm intersecta Ø{CASE_OD:.1f} en (x=±{LUG_NECK_W/2:.1f}, y=±{y_neck_join:.2f})")
    for bname in ["PWR_BTN", "BOOT_BTN"]:
        cx, cy = box_center(ROT_COMP[bname])
        rlen = math.hypot(cx, cy)
        ox, oy = cx / rlen * CASE_R, cy / rlen * CASE_R
        print(f"    Rayo {bname} en pared ext R={CASE_R:.2f}: ({ox:6.2f}, {oy:6.2f}) | holgura Y a barra asa (24.80): {LUG_BAR_Y_IN - oy:.2f} mm | holgura X a cuello (11.0): {abs(ox) - LUG_NECK_W/2:.2f} mm")


def draw_dim_h(ax, x1, x2, y, text, ext_y=None, color="#1a365d", fs=7.5, text_offset=0.9, lw=0.8):
    if ext_y is not None:
        for xp in (x1, x2):
            sg = 1 if y > ext_y else -1
            ax.plot([xp, xp], [ext_y, y + sg * 0.8], color="#64748b", lw=0.55, ls="-")
    ax.annotate("", xy=(x2, y), xytext=(x1, y),
                arrowprops=dict(arrowstyle="<->", color=color, lw=lw, shrinkA=0, shrinkB=0, mutation_scale=8))
    ax.text((x1 + x2) / 2.0, y + text_offset, text, color=color, fontsize=fs,
            ha="center", va="bottom" if text_offset >= 0 else "top", fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.12", fc="#f8fafc", ec="none", alpha=0.88))


def draw_dim_v(ax, y1, y2, x, text, ext_x=None, color="#1a365d", fs=7.5, text_offset=0.9, lw=0.8, rot=90):
    if ext_x is not None:
        for yp in (y1, y2):
            sg = 1 if x > ext_x else -1
            ax.plot([ext_x, x + sg * 0.8], [yp, yp], color="#64748b", lw=0.55, ls="-")
    ax.annotate("", xy=(x, y2), xytext=(x, y1),
                arrowprops=dict(arrowstyle="<->", color=color, lw=lw, shrinkA=0, shrinkB=0, mutation_scale=8))
    ax.text(x + text_offset, (y1 + y2) / 2.0, text, color=color, fontsize=fs,
            ha="left" if text_offset >= 0 else "right", va="center", rotation=rot, fontweight="bold",
            bbox=dict(boxstyle="round,pad=0.12", fc="#f8fafc", ec="none", alpha=0.88))


def draw_callout(ax, xy, xytext, text, color="#0f172a", ec="#334155", fs=7.0, ha="left", va="center"):
    ax.annotate(
        text, xy=xy, xytext=xytext,
        fontsize=fs, color=color, fontweight="bold",
        ha=ha, va=va,
        bbox=dict(boxstyle="round,pad=0.22", fc="#ffffff", ec=ec, lw=0.7, alpha=0.94),
        arrowprops=dict(arrowstyle="->", color=ec, lw=0.75, shrinkA=2, shrinkB=1, connectionstyle="arc3,rad=0.0")
    )


def draw_case_outline_polys(ax, mirror_x=False, lw=1.6, ec="#0f172a", fc="#dbeafe", alpha=0.35, zorder=2):
    """Dibuja caja circular + cuellos curvos + barras de riel Apple Watch."""
    s = -1.0 if mirror_x else 1.0
    y_join = math.sqrt(CASE_R**2 - (LUG_NECK_W / 2.0)**2)
    # Barras de riel superior e inferior (12:00 y 6:00)
    for sign_y in (1.0, -1.0):
        # Puente / cuello de unión
        neck_pts = [
            (-LUG_NECK_W / 2.0 * s, sign_y * (y_join - 0.6)),
            ( LUG_NECK_W / 2.0 * s, sign_y * (y_join - 0.6)),
            ( LUG_NECK_W / 2.0 * s, sign_y * LUG_BAR_Y_IN),
            (-LUG_NECK_W / 2.0 * s, sign_y * LUG_BAR_Y_IN),
        ]
        ax.add_patch(Polygon(neck_pts, closed=True, fc=fc, ec=ec, lw=lw * 0.85, zorder=zorder))
        # Barra de riel Apple Watch (con esquinas redondeadas)
        y0 = LUG_BAR_Y_IN if sign_y > 0 else -LUG_BAR_Y_OUT
        bar = FancyBboxPatch(
            (-LUG_WIDTH / 2.0, y0), LUG_WIDTH, LUG_BAR_Y_OUT - LUG_BAR_Y_IN,
            boxstyle="round,pad=0,rounding_size=1.3",
            fc=fc, ec=ec, lw=lw, zorder=zorder + 0.1
        )
        ax.add_patch(bar)
        # Línea punteada del canal interno + muesca de pestillo
        y_rail = sign_y * (LUG_BAR_Y_IN + (LUG_BAR_Y_OUT - LUG_BAR_Y_IN) * 0.52)
        ax.plot([-LUG_WIDTH / 2.0 + 0.6, LUG_WIDTH / 2.0 - 0.6], [y_rail, y_rail],
                color="#1d4ed8", lw=0.8, ls="--", zorder=zorder + 0.3)
        # Muesca central del pestillo
        latch_w = LATCH_NOTCH_W
        ax.add_patch(Rectangle((-latch_w / 2.0, y_rail - 0.55), latch_w, 1.1,
                               fc="#1d4ed8", ec="none", alpha=0.75, zorder=zorder + 0.4))

    # Caja circular principal
    ax.add_patch(Circle((0, 0), CASE_R, fc=fc, ec=ec, lw=lw, alpha=1.0, zorder=zorder + 0.2))


def setup_cad_ax(ax, title, subtitle=""):
    ax.set_facecolor("#f8fafc")
    ax.set_aspect("equal")
    ax.grid(True, which="major", color="#cbd5e1", lw=0.45, ls="-", alpha=0.6)
    ax.minorticks_on()
    ax.grid(True, which="minor", color="#e2e8f0", lw=0.25, ls=":", alpha=0.55)
    for sp in ax.spines.values():
        sp.set_edgecolor("#475569")
        sp.set_linewidth(1.0)
    full_title = f"{title}" if not subtitle else f"{title}\n{subtitle}"
    ax.set_title(full_title, fontsize=10.5, fontweight="bold", color="#0f172a", pad=8)
    ax.tick_params(labelsize=7, colors="#475569")


# ==============================================================================
# 3. CONSTRUCCIÓN DEL PLANO TÉCNICO 2D (PNG / SVG)
# ==============================================================================

def generate_blueprint():
    os.makedirs(OUT_DIR, exist_ok=True)
    print_geometry_report()

    fig = plt.figure(figsize=(18, 12.6), dpi=300, facecolor="#e9eff5")
    gs = fig.add_gridspec(2, 2, left=0.045, right=0.975, top=0.855, bottom=0.108, wspace=0.13, hspace=0.28)

    # Encabezado general
    fig.text(
        0.5, 0.964,
        "PROTOTIPO 2D A ESCALA REAL — CASE RELOJ WAVESHARE ESP32-S3-TOUCH-LCD-1.46 + MANILLA APPLE WATCH (44/45/49 mm)",
        ha="center", va="center", fontsize=13.6, fontweight="bold", color="#0f172a"
    )
    fig.text(
        0.5, 0.934,
        "Orientación: rotación 90° CCW  •  USB-C a las 3:00 (hacia los nudillos, muñeca izquierda)  •  Referencia mecánica: STEP oficial Waveshare  •  Unidades: mm  •  Impresora objetivo: Bambu Lab X1C",
        ha="center", va="center", fontsize=9.0, color="#334155"
    )

    # ------------------------------------------------------------------
    # PANEL 1: VISTA FRONTAL (Escala 1:1)
    # ------------------------------------------------------------------
    ax1 = fig.add_subplot(gs[0, 0])
    setup_cad_ax(ax1, "1. VISTA FRONTAL (ESC. 1:1 — MIRANDO LA PANTALLA)", "Rotación 90° CCW: USB-C libre en 3:00 • Asas Apple Watch en 12:00 / 6:00")

    # Ejes centrales
    ax1.axhline(0, color="#64748b", lw=0.6, ls="-.", zorder=1)
    ax1.axvline(0, color="#64748b", lw=0.6, ls="-.", zorder=1)

    draw_case_outline_polys(ax1, lw=1.6, ec="#0f172a", fc="#e2e8f0", zorder=2)

    # Vidrio protector Ø44.77 y AA Ø36.96
    ax1.add_patch(Circle((0, 0), GLASS_R + GLASS_CLEARANCE, fc="#cbd5e1", ec="#475569", lw=0.8, ls=":", zorder=2.5))
    ax1.add_patch(Circle((0, 0), GLASS_R, fc="#1e293b", ec="#0f172a", lw=1.2, zorder=3))
    ax1.add_patch(Circle((0, 0), AA_R, fc="#0b1220", ec="#38bdf8", lw=1.1, zorder=3.5))

    # Reloj simbólico sutil dentro de la pantalla
    for hr in range(12):
        a = math.radians(90 - hr * 30)
        r0 = AA_R - (1.8 if hr % 3 == 0 else 1.0)
        ax1.plot([r0 * math.cos(a), (AA_R - 0.35) * math.cos(a)],
                 [r0 * math.sin(a), (AA_R - 0.35) * math.sin(a)],
                 color="#64748b", lw=1.0 if hr % 3 == 0 else 0.5, zorder=3.7)
    ax1.text(0, 2.2, "10:10", color="#e0f2fe", fontsize=12.5, fontweight="bold", ha="center", va="center", zorder=4)
    ax1.text(0, -3.5, "AA Ø36.96 mm\n(412 × 412 px)", color="#7dd3fc", fontsize=6.6, ha="center", va="center", zorder=4)
    ax1.text(0, 11.2, "↑ 12:00", color="#94a3b8", fontsize=6.4, fontweight="bold", ha="center", va="center", zorder=4)

    # Proyección interna PCB punteada
    pb = ROT_COMP["PCB"]
    ax1.add_patch(Rectangle((pb[0], pb[2]), pb[1] - pb[0], pb[3] - pb[2],
                            fc="none", ec="#f59e0b", lw=0.75, ls="--", zorder=4.2, alpha=0.8))

    # Proyección periféricos internos clave
    # USB-C a las 3:00 + apertura biselada en pared derecha
    ub = ROT_COMP["USB_C"]
    ax1.add_patch(Rectangle((ub[0], ub[2]), ub[1] - ub[0], ub[3] - ub[2],
                            fc="#94a3b8", ec="#f97316", lw=1.0, ls="--", alpha=0.55, zorder=4.3))
    # Corte USB-C en la pared del case
    ax1.add_patch(Rectangle((CASE_R - 2.6, -USB_SLOT_H / 2.0), 3.0, USB_SLOT_H,
                            fc="#f8fafc", ec="#ea580c", lw=1.3, zorder=5))
    # Bisel / guía conector USB-C externo
    ax1.add_patch(Rectangle((CASE_R + 0.1, -6.0), 1.4, 12.0,
                            fc="#fed7aa", ec="#ea580c", lw=0.7, ls=":", alpha=0.65, zorder=4.5))

    # Botones físicos (pasadores laterales en pared) PWR (~10:50) y BOOT (~1:10)
    for bname, lbl, col in [("PWR_BTN", "PWR", "#16a34a"), ("BOOT_BTN", "BOOT", "#0284c7")]:
        b = ROT_COMP[bname]
        cx, cy = box_center(b)
        rlen = math.hypot(cx, cy)
        ux, uy = cx / rlen, cy / rlen
        # Cuerpo interno del switch
        ax1.add_patch(Rectangle((b[0], b[2]), b[1] - b[0], b[3] - b[2],
                                fc="none", ec=col, lw=0.75, ls=":", zorder=4.4))
        # Pulsador sobresaliente en la pared exterior
        ang_deg = math.degrees(math.atan2(uy, ux))
        btn_center_r = CASE_R + 0.75
        px, py = ux * btn_center_r, uy * btn_center_r
        btn = Rectangle((-2.4, -0.9), 4.8, 1.8, fc=col, ec="#0f172a", lw=0.8, zorder=5.2)
        t = matplotlib.transforms.Affine2D().rotate_deg(ang_deg - 90).translate(px, py) + ax1.transData
        btn.set_transform(t)
        ax1.add_patch(btn)

    # Orificio MIC (~4:40)
    mb = ROT_COMP["MIC"]
    mx, my = box_center(mb)
    mlen = math.hypot(mx, my)
    mux, muy = mx / mlen, my / mlen
    ax1.add_patch(Circle((mx, my), 1.4, fc="none", ec="#dc2626", lw=0.8, ls=":", zorder=4.4))
    ax1.add_patch(Circle((mux * (CASE_R - 0.8), muy * (CASE_R - 0.8)), MIC_HOLE_D / 2.0,
                         fc="#dc2626", ec="#7f1d1d", lw=0.7, zorder=5.2))

    # Ranuras de altavoz simbólicas (en 12:00 lateral/trasera)
    sp = ROT_COMP["SPEAKER"]
    ax1.add_patch(Rectangle((sp[0], sp[2]), sp[1] - sp[0], sp[3] - sp[2],
                            fc="none", ec="#7c3aed", lw=0.7, ls=":", zorder=4.3))
    for sx in [-3.0, -1.0, 1.0, 3.0]:
        ax1.plot([sx, sx], [22.9, 24.0], color="#7c3aed", lw=1.4, zorder=5.0)

    # Separadores M2
    for n, x, y in ROT_STANDOFFS:
        ax1.add_patch(Circle((x, y), STANDOFF_OD / 2.0, fc="none", ec="#b45309", lw=0.75, ls="--", zorder=4.5))

    # Flecha simbólica "HACIA NUDILLOS"
    ax1.annotate("HACIA\nNUDILLOS\n(muñeca izq.)", xy=(CASE_R + 7.5, 0), xytext=(CASE_R + 1.8, 0),
                 fontsize=6.5, color="#c2410c", fontweight="bold", ha="center", va="center",
                 alpha=0.0)  # placeholder
    ax1.annotate("", xy=(38.5, 0), xytext=(28.5, 0),
                 arrowprops=dict(arrowstyle="-|>", color="#ea580c", lw=1.8, mutation_scale=13))
    ax1.text(33.5, -2.5, "HACIA NUDILLOS\n(muñeca izq.)", color="#c2410c", fontsize=6.6, fontweight="bold", ha="center", va="top")

    # Callouts limpios
    b_pwr = box_center(ROT_COMP["PWR_BTN"])
    r_pwr = math.hypot(*b_pwr)
    draw_callout(ax1, (b_pwr[0] / r_pwr * (CASE_R + 1.1), b_pwr[1] / r_pwr * (CASE_R + 1.1)),
                 (-37.5, 20.5), "Botón PWR\n(~10:50)", ec="#16a34a", color="#14532d", ha="left")

    b_boot = box_center(ROT_COMP["BOOT_BTN"])
    r_boot = math.hypot(*b_boot)
    draw_callout(ax1, (b_boot[0] / r_boot * (CASE_R + 1.1), b_boot[1] / r_boot * (CASE_R + 1.1)),
                 (25.5, 22.8), "Botón BOOT\n(~1:10)", ec="#0284c7", color="#0c4a6e", ha="left")

    draw_callout(ax1, (CASE_R + 0.3, 3.0), (26.5, 11.5),
                 f"Apertura USB-C\n{USB_SLOT_W:.0f} × {USB_SLOT_H:.1f} mm\nbiselada", ec="#ea580c", color="#7c2d12", ha="left")

    draw_callout(ax1, (mux * (CASE_R - 0.5), muy * (CASE_R - 0.5)),
                 (23.5, -21.5), f"Orificio MIC I2S\nØ {MIC_HOLE_D:.1f} mm (~4:40)", ec="#dc2626", color="#7f1d1d", ha="left")

    draw_callout(ax1, (-22.0, -10.5), (-39.5, -19.5),
                 f"Vidrio Ø {GLASS_OD:.2f} mm\nCaja Ø {CASE_OD:.1f} mm", ec="#334155", color="#0f172a", ha="left")

    draw_callout(ax1, (-13.0, 29.0), (-39.5, 32.5),
                 "Riel Apple Watch\n44 / 45 / 46 / 49 mm", ec="#1d4ed8", color="#1e3a8a", ha="left")

    draw_callout(ax1, (3.0, 23.6), (17.5, 34.0),
                 "Rejilla altavoz\n(12:00, tras./lat.)", ec="#7c3aed", color="#4c1d95", ha="left")

    # Cotas principales Panel 1
    draw_dim_h(ax1, -LUG_WIDTH / 2.0, LUG_WIDTH / 2.0, -35.0, f"Ancho riel: {LUG_WIDTH:.1f} mm", ext_y=-LUG_BAR_Y_OUT, text_offset=-1.2)
    draw_dim_h(ax1, -CASE_R, CASE_R, -41.2, f"Ø Exterior caja: {CASE_OD:.1f} mm", ext_y=-6.0, text_offset=-1.2)
    draw_dim_v(ax1, -LUG_BAR_Y_OUT, LUG_BAR_Y_OUT, -42.5, f"Lug-to-lug: {LUG_TO_LUG:.1f} mm", ext_x=-LUG_WIDTH / 2.0, text_offset=-1.3)
    # Cota gap botón-barra asa
    y_boot_outer = b_boot[1] / r_boot * CASE_R
    draw_dim_v(ax1, y_boot_outer, LUG_BAR_Y_IN, 21.0, f"{LUG_BAR_Y_IN - y_boot_outer:.1f}", ext_x=16.5, color="#0369a1", fs=6.2, text_offset=0.7)

    ax1.set_xlim(-49.0, 44.5)
    ax1.set_ylim(-46.5, 40.5)
    ax1.set_xlabel("X' (mm)", fontsize=7.5, color="#475569")
    ax1.set_ylabel("Y' (mm)", fontsize=7.5, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 2: VISTA TRASERA INTERNA & COMPARATIVA DE BATERÍAS (Esc. 1:1)
    # ------------------------------------------------------------------
    ax2 = fig.add_subplot(gs[0, 1])
    setup_cad_ax(ax2, "2. VISTA TRASERA INTERNA & BATERÍAS (ESC. 1:1 — ESPEJADA)", "Mirando el respaldo del PCB desde la muñeca (USB-C queda a la izquierda)")

    ax2.axhline(0, color="#64748b", lw=0.6, ls="-.", zorder=1)
    ax2.axvline(0, color="#64748b", lw=0.6, ls="-.", zorder=1)

    draw_case_outline_polys(ax2, mirror_x=True, lw=1.5, ec="#0f172a", fc="#e2e8f0", zorder=2)
    # Cavidad interna de caja
    ax2.add_patch(Circle((0, 0), CASE_R - WALL_RADIAL, fc="#f1f5f9", ec="#475569", lw=0.9, ls="--", zorder=2.5))

    # PCB (espejado en X: x_rear = -x_front)
    ax2.add_patch(Rectangle((-pb[1], pb[2]), pb[1] - pb[0], pb[3] - pb[2],
                            fc="#0b4f6c", ec="#082f49", lw=1.1, alpha=0.82, zorder=3))

    # Componentes reales en cara trasera (espejados en X)
    comp_styles = [
        ("USB_C",       "#cbd5e1", "#0f172a", "USB-C\n(3:00)",   5.7, "#0f172a"),
        ("HEADER_2x10", "#334155", "#ef4444", "Header 2×10\nZ=-12.95", 5.5, "#fef2f2"),
        ("SPEAKER",     "#a8a29e", "#44403c", "Altavoz\n12×10",   5.6, "#1c1917"),
        ("BAT_MX125",   "#fef3c7", "#b45309", "BAT\nMX1.25",      5.0, "#78350f"),
        ("RTC_SH10",    "#fef9c3", "#a16207", "RTC",              5.0, "#713f12"),
        ("PWR_BTN",     "#86efac", "#166534", "PWR",              4.8, "#14532d"),
        ("BOOT_BTN",    "#7dd3fc", "#075985", "BOOT",             4.8, "#0c4a6e"),
        ("MIC",         "#fca5a5", "#991b1b", "MIC",              4.8, "#7f1d1d"),
        ("VOL_TRIM",    "#fde68a", "#92400e", "VOL",              4.5, "#78350f"),
        ("ANT_CER",     "#fecaca", "#b91c1c", "ANT",              4.8, "#7f1d1d"),
    ]
    for k, fc, ec, lbl, fs, tc in comp_styles:
        b = ROT_COMP[k]
        x0, x1 = -b[1], -b[0]  # espejado
        y0, y1 = b[2], b[3]
        ax2.add_patch(Rectangle((x0, y0), x1 - x0, y1 - y0, fc=fc, ec=ec, lw=0.85, zorder=3.6, alpha=0.92))
        ax2.text((x0 + x1) / 2.0, (y0 + y1) / 2.0, lbl, color=tc, fontsize=fs,
                 fontweight="bold", ha="center", va="center", zorder=3.8)

    # Separadores M2
    for n, x, y in ROT_STANDOFFS:
        xr = -x
        ax2.add_patch(Circle((xr, y), STANDOFF_OD / 2.0, fc="#f59e0b", ec="#78350f", lw=0.9, zorder=4.0))
        ax2.add_patch(Circle((xr, y), 1.0, fc="#1e293b", ec="none", zorder=4.1))

    # --- Superposición de baterías candidatas (espejadas en X) ---
    # 1) LiPo 403030 (30 x 30 x 4.0 mm, ~400 mAh) — azul
    ax2.add_patch(Rectangle((-LIPO_403030[1], LIPO_403030[2]),
                            LIPO_403030[1] - LIPO_403030[0], LIPO_403030[3] - LIPO_403030[2],
                            fc="#3b82f6", ec="#1d4ed8", lw=1.6, ls="-", alpha=0.14, zorder=4.6))
    ax2.add_patch(Rectangle((-LIPO_403030[1], LIPO_403030[2]),
                            LIPO_403030[1] - LIPO_403030[0], LIPO_403030[3] - LIPO_403030[2],
                            fc="none", ec="#1d4ed8", lw=1.5, ls="--", zorder=4.7))

    # 2) LiPo 402030 (30 x 20 x 4.0 mm, ~250 mAh) — verde
    ax2.add_patch(Rectangle((-LIPO_402030[1], LIPO_402030[2]),
                            LIPO_402030[1] - LIPO_402030[0], LIPO_402030[3] - LIPO_402030[2],
                            fc="#22c55e", ec="#15803d", lw=1.7, alpha=0.18, zorder=4.8))
    ax2.add_patch(Rectangle((-LIPO_402030[1], LIPO_402030[2]),
                            LIPO_402030[1] - LIPO_402030[0], LIPO_402030[3] - LIPO_402030[2],
                            fc="none", ec="#15803d", lw=1.6, zorder=4.9))

    # 3) LIR2032 (Ø 20 x 3.2 mm) — rojo punteado (NO SEGURA)
    ax2.add_patch(Circle((-LIR2032_CENTER[0], LIR2032_CENTER[1]), LIR2032_R,
                         fc="none", ec="#dc2626", lw=1.5, ls=":", zorder=5.0))
    ax2.text(0, -0.5, "LIR2032 Ø20\n(NO SEGURA\nETA6098 2 A)", color="#991b1b", fontsize=5.8,
             fontweight="bold", ha="center", va="center",
             bbox=dict(boxstyle="round,pad=0.15", fc="#fef2f2", ec="#dc2626", lw=0.6, alpha=0.9), zorder=5.2)

    # Cableado simbólico LiPo -> BAT MX1.25 (el conector BAT está en x_rear positivo!)
    ax2.plot([15.0, 15.8, 15.8], [6.5, 6.5, 7.6], color="#dc2626", lw=1.1, ls="-", zorder=5.1)
    ax2.plot([15.0, 16.4, 16.4], [5.8, 5.8, 7.6], color="#0f172a", lw=1.1, ls="-", zorder=5.1)

    # Callouts Panel 2
    draw_callout(ax2, (-12.0, 10.0), (-38.5, 22.0),
                 "LiPo 402030 (verde)\n30 × 20 × 4.0 mm (~250 mAh)\nNo pisa pines 2×10", ec="#15803d", color="#14532d", ha="left")
    draw_callout(ax2, (12.0, -15.0), (19.5, -24.0),
                 "LiPo 403030 (azul)\n30 × 30 × 4.0 mm (~400 mAh)\nRequiere cortar o apilar pines", ec="#1d4ed8", color="#1e3a8a", ha="left")
    draw_callout(ax2, (-3.0, -16.8), (-39.5, -22.5),
                 "Header 2×10\nSobresale 2.05 mm\n(Z = -12.95 mm)", ec="#ef4444", color="#7f1d1d", ha="left")
    draw_callout(ax2, (17.75, 0.0), (22.5, 13.0),
                 "3× M2 (H3.5)\nZ = -10.90 mm\n(base fijación tapa)", ec="#b45309", color="#78350f", ha="left")
    draw_callout(ax2, (14.8, 7.2), (22.0, 23.0),
                 "Conector BAT\nMX1.25 2P\n(cable corto ~8 mm)", ec="#b45309", color="#78350f", ha="left")

    draw_dim_h(ax2, -15.0, 15.0, -34.5, "LiPo: 30.0 mm", ext_y=-15.0, color="#1d4ed8", text_offset=-1.2)
    draw_dim_v(ax2, -10.0, 10.0, -34.5, "402030: 20 mm", ext_x=-15.0, color="#15803d", text_offset=-1.2)

    ax2.set_xlim(-44.0, 45.5)
    ax2.set_ylim(-42.0, 38.0)
    ax2.set_xlabel("-X' trasera (mm)", fontsize=7.5, color="#475569")
    ax2.set_ylabel("Y' (mm)", fontsize=7.5, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 3: CORTE LATERAL / STACK-UP EN Z (Eje 9:00 – 3:00, Esc. 1:1)
    # ------------------------------------------------------------------
    ax3 = fig.add_subplot(gs[1, 0])
    setup_cad_ax(ax3, "3. CORTE LATERAL / STACK-UP EN Z (EJE 9:00 – 3:00)", "Comparación espesor total: Config. A (17.3 mm) vs Config. B sobre pines (19.4 mm)")

    # Eje vertical Z=0 (cara frontal vidrio) — lo dibujamos horizontalmente: eje Y = Z, eje X = X' (9:00 izq, 3:00 der)
    # Así pantalla queda ARRIBA (+Z) y muñeca ABAJO (-Z)!
    ax3.axhline(0, color="#0284c7", lw=0.75, ls="--", zorder=1)
    ax3.text(-35.5, 0.35, "Z = 0.0 (vidrio)", color="#0369a1", fontsize=6.0, va="bottom", ha="left")

    # Carcasa frontal + paredes (Config. A: tapa trasera en Z = -16.7, labio +0.6 -> 17.3 mm)
    z_top = BEZEL_LIP              # +0.6
    z_m2 = STANDOFF_Z_END          # -10.9
    z_hdr = HEADER_Z_END           # -12.95
    z_lipo_a_bot = -11.10 - LIPO_40_T  # -15.10
    z_cov_a_bot = z_lipo_a_bot - BACK_COVER_T  # -16.70

    z_lipo_b_bot = -13.20 - LIPO_40_T  # -17.20
    z_cov_b_bot = z_lipo_b_bot - BACK_COVER_T  # -18.80

    # Pared izquierda (9:00) y derecha (3:00, con hueco USB-C)
    # Izquierda continua
    ax3.add_patch(Rectangle((-CASE_R, z_cov_a_bot), WALL_RADIAL, z_top - z_cov_a_bot,
                            fc="#cbd5e1", ec="#0f172a", lw=1.2, zorder=2))
    # Bisel frontal izquierdo (tapa borde vidrio dejando AA libre)
    ax3.add_patch(Rectangle((-CASE_R, 0.0), CASE_R - (AA_R + 1.2), z_top,
                            fc="#cbd5e1", ec="#0f172a", lw=1.1, zorder=2.5))
    # Bisel frontal derecho
    ax3.add_patch(Rectangle((AA_R + 1.2, 0.0), CASE_R - (AA_R + 1.2), z_top,
                            fc="#cbd5e1", ec="#0f172a", lw=1.1, zorder=2.5))
    # Pared derecha (3:00) dividida por apertura USB-C (Z = -10.64 .. -6.58 -> hueco -11.3 .. -5.3)
    usb_z0, usb_z1 = -11.3, -5.3
    ax3.add_patch(Rectangle((CASE_R - WALL_RADIAL, usb_z1), WALL_RADIAL, 0.0 - usb_z1,
                            fc="#cbd5e1", ec="#0f172a", lw=1.2, zorder=2))
    ax3.add_patch(Rectangle((CASE_R - WALL_RADIAL, z_cov_a_bot), WALL_RADIAL, usb_z0 - z_cov_a_bot,
                            fc="#cbd5e1", ec="#0f172a", lw=1.2, zorder=2))
    # Indicador apertura USB-C
    ax3.add_patch(Rectangle((CASE_R - WALL_RADIAL - 0.1, usb_z0), WALL_RADIAL + 0.2, usb_z1 - usb_z0,
                            fc="#fff7ed", ec="#ea580c", lw=1.1, ls="--", zorder=2.2))

    # Vidrio frontal (Z = -1.6 .. 0)
    ax3.add_patch(Rectangle((-GLASS_R, -GLASS_THICK), GLASS_OD, GLASS_THICK,
                            fc="#1e293b", ec="#0f172a", lw=1.0, zorder=3))
    # Módulo LCD (Z = -6.2 .. -1.6)
    ax3.add_patch(Rectangle((-19.68, -6.20), 19.68 + 21.85, 6.20 - 1.60,
                            fc="#475569", ec="#0f172a", lw=0.8, alpha=0.85, zorder=2.8))
    ax3.text(-1.0, -3.9, "LCD + Chasis", color="#f8fafc", fontsize=6.4, ha="center", va="center", fontweight="bold", zorder=3.5)

    # PCB (Z = -7.4 .. -6.2)
    ax3.add_patch(Rectangle((-19.64, -7.40), 19.64 + 21.71, 1.20,
                            fc="#0b4f6c", ec="#082f49", lw=1.0, zorder=3.2))
    ax3.text(-1.0, -6.8, "PCB 1.20 mm", color="#e0f2fe", fontsize=5.8, ha="center", va="center", fontweight="bold", zorder=3.6)

    # USB-C a la derecha (3:00): X'=[15.4, 23.0], Z=[-10.64, -6.58]
    ax3.add_patch(Rectangle((15.40, -10.64), 7.60, 4.06,
                            fc="#94a3b8", ec="#0f172a", lw=1.0, zorder=3.5))
    ax3.text(19.2, -8.61, "USB-C", color="#0f172a", fontsize=5.5, ha="center", va="center", fontweight="bold", zorder=3.7)

    # Separador M2 izquierdo (9:00): X'=-17.75, Z=[-10.90, -7.40]
    ax3.add_patch(Rectangle((-17.75 - 1.75, -10.90), 3.50, 3.50,
                            fc="#f59e0b", ec="#78350f", lw=0.9, zorder=3.4))
    # Tornillo M2 simbólico
    ax3.add_patch(Rectangle((-17.75 - 0.9, z_cov_a_bot), 1.80, z_cov_a_bot * -1 - 7.40,
                            fc="#64748b", ec="#0f172a", lw=0.5, alpha=0.55, zorder=3.3))

    # Proyección altavoz + BAT MX1.25
    ax3.add_patch(Rectangle((-17.20, -10.80), 5.20, 3.40, fc="#fef3c7", ec="#b45309", lw=0.8, zorder=3.3))
    ax3.text(-14.6, -9.1, "BAT", color="#78350f", fontsize=5.3, ha="center", va="center", fontweight="bold", zorder=3.5)
    ax3.add_patch(Rectangle((-5.0, -10.10), 10.0, 2.70, fc="#d6d3d1", ec="#57514e", lw=0.75, ls="--", zorder=3.1))
    ax3.text(0.0, -8.75, "Altavoz / comp.", color="#292524", fontsize=5.3, ha="center", va="center", zorder=3.5)

    # Proyección Header 2x10 (6:00, detrás del plano): Z=[-12.95, -7.40]
    ax3.add_patch(Rectangle((-6.33, -12.95), 12.43, 5.55,
                            fc="#fecaca", ec="#dc2626", lw=1.0, ls="--", alpha=0.55, zorder=3.0))
    ax3.text(0.0, -11.90, "Proy. pines 2×10 (-12.95)", color="#7f1d1d", fontsize=4.9, ha="center", va="center", fontweight="bold", zorder=3.6)

    # LiPo 4.0 mm (Config A) — no pisa pines en XY, por lo que va desde Z = -11.10 a -15.10
    ax3.add_patch(Rectangle((-15.0, z_lipo_a_bot), 30.0, LIPO_40_T,
                            fc="#22c55e", ec="#15803d", lw=1.3, alpha=0.38, zorder=3.5))
    ax3.text(0.0, -13.95, "LiPo 402030 (4.0 mm, Config. A) — no pisa el header 2×10 en planta",
             color="#14532d", fontsize=5.1, ha="center", va="center", fontweight="bold", zorder=3.8)

    # Tapa trasera Config. A
    ax3.add_patch(Rectangle((-CASE_R, z_cov_a_bot), CASE_OD, BACK_COVER_T,
                            fc="#94a3b8", ec="#0f172a", lw=1.2, zorder=2.6))
    ax3.text(0.0, z_cov_a_bot + BACK_COVER_T / 2.0, "Tapa trasera Config. A (1.6 mm) + tornillos M2",
             color="#0f172a", fontsize=5.5, ha="center", va="center", fontweight="bold", zorder=3.8)

    # Contorno fantasma Config. B (LiPo 4 mm apilada debajo de los pines intactos)
    ax3.add_patch(Rectangle((-CASE_R, z_cov_b_bot), CASE_OD, z_cov_a_bot - z_cov_b_bot,
                            fc="#dbeafe", ec="#1d4ed8", lw=1.2, ls="--", alpha=0.45, zorder=1.8))
    ax3.text(0.0, (z_cov_b_bot + z_cov_a_bot) / 2.0, "Extensión Config. B (+2.1 mm): LiPo 403030 debajo de pines 2×10 intactos",
             color="#1e3a8a", fontsize=5.3, ha="center", va="center", fontweight="bold", zorder=3.8)

    # Cotas verticales de stack-up
    draw_dim_v(ax3, z_cov_a_bot, z_top, 28.5, f"Config. A\n{TOTAL_Z_CONFIG_A:.1f} mm", ext_x=CASE_R, color="#15803d", fs=6.8, text_offset=0.9, rot=0)
    draw_dim_v(ax3, z_cov_b_bot, z_top, -29.0, f"Config. B\n{TOTAL_Z_CONFIG_B:.1f} mm", ext_x=-CASE_R, color="#1d4ed8", fs=6.8, text_offset=-0.9, rot=0)
    draw_dim_v(ax3, -10.90, 0.0, 25.0, "10.9", ext_x=19.2, color="#475569", fs=6.0, text_offset=0.5)
    # Cota USB-C externo
    draw_dim_h(ax3, -CASE_R, CASE_R, 3.6, f"Ø Exterior caja: {CASE_OD:.1f} mm", ext_y=z_top, text_offset=0.6)

    # Nota de variante 3 mm
    ax3.text(0.0, -22.2, "Con LiPo de 3.0 mm (ej. 303030) sin pines 2×10: espesor total = 16.3 mm  •  Con LiPo 5.0 mm (503035) sobre pines: 20.4 mm",
             ha="center", va="center", fontsize=6.6, color="#334155",
             bbox=dict(boxstyle="round,pad=0.25", fc="#ffffff", ec="#94a3b8", lw=0.7))

    # Etiqueta orientación
    ax3.text(-21.5, -19.8, "← 9:00", fontsize=6.5, color="#475569", fontweight="bold", ha="center")
    ax3.text(21.5, -19.8, "3:00 (USB-C) →", fontsize=6.5, color="#c2410c", fontweight="bold", ha="center")

    ax3.set_xlim(-39.5, 40.5)
    ax3.set_ylim(-24.8, 7.8)
    ax3.set_xlabel("X' (mm) — corte eje 9:00 ↔ 3:00", fontsize=7.5, color="#475569")
    ax3.set_ylabel("Z (mm)", fontsize=7.5, color="#475569")

    # ------------------------------------------------------------------
    # PANEL 4: DETALLE RIEL APPLE WATCH 44/45/49 mm (ESCALA AMPLIADA)
    # ------------------------------------------------------------------
    ax4 = fig.add_subplot(gs[1, 1])
    setup_cad_ax(ax4, "4. DETALLE RIEL APPLE WATCH 44/45/49 mm (AMPLIADO ~4×)", "Perfil deslizable directo para impresión FDM (Bambu Lab X1C, boquilla 0.4 mm)")

    # Perfil transversal del asa en plano (Y' horizontal = dirección radial hacia afuera, Z vertical = espesor del asa)
    # Pared interior empieza en Y'=0 (= 24.80 mm desde el centro) y termina en Y'=4.70 mm (= 29.50 mm)
    # Altura del asa: Z = -4.60 .. +1.60 (6.20 mm total, centrado con el perfil del lug)
    # Geometría en forma de "C" con ranura interior en forma de "T"/cuello estrecho:
    # Exterior boca derecha (Y' = 4.70): abertura para cuello del conector (2.65 mm alto)
    # Interior cavidad (Y' = 1.50 .. 3.55): aloja el labio/bulbo redondeado de la correa Apple Watch
    lug_profile = [
        (0.00, -4.60),   # base muñeca int
        (4.70, -4.60),   # base muñeca ext
        (4.70, -2.55),   # labio inferior ext
        (3.55, -2.55),   # cuello inf
        (3.55, -3.15),   # cámara retención inf
        (1.50, -3.15),   # fondo cavidad inf
        (1.50,  0.15),   # fondo cavidad sup (alto interno = 3.30 mm)
        (3.55,  0.15),   # cámara retención sup
        (3.55, -0.45),   # cuello sup
        (4.70, -0.45),   # labio superior ext
        (4.70,  1.60),   # techo ext
        (0.00,  1.60),   # techo int (unión al cuello del reloj)
    ]
    ax4.add_patch(Polygon(lug_profile, closed=True, fc="#cbd5e1", ec="#0f172a", lw=1.6, hatch="///", alpha=0.88, zorder=2))

    # Conector deslizable metálico de la correa Apple Watch (ilustrativo en azul)
    band_profile = [
        (1.75, -2.95),
        (3.35, -2.95),
        (3.35, -2.35),
        (6.40, -2.35),
        (6.40, -0.65),
        (3.35, -0.65),
        (3.35, -0.05),
        (1.75, -0.05),
    ]
    ax4.add_patch(Polygon(band_profile, closed=True, fc="#38bdf8", ec="#0369a1", lw=1.2, alpha=0.65, zorder=3))
    # Cuerpo flexible de la correa saliendo hacia la derecha
    ax4.add_patch(FancyBboxPatch((6.40, -2.55), 3.10, 2.10,
                                 boxstyle="round,pad=0,rounding_size=0.45",
                                 fc="#0284c7", ec="#0c4a6e", lw=1.0, alpha=0.55, zorder=2.8))
    ax4.text(7.95, -1.50, "Correa\nApple\nWatch", color="#082f49", fontsize=6.4, fontweight="bold", ha="center", va="center", zorder=3.5)

    # Muesca del pestillo central (retenedor del botón de la correa)
    ax4.add_patch(Rectangle((2.00, -3.55), 1.15, 0.40, fc="#dc2626", ec="#7f1d1d", lw=0.8, zorder=3.4))
    ax4.text(2.58, -1.50, "Bulbo\nlug", color="#0c4a6e", fontsize=5.8, fontweight="bold", ha="center", va="center", zorder=3.5)

    # Líneas guía de capas de impresión FDM (horizontales -> eje Z de la impresora!)
    for ly in np.linspace(-4.2, 1.2, 8):
        ax4.plot([0.15, 1.35], [ly, ly], color="#64748b", lw=0.35, alpha=0.6, zorder=2.5)

    # Cotas ampliadas
    draw_dim_h(ax4, 0.0, 4.70, 2.45, "4.70 mm", ext_y=1.60, color="#0f172a", fs=7.2, text_offset=0.22)
    draw_dim_h(ax4, 1.50, 3.55, -5.55, "2.05", ext_y=-3.15, color="#1d4ed8", fs=6.8, text_offset=-0.22)
    draw_dim_v(ax4, -4.60, 1.60, -0.95, "6.20\nmm", ext_x=0.0, color="#0f172a", fs=7.0, text_offset=-0.25, rot=0)
    draw_dim_v(ax4, -3.15, 0.15, 0.65, "3.30", ext_x=1.50, color="#0369a1", fs=6.2, text_offset=0.10, rot=0)
    draw_dim_v(ax4, -2.55, -0.45, 5.45, "2.10\n(boca)", ext_x=4.70, color="#c2410c", fs=6.0, text_offset=0.18, rot=0)

    # Callouts clave de diseño FDM
    draw_callout(ax4, (2.58, -3.55), (4.35, -5.85),
                 "Muesca central pestillo\n2.4 × 0.85 mm (bloquea la correa)", ec="#dc2626", color="#7f1d1d", ha="left", fs=6.4)
    draw_callout(ax4, (1.60, 0.05), (5.05, 1.80),
                 "Holgura FDM:\n+0.15 a +0.20 mm\n(probar cupón de ajuste)", ec="#0369a1", color="#0c4a6e", ha="left", fs=6.3)

    # Nota de fabricación en Bambu Lab X1C
    ax4.text(
        4.15, 3.85,
        "Recomendación Bambu Lab X1C: imprimir en PETG o ASA (mejor flexión y resistencia al sudor que PLA).\n"
        "Boquilla 0.4 mm • capa 0.12 mm • 4 paredes • cupón previo de prueba para clavar el deslizamiento del riel.",
        ha="center", va="center", fontsize=6.25, color="#1e293b",
        bbox=dict(boxstyle="round,pad=0.25", fc="#fefce8", ec="#ca8a04", lw=0.8)
    )

    ax4.set_xlim(-2.4, 10.7)
    ax4.set_ylim(-7.3, 5.0)
    ax4.set_xlabel("Profundidad radial desde borde caja (mm)", fontsize=7.5, color="#475569")
    ax4.set_ylabel("Altura / eje Z (mm)", fontsize=7.5, color="#475569")

    # ------------------------------------------------------------------
    # CAJETÍN INFERIOR / NOTA DE SEGURIDAD (2 líneas centradas)
    # ------------------------------------------------------------------
    fig.text(
        0.5, 0.044,
        "ALERTA DE SEGURIDAD (ESQUEMÁTICO OFICIAL): El cargador integrado U1 es un ETA6098 con R8 = 82 kΩ (carga rápida hasta ~2 A).\n"
        "NO usar pilas botón CR2032 ni LIR2032/LIR2450 (riesgo grave de sobrecalentamiento/explosión). Usar batería LiPo 3.7 V con protección PCM/BMS y conector MX1.25 2P (recomendado subir R8 a ≥ 330–470 kΩ si ≤ 400 mAh).",
        ha="center", va="center", fontsize=7.9, color="#991b1b", fontweight="bold",
        bbox=dict(boxstyle="round,pad=0.38", fc="#fef2f2", ec="#dc2626", lw=1.0)
    )

    fig.text(
        0.975, 0.011,
        "Archivos generados: watch_case_2d_blueprint.png • .svg • watch_case_2d_1to1.dxf (escala 1:1 mm)  |  Firmware ESP-IDF sin modificar  |  Rev. 0.1 Prototipo 2D",
        ha="right", va="center", fontsize=7.2, color="#475569"
    )

    png_path = os.path.join(OUT_DIR, "watch_case_2d_blueprint.png")
    svg_path = os.path.join(OUT_DIR, "watch_case_2d_blueprint.svg")
    fig.savefig(png_path, dpi=300)
    fig.savefig(svg_path)
    plt.close(fig)
    print(f"OK PNG: {png_path} ({os.path.getsize(png_path):,} bytes)")
    print(f"OK SVG: {svg_path} ({os.path.getsize(svg_path):,} bytes)")


# ==============================================================================
# 4. EXPORTACIÓN DXF 1:1 REAL (mm) CON CAPAS SEPARADAS
# ==============================================================================

def add_dxf_rect(msp, x0, y0, x1, y1, layer):
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})

def generate_dxf():
    doc = ezdxf.new("R2010")
    doc.units = units.MM

    layers = [
        ("CASE_OUTER",      7),   # blanco/negro
        ("APPLE_LUGS",      5),   # azul
        ("GLASS_AND_AA",    4),   # cyan
        ("PCB_ROTATED",     2),   # amarillo
        ("COMPONENTS",      1),   # rojo
        ("M2_STANDOFFS",   30),   # naranja
        ("BATTERY_OPTIONS", 3),   # verde
        ("SECTION_Z",       6),   # magenta
        ("ANNOTATIONS",     8),   # gris
    ]
    for name, color in layers:
        doc.layers.add(name, color=color)

    msp = doc.modelspace()

    # ----- VISTA 1: FRONTAL (origen en 0, 0) -----
    msp.add_circle((0, 0), radius=CASE_R, dxfattribs={"layer": "CASE_OUTER"})
    msp.add_circle((0, 0), radius=GLASS_R + GLASS_CLEARANCE, dxfattribs={"layer": "GLASS_AND_AA"})
    msp.add_circle((0, 0), radius=GLASS_R, dxfattribs={"layer": "GLASS_AND_AA"})
    msp.add_circle((0, 0), radius=AA_R, dxfattribs={"layer": "GLASS_AND_AA"})

    y_join = math.sqrt(CASE_R**2 - (LUG_NECK_W / 2.0)**2)
    for sy in (1.0, -1.0):
        y0 = LUG_BAR_Y_IN if sy > 0 else -LUG_BAR_Y_OUT
        y1 = LUG_BAR_Y_OUT if sy > 0 else -LUG_BAR_Y_IN
        add_dxf_rect(msp, -LUG_NECK_W / 2.0, sy * y_join, LUG_NECK_W / 2.0, sy * LUG_BAR_Y_IN, "APPLE_LUGS")
        add_dxf_rect(msp, -LUG_WIDTH / 2.0, y0, LUG_WIDTH / 2.0, y1, "APPLE_LUGS")
        yr = sy * (LUG_BAR_Y_IN + (LUG_BAR_Y_OUT - LUG_BAR_Y_IN) * 0.52)
        add_dxf_rect(msp, -LATCH_NOTCH_W / 2.0, yr - 0.55, LATCH_NOTCH_W / 2.0, yr + 0.55, "APPLE_LUGS")

    # Apertura USB-C (3:00) y MIC (~4:40)
    add_dxf_rect(msp, CASE_R - 2.6, -USB_SLOT_H / 2.0, CASE_R + 0.4, USB_SLOT_H / 2.0, "COMPONENTS")
    mx, my = box_center(ROT_COMP["MIC"])
    mlen = math.hypot(mx, my)
    msp.add_circle((mx / mlen * (CASE_R - 0.8), my / mlen * (CASE_R - 0.8)), radius=MIC_HOLE_D / 2.0, dxfattribs={"layer": "COMPONENTS"})

    pb = ROT_COMP["PCB"]
    add_dxf_rect(msp, pb[0], pb[2], pb[1], pb[3], "PCB_ROTATED")
    for k, b in ROT_COMP.items():
        if k in ("PCB", "LCD_ASSY"):
            continue
        add_dxf_rect(msp, b[0], b[2], b[1], b[3], "COMPONENTS")
    for n, x, y in ROT_STANDOFFS:
        msp.add_circle((x, y), radius=STANDOFF_OD / 2.0, dxfattribs={"layer": "M2_STANDOFFS"})
        msp.add_circle((x, y), radius=1.0, dxfattribs={"layer": "M2_STANDOFFS"})
    msp.add_text("VISTA FRONTAL 1:1 (USB-C 3:00)", height=2.2, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((-24, 34))

    # ----- VISTA 2: TRASERA INTERNA + BATERÍAS (offset X = +75 mm) -----
    ox2 = 75.0
    msp.add_circle((ox2, 0), radius=CASE_R, dxfattribs={"layer": "CASE_OUTER"})
    msp.add_circle((ox2, 0), radius=CASE_R - WALL_RADIAL, dxfattribs={"layer": "CASE_OUTER"})
    add_dxf_rect(msp, ox2 - pb[1], pb[2], ox2 - pb[0], pb[3], "PCB_ROTATED")
    for k, b in ROT_COMP.items():
        if k in ("PCB", "LCD_ASSY"):
            continue
        add_dxf_rect(msp, ox2 - b[1], b[2], ox2 - b[0], b[3], "COMPONENTS")
    for n, x, y in ROT_STANDOFFS:
        msp.add_circle((ox2 - x, y), radius=STANDOFF_OD / 2.0, dxfattribs={"layer": "M2_STANDOFFS"})
    # Baterías
    add_dxf_rect(msp, ox2 - LIPO_402030[1], LIPO_402030[2], ox2 - LIPO_402030[0], LIPO_402030[3], "BATTERY_OPTIONS")
    add_dxf_rect(msp, ox2 - LIPO_403030[1], LIPO_403030[2], ox2 - LIPO_403030[0], LIPO_403030[3], "BATTERY_OPTIONS")
    msp.add_circle((ox2, LIR2032_CENTER[1]), radius=LIR2032_R, dxfattribs={"layer": "BATTERY_OPTIONS"})
    msp.add_text("VISTA TRASERA + BATERIAS 1:1", height=2.2, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((ox2 - 24, 34))

    # ----- VISTA 3: CORTE LATERAL Z (offset X = +150 mm) -----
    ox3 = 150.0
    add_dxf_rect(msp, ox3 - CASE_R, -16.70, ox3 + CASE_R, BEZEL_LIP, "SECTION_Z")
    add_dxf_rect(msp, ox3 - CASE_R, -18.80, ox3 + CASE_R, -16.70, "SECTION_Z")
    add_dxf_rect(msp, ox3 - GLASS_R, -GLASS_THICK, ox3 + GLASS_R, 0.0, "GLASS_AND_AA")
    add_dxf_rect(msp, ox3 - 19.64, -7.40, ox3 + 21.71, -6.20, "PCB_ROTATED")
    add_dxf_rect(msp, ox3 + 15.40, -10.64, ox3 + 23.00, -6.58, "COMPONENTS")
    add_dxf_rect(msp, ox3 - 6.33, -12.95, ox3 + 6.10, -7.40, "COMPONENTS")
    add_dxf_rect(msp, ox3 - 15.0, -15.10, ox3 + 15.0, -11.10, "BATTERY_OPTIONS")
    msp.add_text("CORTE LATERAL Z 1:1 (A=17.3 / B=19.4 mm)", height=2.2, dxfattribs={"layer": "ANNOTATIONS"}).set_placement((ox3 - 26, 6))

    dxf_path = os.path.join(OUT_DIR, "watch_case_2d_1to1.dxf")
    doc.saveas(dxf_path)
    print(f"OK DXF: {dxf_path} ({os.path.getsize(dxf_path):,} bytes)")


if __name__ == "__main__":
    generate_blueprint()
    generate_dxf()
