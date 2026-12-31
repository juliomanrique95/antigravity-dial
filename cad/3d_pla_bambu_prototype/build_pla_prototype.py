"""
Prototipo FDM en PLA (Bambu Lab X1 Carbon, boquilla 0.4 mm)
Arquitectura modular de 3 piezas + teclas cautivas con altura libre de 20.50 mm
(batería del usuario: 20.0 mm desde la cara frontal de la pantalla hasta el fondo).

Piezas generadas en cad/3d_pla_bambu_prototype/ (todas STL orientadas con Z_min = 0):
  1. case_body_pla.stl              (cuerpo principal + riel OFICIAL Apple R32 pág. 210)
  2. battery_spacer_ring_20mm_pla.stl (3.ª pieza: anillo adaptador 20.5 mm + 3 columnas M2)
  3. back_cover_pla.stl             (tapa trasera plana compatible con/sin anillo)
  4. buttons_pwr_boot_pla.stl       (teclas PWR y BOOT cautivas, planas sin soportes)
  + watch_3piece_pla_assembly.step  (ensamblaje completo editable)
  + render_pla_3piece.png           (lámina de verificación: explosiva + corte YZ 20.50 mm)

NO modifica ningún archivo del firmware ESP-IDF ni sobrescribe cad/3d_uv_case/.
"""

from __future__ import annotations

import math
import os

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import trimesh
import vtk
from build123d import (
    Align,
    BuildPart,
    BuildSketch,
    Circle,
    Compound,
    FontStyle,
    Locations,
    Mode,
    Plane,
    Polygon,
    Pos,
    Rectangle,
    RectangleRounded,
    Rot,
    SlotOverall,
    Text,
    chamfer,
    export_step,
    export_stl,
    extrude,
    fillet,
)

# ==============================================================================
# 1. PARÁMETROS FDM PLA (0.4 mm NOZZLE, BAMBU LAB X1C)
# ==============================================================================

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\3d_pla_bambu_prototype"
os.makedirs(OUT_DIR, exist_ok=True)

# Placa Waveshare ESP32-S3-Touch-LCD-1.46 (orientación nativa 0°, vidrio estándar)
GLASS_OD = 44.77
GLASS_R = GLASS_OD / 2.0
GLASS_THICK = 1.60

# Tolerancias FDM PLA 0.4 mm
PLA_CLR = 0.22                # Holgura general de encaje entre piezas / botones
PLA_GLASS_CLR = 0.25          # Holgura radial vidrio -> Ø45.27 mm
PLA_LUG_CLR = 0.18            # Holgura por lado en perfil oficial Apple Watch

# Cuerpo principal squircle / cushion
SQ_W = 50.60
SQ_H = 50.60
SQ_R = 16.50
BODY_Z_BOT = -16.80
BODY_Z_TOP = 0.20

# Bisel circular adaptado a 0.4 mm (72 dientes × 0.55 mm)
BEZEL_Z_BOT = 0.10
BEZEL_Z_TOP = 1.30
BEZEL_OUT_R = 22.60
BEZEL_IN_R = 19.00
KNURL_COUNT = 72
KNURL_R_IN = 20.55
KNURL_R_OUT = 22.55
KNURL_W = 0.55
KNURL_Z_BOT = 0.72

# Cavidades internas
GLASS_SEAT_R = GLASS_R + PLA_GLASS_CLR   # 22.635 (Ø45.27 mm)
GLASS_SEAT_Z = -1.75
CAVITY_W = 44.60
CAVITY_H = 44.60
CAVITY_R = 14.00
CAVITY_Z_BOT = -12.20
COVER_RECESS_Z_BOT = -16.95

# Periféricos nativos (STEP oficial)
USB_C_CENTER_Z = -8.61
USB_C_EXT_W = 12.80
USB_C_EXT_H = 6.60
USB_C_INT_W = 9.90
USB_C_INT_H = 4.90

PWR_POS = (14.32, 9.92, -8.10)
BOOT_POS = (14.72, -10.20, -8.10)

M2_STANDOFFS = [
    (0.00, 17.75),
    (12.00, -14.95),
    (-11.54, -15.45),
]
M2_HOLE_R = 1.225             # Ø2.45 mm pasante en PLA
M2_CBORE_R = 2.25             # Ø4.50 mm cabeza avellanada
M2_Z_TOP = -10.90             # tope de separadores de latón H3.5

# Mecanismo OFICIAL Apple Watch R32 pág. 210 (49 mm / compatible 44-46 mm) recalibrado a PLA +0.18/lado
APPLE_LUG_DEPTH = 4.88
LUG_Y_IN = 22.00
LUG_Y_OUT_MAX = 28.80
LUG_Y_NOSE = LUG_Y_OUT_MAX - APPLE_LUG_DEPTH  # 23.92 mm

LUG_Z_TOP = -12.40
LUG_Z_BOT = -18.75
SLOT_Z_CENTER = -15.55

