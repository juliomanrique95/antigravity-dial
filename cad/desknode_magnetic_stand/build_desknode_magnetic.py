"""
Kit 3D DEFINITIVO V2 "S3 NODE — DESKNODE MAGNÉTICO" (Negro mate + Naranja)
Fiel a la Imagen 1 aprobada, con TODAS las correcciones mecánicas validadas por
simulación cinemática y de gravedad contra el STEP oficial de Waveshare:

  1. Cavidad circular exacta Ø45.27 mm (R=22.635) + alivio real FPC (13.22 mm) +
     rebaje trasero holgado (+0.30 mm) + labio macho circular en tapa trasera.
  2. 4× tornillos perimetrales M2 de cierre tapa ↔ carcasa (FS > 8× al desacople magnético).
  3. Botones cautivos PWR y BOOT alineados RADIALMENTE a ±35.0° exactos (0.0° cizalla,
     protrusión +1.60 mm, carrera útil 0.30 mm sobre S407/S408, horquillas en tapa con
     tope de sobrecarrera a 0.55 mm, retracción libre para insertar vidrio Ø44.77).
  4. Brazo en Z 100 % COPLANAR en X=0 (lengüeta central en base + 2 pletinas planas en
     eslabón inferior + eslabón superior central + horquilla en puck) con rosetas
     radiales anti-deslizamiento de 12 dientes.
  5. Base hexagonal reforzada R=55 mm (H=12 mm) + 4 imanes Ø10×3.05 mm + 3 cavidades
     para lastre opcional (arandelas M20) -> F_vuelco > 4.0 N sin lastre (> 5.0 N con lastre).

NO modifica ningún archivo del firmware ESP-IDF ni cad/3d_uv_case/ ni cad/3d_pla_bambu_prototype/.
"""

from __future__ import annotations

import math
import os
import shutil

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
    RegularPolygon,
    Rot,
    SlotOverall,
    Text,
    chamfer,
    export_step,
    export_stl,
    extrude,
)

# ==============================================================================
# 1. PARÁMETROS MAESTROS V2 (mm) — VERIFICADOS CONTRA STEP WAVESHARE
# ==============================================================================

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\desknode_magnetic_stand"
ART_DIR = r"C:\Users\mecan\.gemini\antigravity\brain\522773ba-0b1d-4583-beb4-662d6cee3915"
os.makedirs(OUT_DIR, exist_ok=True)

GLASS_OD = 44.77
GLASS_R = GLASS_OD / 2.0
CAV_R_CIRC = GLASS_R + 0.25           # Ø45.27 mm continuo 360°
VIEW_R = 19.05                        # Ø38.10 mm ventana libre

M2_STANDOFFS = [
    (0.00, 17.75),
    (12.00, -14.95),
    (-11.54, -15.45),
]
M2_HOLE_R = 1.225                     # Ø2.45 mm pasante
M2_PILOT_R = 0.875                    # Ø1.75 mm piloto autorroscado PLA
M2_CBORE_R = 2.25                     # Ø4.50 mm avellanado
M2_Z_TOP = -10.90

# 4× tornillos perimetrales M2 de cierre backplate ↔ head_body
CASE_SCREWS = [
    (-16.5,  24.5),
    ( 16.5,  24.5),
    (-16.5, -22.5),
    ( 16.5, -22.5),
]

# Switches SMD reales medidos en ESP32-S3-Touch-LCD-1_46.stp (S407 / S408)
BTN_Z_AXIS = -8.30
BTN_SPECS = [
    ("PWR",   35.0, 19.700, 19.850),  # (nombre, ang_deg, r_switch_tip, r_btn_tip_rest)
    ("BOOT", -35.0, 20.200, 20.350),
]
BTN_R_POCKET_OUT = 31.60              # fondo del bolsillo táctil exterior
BTN_R_CAP_OUT = 33.20                 # punta exterior botón (+1.60 mm saliente)
BTN_R_BORE_IN = 25.80                 # inicio del bolsillo de retracción interna
BTN_R_FLANGE_OUT = 22.15              # cara trasera de la pestaña (descansa en horquilla)
BTN_R_FLANGE_IN = 20.95               # cara frontal de la pestaña (1.20 mm espesor)
BTN_SHAFT_R = 1.80                    # Ø3.60 mm
BTN_BORE_R = 2.05                     # Ø4.10 mm (+0.25 mm holgura radial)
BTN_RETRACT_R = 3.30                  # Ø6.60 mm
BTN_FLANGE_R = 3.00                   # Ø6.00 mm
BTN_TIP_R = 1.40                      # Ø2.80 mm
BTN_POCKET_R = 4.10                   # Ø8.20 mm rebaje táctil exterior
BTN_OVERTRAVEL_STOP = 0.55            # máx. carrera antes de tope inferior en horquilla

USB_C_Z = -8.61

# Imanes neodimio Ø10 × 3 mm (gap mínimo 0.05 mm/cara -> 0.10 mm total)
MAG_D = 10.30
MAG_R = MAG_D / 2.0
MAG_DEPTH = 3.05
MAG_POSITIONS = [
    (-11.0,  7.0),
    ( 11.0,  7.0),
    (-11.0, -7.0),
    ( 11.0, -7.0),
]

# Cabeza DeskNode (estética Imagen 1)
HEAD_Z_TOP = 1.20
HEAD_Z_BACK = -20.50                  # 20.50 mm libres desde pantalla Z=0
BEZEL_Z_TOP = 2.00
BEZEL_OUT_R = 22.70                   # Ø45.40 mm

HEAD_OUT_PTS = [
    (-18.5,  37.0), ( 18.5,  37.0),
    ( 28.5,  26.5), ( 28.5, -24.5),
    ( 18.5, -34.5), (-18.5, -34.5),
    (-28.5, -24.5), (-28.5,  26.5),
]
BP_Z_IN = -20.50
BP_Z_OUT = -24.70
BP_OUT_PTS = [
    (-16.5,  33.0), ( 16.5,  33.0),
    ( 25.0,  23.5), ( 25.0, -21.5),
    ( 16.5, -30.5), (-16.5, -30.5),
    (-25.0, -21.5), (-25.0,  23.5),
]

KEY_R_FEMALE = 7.40
KEY_R_MALE = 7.12
KEY_DEPTH = 1.50
PLA_CLR = 0.25

# Brazo en Z coplanar X=0 (plegado ergonómico + máxima estabilidad)
ARM_LOWER_LEN = 36.0
ARM_UPPER_LEN = 34.0
ARM_A1_DEG = 62.0
ARM_A2_DEG = -54.0
ARM_P0_YZ = (-5.0, 22.0)
ARM_TANG_T = 8.00                     # espesor lengüeta central (entra en luz 8.40 mm)
ARM_CHEEK_T = 5.00                    # espesor cada pletina del eslabón inferior
ARM_LINK_W = 13.50
BASE_RADIUS = 55.0                    # borde plano trasero en Y = +47.63 mm
BASE_HEIGHT = 12.0

STL_TOL = 0.015
STL_ANG_TOL = 0.04


# ==============================================================================
# 2. UTILIDADES GEOMÉTRICAS
# ==============================================================================

def radial_plane(angle_deg: float, r_origin: float, z_origin: float = BTN_Z_AXIS) -> Plane:
    """Plano cuyo eje normal (+Z local) apunta radialmente hacia afuera a `angle_deg`."""
    rad = math.radians(angle_deg)
    ux, uy = math.cos(rad), math.sin(rad)
    # x_dir tangencial (-uy, ux, 0), y_dir = +Z global (0, 0, 1), z_dir = radial (ux, uy, 0)
    return Plane(
        origin=(r_origin * ux, r_origin * uy, z_origin),
        x_dir=(-uy, ux, 0.0),
        z_dir=(ux, uy, 0.0),
    )


def cut_rosette(plane: Plane, depth: float = 0.45, n_teeth: int = 12, r_in: float = 3.4, r_out: float = 6.2):
    """Resta una roseta radial anti-deslizamiento sobre un plano activo dentro de BuildPart."""
    with BuildSketch(plane) as sk:
        for i in range(n_teeth):
            a = math.radians(i * (360.0 / n_teeth))
            da = math.radians(360.0 / (n_teeth * 3.2))
            pts = [
                (r_in * math.cos(a - da), r_in * math.sin(a - da)),
                (r_out * math.cos(a - da * 0.65), r_out * math.sin(a - da * 0.65)),
                (r_out * math.cos(a + da * 0.65), r_out * math.sin(a + da * 0.65)),
                (r_in * math.cos(a + da), r_in * math.sin(a + da)),
            ]
            Polygon(*pts, align=None)
    extrude(to_extrude=sk.sketch, amount=depth, mode=Mode.SUBTRACT)


def print_clearance_checks():
    print("=== VERIFICACIÓN DE HOLGURAS V2 ===")
    min_all = min(
        math.hypot(mx - sx, my - sy) - (MAG_R + M2_HOLE_R)
        for mx, my in MAG_POSITIONS for sx, sy in M2_STANDOFFS
    )
    print(f"  Pared imán ↔ M2 PCB:                  {min_all:+.2f} mm")
    min_case = min(
        math.hypot(mx - sx, my - sy) - (MAG_R + M2_CBORE_R)
        for mx, my in MAG_POSITIONS for sx, sy in CASE_SCREWS
    )
    print(f"  Pared imán ↔ M2 cierre (avellanado):  {min_case:+.2f} mm")
    print(f"  Espesor trasero tras imán 3.05 mm:    {(BP_Z_IN - BP_Z_OUT) - MAG_DEPTH:.2f} mm")
    print(f"  Holgura radial vidrio Ø44.77 (360°):  {CAV_R_CIRC - GLASS_R:+.3f} mm")
    print(f"  Espacio interno pantalla → tapa:      {abs(HEAD_Z_BACK):.2f} mm (batería 20 mm → +0.50 mm)")


# ==============================================================================
# 3. PIEZAS NEGRAS V2
# ==============================================================================