# Nominal Apple (pág. 210) + 0.18 mm/lado -> 3.57 mm máx -> 3.11 mm boca exterior
APPLE_BASE_D_Z = [
    (0.00, 0.550), (0.20, 0.920), (0.40, 1.160), (0.60, 1.320), (0.80, 1.440),
    (1.00, 1.510), (1.20, 1.570), (1.40, 1.595), (1.60, 1.605), (2.00, 1.600),
    (2.40, 1.575), (2.80, 1.540), (3.20, 1.505), (3.60, 1.470), (4.00, 1.435),
    (4.40, 1.400), (4.65, 1.375), (5.80, 1.375),
]
APPLE_PROFILE_D_Z_PLA = [(d, hz + PLA_LUG_CLR) for d, hz in APPLE_BASE_D_Z]

APPLE_MIDLINE_DROPS = [
    (0.00, 0.00), (11.00, 0.00), (12.00, 0.58), (13.00, 0.85), (14.00, 1.20),
    (15.00, 1.65), (16.00, 2.22), (17.00, 2.95), (17.83, 3.87),
]

LATCH_POCKET_W = 5.65
LATCH_POCKET_D = 2.45
LATCH_POCKET_POS = 1.01 + 1.005     # 2.015 mm desde nariz -> Y = ±25.935 mm
LATCH_POCKET_DEPTH = 0.65
USLOT_W = 0.55                      # Ranura en U para boquilla 0.4 mm (no se fusiona!)

# Teclas laterales cautivas
BTN_SLOT_W = 6.60
BTN_SLOT_H = 3.00
BTN_CAP_W = BTN_SLOT_W - 2 * PLA_CLR   # 6.16 mm
BTN_CAP_H = BTN_SLOT_H - 2 * PLA_CLR   # 2.56 mm
BTN_FLANGE_W = 8.40
BTN_FLANGE_H = 4.60

# Anillo adaptador 3.ª pieza (altura libre total = 20.50 mm desde Z=0)
RING_OUT_W = CAVITY_W - 2 * PLA_CLR    # 44.16 mm (Y ∈ [-22.08, +22.08], 1.84 mm libre de rieles!)
RING_OUT_H = CAVITY_H - 2 * PLA_CLR
RING_OUT_R = CAVITY_R - PLA_CLR        # 13.78 mm
RING_Z_BOT = -20.50                    # Fondo interno exacto de la tapa = 20.50 mm desde pantalla!
RING_Z_COLLAR_TOP = -14.80             # Entra 2.0 mm dentro de case_body_pla (Z ∈ [-16.80, -14.80])
RING_IN_W = 39.40
RING_IN_H = 39.40
RING_IN_R = 11.40
RING_STEP_W = 40.40                    # Escalón hembra inferior para centrar la tapa
RING_STEP_H = 40.40
RING_STEP_R = 11.90
RING_STEP_Z_TOP = -19.50

# Tapa trasera plana
COVER_T = 1.60
COVER_Z_BOT = RING_Z_BOT - COVER_T     # -22.10 mm
COVER_LIP_W = RING_STEP_W - 2 * PLA_CLR  # 39.96 mm
COVER_LIP_H = RING_STEP_H - 2 * PLA_CLR
COVER_LIP_R = RING_STEP_R - PLA_CLR      # 11.68 mm
COVER_LIP_IN_W = 37.60
COVER_LIP_IN_H = 37.60
COVER_LIP_IN_R = 10.50
COVER_LIP_Z_TOP = -19.55

STL_TOL = 0.015
STL_ANG_TOL = 0.04


# ==============================================================================
# 2. UTILIDADES DE GEOMETRÍA
# ==============================================================================

def make_apple_profile_pla(sign_y: float):
    s = sign_y
    pts = [(s * (LUG_Y_NOSE + d), SLOT_Z_CENTER + hz) for d, hz in reversed(APPLE_PROFILE_D_Z_PLA)]
    pts += [(s * (LUG_Y_NOSE + d), SLOT_Z_CENTER - hz) for d, hz in APPLE_PROFILE_D_Z_PLA]
    return pts


def make_apple_midline_housing(sign_y: float):
    s = sign_y
    pts = [(-18.50, s * LUG_Y_IN)]
    for ax, dy in reversed(APPLE_MIDLINE_DROPS):
        if ax != 0.0:
            pts.append((-ax, s * (LUG_Y_OUT_MAX - dy)))
    pts.append((0.0, s * LUG_Y_OUT_MAX))
    for ax, dy in APPLE_MIDLINE_DROPS:
        if ax != 0.0:
            pts.append((ax, s * (LUG_Y_OUT_MAX - dy)))
    pts.append((18.50, s * LUG_Y_IN))
    return pts