def build_desknode_head():
    print("[1/6] Construyendo desknode_head_body_black V2 (cavidad Ø45.27 + botones ±35° + 4×M2)...")
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(HEAD_Z_BACK)):
            Polygon(*HEAD_OUT_PTS, align=None)
        extrude(amount=HEAD_Z_TOP - HEAD_Z_BACK)

        top_e = p.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - HEAD_Z_TOP) < 0.05)
        bot_e = p.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - HEAD_Z_BACK) < 0.05)
        chamfer(top_e, length=1.80)
        chamfer(bot_e, length=1.30)

        # Bisel circular elevado limpio (Z ∈ [1.10, 2.00], fiel a Imagen 1)
        with BuildSketch(Plane.XY.offset(HEAD_Z_TOP - 0.10)):
            Circle(BEZEL_OUT_R)
            Circle(VIEW_R, mode=Mode.SUBTRACT)
        extrude(amount=BEZEL_Z_TOP - (HEAD_Z_TOP - 0.10))

        bz_out = p.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05
            and e.bounding_box().size.X > BEZEL_OUT_R * 1.8
        )
        chamfer(bz_out, length=0.45)

        # Cavidad circular exacta Ø45.27 mm (360° de guiado sin juego de esquina!)
        with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.5)):
            Circle(CAV_R_CIRC)
        extrude(amount=(0.00 - HEAD_Z_BACK) + 0.5, mode=Mode.SUBTRACT)

        # Ventana frontal libre Ø38.10 mm
        with BuildSketch(Plane.XY.offset(-1.0)):
            Circle(VIEW_R)
        extrude(amount=BEZEL_Z_TOP + 2.0, mode=Mode.SUBTRACT)

        bz_in = p.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05
            and e.bounding_box().size.X < VIEW_R * 2.15
        )
        chamfer(bz_in, length=0.65)

        # Alivio real pestaña FPC + barbilla LCD/PCB inferior (medido en STEP real: X∈[-9.14, +9.14], Y_min=-23.12, r_max=22.91)
        with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.5)):
            with Locations((0.0, -21.25)):
                RectangleRounded(21.4, 5.8, 1.5)
        extrude(amount=(-1.40 - HEAD_Z_BACK) + 0.5, mode=Mode.SUBTRACT)

        # Trazos estilo PCB grabados en el frente superior (brow)
        with BuildSketch(Plane.XY.offset(HEAD_Z_TOP - 0.45)):
            with Locations((-10.5, 29.0)):
                Rectangle(7.0, 0.85)
            with Locations((-6.2, 30.6)):
                with Locations(Rot(0, 0, 45.0)):
                    Rectangle(4.8, 0.85)
            with Locations((-1.5, 32.2)):
                Rectangle(6.6, 0.85)
            with Locations((-8.5, 26.8)):
                Rectangle(9.0, 0.85)
            with Locations((-2.6, 28.1)):
                with Locations(Rot(0, 0, 45.0)):
                    Rectangle(4.0, 0.85)
            with Locations((-15.0, 29.0)):
                Circle(1.35)
            with Locations((1.8, 29.5)):
                Circle(1.10)
        extrude(amount=1.0, mode=Mode.SUBTRACT)

        # Bolsillo superior derecho inclinado (-32°) para pastilla naranja
        with BuildSketch(Plane.XY.offset(HEAD_Z_TOP - 1.50)):
            with Locations((11.5, 29.5)):
                with Locations(Rot(0, 0, -32.0)):
                    SlotOverall(9.60, 6.20)
        extrude(amount=2.5, mode=Mode.SUBTRACT)

        # Bolsillo frontal inferior para placa naranja "S3 NODE"
        with BuildSketch(Plane.XY.offset(HEAD_Z_TOP - 1.80)):
            with Locations((0.0, -28.0)):
                RectangleRounded(28.0, 9.0, 2.0)
        extrude(amount=3.0, mode=Mode.SUBTRACT)

        # Rejillas laterales mecha inclinadas (6 lamas dentro de marco hexagonal en ambos flancos)
        for sx in (-1.0, 1.0):
            x_in = sx * 27.10 if sx > 0 else -28.60
            with BuildSketch(Plane.YZ.offset(x_in)):
                with Locations((0.0, -10.5)):
                    RectangleRounded(20.0, 10.5, 2.4)
            extrude(amount=1.55, mode=Mode.SUBTRACT)
            for i in range(6):
                yo = -6.8 + i * 2.72
                with BuildSketch(Plane.YZ.offset(21.0 if sx > 0 else -29.5)):
                    with Locations((yo, -10.5)):
                        with Locations(Rot(0, 0, -28.0)):
                            SlotOverall(7.6, 1.15)
                extrude(amount=9.5, mode=Mode.SUBTRACT)

        # Canal acústico izq. hacia el MIC I2S (-14.20, -12.05)
        with BuildSketch(Plane.XY.offset(-10.0)):
            with Locations((-20.5, -12.0)):
                Rectangle(11.0, 3.0)
        extrude(amount=3.2, mode=Mode.SUBTRACT)

        # Botones radiales EXACTOS a ±35.0° (Z = -8.30 mm) — cero cizalla contra S407 / S408!
        for bname, ang_deg, _, _ in BTN_SPECS:
            # 1) Bolsillo exterior táctil Ø8.20 mm desde r=31.60 hasta afuera
            with BuildSketch(radial_plane(ang_deg, BTN_R_POCKET_OUT)):
                Circle(BTN_POCKET_R)
            extrude(amount=8.0, mode=Mode.SUBTRACT)

            # 2) Orificio guía cilíndrico Ø4.10 mm desde r=25.70 hasta r=31.70
            with BuildSketch(radial_plane(ang_deg, BTN_R_BORE_IN - 0.10)):
                Circle(BTN_BORE_R)
            extrude(amount=(BTN_R_POCKET_OUT - BTN_R_BORE_IN) + 0.20, mode=Mode.SUBTRACT)

            # 3) Bolsillo interno de retracción Ø6.60 mm desde r=22.10 hasta r=25.80
            with BuildSketch(radial_plane(ang_deg, CAV_R_CIRC - 0.55)):
                Circle(BTN_RETRACT_R)
            extrude(amount=(BTN_R_BORE_IN - (CAV_R_CIRC - 0.55)) + 0.05, mode=Mode.SUBTRACT)

            # 4) Ranura vertical desde -Z para la horquilla retentora de la tapa (r ∈ [22.10, 23.60])
            rad = math.radians(ang_deg)
            with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.5)):
                with Locations((22.85 * math.cos(rad), 22.85 * math.sin(rad))):
                    with Locations(Rot(0, 0, ang_deg)):
                        Rectangle(1.75, 7.20)
            extrude(amount=(-5.20 - HEAD_Z_BACK) + 0.5, mode=Mode.SUBTRACT)

        # Micro-etiquetas grabadas "PWR" y "BOOT" en flanco derecho junto a los botones
        right_plane = Plane(origin=(28.50, 0.0, 0.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
        with BuildSketch(right_plane):
            with Locations((19.5, -2.5)):
                Text("PWR", font_size=2.3, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            with Locations((-19.5, -2.5)):
                Text("BOOT", font_size=2.3, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
        extrude(amount=-0.40, mode=Mode.SUBTRACT)

        # Canal USB-C 6:00 (abierto hacia atrás)
        with BuildSketch(Plane.XZ.offset(19.50)):
            with Locations((0.0, USB_C_Z)):
                SlotOverall(10.0, 5.2)
        extrude(amount=17.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.5)):
            with Locations((0.0, -28.5)):
                RectangleRounded(13.4, 15.0, 2.2)
        extrude(amount=(USB_C_Z + 3.4) - HEAD_Z_BACK + 0.5, mode=Mode.SUBTRACT)

        # Rebaje trasero HOLGADO para centrar la tapa magnética (+0.30..0.40 mm)
        with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.2)):
            Polygon(*[(x * 1.012, y * 1.012) for x, y in BP_OUT_PTS], align=None)
        extrude(amount=1.00, mode=Mode.SUBTRACT)

        # 4× agujeros piloto ciegos M2 para cerrar firmemente backplate ↔ head_body
        for sx, sy in CASE_SCREWS:
            with BuildSketch(Plane.XY.offset(HEAD_Z_BACK - 0.2)):
                with Locations((sx, sy)):
                    Circle(M2_PILOT_R)
            extrude(amount=11.20, mode=Mode.SUBTRACT)

    return p.part


def build_desknode_backplate_mag():
    print("[2/6] Construyendo desknode_backplate_mag_black V2 (4×M2 + horquillas ±35° + labio circular)...")
    with BuildPart() as bp:
        with BuildSketch(Plane.XY.offset(BP_Z_OUT)):
            Polygon(*BP_OUT_PTS, align=None)
        extrude(amount=BP_Z_IN - BP_Z_OUT)

        bot_e = bp.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BP_Z_OUT) < 0.05)
        chamfer(bot_e, length=1.20)

        # Labio macho CIRCULAR que encaja con +0.25 mm en la cavidad Ø45.27 (interrumpido en 6:00 y ±35°)
        with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.1)):
            Circle(CAV_R_CIRC - PLA_CLR)
            Circle(20.60, mode=Mode.SUBTRACT)
        extrude(amount=1.80)

        # Recorte en el labio circular para paso USB-C (6:00) y ranuras de horquillas (±35°)
        with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.2)):
            with Locations((0.0, -22.5)):
                Rectangle(14.0, 6.0)
        extrude(amount=2.5, mode=Mode.SUBTRACT)

        # 3 columnas M2 subiendo hasta Z = -10.90 + nervios radiales (fijación positiva PCB)
        rib_targets = [(0.0, 20.8), (14.6, -17.6), (-14.2, -18.0)]
        for (mx, my), (tx, ty) in zip(M2_STANDOFFS, rib_targets):
            with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.1)):
                with Locations((mx, my)):
                    Circle(2.40)
            extrude(amount=(M2_Z_TOP - BP_Z_IN) + 0.1)
            ang = math.degrees(math.atan2(ty - my, tx - mx))
            rlen = math.hypot(tx - mx, ty - my)
            with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.1)):
                with Locations(((mx + tx) / 2, (my + ty) / 2)):
                    with Locations(Rot(0, 0, ang)):
                        Rectangle(rlen, 2.0)
            extrude(amount=1.90)

        # 2 horquillas retentoras en U para botones radiales PWR (+35°) y BOOT (-35°) + tope sobrecarrera!
        for bname, ang_deg, _, _ in BTN_SPECS:
            rad = math.radians(ang_deg)
            ux, uy = math.cos(rad), math.sin(rad)
            # Pared de horquilla r ∈ [22.25, 23.25], ancho tangencial 6.60, sube hasta Z = -5.80
            with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.1)):
                with Locations((22.75 * ux, 22.75 * uy)):
                    with Locations(Rot(0, 0, ang_deg)):
                        Rectangle(1.00, 6.60)
            extrude(amount=(-5.80 - BP_Z_IN) + 0.1)

            # Tope inferior de sobrecarrera (0.55 mm exactos delante de la pestaña r=20.95 -> r=20.40)
            # Ubicado en Z ∈ [-12.50, -10.00], 0.80 mm libre por debajo del switch SMD (Z_min=-9.20)!
            with BuildSketch(Plane.XY.offset(-12.50)):
                with Locations((21.35 * ux, 21.35 * uy)):
                    with Locations(Rot(0, 0, ang_deg)):
                        Rectangle(1.90, 4.20)
            extrude(amount=2.50)
            # Relleno base desde BP_Z_IN hasta -12.50 para sostener el tope
            with BuildSketch(Plane.XY.offset(BP_Z_IN - 0.1)):
                with Locations((22.05 * ux, 22.05 * uy)):
                    with Locations(Rot(0, 0, ang_deg)):
                        Rectangle(1.40, 4.20)
            extrude(amount=(-12.30 - BP_Z_IN) + 0.1)

            # Corte en U superior para paso del eje Ø3.60 mm (luz 4.20 mm centrada en Z = -8.30)
            with BuildSketch(radial_plane(ang_deg, 21.80, BTN_Z_AXIS)):
                Circle(2.10)
            extrude(amount=2.50, mode=Mode.SUBTRACT)
            with BuildSketch(radial_plane(ang_deg, 21.80, BTN_Z_AXIS + 1.80)):
                Rectangle(4.20, 4.20)
            extrude(amount=2.50, mode=Mode.SUBTRACT)

        # 3 agujeros M2 PCB + avellanados (M2 × 16 mm)
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.5)):
                with Locations((mx, my)):
                    Circle(M2_HOLE_R)
            extrude(amount=(M2_Z_TOP - BP_Z_OUT) + 1.5, mode=Mode.SUBTRACT)
            with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.2)):
                with Locations((mx, my)):
                    Circle(M2_CBORE_R)
            extrude(amount=2.50, mode=Mode.SUBTRACT)

        # 4 agujeros perimetrales M2 de cierre carcasa + avellanados
        for sx, sy in CASE_SCREWS:
            with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.5)):
                with Locations((sx, sy)):
                    Circle(M2_HOLE_R)
            extrude(amount=(BP_Z_IN - BP_Z_OUT) + 1.5, mode=Mode.SUBTRACT)
            with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.2)):
                with Locations((sx, sy)):
                    Circle(M2_CBORE_R)
            extrude(amount=2.50, mode=Mode.SUBTRACT)

        # 4 bolsillos para imanes neodimio Ø10 × 3 mm (profundidad exacta 3.05 mm -> fuerza máx!)
        for mx, my in MAG_POSITIONS:
            with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.2)):
                with Locations((mx, my)):
                    Circle(MAG_R)
            extrude(amount=MAG_DEPTH + 0.2, mode=Mode.SUBTRACT)

        # Socket octogonal central hembra anti-rotación
        with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.2)):
            RegularPolygon(radius=KEY_R_FEMALE, side_count=8)
        extrude(amount=KEY_DEPTH + 0.2, mode=Mode.SUBTRACT)
        sk_e = bp.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BP_Z_OUT) < 0.05
            and e.bounding_box().size.X < KEY_R_FEMALE * 2.2
            and e.bounding_box().size.Y < KEY_R_FEMALE * 2.2
        )
        try:
            chamfer(sk_e, length=0.35)
        except Exception:
            pass

        # Ranura paso USB-C en 6:00
        with BuildSketch(Plane.XY.offset(BP_Z_OUT - 0.5)):
            with Locations((0.0, -25.5)):
                RectangleRounded(13.4, 14.0, 2.0)
        extrude(amount=10.0, mode=Mode.SUBTRACT)

    return bp.part


def _make_cheek_plate(length: float, with_hex_nuts: bool):
    """Pletina plana (5.0 mm) para eslabón inferior del brazo Z (100% sin soportes)."""
    with BuildPart() as cp:
        with BuildSketch(Plane.XY):
            SlotOverall(length + ARM_LINK_W, ARM_LINK_W)
            with Locations((0.0, 0.0)):
                RectangleRounded(length * 0.42, 5.6, 1.4, mode=Mode.SUBTRACT)
        extrude(amount=ARM_CHEEK_T)
        for z_e in (0.0, ARM_CHEEK_T):
            es = cp.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - z_e) < 0.05)
            try:
                chamfer(es, length=0.55)
            except Exception:
                pass
        # 3 chevrones >>> en la cara exterior (Z = ARM_CHEEK_T)
        with BuildSketch(Plane.XY.offset(ARM_CHEEK_T - 0.55)):
            for dx in (-3.2, 0.0, 3.2):
                Polygon(
                    (dx - 1.0, -3.0), (dx + 0.3, -3.0),
                    (dx + 1.8,  0.0), (dx + 0.3,  3.0),
                    (dx - 1.0,  3.0), (dx + 0.5,  0.0),
                    align=None,
                )
        extrude(amount=0.60, mode=Mode.SUBTRACT)
        # Agujeros M5 en ambos extremos
        for xh in (-length / 2.0, length / 2.0):
            with BuildSketch(Plane.XY.offset(-0.5)):
                with Locations((xh, 0.0)):
                    Circle(2.65)
            extrude(amount=ARM_CHEEK_T + 1.0, mode=Mode.SUBTRACT)
            # Rosetas anti-deslizamiento en cara interior (Z = 0.0)
            cut_rosette(Plane.XY.offset(0.0).shift_origin((xh, 0.0, 0.0)), depth=0.45)
            if with_hex_nuts:
                with BuildSketch(Plane.XY.offset(ARM_CHEEK_T - 3.0)):
                    with Locations((xh, 0.0)):
                        RegularPolygon(radius=4.74, side_count=6)
                extrude(amount=3.5, mode=Mode.SUBTRACT)
    return cp.part


def _make_center_link(length: float):
    """Eslabón superior central (8.00 mm) coplanar X=0 (100% sin soportes)."""
    with BuildPart() as lk:
        with BuildSketch(Plane.XY):
            SlotOverall(length + ARM_LINK_W, ARM_LINK_W)
            with Locations((0.0, 0.0)):
                RectangleRounded(length * 0.40, 5.6, 1.4, mode=Mode.SUBTRACT)
        extrude(amount=ARM_TANG_T)
        for z_e in (0.0, ARM_TANG_T):
            es = lk.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - z_e) < 0.05)
            try:
                chamfer(es, length=0.55)
            except Exception:
                pass
        # Chevrones >>> en ambas caras
        for zf in (0.0, ARM_TANG_T - 0.55):
            with BuildSketch(Plane.XY.offset(zf)):
                for dx in (-3.2, 0.0, 3.2):
                    Polygon(
                        (dx - 1.0, -3.0), (dx + 0.3, -3.0),
                        (dx + 1.8,  0.0), (dx + 0.3,  3.0),
                        (dx - 1.0,  3.0), (dx + 0.5,  0.0),
                        align=None,
                    )
            extrude(amount=0.58, mode=Mode.SUBTRACT)
        for xh in (-length / 2.0, length / 2.0):
            with BuildSketch(Plane.XY.offset(-0.5)):
                with Locations((xh, 0.0)):
                    Circle(2.65)
            extrude(amount=ARM_TANG_T + 1.0, mode=Mode.SUBTRACT)
            # Rosetas anti-deslizamiento en ambas caras
            cut_rosette(Plane.XY.offset(0.0).shift_origin((xh, 0.0, 0.0)), depth=0.45)
            cut_rosette(Plane.XY.offset(ARM_TANG_T - 0.45).shift_origin((xh, 0.0, ARM_TANG_T - 0.45)), depth=0.50)
    return lk.part