def cut_apple_release_pla(sign_y: float):
    s = sign_y
    y_latch = s * (LUG_Y_NOSE + LATCH_POCKET_POS)
    z_floor = SLOT_Z_CENTER - (1.605 + PLA_LUG_CLR)   # -17.335 mm
    z_pbot = z_floor - LATCH_POCKET_DEPTH             # -17.985 mm

    with BuildSketch(Plane.XY.offset(z_pbot)) as sk_p:
        with Locations((0.0, y_latch)):
            SlotOverall(LATCH_POCKET_W, LATCH_POCKET_D)
    extrude(to_extrude=sk_p.sketch, amount=LATCH_POCKET_DEPTH + 0.18, mode=Mode.SUBTRACT)

    y_inner_hinge = s * (LUG_Y_NOSE + 0.65)
    y_outer_cut = s * (LUG_Y_NOSE + 3.72)
    y_mid_leg = (y_inner_hinge + y_outer_cut) / 2.0
    leg_len = abs(y_outer_cut - y_inner_hinge)
    x_leg = LATCH_POCKET_W / 2.0 + USLOT_W / 2.0 + 0.30   # 3.40 mm -> cero tangent pinch!

    with BuildSketch(Plane.XY.offset(LUG_Z_BOT - 0.35)) as sk_u:
        with Locations((-x_leg, y_mid_leg)):
            Rectangle(USLOT_W, leg_len)
        with Locations((x_leg, y_mid_leg)):
            Rectangle(USLOT_W, leg_len)
        with Locations((0.0, y_outer_cut - s * (USLOT_W / 2.0))):
            Rectangle(2 * x_leg + USLOT_W, USLOT_W)
    extrude(to_extrude=sk_u.sketch, amount=(z_floor - LUG_Z_BOT) + 0.45, mode=Mode.SUBTRACT)

    # Relieve táctil cápsula exterior (0.25 mm)
    with BuildSketch(Plane.XY.offset(LUG_Z_BOT - 0.25)) as sk_b:
        with Locations((0.0, y_latch)):
            SlotOverall(4.80, 1.85)
    extrude(to_extrude=sk_b.sketch, amount=0.30, mode=Mode.ADD)


def cut_curved_acoustic_grille_pla(center_deg: float, rows_counts, r_vals):
    with BuildSketch(Plane.XY.offset(-6.0)) as sk_h:
        for r_cur, cnt in zip(rows_counts, r_vals) if False else zip(r_vals, rows_counts):
            d_ang = math.degrees(1.45 / r_cur)
            for i in range(cnt):
                ang = math.radians(center_deg + (i - (cnt - 1) / 2.0) * d_ang)
                with Locations((r_cur * math.cos(ang), r_cur * math.sin(ang))):
                    Circle(0.45)  # Ø0.90 mm para boquilla 0.4 mm PLA
    extrude(to_extrude=sk_h.sketch, amount=8.0, mode=Mode.SUBTRACT)


# ==============================================================================
# 3. CONSTRUCTORES DE LAS 4 PIEZAS EN COORDENADAS DE ENSAMBLAJE
# ==============================================================================