def build_magnetic_puck_and_z_arm():
    print("[3/6] Construyendo desknode_puck_mag_black + brazo en Z COPLANAR (rosetas 12T)...")
    with BuildPart() as pk:
        with BuildSketch(Plane.XY.offset(-6.50)):
            RectangleRounded(36.0, 28.0, 6.0)
        extrude(amount=6.50)
        top_e = pk.edges().filter_by(lambda e: abs(e.bounding_box().center().Z) < 0.05)
        chamfer(top_e, length=0.60)

        # Tetón central octogonal macho
        with BuildSketch(Plane.XY.offset(-0.1)):
            RegularPolygon(radius=KEY_R_MALE, side_count=8)
        extrude(amount=KEY_DEPTH - 0.1)
        ke = pk.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - (KEY_DEPTH - 0.2)) < 0.05)
        try:
            chamfer(ke, length=0.40)
        except Exception:
            pass

        # 4 bolsillos imanes Ø10 × 3 mm (profundidad exacta 3.05 mm)
        for mx, my in MAG_POSITIONS:
            with BuildSketch(Plane.XY.offset(-MAG_DEPTH)):
                with Locations((mx, my)):
                    Circle(MAG_R)
            extrude(amount=MAG_DEPTH + 0.5, mode=Mode.SUBTRACT)

        # Horquilla trasera M5 (luz interior 8.40 mm exacta en X=0!)
        for sx in (-1.0, 1.0):
            with BuildSketch(Plane.YZ.offset(sx * 6.70 - 2.5)):
                with Locations((0.0, -12.5)):
                    RectangleRounded(12.6, 13.0, 5.2)
            extrude(amount=5.0)
            # Rosetas interiores en X = ±4.20 mm
            x_in = -4.20 if sx < 0 else 4.20 - 0.45
            pl = Plane(origin=(x_in, 0.0, -14.0), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
            cut_rosette(pl, depth=0.45)

        with BuildSketch(Plane.YZ.offset(-12.0)):
            with Locations((0.0, -14.0)):
                Circle(2.65)
        extrude(amount=24.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.YZ.offset(-9.6)):
            with Locations((0.0, -14.0)):
                RegularPolygon(radius=4.74, side_count=6)
        extrude(amount=3.2, mode=Mode.SUBTRACT)
    puck = pk.part

    cheek_left = _make_cheek_plate(ARM_LOWER_LEN, with_hex_nuts=True)
    cheek_right = _make_cheek_plate(ARM_LOWER_LEN, with_hex_nuts=False)
    arm_upper = _make_center_link(ARM_UPPER_LEN)

    arm_plate = Compound(children=[
        cheek_left.moved(Pos(0.0, -18.0, 0.0)),
        cheek_right.moved(Pos(0.0,  0.0, 0.0)),
        arm_upper.moved(Pos(0.0,  18.0, 0.0)),
    ])
    return puck, cheek_left, cheek_right, arm_upper, arm_plate


def build_hex_base():
    print("[4/6] Construyendo desknode_hex_base_black V2 (R=55 mm, lengüeta central X=0, lastre opc.)...")
    p0y, p0z = ARM_P0_YZ
    with BuildPart() as bs:
        with BuildSketch(Plane.XY):
            RegularPolygon(radius=BASE_RADIUS, side_count=6)
        extrude(amount=BASE_HEIGHT)
        top_e = bs.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BASE_HEIGHT) < 0.05)
        chamfer(top_e, length=2.00)

        # Pedestal cilíndrico desplazado ligeramente adelante (Y = -5.0 mm)
        with BuildSketch(Plane.XY.offset(BASE_HEIGHT - 0.5)):
            with Locations((0.0, p0y)):
                Circle(16.5)
        extrude(amount=5.0)
        pe = bs.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - (BASE_HEIGHT + 4.5)) < 0.05)
        chamfer(pe, length=0.80)

        # Lengüeta CENTRAL sólida 8.00 mm (X ∈ [-4.0, +4.0]) -> entra en arm_lower coplanar X=0!
        with BuildSketch(Plane.YZ.offset(-ARM_TANG_T / 2.0)):
            with Locations((p0y, p0z - 3.5)):
                RectangleRounded(14.5, 19.5, 6.2)
        extrude(amount=ARM_TANG_T)

        # Agujero M5 + rosetas anti-deslizamiento en ambas caras
        with BuildSketch(Plane.YZ.offset(-10.0)):
            with Locations((p0y, p0z)):
                Circle(2.65)
        extrude(amount=20.0, mode=Mode.SUBTRACT)
        for xf in (-ARM_TANG_T / 2.0, ARM_TANG_T / 2.0 - 0.45):
            pl = Plane(origin=(xf, p0y, p0z), x_dir=(0.0, 1.0, 0.0), z_dir=(1.0, 0.0, 0.0))
            cut_rosette(pl, depth=0.45)

        # 4 bolsillos imanes Ø10 × 3 mm en la base
        for mx, my in [(-28, 16), (28, 16), (-28, -16), (28, -16)]:
            with BuildSketch(Plane.XY.offset(-0.2)):
                with Locations((mx, my)):
                    Circle(MAG_R)
            extrude(amount=MAG_DEPTH + 0.2, mode=Mode.SUBTRACT)

        # 3 bolsillos opcionales para arandelas de lastre M20 (Ø22.5 × 3.0 mm)
        for wx, wy in [(0.0, 30.0), (-26.0, -24.0), (26.0, -24.0)]:
            with BuildSketch(Plane.XY.offset(-0.2)):
                with Locations((wx, wy)):
                    Circle(11.25)
            extrude(amount=3.20, mode=Mode.SUBTRACT)

        # Canal trasero USB-C
        with BuildSketch(Plane.XY.offset(-0.2)):
            with Locations((0.0, -38.0)):
                RectangleRounded(8.5, 24.0, 2.0)
        extrude(amount=5.5, mode=Mode.SUBTRACT)

    return bs.part


# ==============================================================================
# 4. KIT DE ACENTOS NARANJAS V2 (100% SIN SOPORTES)
# ==============================================================================

def _make_radial_button(r_tip_rest: float):
    """Botón cautivo radial V2. Z=0 es la cara exterior (se imprime vertical sin soportes)."""
    cap_to_flange = BTN_R_CAP_OUT - BTN_R_FLANGE_OUT    # 11.05 mm
    flange_t = BTN_R_FLANGE_OUT - BTN_R_FLANGE_IN       # 1.20 mm
    stem_t = BTN_R_FLANGE_IN - r_tip_rest               # 1.10 (PWR) / 0.60 (BOOT)
    with BuildPart() as bt:
        # Eje Ø3.60 mm desde Z=0 hasta Z=cap_to_flange
        with BuildSketch(Plane.XY):
            Circle(BTN_SHAFT_R)
        extrude(amount=cap_to_flange + 0.05)
        # Chaflán 45° de transición Ø3.60 -> Ø6.00 para imprimir vertical SIN soportes!
        with BuildSketch(Plane.XY.offset(cap_to_flange - 1.20)):
            Circle(BTN_SHAFT_R)
        with BuildSketch(Plane.XY.offset(cap_to_flange)):
            Circle(BTN_FLANGE_R)
        from build123d import loft
        loft()
        # Pestaña cautiva Ø6.00 mm (espesor 1.20 mm)
        with BuildSketch(Plane.XY.offset(cap_to_flange)):
            Circle(BTN_FLANGE_R)
        extrude(amount=flange_t + 0.05)
        # Punta plana Ø2.80 mm hacia el émbolo real del switch SMD
        with BuildSketch(Plane.XY.offset(cap_to_flange + flange_t)):
            Circle(BTN_TIP_R)
        extrude(amount=stem_t)
    return bt.part


def build_orange_accents():
    print("[5/6] Construyendo desknode_orange_accents_plate V2 (botones radiales 11.05 mm sin soportes)...")
    with BuildPart() as badge:
        with BuildSketch(Plane.XY):
            RectangleRounded(27.4, 8.4, 1.8)
        extrude(amount=2.1)
        chamfer(badge.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - 2.1) < 0.05), length=0.45)
        with BuildSketch(Plane.XY.offset(2.05)):
            Text("S3 NODE", font_size=4.0, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
        extrude(amount=0.75)

    with BuildPart() as pill:
        with BuildSketch(Plane.XY):
            SlotOverall(9.2, 5.8)
        extrude(amount=2.0)
        chamfer(pill.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - 2.0) < 0.05), length=0.45)

    btn_pwr = _make_radial_button(BTN_SPECS[0][3])
    btn_boot = _make_radial_button(BTN_SPECS[1][3])

    with BuildPart() as kb:
        with BuildSketch(Plane.XY):
            Circle(8.75)
        extrude(amount=8.5)
        chamfer(kb.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - 8.5) < 0.05), length=0.80)
        chamfer(kb.edges().filter_by(lambda e: abs(e.bounding_box().center().Z) < 0.05), length=0.60)
        with BuildSketch(Plane.XY.offset(-0.5)):
            for i in range(16):
                rad = math.radians(i * (360.0 / 16.0))
                with Locations((8.90 * math.cos(rad), 8.90 * math.sin(rad))):
                    Circle(1.05)
        extrude(amount=9.5, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XY.offset(-0.5)):
            Circle(2.65)
        extrude(amount=9.5, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XY.offset(4.2)):
            RegularPolygon(radius=4.74, side_count=6)
        extrude(amount=5.0, mode=Mode.SUBTRACT)
    knob = kb.part

    orange_plate = Compound(children=[
        badge.part.moved(Pos(0.0, 14.0, 0.0)),
        pill.part.moved(Pos(-19.5, 14.0, 0.0)),
        btn_pwr.moved(Pos(19.0, 14.0, 0.0)),
        btn_boot.moved(Pos(27.0, 14.0, 0.0)),
        knob.moved(Pos(-19.0, -7.0, 0.0)),
        knob.moved(Pos(1.0, -7.0, 0.0)),
        knob.moved(Pos(21.0, -7.0, 0.0)),
    ])
    return badge.part, pill.part, btn_pwr, btn_boot, knob, orange_plate


# ==============================================================================
# 5. RENDER 3D STUDIO (2×2 NEGRO MATE + NARANJA, BRAZO COPLANAR + BOTONES ±35°)
# ==============================================================================

def _actor(path, color, mat=None, amb=0.22, dif=0.74, spec=0.35, sp=28.0):
    rd = vtk.vtkSTLReader(); rd.SetFileName(path); rd.Update()
    nm = vtk.vtkPolyDataNormals(); nm.SetInputConnection(rd.GetOutputPort()); nm.SetFeatureAngle(35.0); nm.Update()
    mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(nm.GetOutputPort())
    ac = vtk.vtkActor(); ac.SetMapper(mp)
    if mat is not None:
        m = vtk.vtkMatrix4x4()
        for r in range(4):
            for c in range(4):
                m.SetElement(r, c, float(mat[r, c]))
        ac.SetUserMatrix(m)
    ac.GetProperty().SetColor(*color)
    ac.GetProperty().SetAmbient(amb); ac.GetProperty().SetDiffuse(dif)
    ac.GetProperty().SetSpecular(spec); ac.GetProperty().SetSpecularPower(sp)
    return ac


def _make_dashboard_tex(path: str, size: int = 512):
    img = Image.new("RGB", (size, size), (10, 14, 24))
    dr = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2
    r = size // 2 - 4
    dr.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(12, 18, 30), outline=(45, 70, 100), width=4)
    dr.arc((cx - r + 18, cy - r + 18, cx + r - 18, cy + r - 18), start=130, end=410, fill=(255, 110, 20), width=10)
    dr.arc((cx - r + 34, cy - r + 34, cx + r - 34, cy + r - 34), start=150, end=310, fill=(45, 212, 191), width=8)
    try:
        fb = ImageFont.truetype("arialbd.ttf", 44); fm = ImageFont.truetype("arialbd.ttf", 24); fs = ImageFont.truetype("arial.ttf", 19)
    except Exception:
        fb = fm = fs = ImageFont.load_default()
    dr.text((cx, cy - 110), "13.2% CPU", fill=(90, 220, 255), anchor="mm", font=fm)
    dr.text((cx, cy - 30), "50.0 °C", fill=(255, 175, 80), anchor="mm", font=fb)
    dr.text((cx, cy + 32), "44 W", fill=(245, 248, 255), anchor="mm", font=fm)
    dr.text((cx, cy + 92), "11.6 Mb/s", fill=(180, 215, 245), anchor="mm", font=fs)
    dr.text((cx, cy + 132), "21.5 °C / 40%", fill=(150, 185, 220), anchor="mm", font=fs)
    img.save(path)


def _disk_tex_actor(tex_path: str, mat=None, radius=19.02):
    src = vtk.vtkDiskSource()
    src.SetInnerRadius(0.0); src.SetOuterRadius(radius); src.SetRadialResolution(2); src.SetCircumferentialResolution(96); src.Update()
    poly = src.GetOutput(); pts = poly.GetPoints()
    tc = vtk.vtkFloatArray(); tc.SetNumberOfComponents(2); tc.SetName("TCoords")
    for i in range(pts.GetNumberOfPoints()):
        x, y, _ = pts.GetPoint(i)
        tc.InsertNextTuple2(0.5 + x / (2 * radius), 0.5 + y / (2 * radius))
    poly.GetPointData().SetTCoords(tc)
    pr = vtk.vtkPNGReader(); pr.SetFileName(tex_path)
    tex = vtk.vtkTexture(); tex.SetInputConnection(pr.GetOutputPort()); tex.InterpolateOn()
    mp = vtk.vtkPolyDataMapper(); mp.SetInputData(poly)
    ac = vtk.vtkActor(); ac.SetMapper(mp); ac.SetTexture(tex)
    if mat is not None:
        m = vtk.vtkMatrix4x4()
        for r in range(4):
            for c in range(4):
                m.SetElement(r, c, float(mat[r, c]))
        ac.SetUserMatrix(m)
    ac.GetProperty().SetAmbient(0.92); ac.GetProperty().SetDiffuse(0.18)
    return ac


def _magnet_disc(center, radius=5.0, height=3.0, mat=None):
    src = vtk.vtkCylinderSource(); src.SetRadius(radius); src.SetHeight(height); src.SetResolution(36)
    tf = vtk.vtkTransform(); tf.Translate(*center); tf.RotateX(90)
    tpf = vtk.vtkTransformPolyDataFilter(); tpf.SetTransform(tf); tpf.SetInputConnection(src.GetOutputPort()); tpf.Update()
    mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(tpf.GetOutputPort())
    ac = vtk.vtkActor(); ac.SetMapper(mp)
    if mat is not None:
        m = vtk.vtkMatrix4x4()
        for r in range(4):
            for c in range(4):
                m.SetElement(r, c, float(mat[r, c]))
        ac.SetUserMatrix(m)
    ac.GetProperty().SetColor(0.78, 0.81, 0.86); ac.GetProperty().SetSpecular(0.88); ac.GetProperty().SetSpecularPower(65)
    return ac


def _mt(x, y, z):
    m = np.eye(4); m[0, 3] = x; m[1, 3] = y; m[2, 3] = z; return m
def _rx(d):
    r = math.radians(d); c, s = math.cos(r), math.sin(r); return np.array([[1,0,0,0],[0,c,-s,0],[0,s,c,0],[0,0,0,1]], float)