def build_case_body_pla():
    print("[1/4] Construyendo case_body_pla (tolerancias PLA 0.4 mm + riel OFICIAL Apple)...")
    with BuildPart() as body:
        with BuildSketch(Plane.XY.offset(BODY_Z_BOT)):
            RectangleRounded(SQ_W, SQ_H, SQ_R)
        extrude(amount=BODY_Z_TOP - BODY_Z_BOT)

        top_e = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BODY_Z_TOP) < 0.05)
        bot_e = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BODY_Z_BOT) < 0.05)
        fillet(top_e, radius=2.10)
        fillet(bot_e, radius=1.30)

        # Ranura ecuatorial sutil (0.45 × 0.35 mm para FDM)
        with BuildSketch(Plane.XY.offset(-4.42)):
            RectangleRounded(SQ_W + 1.0, SQ_H + 1.0, SQ_R + 0.5)
            RectangleRounded(SQ_W - 0.70, SQ_H - 0.70, SQ_R - 0.35, mode=Mode.SUBTRACT)
        extrude(amount=0.45, mode=Mode.SUBTRACT)

        # Guardas curvas OFICIALES Apple Watch
        for sy in (1.0, -1.0):
            with BuildSketch(Plane.XY.offset(LUG_Z_BOT)):
                Polygon(*make_apple_midline_housing(sy), align=None)
            extrude(amount=LUG_Z_TOP - LUG_Z_BOT)

        lug_bot_e = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - LUG_Z_BOT) < 0.05)
        try:
            chamfer(lug_bot_e, length=0.60)
        except Exception:
            pass

        # Bisel circular estriado (72 dientes × 0.55 mm) + rehaut
        with BuildSketch(Plane.XY.offset(BEZEL_Z_BOT)):
            Circle(BEZEL_OUT_R)
            Circle(BEZEL_IN_R, mode=Mode.SUBTRACT)
        extrude(amount=BEZEL_Z_TOP - BEZEL_Z_BOT)

        bz_out = body.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05 and e.bounding_box().size.X > BEZEL_OUT_R * 1.8
        )
        chamfer(bz_out, length=0.40)
        bz_in = body.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05 and e.bounding_box().size.X < BEZEL_IN_R * 2.15
        )
        chamfer(bz_in, length=0.60)

        knurl_r_mid = (KNURL_R_IN + KNURL_R_OUT) / 2.0
        with BuildSketch(Plane.XY.offset(KNURL_Z_BOT)):
            for k in range(KNURL_COUNT):
                ang = k * (360.0 / KNURL_COUNT)
                rad = math.radians(ang)
                with Locations((knurl_r_mid * math.cos(rad), knurl_r_mid * math.sin(rad))):
                    with Locations(Rot(0, 0, ang)):
                        Rectangle(KNURL_R_OUT - KNURL_R_IN + 0.30, KNURL_W)
        extrude(amount=BEZEL_Z_TOP - KNURL_Z_BOT + 0.25, mode=Mode.SUBTRACT)

        # Cavidades internas
        with BuildSketch(Plane.XY.offset(GLASS_SEAT_Z)):
            Circle(GLASS_SEAT_R)
        extrude(amount=0.00 - GLASS_SEAT_Z, mode=Mode.SUBTRACT)

        with BuildSketch(Plane.XY.offset(GLASS_SEAT_Z)):
            Circle(BEZEL_IN_R)
        extrude(amount=BEZEL_Z_TOP + 2.0 - GLASS_SEAT_Z, mode=Mode.SUBTRACT)

        with BuildSketch(Plane.XY.offset(COVER_RECESS_Z_BOT)):
            RectangleRounded(CAVITY_W, CAVITY_H, CAVITY_R)
        extrude(amount=GLASS_SEAT_Z - COVER_RECESS_Z_BOT, mode=Mode.SUBTRACT)

        # Bolsillo FPC LCD / USB-C
        with BuildSketch(Plane.XY.offset(CAVITY_Z_BOT)):
            with Locations((0, -21.2)):
                RectangleRounded(12.6, 4.6, 1.5)
        extrude(amount=GLASS_SEAT_Z - CAVITY_Z_BOT, mode=Mode.SUBTRACT)

        # Rieles OFICIALES Apple Watch (+0.18 mm/lado PLA) + botón de liberación U-slot 0.55 mm
        for sy in (1.0, -1.0):
            with BuildSketch(Plane.YZ.offset(-20.0)):
                Polygon(*make_apple_profile_pla(sy), align=None)
            extrude(amount=40.0, mode=Mode.SUBTRACT)
            cut_apple_release_pla(sy)

        # Alivio central superior guarda 6:00 para enchufes USB-C gruesos
        with BuildSketch(Plane.XY.offset(-12.80)):
            with Locations((0, -26.5)):
                RectangleRounded(15.2, 6.2, 1.5)
        extrude(amount=1.20, mode=Mode.SUBTRACT)

        # Cajera y paso USB-C en 6:00
        with BuildSketch(Plane.XZ.offset(23.40)):
            with Locations((0, USB_C_CENTER_Z)):
                SlotOverall(USB_C_EXT_W, USB_C_EXT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XZ.offset(19.00)):
            with Locations((0, USB_C_CENTER_Z)):
                SlotOverall(USB_C_INT_W, USB_C_INT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)

        # Botones laterales derechos
        for bx, by, bz in (PWR_POS, BOOT_POS):
            with BuildSketch(Plane.YZ.offset(21.0)):
                with Locations((by, bz)):
                    SlotOverall(BTN_SLOT_W, BTN_SLOT_H)
            extrude(amount=7.0, mode=Mode.SUBTRACT)

        # Rejillas acústicas Ø0.90 mm (10:30 5-7-5 y 7:30 3-5-3 MIC)
        cut_curved_acoustic_grille_pla(135.0, [5, 7, 5], [23.60, 24.75, 25.90])
        cut_curved_acoustic_grille_pla(-135.0, [3, 5, 3], [23.60, 24.75, 25.90])
        with BuildSketch(Plane.XY.offset(-9.2)):
            with Locations((-16.3, -15.0)):
                with Locations(Rot(0, 0, -45.0)):
                    Rectangle(7.6, 2.4)
        extrude(amount=3.5, mode=Mode.SUBTRACT)

        # 3 ranuras altavoz flanco derecho (0.85 mm alto, paso 1.60 mm)
        with BuildSketch(Plane.YZ.offset(21.0)):
            for sz_off in (-1.60, 0.0, 1.60):
                with Locations((0.0, -8.50 + sz_off)):
                    SlotOverall(5.40, 0.85)
        extrude(amount=6.5, mode=Mode.SUBTRACT)

    return body.part