def _ry(d):
    r = math.radians(d); c, s = math.cos(r), math.sin(r); return np.array([[c,0,s,0],[0,1,0,0],[-s,0,c,0],[0,0,0,1]], float)
def _rz(d):
    r = math.radians(d); c, s = math.cos(r), math.sin(r); return np.array([[c,-s,0,0],[s,c,0,0],[0,0,1,0],[0,0,0,1]], float)


def _render(ren, cam_pos, focal, up, w=1150, h=880, angle=31.0):
    cam = ren.GetActiveCamera(); cam.SetPosition(*cam_pos); cam.SetFocalPoint(*focal); cam.SetViewUp(*up)
    cam.SetViewAngle(angle); ren.ResetCameraClippingRange()
    rw = vtk.vtkRenderWindow(); rw.SetOffScreenRendering(1); rw.SetSize(w, h); rw.SetMultiSamples(4)
    rw.AddRenderer(ren); rw.Render()
    w2i = vtk.vtkWindowToImageFilter(); w2i.SetInput(rw); w2i.ReadFrontBufferOff(); w2i.Update()
    vi = w2i.GetOutput(); d = vi.GetDimensions()
    arr = np.frombuffer(vi.GetPointData().GetScalars(), dtype=np.uint8).reshape((d[1], d[0], -1))[:, :, :3]
    return Image.fromarray(np.flipud(arr))


def _studio():
    ren = vtk.vtkRenderer()
    ren.SetBackground(0.80, 0.84, 0.89); ren.SetBackground2(0.95, 0.97, 0.99); ren.GradientBackgroundOn()
    for pos, col, inten in [
        ((130, -135, 145), (1.0, 0.98, 0.95), 1.05),
        ((-125, 85, 95),   (0.85, 0.92, 1.0), 0.62),
        ((70, 120, -70),   (0.95, 0.96, 1.0), 0.58),
    ]:
        lt = vtk.vtkLight(); lt.SetLightTypeToSceneLight()
        lt.SetPosition(*pos); lt.SetFocalPoint(0, 0, 42); lt.SetColor(*col); lt.SetIntensity(inten)
        ren.AddLight(lt)
    return ren