def build_battery_spacer_ring():
    """3.ª pieza: anillo adaptador modular (altura libre total = 20.50 mm desde pantalla Z=0)."""
    print("[2/4] Construyendo battery_spacer_ring_20mm_pla (anillo 20.50 mm + 3 columnas M2)...")
    with BuildPart() as ring:
        # 1) Cuerpo + collar superior de centrado (Z ∈ [-20.50, -14.80])
        with BuildSketch(Plane.XY.offset(RING_Z_BOT)):
            RectangleRounded(RING_OUT_W, RING_OUT_H, RING_OUT_R)
            RectangleRounded(RING_IN_W, RING_IN_H, RING_IN_R, mode=Mode.SUBTRACT)
        extrude(amount=RING_Z_COLLAR_TOP - RING_Z_BOT)

        # 2) Chaflán suave en el canto exterior visible (Z = -20.50 .. -16.80)
        #    Nota: el collar superior (Z=-16.80..-14.80) queda oculto dentro de case_body_pla.

        # 3) Escalón hembra inferior para centrar la tapa trasera (Z ∈ [-20.50, -19.50])
        with BuildSketch(Plane.XY.offset(RING_Z_BOT - 0.1)):
            RectangleRounded(RING_STEP_W, RING_STEP_H, RING_STEP_R)
        extrude(amount=(RING_STEP_Z_TOP - RING_Z_BOT) + 0.1, mode=Mode.SUBTRACT)

        # 4) 3 columnas pasantes M2 (Z ∈ [-20.50, -10.90]) + nervios radiales a la pared del anillo
        rib_targets = [
            (0.00, 20.80),      # M2_0 -> pared superior
            (15.20, -18.20),    # M2_1 -> esquina inferior derecha
            (-14.80, -18.70),   # M2_2 -> esquina inferior izquierda
        ]
        for (mx, my), (tx, ty) in zip(M2_STANDOFFS, rib_targets):
            with BuildSketch(Plane.XY.offset(RING_Z_BOT)):
                with Locations((mx, my)):
                    Circle(2.40)
            extrude(amount=M2_Z_TOP - RING_Z_BOT)

            # Nervio radial de refuerzo (2.2 mm ancho, Z ∈ [-20.50, -14.80])
            ang = math.degrees(math.atan2(ty - my, tx - mx))
            rlen = math.hypot(tx - mx, ty - my)
            cx, cy = (mx + tx) / 2.0, (my + ty) / 2.0
            with BuildSketch(Plane.XY.offset(RING_Z_BOT)):
                with Locations((cx, cy)):
                    with Locations(Rot(0, 0, ang)):
                        Rectangle(rlen, 2.20)
            extrude(amount=RING_Z_COLLAR_TOP - RING_Z_BOT)

        # 5) Recorte final de los 3 agujeros pasantes M2 (Ø2.45 mm)
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(RING_Z_BOT - 0.5)):
                with Locations((mx, my)):
                    Circle(M2_HOLE_R)
            extrude(amount=(M2_Z_TOP - RING_Z_BOT) + 1.0, mode=Mode.SUBTRACT)

    return ring.part


def build_back_cover_pla():
    """Tapa trasera plana (Z_in = -20.50 mm -> 20.50 mm libres desde pantalla frontal Z=0)."""
    print("[3/4] Construyendo back_cover_pla (tapa plana, compatible con anillo 20 mm)...")
    with BuildPart() as cov:
        # Placa plana exterior (Z ∈ [-22.10, -20.50])
        with BuildSketch(Plane.XY.offset(COVER_Z_BOT)):
            RectangleRounded(RING_OUT_W, RING_OUT_H, RING_OUT_R)
        extrude(amount=COVER_T)

        bot_e = cov.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - COVER_Z_BOT) < 0.05)
        chamfer(bot_e, length=0.75)

        # Labio macho de centrado que encaja en el escalón hembra del anillo
        with BuildSketch(Plane.XY.offset(RING_Z_BOT - 0.05)):
            RectangleRounded(COVER_LIP_W, COVER_LIP_H, COVER_LIP_R)
            RectangleRounded(COVER_LIP_IN_W, COVER_LIP_IN_H, COVER_LIP_IN_R, mode=Mode.SUBTRACT)
        extrude(amount=(COVER_LIP_Z_TOP - RING_Z_BOT) + 0.05)

        # 3 agujeros pasantes M2 + avellanados exteriores (para M2 × 14 mm inox)
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(COVER_Z_BOT - 0.5)):
                with Locations((mx, my)):
                    Circle(M2_HOLE_R)
            extrude(amount=COVER_T + 2.0, mode=Mode.SUBTRACT)
            with BuildSketch(Plane.XY.offset(COVER_Z_BOT - 0.2)):
                with Locations((mx, my)):
                    Circle(M2_CBORE_R)
            extrude(amount=1.05, mode=Mode.SUBTRACT)

        # Grabado discreto 12H ▲ + 20MM en cara exterior
        back_plane = Plane(origin=(0.0, 0.0, COVER_Z_BOT), x_dir=(-1.0, 0.0, 0.0), z_dir=(0.0, 0.0, -1.0))
        with BuildSketch(back_plane):
            with Locations((0.0, 12.6)):
                Text("12H", font_size=2.2, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            Polygon((-1.1, 14.0), (1.1, 14.0), (0.0, 15.3), align=None)
            with Locations((0.0, 0.0)):
                Text("ESP32-S3 1.46", font_size=2.5, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            with Locations((0.0, -4.4)):
                Text("PLA PROTOTYPE • 20MM", font_size=1.8, font_style=FontStyle.REGULAR, align=(Align.CENTER, Align.CENTER))
        extrude(amount=-0.35, mode=Mode.SUBTRACT)

    return cov.part


def build_buttons_pla():
    """Par de teclas cautivas PWR / BOOT (holgura PLA +0.22 mm)."""
    print("[4/4] Construyendo buttons_pwr_boot_pla...")
    btns = []
    for x_sw, y_pos, z_pos in ((16.67, PWR_POS[1], PWR_POS[2]), (17.08, BOOT_POS[1], BOOT_POS[2])):
        with BuildPart() as b:
            with BuildSketch(Plane.YZ.offset(22.10)):
                with Locations((y_pos, z_pos)):
                    SlotOverall(BTN_CAP_W, BTN_CAP_H)
            extrude(amount=3.95)
            out_e = b.edges().filter_by(lambda e: abs(e.bounding_box().center().X - 26.05) < 0.05)
            chamfer(out_e, length=0.35)
            with BuildSketch(Plane.YZ.offset(21.15)):
                with Locations((y_pos, z_pos)):
                    SlotOverall(BTN_FLANGE_W, BTN_FLANGE_H)
            extrude(amount=1.00)
            x_tip = x_sw + 0.25
            with BuildSketch(Plane.YZ.offset(x_tip)):
                with Locations((y_pos, z_pos)):
                    Circle(1.05)
            extrude(amount=21.20 - x_tip)
        btns.append(b.part)
    return Compound(children=btns)


def place_for_print(part, mode="zmin0"):
    bb = part.bounding_box()
    if mode == "zmin0":
        return part.moved(Pos(0, 0, -bb.min.Z))
    return part


def place_buttons_flat_for_print():
    """Orientar ambas teclas PWR y BOOT paradas/planas sobre su cara plana exterior sin soportes."""
    btns = []
    for i, (x_sw, y_off) in enumerate(((16.67, -6.5), (17.08, 6.5))):
        with BuildPart() as b:
            # Base pestaña plana en Z=0..1.00
            with BuildSketch(Plane.XY):
                with Locations((0, y_off)):
                    SlotOverall(BTN_FLANGE_W, BTN_FLANGE_H)
            extrude(amount=1.00)
            # Cuerpo tecla hacia arriba Z=1.00..4.95
            with BuildSketch(Plane.XY.offset(0.95)):
                with Locations((0, y_off)):
                    SlotOverall(BTN_CAP_W, BTN_CAP_H)
            extrude(amount=4.00)
            top_e = b.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - 4.95) < 0.05)
            chamfer(top_e, length=0.35)
            # Vástago corto en dirección contraria (mejor plano sobre la base: invertimos? No, dejamos vástago arriba para 0 soportes!)
        btns.append(b.part)
    # Reconstruimos con la punta plana sobre la cama? No: pestaña plana en Z=0, tapa en Z=1..4.95, y el vástago de 4mm
    # sale HACIA ABAJO en el ensamblaje — en impresión lo ponemos plano en XY (eje de tecla = +Y) o vertical desde pestaña?
    # Vertical desde la cara exterior (Z=0): tapa plana 0..3.95, pestaña 3.95..4.95, vástago 4.95..9.0 -> ¡100% CERO SOPORTES!
    btns_zero_sup = []
    for x_sw, y_off in ((16.67, -6.0), (17.08, 6.0)):
        stem_len = 21.15 - (x_sw + 0.25)
        with BuildPart() as b:
            with BuildSketch(Plane.XY):
                with Locations((0, y_off)):
                    SlotOverall(BTN_CAP_W, BTN_CAP_H)
            extrude(amount=3.95)
            with BuildSketch(Plane.XY.offset(3.90)):
                with Locations((0, y_off)):
                    SlotOverall(BTN_FLANGE_W, BTN_FLANGE_H)
            extrude(amount=1.05)
            with BuildSketch(Plane.XY.offset(4.90)):
                with Locations((0, y_off)):
                    Circle(1.05)
            extrude(amount=stem_len + 0.05)
        btns_zero_sup.append(b.part)
    return Compound(children=btns_zero_sup)


def validate_stl(path: str):
    mesh = trimesh.load(path, force="mesh")
    bb = mesh.bounds
    sz = bb[1] - bb[0]
    vol = abs(mesh.volume) / 1000.0 if mesh.is_volume else 0.0
    print(
        f"  CHECK {os.path.basename(path):34s} | watertight={str(mesh.is_watertight):5s} | "
        f"vol={vol:5.2f} cm³ | tris={len(mesh.faces):6d} | size=({sz[0]:.2f}×{sz[1]:.2f}×{sz[2]:.2f} mm)"
    )
    return mesh.is_watertight


# ==============================================================================
# 4. RENDER VTK RÁPIDO (2 PANELES: EXPLOSIVA 3 PIEZAS + CORTE YZ 20.50 mm)
# ==============================================================================

def _stl_actor(path, color, shift=(0, 0, 0), clip=None):
    rd = vtk.vtkSTLReader()
    rd.SetFileName(path)
    rd.Update()
    poly = rd.GetOutput()
    if shift != (0, 0, 0):
        tf = vtk.vtkTransform()
        tf.Translate(*shift)
        tpf = vtk.vtkTransformPolyDataFilter()
        tpf.SetTransform(tf)
        tpf.SetInputData(poly)
        tpf.Update()
        poly = tpf.GetOutput()
    if clip is not None:
        cp = vtk.vtkClipPolyData()
        cp.SetInputData(poly)
        cp.SetClipFunction(clip)
        cp.InsideOutOff()
        cp.Update()
        poly = cp.GetOutput()
    nm = vtk.vtkPolyDataNormals()
    nm.SetInputData(poly)
    nm.SetFeatureAngle(35.0)
    nm.Update()
    mp = vtk.vtkPolyDataMapper()
    mp.SetInputConnection(nm.GetOutputPort())
    ac = vtk.vtkActor()
    ac.SetMapper(mp)
    ac.GetProperty().SetColor(*color)
    ac.GetProperty().SetAmbient(0.24)
    ac.GetProperty().SetDiffuse(0.74)
    ac.GetProperty().SetSpecular(0.32)
    ac.GetProperty().SetSpecularPower(26)
    if clip is not None:
        bf = vtk.vtkProperty()
        bf.SetColor(color[0] * 0.55, color[1] * 0.58, color[2] * 0.65)
        ac.SetBackfaceProperty(bf)
    return ac