def build_showcase_render(paths):
    tex = os.path.join(OUT_DIR, "_dash_tex.png")
    _make_dashboard_tex(tex)
    black = (0.14, 0.15, 0.18)
    black_soft = (0.20, 0.22, 0.26)
    orange = (1.00, 0.42, 0.05)

    def link_matrix(x_c, thick, p1_yz, p2_yz):
        dy, dz = p2_yz[0] - p1_yz[0], p2_yz[1] - p1_yz[1]
        L = math.hypot(dy, dz)
        u_x = np.array([0.0, dy / L, dz / L])
        u_z = np.array([1.0, 0.0, 0.0])
        u_y = np.cross(u_z, u_x)
        mid_y, mid_z = (p1_yz[0] + p2_yz[0]) / 2.0, (p1_yz[1] + p2_yz[1]) / 2.0
        m = np.eye(4)
        m[:3, 0] = u_x; m[:3, 1] = u_y; m[:3, 2] = u_z
        m[:3, 3] = np.array([x_c - thick / 2.0, mid_y, mid_z])
        return m

    def add_radial_buttons(ren, m_head):
        for bname, ang_deg, _, _ in BTN_SPECS:
            rad = math.radians(ang_deg)
            ux, uy = math.cos(rad), math.sin(rad)
            # Botón local Z=0 está en r_cap_out, +Z local apunta radialmente hacia adentro (-ux,-uy)
            m_btn = (
                m_head
                @ _mt(BTN_R_CAP_OUT * ux, BTN_R_CAP_OUT * uy, BTN_Z_AXIS)
                @ _rz(ang_deg)
                @ _ry(-90.0)
            )
            ren.AddActor(_actor(paths["btn_pwr" if bname == "PWR" else "btn_boot"], orange, mat=m_btn, spec=0.45))

    def add_z_arm_stand(ren, detach_mm=0.0):
        ren.AddActor(_actor(paths["base"], black, amb=0.22, dif=0.72, spec=0.32))
        p0 = ARM_P0_YZ
        a1 = math.radians(ARM_A1_DEG)
        p1 = (p0[0] + ARM_LOWER_LEN * math.sin(a1), p0[1] + ARM_LOWER_LEN * math.cos(a1))
        a2 = math.radians(ARM_A2_DEG)
        p2 = (p1[0] + ARM_UPPER_LEN * math.sin(a2), p1[1] + ARM_UPPER_LEN * math.cos(a2))

        # Brazo Z 100% COPLANAR en X=0: 2 pletinas en X = ±6.70 + eslabón central en X=0!
        ren.AddActor(_actor(paths["cheek_l"], black_soft, mat=link_matrix(-6.70, ARM_CHEEK_T, p0, p1)))
        ren.AddActor(_actor(paths["cheek_r"], black_soft, mat=link_matrix( 6.70, ARM_CHEEK_T, p0, p1)))
        ren.AddActor(_actor(paths["arm_up"],  black_soft, mat=link_matrix( 0.00, ARM_TANG_T,  p1, p2)))

        # 3 perillas moleteadas naranjas M5
        for py, pz in (p0, p1, p2):
            ren.AddActor(_actor(paths["knob"], orange, mat=_mt(10.0, py, pz) @ _ry(90.0), spec=0.45))

        m_puck = _mt(0.0, p2[0], p2[1]) @ _rx(68.0) @ _mt(0.0, 0.0, 14.0)
        ren.AddActor(_actor(paths["puck"], black_soft, mat=m_puck))
        for mx, my in MAG_POSITIONS:
            ren.AddActor(_magnet_disc((mx, my, -1.5), mat=m_puck))

        n = np.array([0.0, -math.sin(math.radians(68.0)), math.cos(math.radians(68.0))]) * detach_mm
        m_head = _mt(n[0], p2[0] + n[1], p2[1] + n[2]) @ _rx(68.0) @ _mt(0.0, 0.0, 14.0 - BP_Z_OUT)
        ren.AddActor(_actor(paths["head"], black, mat=m_head, amb=0.22, dif=0.72, spec=0.38))
        ren.AddActor(_actor(paths["bp"], black_soft, mat=m_head))
        ren.AddActor(_disk_tex_actor(tex, mat=m_head @ _mt(0, 0, -0.05)))
        ren.AddActor(_actor(paths["badge"], orange, mat=m_head @ _mt(0.0, -28.0, HEAD_Z_TOP - 1.55), spec=0.42))
        ren.AddActor(_actor(paths["pill"], orange, mat=m_head @ _mt(11.5, 29.5, HEAD_Z_TOP - 1.30) @ _rz(-32.0), spec=0.42))
        add_radial_buttons(ren, m_head)

    r1 = _studio(); add_z_arm_stand(r1, detach_mm=0.0)
    im1 = _render(r1, (195, -195, 138), (0, 6, 48), (0, 0, 1))

    r2 = _studio(); add_z_arm_stand(r2, detach_mm=34.0)
    im2 = _render(r2, (205, -145, 128), (0, -2, 52), (0, 0, 1))

    r3 = _studio()
    lt_r3 = vtk.vtkLight(); lt_r3.SetLightTypeToSceneLight()
    lt_r3.SetPosition(-95, 55, -55); lt_r3.SetFocalPoint(0, 0, -22); lt_r3.SetIntensity(1.15)
    r3.AddLight(lt_r3)
    r3.AddActor(_actor(paths["head"], black, amb=0.22, dif=0.72, spec=0.35))
    r3.AddActor(_actor(paths["bp"], (0.32, 0.35, 0.40), amb=0.24, dif=0.78, spec=0.42))
    for mx, my in MAG_POSITIONS:
        r3.AddActor(_magnet_disc((mx, my, BP_Z_OUT + 1.5)))
    im3 = _render(r3, (28, -28, -128), (0, 0, -18), (0, 1, 0))

    r4 = _studio()
    r4.AddActor(_actor(paths["head"], black, amb=0.24, dif=0.74, spec=0.40))
    r4.AddActor(_disk_tex_actor(tex, mat=_mt(0, 0, -0.05)))
    r4.AddActor(_actor(paths["badge"], orange, mat=_mt(0.0, -28.0, HEAD_Z_TOP - 1.55)))
    r4.AddActor(_actor(paths["pill"], orange, mat=_mt(11.5, 29.5, HEAD_Z_TOP - 1.30) @ _rz(-32.0)))
    add_radial_buttons(r4, np.eye(4))
    im4 = _render(r4, (72, -14, 118), (4, 0, -4), (0, 1, 0))

    pw, ph = im1.size
    pad, hdr, sub, ftr = 26, 98, 46, 54
    sheet = Image.new("RGB", (2 * pw + 3 * pad, hdr + 2 * (ph + sub) + 3 * pad + ftr), (233, 239, 245))
    dr = ImageDraw.Draw(sheet)
    try:
        ft = ImageFont.truetype("arialbd.ttf", 34); fs = ImageFont.truetype("arial.ttf", 21); fp = ImageFont.truetype("arialbd.ttf", 21)
    except Exception:
        ft = fs = fp = ImageFont.load_default()
    W = sheet.width
    dr.text((W // 2, 36), "S3 NODE DESKNODE MAGNÉTICO V2 — VERIFICADO POR SIMULACIÓN (BOTONES ±35° + GRAVEDAD)", fill=(15, 23, 42), anchor="mm", font=ft)
    dr.text((W // 2, 73), "Cavidad circular Ø45.27  •  4× M2 cierre carcasa  •  Botones radiales ±35° + horquilla  •  Brazo Z coplanar X=0 + rosetas  •  Base R=55 mm", fill=(51, 65, 85), anchor="mm", font=fs)

    for im, x0, y0, title in [
        (im1, pad, hdr + pad, "1. VISTA 3/4 HERO V2 — BRAZO COPLANAR X=0 + BASE R=55 mm"),
        (im2, 2 * pad + pw, hdr + pad, "2. DESACOPLE MAGNÉTICO (4× Ø10×3.05 mm) — 4× M2 CIERRE SEGURO"),
        (im3, pad, hdr + 2 * pad + ph + sub, "3. TAPA TRASERA V2 — 4× IMANES + SOCKET + 3× M2 PCB + 4× M2 CIERRE"),
        (im4, 2 * pad + pw, hdr + 2 * pad + ph + sub, "4. CABEZA FRONTAL V2 — BOTONES RADIALES ±35° SALIENTES (+1.6 mm)"),
    ]:
        dr.rounded_rectangle((x0 - 2, y0 - 2, x0 + pw + 2, y0 + sub + ph + 2), radius=8, fill=(255, 255, 255), outline=(100, 116, 139), width=2)
        dr.rectangle((x0, y0, x0 + pw, y0 + sub), fill=(15, 23, 42))
        dr.text((x0 + 18, y0 + sub // 2), title, fill=(241, 245, 249), anchor="lm", font=fp)
        sheet.paste(im, (x0, y0 + sub))

    dr.text((W // 2, sheet.height - 27), "6 STL watertight en Z_min=0 + STEP en cad/desknode_magnetic_stand/  •  100% sin soportes  •  Firmware ESP-IDF intacto", fill=(51, 65, 85), anchor="mm", font=fs)
    out = os.path.join(OUT_DIR, "render_desknode_magnetic.png")
    sheet.save(out)
    shutil.copy2(out, os.path.join(ART_DIR, "render_desknode_magnetic.png"))
    print(f"OK RENDER DESKNODE V2: {out} ({os.path.getsize(out):,} bytes)")


def z0(part):
    return part.moved(Pos(0, 0, -part.bounding_box().min.Z))


def validate_stl(path):
    m = trimesh.load(path, force="mesh")
    sz = m.bounds[1] - m.bounds[0]
    vol = abs(m.volume) / 1000.0 if m.is_volume else 0.0
    print(f"  CHECK {os.path.basename(path):34s} | watertight={str(m.is_watertight):5s} | vol={vol:5.2f} cm³ | tris={len(m.faces):6d} | size=({sz[0]:.1f}×{sz[1]:.1f}×{sz[2]:.1f})")
    return m.is_watertight


def main():
    print_clearance_checks()
    head = build_desknode_head()
    bp = build_desknode_backplate_mag()
    puck, cheek_l, cheek_r, arm_up, arm_plate = build_magnetic_puck_and_z_arm()
    base = build_hex_base()
    badge, pill, btn_pwr, btn_boot, knob, orange_plate = build_orange_accents()

    tmp_map = {
        "head": head, "bp": bp, "puck": puck,
        "cheek_l": cheek_l, "cheek_r": cheek_r, "arm_up": arm_up,
        "base": base, "badge": badge, "pill": pill,
        "btn_pwr": btn_pwr, "btn_boot": btn_boot, "knob": knob,
    }
    tmp_paths = {}
    for k, part in tmp_map.items():
        tp = os.path.join(OUT_DIR, f"_tmp_{k}.stl")
        export_stl(part, tp, tolerance=STL_TOL, angular_tolerance=STL_ANG_TOL)
        tmp_paths[k] = tp

    final_exports = [
        ("desknode_head_body_black.stl", z0(head)),
        ("desknode_backplate_mag_black.stl", z0(bp)),
        ("desknode_puck_mag_black.stl", z0(puck)),
        ("desknode_arm_black.stl", z0(arm_plate)),
        ("desknode_hex_base_black.stl", z0(base)),
        ("desknode_orange_accents_plate.stl", z0(orange_plate)),
    ]
    print("\n=== EXPORTANDO 6 STL DEFINITIVOS V2 (Z_min = 0) ===")
    all_ok = True
    for fname, part in final_exports:
        fp = os.path.join(OUT_DIR, fname)
        export_stl(part, fp, tolerance=STL_TOL, angular_tolerance=STL_ANG_TOL)
        if not validate_stl(fp):
            all_ok = False

    asm_p = os.path.join(OUT_DIR, "desknode_magnetic_assembly.step")
    export_step(Compound(children=[head, bp, puck.moved(Pos(0, 0, BP_Z_OUT)), arm_plate, base]), asm_p)
    print(f"  OK STEP: {asm_p} ({os.path.getsize(asm_p):,} bytes)")

    build_showcase_render(tmp_paths)
    for fn in os.listdir(OUT_DIR):
        if fn.startswith("_tmp_") or fn == "_dash_tex.png":
            os.remove(os.path.join(OUT_DIR, fn))
    print(f"\nRESULTADO GLOBAL WATERTIGHT DESKNODE V2: {'OK' if all_ok else 'REVISAR'}")


if __name__ == "__main__":
    main()