def _box_actor(center, size, color, clip=None):
    src = vtk.vtkCubeSource()
    src.SetCenter(*center)
    src.SetXLength(size[0]); src.SetYLength(size[1]); src.SetZLength(size[2])
    src.Update()
    data = src.GetOutput()
    if clip is not None:
        tri = vtk.vtkTriangleFilter()
        tri.SetInputData(data)
        tri.Update()
        cp = vtk.vtkClipPolyData()
        cp.SetInputConnection(tri.GetOutputPort())
        cp.SetClipFunction(clip)
        cp.InsideOutOff()
        cp.Update()
        data = cp.GetOutput()
    mp = vtk.vtkPolyDataMapper()
    mp.SetInputData(data)
    ac = vtk.vtkActor()
    ac.SetMapper(mp)
    ac.GetProperty().SetColor(*color)
    return ac


def _render(ren, cam_pos, focal, up, pscale=None, w=1050, h=820):
    cam = ren.GetActiveCamera()
    cam.SetPosition(*cam_pos); cam.SetFocalPoint(*focal); cam.SetViewUp(*up)
    if pscale is not None:
        cam.ParallelProjectionOn(); cam.SetParallelScale(pscale)
    else:
        cam.SetViewAngle(30.0)
    ren.ResetCameraClippingRange()
    rw = vtk.vtkRenderWindow()
    rw.SetOffScreenRendering(1); rw.SetSize(w, h); rw.SetMultiSamples(4)
    rw.AddRenderer(ren); rw.Render()
    w2i = vtk.vtkWindowToImageFilter()
    w2i.SetInput(rw); w2i.ReadFrontBufferOff(); w2i.Update()
    vi = w2i.GetOutput()
    dims = vi.GetDimensions()
    arr = np.frombuffer(vi.GetPointData().GetScalars(), dtype=np.uint8).reshape((dims[1], dims[0], -1))[:, :, :3]
    return Image.fromarray(np.flipud(arr))


def _make_ren():
    ren = vtk.vtkRenderer()
    ren.SetBackground(0.78, 0.83, 0.89)
    ren.SetBackground2(0.92, 0.95, 0.98)
    ren.GradientBackgroundOn()
    for pos, inten in [((75, -80, 100), 0.95), ((-80, 60, 70), 0.55), ((50, 70, -90), 0.65)]:
        lt = vtk.vtkLight()
        lt.SetLightTypeToSceneLight(); lt.SetPosition(*pos); lt.SetFocalPoint(0, 0, -12)
        lt.SetIntensity(inten); ren.AddLight(lt)
    return ren


def render_pla_sheet(body_asm, ring_asm, cover_asm):
    # Exportar temporales en coordenadas de ensamblaje solo para renderizado exacto
    tmp_b = os.path.join(OUT_DIR, "_tmp_body.stl")
    tmp_r = os.path.join(OUT_DIR, "_tmp_ring.stl")
    tmp_c = os.path.join(OUT_DIR, "_tmp_cov.stl")
    export_stl(body_asm, tmp_b, tolerance=0.04, angular_tolerance=0.10)
    export_stl(ring_asm, tmp_r, tolerance=0.04, angular_tolerance=0.10)
    export_stl(cover_asm, tmp_c, tolerance=0.04, angular_tolerance=0.10)

    # Panel 1: Explosiva de las 3 piezas + batería 20 mm
    r1 = _make_ren()
    r1.AddActor(_stl_actor(tmp_b, (0.34, 0.38, 0.44), shift=(0, 0, 18)))
    r1.AddActor(_box_actor((0, 0, -6), (26.0, 32.0, 12.6), (0.18, 0.72, 0.38)))  # batería mock hasta Z=20 mm desde pantalla
    r1.AddActor(_stl_actor(tmp_r, (0.95, 0.55, 0.18), shift=(0, 0, -14)))      # 3ra pieza: anillo adaptador naranja
    r1.AddActor(_stl_actor(tmp_c, (0.52, 0.57, 0.64), shift=(0, 0, -34)))      # tapa plana
    im1 = _render(r1, (98, -108, 62), (0, 0, -12), (0, 0, 1))

    # Panel 2: Corte seccional YZ (X = 0) mostrando los 20.50 mm exactos libres
    clip = vtk.vtkPlane()
    clip.SetOrigin(0, 0, 0); clip.SetNormal(1, 0, 0)
    r2 = _make_ren()
    r2.AddActor(_stl_actor(tmp_b, (0.34, 0.38, 0.44), clip=clip))
    r2.AddActor(_stl_actor(tmp_r, (0.95, 0.55, 0.18), clip=clip))
    r2.AddActor(_stl_actor(tmp_c, (0.52, 0.57, 0.64), clip=clip))
    # Pantalla + batería de 20.0 mm exacta (Z = 0 .. -20.0 mm!)
    r2.AddActor(_box_actor((0, 0, -0.8), (38.0, 44.77, 1.6), (0.12, 0.16, 0.22), clip=clip))
    r2.AddActor(_box_actor((0, 0, -10.8), (24.0, 30.0, 18.4), (0.18, 0.72, 0.38), clip=clip))  # total 0..-20.0 mm
    im2 = _render(r2, (-120, -2, -10), (0, -2, -10), (0, 0, 1), pscale=34.5)

    for p in (tmp_b, tmp_r, tmp_c):
        if os.path.exists(p):
            os.remove(p)

    pw, ph = im1.size
    pad, hdr, sub, ftr = 24, 90, 44, 50
    sheet = Image.new("RGB", (2 * pw + 3 * pad, hdr + ph + sub + 2 * pad + ftr), (233, 239, 245))
    dr = ImageDraw.Draw(sheet)
    try:
        ft = ImageFont.truetype("arialbd.ttf", 31)
        fs = ImageFont.truetype("arial.ttf", 20)
        fp = ImageFont.truetype("arialbd.ttf", 20)
    except Exception:
        ft = fs = fp = ImageFont.load_default()

    W = sheet.width
    dr.text((W // 2, 34), "PROTOTIPO MODULAR 3 PIEZAS EN PLA — BAMBU LAB X1C (20.50 mm LIBRES PARA BATERÍA)", fill=(15, 23, 42), anchor="mm", font=ft)
    dr.text((W // 2, 68), "Cuerpo + Riel OFICIAL Apple R32 (+0.18/lado PLA)  •  Anillo adaptador 3.ª pieza (naranja) con 3 columnas M2  •  Tapa plana (M2 × 14 mm)", fill=(51, 65, 85), anchor="mm", font=fs)

    for im, x0, title in [
        (im1, pad, "1. VISTA EXPLOSIVA: CUERPO + ANILLO ADAPTADOR 20 mm (NARANJA) + TAPA"),
        (im2, 2 * pad + pw, "2. CORTE YZ (X = 0): BATERÍA 20.0 mm (VERDE) = 0.50 mm LIBRE HASTA TAPA"),
    ]:
        y0 = hdr + pad
        dr.rectangle((x0, y0, x0 + pw, y0 + sub), fill=(15, 23, 42))
        dr.text((x0 + 16, y0 + sub // 2), title, fill=(241, 245, 249), anchor="lm", font=fp)
        sheet.paste(im, (x0, y0 + sub))

    dr.text((W // 2, sheet.height - 25), "Archivos STL en cad/3d_pla_bambu_prototype/ listos en Z_min=0 para Bambu Studio (PLA 0.4 mm)", fill=(51, 65, 85), anchor="mm", font=fs)
    out = os.path.join(OUT_DIR, "render_pla_3piece.png")
    sheet.save(out)
    print(f"OK RENDER PLA: {out} ({os.path.getsize(out):,} bytes)")


def main():
    body = build_case_body_pla()
    ring = build_battery_spacer_ring()
    cover = build_back_cover_pla()
    buttons_asm = build_buttons_pla()
    buttons_print = place_buttons_flat_for_print()

    print("\n=== VERIFICACIÓN ALTURA LIBRE BATERÍA ===")
    print(f"  Cara frontal vidrio Z = 0.00 mm")
    print(f"  Cara interna tapa plana Z = {RING_Z_BOT:.2f} mm -> ALTURA LIBRE = {abs(RING_Z_BOT):.2f} mm (batería 20.0 mm -> +{abs(RING_Z_BOT)-20.0:.2f} mm holgura)")
    print(f"  Huella exterior anillo Y ∈ [{-RING_OUT_H/2:.2f}, +{RING_OUT_H/2:.2f}] mm vs nariz riel Apple Y = ±{LUG_Y_NOSE:.2f} mm -> {LUG_Y_NOSE - RING_OUT_H/2:.2f} mm libres")
    print(f"  Tornillos recomendados con anillo: 3× M2 × 14 mm inox (avellanados)")

    exports = [
        ("case_body_pla.stl", place_for_print(body)),
        ("battery_spacer_ring_20mm_pla.stl", place_for_print(ring)),
        ("back_cover_pla.stl", place_for_print(cover)),
        ("buttons_pwr_boot_pla.stl", place_for_print(buttons_print)),
    ]

    print("\n=== EXPORTANDO STL PLA (Z_min = 0) ===")
    all_ok = True
    for fname, part in exports:
        p = os.path.join(OUT_DIR, fname)
        export_stl(part, p, tolerance=STL_TOL, angular_tolerance=STL_ANG_TOL)
        if not validate_stl(p):
            all_ok = False

    asm_p = os.path.join(OUT_DIR, "watch_3piece_pla_assembly.step")
    export_step(Compound(children=[body, ring, cover, buttons_asm]), asm_p)
    print(f"  OK STEP ASM: {asm_p} ({os.path.getsize(asm_p):,} bytes)")

    render_pla_sheet(body, ring, cover)
    print(f"\nRESULTADO GLOBAL WATERTIGHT PLA: {'OK' if all_ok else 'REVISAR'}")


if __name__ == "__main__":
    main()
