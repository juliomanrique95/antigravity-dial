"""
Modelado 3D paramétrico EDICIÓN 16K UV (SLA/MSLA ~14–19 µm XY)
Case tipo reloj "Squircle / Cushion" con MECANISMO OFICIAL APPLE WATCH para:
  Waveshare ESP32-S3-Touch-LCD-1.46 + manilla Apple Watch 44/45/46/49 mm

Mecanismo de correa extraído de los planos vectoriales NX OFICIALES de Apple:
  Accessory Design Guidelines for Apple Devices (rev. 2026-12-17, pág. 210–214)
  - Perfil transversal real en lágrima/cuña redondeada (NO T cuadrada):
      3.21 mm nominal -> 2.75 mm boca exterior, prof. 4.88 mm (+0.07 mm holgura UV/lado)
  - Contorno exterior curvo oficial CURVE AT LUG MIDLINE (49 mm, ancho 35.66 mm)
  - Bolsillo central de pestillo oficial: 5.21 × 1.93 mm a 1.01 mm de la nariz interna
  - Botón de liberación trasero tipo cápsula (flexura en "U" de 0.32 mm en resina Tough UV)

Orientación NATIVA 0° (fiel a la foto de referencia):
  - USB-C a las 6:00 escalonado POR ENCIMA del riel Apple Watch (con marco biselado 0.4 mm).
  - Cuerpo cushion redondeado (fillet superior 2.2 mm, inferior 1.4 mm) + ranura ecuatorial.
  - Bisel circular de relojería con 144 micro-dientes radiales + rehaut con 12 índices horarios.
  - Rejillas acústicas avellanadas 16K: 17 orificios (5-7-5) en 10:30 y 11 (3-5-3) en 7:30 (MIC).
  - Flanco derecho: 3 ranuras de altavoz enmarcadas + teclas PWR (5 estrías táctiles) y BOOT (lisa + hoyuelo).
  - Tapas traseras con grabado relojero en bajo relieve, canal de cables LiPo y 3 avellanados M2.
  - Exportación STL ultra fina (tol=0.006 mm, ang=0.03) sin faceteado en 16K.

NO modifica ningún archivo del firmware ESP-IDF.
"""

from __future__ import annotations

import math
import os

import trimesh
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
# 1. PARÁMETROS MAESTROS (mm) — COORDENADAS NATIVAS DEL STEP OFICIAL
# ==============================================================================

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\3d_uv_case"
os.makedirs(OUT_DIR, exist_ok=True)

# Placa Waveshare ESP32-S3-Touch-LCD-1.46 (vidrio estándar, orientación 0°)
GLASS_OD = 44.77
GLASS_R = GLASS_OD / 2.0
GLASS_THICK = 1.60
AA_DIAM = 36.96

# Holguras resina UV 16K Tough / ABS-Like
UV_CLR = 0.12
UV_GLASS_CLR = 0.14

# Cuerpo principal squircle / cushion esculpido
SQ_W = 50.60
SQ_H = 50.60
SQ_R = 16.50
BODY_Z_BOT = -16.80
BODY_Z_TOP = 0.20

# Bisel circular de relojería (144 micro-dientes + rehaut inclinado + 12 índices)
BEZEL_Z_BOT = 0.10
BEZEL_Z_TOP = 1.30
BEZEL_OUT_R = 22.60        # Ø45.2 mm
BEZEL_IN_R = 19.00         # Ø38.0 mm (deja AA Ø36.96 con +0.52 mm radial)
KNURL_COUNT = 144          # paso 2.5° -> ~0.90 mm entre dientes (~15 px por surco en 16K)
KNURL_R_IN = 20.55
KNURL_R_OUT = 22.50
KNURL_W = 0.28
KNURL_Z_BOT = 0.78

# Cavidades internas
GLASS_SEAT_R = GLASS_R + UV_GLASS_CLR  # Ø45.05 mm
GLASS_SEAT_Z = -1.75
CAVITY_W = 44.60
CAVITY_H = 44.60
CAVITY_R = 14.00
CAVITY_Z_BOT = -12.20
COVER_RECESS_Z_BOT = -16.95

# Coordenadas nativas del STEP oficial
USB_C_CENTER_Z = -8.61
USB_C_EXT_W = 12.60
USB_C_EXT_H = 6.40
USB_C_INT_W = 9.60
USB_C_INT_H = 4.60

PWR_POS = (14.32, 9.92, -8.10)      # X_max switch = 16.67
BOOT_POS = (14.72, -10.20, -8.10)   # X_max switch = 17.08
MIC_POS = (-14.20, -12.05, -8.00)

# 3 separadores M2 (H3.5, terminan en Z = -10.90)
M2_STANDOFFS = [
    (0.00, 17.75),
    (12.00, -14.95),
    (-11.54, -15.45),
]

# Rieles Apple Watch OFICIALES (Accessory Design Guidelines R32, pág. 210 — 49 mm / compatible 44-46 mm)
APPLE_LUG_WIDTH = 35.66            # Ancho total oficial 49 mm (X ∈ [-17.83, +17.83])
APPLE_LUG_DEPTH = 4.88             # Profundidad radial desde nariz interna hasta boca exterior
LUG_Y_IN = 22.00                   # Unión interna dentro del squircle
LUG_Y_OUT_MAX = 28.80              # Cara exterior central (lug-to-lug = 57.60 mm)
LUG_Y_NOSE = LUG_Y_OUT_MAX - APPLE_LUG_DEPTH  # 23.92 mm (1.62 mm sólidos contra cavidad ±22.30)

LUG_Z_TOP = -12.40                 # Deja 1.475 mm sobre techo del canal (-13.875) y 1.075 bajo alivio USB-C (-12.80)
LUG_Z_BOT = -18.55                 # Deja 1.325 mm bajo suelo del canal (-17.225)
SLOT_Z_CENTER = -15.55

# Perfil transversal OFICIAL Apple (SECTION B-B, pág. 210) + holgura UV 16K (+0.07 mm/lado = +0.14 mm altura)
# Pares (d desde nariz interna [mm], ±z desde SLOT_Z_CENTER [mm])
APPLE_PROFILE_D_Z = [
    (0.00, 0.620),
    (0.20, 0.990),
    (0.40, 1.230),
    (0.60, 1.390),
    (0.80, 1.510),
    (1.00, 1.580),
    (1.20, 1.640),
    (1.40, 1.665),
    (1.60, 1.675),   # Altura máx. interior = 3.350 mm (nominal Apple 3.21 ±0.03)
    (2.00, 1.670),
    (2.40, 1.645),
    (2.80, 1.610),
    (3.20, 1.575),
    (3.60, 1.540),
    (4.00, 1.505),
    (4.40, 1.470),
    (4.65, 1.445),   # Boca exterior = 2.890 mm (nominal Apple 2.75 mm, cuña retenedora ~4.3°/lado)
    (5.80, 1.445),   # Extensión limpia para atravesar cara exterior curva
]

# Contorno exterior curvo OFICIAL Apple (CURVE AT LUG MIDLINE, 49 mm, pág. 210)
# Pares (|X| [mm], caída ΔY hacia el centro desde LUG_Y_OUT_MAX [mm])
APPLE_MIDLINE_DROPS = [
    (0.00,  0.00),
    (11.00, 0.00),
    (12.00, 0.58),
    (13.00, 0.85),
    (14.00, 1.20),
    (15.00, 1.65),
    (16.00, 2.22),
    (17.00, 2.95),
    (17.83, 3.87),
]

# Bolsillo central de pestillo oficial (SECTION A-A: 5.21 × 1.93 en bolsillo 2.01 a 1.01 mm de la nariz)
LATCH_POCKET_W = 5.45              # +0.24 mm holgura UV sobre 5.21 mm
LATCH_POCKET_D = 2.25              # +0.24 mm holgura UV sobre 2.01 mm
LATCH_POCKET_POS = 1.01 + 1.005    # centro a 2.015 mm de la nariz interna -> Y = ±25.935 mm
LATCH_POCKET_DEPTH = 0.60          # Z = -17.225 -> -17.825 mm
LATCH_Z_FLOOR = SLOT_Z_CENTER - 1.675        # -17.225 mm
LATCH_Z_POCKET_BOT = LATCH_Z_FLOOR - LATCH_POCKET_DEPTH  # -17.825 mm
USLOT_W = 0.32                     # Ranura flexura en "U" para el botón de liberación trasero tipo cápsula

# Teclas laterales cautivas
BTN_SLOT_W = 6.60
BTN_SLOT_H = 3.00
BTN_CAP_W = BTN_SLOT_W - 2 * UV_CLR    # 6.36 mm
BTN_CAP_H = BTN_SLOT_H - 2 * UV_CLR    # 2.76 mm
BTN_FLANGE_W = 8.40
BTN_FLANGE_H = 4.60

# Precisión de malla STL 16K (ultra suave, sin faceteado)
STL_TOL = 0.006
STL_ANG_TOL = 0.03


# ==============================================================================
# 2. UTILIDADES
# ==============================================================================

def make_apple_official_lug_profile(sign_y: float, y_nose: float = LUG_Y_NOSE, z_center: float = SLOT_Z_CENTER):
    """Polilínea Y-Z del perfil oficial Apple Watch en lágrima/cuña redondeada (SECTION B-B, pág. 210)."""
    s = sign_y
    pts = []
    # Contorno superior: de boca exterior (d máx) hasta nariz interna (d=0)
    for d, hz in reversed(APPLE_PROFILE_D_Z):
        pts.append((s * (y_nose + d), z_center + hz))
    # Contorno inferior: de nariz interna (d=0) hasta boca exterior (d máx)
    for d, hz in APPLE_PROFILE_D_Z:
        pts.append((s * (y_nose + d), z_center - hz))
    return pts


def make_apple_midline_housing(sign_y: float, y_out_max: float = LUG_Y_OUT_MAX, y_in: float = LUG_Y_IN):
    """Polilínea X-Y del contorno curvo oficial Apple (CURVE AT LUG MIDLINE, 49 mm, pág. 210)."""
    s = sign_y
    pts = []
    # Base interna pegada al squircle (de izq a der)
    pts.append((-18.50, s * y_in))
    # Lado izquierdo subiendo por la curva oficial (de |X|=17.83 hasta 11.00)
    for ax, dy in reversed(APPLE_MIDLINE_DROPS):
        if ax == 0.0:
            continue
        pts.append((-ax, s * (y_out_max - dy)))
    # Centro recto (|X| = 0)
    pts.append((0.0, s * y_out_max))
    # Lado derecho bajando por la curva oficial (de 11.00 hasta 17.83)
    for ax, dy in APPLE_MIDLINE_DROPS:
        if ax == 0.0:
            continue
        pts.append((ax, s * (y_out_max - dy)))
    # Cierre al squircle
    pts.append((18.50, s * y_in))
    return pts


def cut_apple_band_release_mechanism(sign_y: float, y_nose: float, z_slot: float, z_bot: float):
    """Corta bolsillo oficial Apple (5.45×2.25) + flexura en 'U' de botón de liberación trasero."""
    s = sign_y
    y_latch = s * (y_nose + LATCH_POCKET_POS)
    z_floor = z_slot - 1.675
    z_pbot = z_floor - LATCH_POCKET_DEPTH

    # 1) Bolsillo interno donde traba el pestillo de resorte (5.21 × 1.93 mm)
    with BuildSketch(Plane.XY.offset(z_pbot)) as sk_p:
        with Locations((0.0, y_latch)):
            SlotOverall(LATCH_POCKET_W, LATCH_POCKET_D)
    extrude(to_extrude=sk_p.sketch, amount=LATCH_POCKET_DEPTH + 0.15, mode=Mode.SUBTRACT)

    # 2) Ranura en "U" de 0.32 mm que convierte la pared trasera bajo el bolsillo en botón cápsula
    #    Despejada +0.25 mm de los bordes del bolsillo (evita aristas no-manifold tangentes!)
    y_inner_hinge = s * (y_nose + 0.72)      # ~24.64 mm
    y_outer_cut = s * (y_nose + 3.58)        # ~27.50 mm (libre del bolsillo 27.06 y del chaflán 28.15!)
    y_mid_leg = (y_inner_hinge + y_outer_cut) / 2.0
    leg_len = abs(y_outer_cut - y_inner_hinge)
    x_leg = LATCH_POCKET_W / 2.0 + USLOT_W / 2.0 + 0.25  # 3.135 mm (0.25 mm de pared limpia fuera del bolsillo)
    u_h = (z_floor - z_bot) + 0.45

    with BuildSketch(Plane.XY.offset(z_bot - 0.35)) as sk_u:
        # Lateral izq. y der.
        with Locations((-x_leg, y_mid_leg)):
            Rectangle(USLOT_W, leg_len)
        with Locations((x_leg, y_mid_leg)):
            Rectangle(USLOT_W, leg_len)
        # Tramo exterior (cierra la U lejos de la bisagra)
        with Locations((0.0, y_outer_cut - s * (USLOT_W / 2.0))):
            Rectangle(2 * x_leg + USLOT_W, USLOT_W)
    extrude(to_extrude=sk_u.sketch, amount=u_h, mode=Mode.SUBTRACT)

    # 3) Rebaje ligero en la bisagra interna (espesor ~0.60 mm para que flexione suave al presionar)
    with BuildSketch(Plane.XY.offset(z_bot - 0.10)) as sk_h:
        with Locations((0.0, y_inner_hinge)):
            Rectangle(LATCH_POCKET_W, 0.70)
    extrude(to_extrude=sk_h.sketch, amount=0.32, mode=Mode.SUBTRACT)

    # 4) Botón táctil ovalado en relieve suave (0.25 mm) en la cara exterior trasera (como Apple Watch Ultra)
    with BuildSketch(Plane.XY.offset(z_bot - 0.25)) as sk_b:
        with Locations((0.0, y_latch)):
            SlotOverall(4.80, 1.85)
    extrude(to_extrude=sk_b.sketch, amount=0.30, mode=Mode.ADD)


def cut_curved_acoustic_grille(center_deg: float, rows_counts, r_vals, hole_r=0.325, cs_r=0.475, cs_depth=0.35, z_from=-6.0, z_to=2.0):
    """Dibuja perforación Ø0.65 mm + avellanado Ø0.95 mm × 0.35 mm en arco."""
    # Perforaciones pasantes
    with BuildSketch(Plane.XY.offset(z_from)) as sk_hole:
        for r_cur, cnt in zip(r_vals, rows_counts):
            d_ang = math.degrees(1.35 / r_cur)
            for i in range(cnt):
                ang = math.radians(center_deg + (i - (cnt - 1) / 2.0) * d_ang)
                with Locations((r_cur * math.cos(ang), r_cur * math.sin(ang))):
                    Circle(hole_r)
    extrude(to_extrude=sk_hole.sketch, amount=z_to - z_from, mode=Mode.SUBTRACT)

    # Avellanados superficiales en la cara frontal Z = BODY_Z_TOP (0.20)
    with BuildSketch(Plane.XY.offset(BODY_Z_TOP - cs_depth)) as sk_cs:
        for r_cur, cnt in zip(r_vals, rows_counts):
            d_ang = math.degrees(1.35 / r_cur)
            for i in range(cnt):
                ang = math.radians(center_deg + (i - (cnt - 1) / 2.0) * d_ang)
                with Locations((r_cur * math.cos(ang), r_cur * math.sin(ang))):
                    Circle(cs_r)
    extrude(to_extrude=sk_cs.sketch, amount=cs_depth + 0.60, mode=Mode.SUBTRACT)


# ==============================================================================
# 3. CONSTRUCTORES 16K
# ==============================================================================

def build_case_body_16k():
    print("[1/5] Construyendo cuerpo principal EDICIÓN 16K (case_body_uv)...")
    with BuildPart() as body:
        # 1) Bloque principal cushion squircle + fillets orgánicos ANTES de cavidades
        with BuildSketch(Plane.XY.offset(BODY_Z_BOT)):
            RectangleRounded(SQ_W, SQ_H, SQ_R)
        extrude(amount=BODY_Z_TOP - BODY_Z_BOT)

        top_edges = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BODY_Z_TOP) < 0.05)
        bot_edges = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - BODY_Z_BOT) < 0.05)
        try:
            fillet(top_edges, radius=2.20)
        except Exception as exc:
            print(f"  WARN fillet superior 2.2 ({exc}) -> usando chamfer escalonado")
            chamfer(top_edges, length=1.60)
        try:
            fillet(bot_edges, radius=1.40)
        except Exception as exc:
            print(f"  WARN fillet inferior 1.4 ({exc}) -> usando chamfer 1.0")
            chamfer(bot_edges, length=1.00)

        # 2) Ranura perimetral decorativa "equator groove" (0.36 ancho × 0.30 prof. en Z=-4.20)
        with BuildSketch(Plane.XY.offset(-4.38)):
            RectangleRounded(SQ_W + 1.0, SQ_H + 1.0, SQ_R + 0.5)
            RectangleRounded(SQ_W - 0.60, SQ_H - 0.60, SQ_R - 0.30, mode=Mode.SUBTRACT)
        extrude(amount=0.36, mode=Mode.SUBTRACT)

        # 3) Guardas curvas OFICIALES Apple Watch 49 mm / 44-46 mm (Z ∈ [-18.55, -12.40])
        for sy in (1.0, -1.0):
            pts_xy = make_apple_midline_housing(sy)
            with BuildSketch(Plane.XY.offset(LUG_Z_BOT)):
                Polygon(*pts_xy, align=None)
            extrude(amount=LUG_Z_TOP - LUG_Z_BOT)

        # Suavizado inferior de guardas (antes de cortar canal y ranura en U)
        lug_bot_e = body.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - LUG_Z_BOT) < 0.05)
        try:
            chamfer(lug_bot_e, length=0.65)
        except Exception as exc:
            print(f"  WARN chamfer guarda inf ({exc})")

        # 4) Bisel circular de relojería (Ø45.2 ext / Ø38.0 int, Z ∈ [0.10, 1.30])
        with BuildSketch(Plane.XY.offset(BEZEL_Z_BOT)):
            Circle(BEZEL_OUT_R)
            Circle(BEZEL_IN_R, mode=Mode.SUBTRACT)
        extrude(amount=BEZEL_Z_TOP - BEZEL_Z_BOT)

        # Chaflán exterior 0.40 mm + rehaut interior inclinado 0.65 mm
        bz_top_out = body.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05
            and e.bounding_box().size.X > BEZEL_OUT_R * 1.8
        )
        chamfer(bz_top_out, length=0.40)

        bz_top_in = body.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - BEZEL_Z_TOP) < 0.05
            and e.bounding_box().size.X < BEZEL_IN_R * 2.15
        )
        try:
            chamfer(bz_top_in, length=0.65)
        except Exception as exc:
            print(f"  WARN rehaut chamfer ({exc})")

        # 5) 144 micro-dientes radiales 3D reales (paso 2.5°, ancho 0.28 mm)
        knurl_r_mid = (KNURL_R_IN + KNURL_R_OUT) / 2.0
        knurl_len = KNURL_R_OUT - KNURL_R_IN + 0.30
        knurl_h = BEZEL_Z_TOP - KNURL_Z_BOT + 0.25
        with BuildSketch(Plane.XY.offset(KNURL_Z_BOT)):
            for k in range(KNURL_COUNT):
                ang = k * (360.0 / KNURL_COUNT)
                rad = math.radians(ang)
                with Locations((knurl_r_mid * math.cos(rad), knurl_r_mid * math.sin(rad))):
                    with Locations(Rot(0, 0, ang)):
                        Rectangle(knurl_len, KNURL_W)
        extrude(amount=knurl_h, mode=Mode.SUBTRACT)

        # 6) 12 micro-índices horarios en el anillo interior (rehaut) cada 30°
        with BuildSketch(Plane.XY.offset(0.78)):
            for h in range(12):
                ang = h * 30.0
                rad = math.radians(ang)
                idx_len = 1.05 if h % 3 == 0 else 0.78
                idx_w = 0.34 if h % 3 == 0 else 0.26
                with Locations((19.58 * math.cos(rad), 19.58 * math.sin(rad))):
                    with Locations(Rot(0, 0, ang)):
                        Rectangle(idx_len, idx_w)
        extrude(amount=0.65, mode=Mode.SUBTRACT)

        # 7) Cavidades internas
        with BuildSketch(Plane.XY.offset(GLASS_SEAT_Z)):
            Circle(GLASS_SEAT_R)
        extrude(amount=0.00 - GLASS_SEAT_Z, mode=Mode.SUBTRACT)

        with BuildSketch(Plane.XY.offset(GLASS_SEAT_Z)):
            Circle(BEZEL_IN_R)
        extrude(amount=BEZEL_Z_TOP + 2.0 - GLASS_SEAT_Z, mode=Mode.SUBTRACT)

        with BuildSketch(Plane.XY.offset(CAVITY_Z_BOT)):
            RectangleRounded(CAVITY_W, CAVITY_H, CAVITY_R)
        extrude(amount=GLASS_SEAT_Z - CAVITY_Z_BOT, mode=Mode.SUBTRACT)

        with BuildSketch(Plane.XY.offset(COVER_RECESS_Z_BOT)):
            RectangleRounded(CAVITY_W, CAVITY_H, CAVITY_R)
        extrude(amount=CAVITY_Z_BOT - COVER_RECESS_Z_BOT + 0.05, mode=Mode.SUBTRACT)

        # Bolsillo inferior para FPC LCD y cuerpo USB-C
        with BuildSketch(Plane.XY.offset(CAVITY_Z_BOT)):
            with Locations((0, -21.2)):
                RectangleRounded(12.2, 4.4, 1.5)
        extrude(amount=GLASS_SEAT_Z - CAVITY_Z_BOT, mode=Mode.SUBTRACT)

        # 8) Rieles OFICIALES Apple Watch (perfil lágrima/cuña SECTION B-B + botón liberación trasero)
        for sy in (1.0, -1.0):
            pts_yz = make_apple_official_lug_profile(sy)
            with BuildSketch(Plane.YZ.offset(-20.0)):
                Polygon(*pts_yz, align=None)
            extrude(amount=40.0, mode=Mode.SUBTRACT)

            # Bolsillo oficial del pestillo (5.45×2.25) + flexura en U + botón cápsula trasero
            cut_apple_band_release_mechanism(sy, LUG_Y_NOSE, SLOT_Z_CENTER, LUG_Z_BOT)

        # Alivio central superior en guarda 6:00 para enchufes USB-C gruesos (deja 1.075 mm sólidos sobre canal!)
        with BuildSketch(Plane.XY.offset(-12.80)):
            with Locations((0, -26.5)):
                RectangleRounded(15.0, 6.2, 1.5)
        extrude(amount=1.20, mode=Mode.SUBTRACT)

        # 9) Cajera USB-C 6:00 con marco exterior biselado 16K
        with BuildSketch(Plane.XZ.offset(24.90)):
            with Locations((0, USB_C_CENTER_Z)):
                SlotOverall(13.80, 7.40)
        extrude(amount=3.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XZ.offset(23.40)):
            with Locations((0, USB_C_CENTER_Z)):
                SlotOverall(USB_C_EXT_W, USB_C_EXT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XZ.offset(19.00)):
            with Locations((0, USB_C_CENTER_Z)):
                SlotOverall(USB_C_INT_W, USB_C_INT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)

        # 10) Botones laterales derechos con marco rebajado 0.35 mm
        for bx, by, bz in (PWR_POS, BOOT_POS):
            with BuildSketch(Plane.YZ.offset(24.90)):
                with Locations((by, bz)):
                    SlotOverall(7.80, 4.00)
            extrude(amount=2.5, mode=Mode.SUBTRACT)
            with BuildSketch(Plane.YZ.offset(21.0)):
                with Locations((by, bz)):
                    SlotOverall(BTN_SLOT_W, BTN_SLOT_H)
            extrude(amount=7.0, mode=Mode.SUBTRACT)

        # 11) Rejillas acústicas avellanadas 16K (Ø0.65 mm + avellanado Ø0.95 mm)
        # 11a) Esquina superior izquierda (135° / 10:30, 5-7-5 = 17 orificios)
        cut_curved_acoustic_grille(135.0, [5, 7, 5], [23.60, 24.65, 25.70], z_from=-4.0, z_to=2.0)

        # 11b) Esquina inferior izquierda (-135° / 7:30, 3-5-3 = 11 orificios -> MIC I2S)
        cut_curved_acoustic_grille(-135.0, [3, 5, 3], [23.60, 24.65, 25.70], z_from=-6.0, z_to=2.0)
        # Canal interno acústico directo al MEMS MIC (-14.20, -12.05)
        with BuildSketch(Plane.XY.offset(-9.2)):
            with Locations((-16.3, -15.0)):
                with Locations(Rot(0, 0, -45.0)):
                    Rectangle(7.6, 2.3)
        extrude(amount=3.5, mode=Mode.SUBTRACT)

        # 11c) Altavoz en flanco derecho (3:00): marco biselado + 3 ranuras apiladas en Z
        with BuildSketch(Plane.YZ.offset(24.95)):
            with Locations((0.0, -8.50)):
                RectangleRounded(6.40, 4.40, 0.80)
        extrude(amount=2.5, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.YZ.offset(21.0)):
            for sz_off in (-1.35, 0.0, 1.35):
                with Locations((0.0, -8.50 + sz_off)):
                    SlotOverall(5.40, 0.62)
        extrude(amount=6.5, mode=Mode.SUBTRACT)

    return body.part


def build_back_cover_16k(
    name: str,
    z_out: float,
    cap_label: str,
    pocket_w: float,
    pocket_h: float,
    pocket_z_bot: float,
    pocket_z_top: float,
    pocket_cx: float,
    pocket_cy: float,
    cbore_depth: float,
    add_header_relief: bool = True,
):
    """Tapa trasera 16K con grabado relojero en bajo relieve, anillo concéntrico y canal de cables."""
    print(f"[Tapa 16K] Construyendo {name}...")
    skirt_w = CAVITY_W - 2 * UV_CLR
    skirt_h = CAVITY_H - 2 * UV_CLR
    skirt_r = CAVITY_R - UV_CLR
    z_top = -10.90
    plate_top = -12.30

    with BuildPart() as cov:
        with BuildSketch(Plane.XY.offset(z_out)):
            RectangleRounded(skirt_w, skirt_h, skirt_r)
        extrude(amount=plate_top - z_out)

        bot_e = cov.edges().filter_by(lambda e: abs(e.bounding_box().center().Z - z_out) < 0.05)
        chamfer(bot_e, length=0.80)

        # 3 pilares M2 subiendo hasta el separador (-10.90)
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(plate_top - 0.1)):
                with Locations((mx, my)):
                    Circle(2.40)
            extrude(amount=(z_top - plate_top) + 0.1)

        # Bolsillo interno LiPo
        with BuildSketch(Plane.XY.offset(pocket_z_bot)):
            with Locations((pocket_cx, pocket_cy)):
                RectangleRounded(pocket_w, pocket_h, 1.2)
        extrude(amount=pocket_z_top - pocket_z_bot + 1.0, mode=Mode.SUBTRACT)

        # Canal de paso de cables hacia el conector BAT MX1.25 (X ∈ [3.67, 11.32], Y ∈ [12.0, 17.2])
        with BuildSketch(Plane.XY.offset(-13.20)):
            with Locations((7.50, 16.00)):
                RectangleRounded(3.50, 4.20, 0.8)
        extrude(amount=2.80, mode=Mode.SUBTRACT)

        if add_header_relief:
            with BuildSketch(Plane.XY.offset(-13.60)):
                with Locations((-14.30, 0.10)):
                    RectangleRounded(6.60, 13.80, 1.0)
            extrude(amount=2.80, mode=Mode.SUBTRACT)

        # 3 agujeros M2 + avellanados con micro-chaflán exterior 0.40 mm
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(z_out - 0.5)):
                with Locations((mx, my)):
                    Circle(1.125)
            extrude(amount=(z_top - z_out) + 1.5, mode=Mode.SUBTRACT)
            with BuildSketch(Plane.XY.offset(z_out - 0.2)):
                with Locations((mx, my)):
                    Circle(2.15)
            extrude(amount=cbore_depth + 0.2, mode=Mode.SUBTRACT)

        # Micro-chaflán en boca de los 3 avellanados exteriores
        cb_edges = cov.edges().filter_by(
            lambda e: abs(e.bounding_box().center().Z - z_out) < 0.05
            and 3.8 < e.bounding_box().size.X < 4.7
        )
        try:
            chamfer(cb_edges, length=0.35)
        except Exception:
            pass

        # --- Grabado relojero en bajo relieve (0.24 mm prof.) en cara exterior ---
        # Plano orientado mirando la tapa desde atrás (-Z), +Y arriba (12:00) y -X derecha
        back_plane = Plane(origin=(0.0, 0.0, z_out), x_dir=(-1.0, 0.0, 0.0), z_dir=(0.0, 0.0, -1.0))

        # Anillo concéntrico decorativo Ø31.0 mm (surco 0.36 ancho × 0.24 prof.)
        with BuildSketch(back_plane):
            Circle(15.68)
            Circle(15.32, mode=Mode.SUBTRACT)
        extrude(amount=-0.24, mode=Mode.SUBTRACT)

        # Texto técnico en bajo relieve (legible al derecho desde atrás)
        with BuildSketch(back_plane):
            with Locations((0.0, 5.2)):
                Text("ESP32-S3  1.46", font_size=2.45, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            with Locations((0.0, 0.8)):
                Text("SQUIRCLE EDITION", font_size=1.55, font_style=FontStyle.REGULAR, align=(Align.CENTER, Align.CENTER))
            with Locations((0.0, -4.6)):
                Text(f"UV 16K • {cap_label}", font_size=2.05, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            with Locations((0.0, 12.6)):
                Text("12H", font_size=1.55, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
            # Triángulo indicador pequeño hacia el tornillo superior (12:00)
            Polygon((-1.0, 13.8), (1.0, 13.8), (0.0, 15.0), align=None)
        extrude(amount=-0.24, mode=Mode.SUBTRACT)

    return cov.part


def build_buttons_16k():
    """Teclas cautivas PWR (5 micro-estrías antideslizantes) y BOOT (satinada + hoyuelo táctil)."""
    print("[Botones 16K] Construyendo buttons_pwr_boot_uv...")
    btns = []
    # PWR (superior)
    with BuildPart() as pwr:
        x_cap_in, x_cap_out = 22.10, 26.05
        with BuildSketch(Plane.YZ.offset(x_cap_in)):
            with Locations((PWR_POS[1], PWR_POS[2])):
                SlotOverall(BTN_CAP_W, BTN_CAP_H)
        extrude(amount=x_cap_out - x_cap_in)
        out_e = pwr.edges().filter_by(lambda e: abs(e.bounding_box().center().X - x_cap_out) < 0.05)
        chamfer(out_e, length=0.35)
        # 5 micro-estrías verticales táctiles en cara exterior
        with BuildSketch(Plane.YZ.offset(x_cap_out - 0.22)):
            for y_off in (-1.70, -0.85, 0.0, 0.85, 1.70):
                with Locations((PWR_POS[1] + y_off, PWR_POS[2])):
                    Rectangle(0.26, 2.10)
        extrude(amount=0.50, mode=Mode.SUBTRACT)
        # Pestaña cautiva + vástago
        with BuildSketch(Plane.YZ.offset(21.15)):
            with Locations((PWR_POS[1], PWR_POS[2])):
                SlotOverall(BTN_FLANGE_W, BTN_FLANGE_H)
        extrude(amount=1.00)
        x_tip = 16.67 + 0.15
        with BuildSketch(Plane.YZ.offset(x_tip)):
            with Locations((PWR_POS[1], PWR_POS[2])):
                Circle(1.05)
        extrude(amount=21.20 - x_tip)
    btns.append(pwr.part)

    # BOOT (inferior)
    with BuildPart() as boot:
        x_cap_in, x_cap_out = 22.10, 26.05
        with BuildSketch(Plane.YZ.offset(x_cap_in)):
            with Locations((BOOT_POS[1], BOOT_POS[2])):
                SlotOverall(BTN_CAP_W, BTN_CAP_H)
        extrude(amount=x_cap_out - x_cap_in)
        out_e = boot.edges().filter_by(lambda e: abs(e.bounding_box().center().X - x_cap_out) < 0.05)
        chamfer(out_e, length=0.35)
        # Hoyuelo central táctil (Ø1.10 × 0.22 mm)
        with BuildSketch(Plane.YZ.offset(x_cap_out - 0.22)):
            with Locations((BOOT_POS[1], BOOT_POS[2])):
                Circle(0.55)
        extrude(amount=0.50, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.YZ.offset(21.15)):
            with Locations((BOOT_POS[1], BOOT_POS[2])):
                SlotOverall(BTN_FLANGE_W, BTN_FLANGE_H)
        extrude(amount=1.00)
        x_tip = 17.08 + 0.15
        with BuildSketch(Plane.YZ.offset(x_tip)):
            with Locations((BOOT_POS[1], BOOT_POS[2])):
                Circle(1.05)
        extrude(amount=21.20 - x_tip)
    btns.append(boot.part)

    return Compound(children=btns)


def build_uv_fit_coupon_16k():
    """Cupón de calibración 16K con perfil y botón de liberación OFICIAL Apple Watch 49/44-46 mm."""
    print("[Cupón 16K] Construyendo uv_fit_test_coupon (perfil OFICIAL Apple)...")
    c_y_out = 7.00
    c_y_nose = c_y_out - APPLE_LUG_DEPTH  # 2.12 mm
    c_z_slot = 5.00
    c_z_bot = 0.00
    with BuildPart() as c:
        # Base con curva exterior oficial Apple en el borde +Y (42 × 14 mm aprox.)
        pts_xy = make_apple_midline_housing(+1.0, y_out_max=c_y_out, y_in=-7.00)
        with BuildSketch(Plane.XY):
            Polygon(*pts_xy, align=None)
        extrude(amount=10.0)

        # 1) Canal OFICIAL Apple Watch en lágrima/cuña (SECTION B-B, pág. 210)
        pts_yz = make_apple_official_lug_profile(+1.0, y_nose=c_y_nose, z_center=c_z_slot)
        with BuildSketch(Plane.YZ.offset(-22.0)):
            Polygon(*pts_yz, align=None)
        extrude(amount=44.0, mode=Mode.SUBTRACT)

        # Bolsillo oficial del pestillo (5.45×2.25) + botón de liberación trasero tipo cápsula
        cut_apple_band_release_mechanism(+1.0, c_y_nose, c_z_slot, c_z_bot)

        # 2) Calibre USB-C (-Y face)
        with BuildSketch(Plane.XZ.offset(4.0)):
            with Locations((-10.5, 5.0)):
                SlotOverall(USB_C_INT_W, USB_C_INT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)

        # 3) Calibre ranura botón (-Y face)
        with BuildSketch(Plane.XZ.offset(4.0)):
            with Locations((4.0, 5.0)):
                SlotOverall(BTN_SLOT_W, BTN_SLOT_H)
        extrude(amount=6.0, mode=Mode.SUBTRACT)

        # 4) Agujero M2
        with BuildSketch(Plane.XY.offset(-0.5)):
            with Locations((14.0, -3.5)):
                Circle(1.125)
        extrude(amount=11.0, mode=Mode.SUBTRACT)

        # 5) 4 micro-orificios 16K Ø0.65 mm con avellanado Ø0.95 mm
        with BuildSketch(Plane.XY.offset(-0.5)):
            for ox in (-15.0, -13.5, -12.0, -10.5):
                with Locations((ox, -2.2)):
                    Circle(0.325)
        extrude(amount=11.0, mode=Mode.SUBTRACT)
        with BuildSketch(Plane.XY.offset(9.65)):
            for ox in (-15.0, -13.5, -12.0, -10.5):
                with Locations((ox, -2.2)):
                    Circle(0.475)
        extrude(amount=1.0, mode=Mode.SUBTRACT)

        # 6) Muestra de 6 micro-dientes 16K en la cara superior (Z = 10.0)
        with BuildSketch(Plane.XY.offset(9.55)):
            for i in range(6):
                with Locations((-2.5 + i * 0.90, -4.0)):
                    Rectangle(0.28, 2.20)
        extrude(amount=1.0, mode=Mode.SUBTRACT)

        # 7) Micro-texto grabado "APPLE 16K"
        with BuildSketch(Plane.XY.offset(10.0)):
            with Locations((0.0, 0.2)):
                Text("APPLE 16K", font_size=2.25, font_style=FontStyle.BOLD, align=(Align.CENTER, Align.CENTER))
        extrude(amount=-0.24, mode=Mode.SUBTRACT)

    return c.part


def build_board_proxy():
    with BuildPart() as p:
        with BuildSketch(Plane.XY.offset(-GLASS_THICK)):
            Circle(GLASS_R)
        extrude(amount=GLASS_THICK)
        with BuildSketch(Plane.XY.offset(-6.20)):
            Circle(19.5)
        extrude(amount=4.60)
        with BuildSketch(Plane.XY.offset(-7.40)):
            with Locations((0, -1.0)):
                RectangleRounded(39.18, 41.35, 16.0)
        extrude(amount=1.20)
        with BuildSketch(Plane.XY.offset(-10.64)):
            with Locations((0, -19.2)):
                Rectangle(8.94, 7.60)
        extrude(amount=4.06)
        with BuildSketch(Plane.XY.offset(-12.95)):
            with Locations((-14.27, 0.12)):
                Rectangle(5.50, 12.43)
        extrude(amount=5.55)
        for mx, my in M2_STANDOFFS:
            with BuildSketch(Plane.XY.offset(-10.90)):
                with Locations((mx, my)):
                    Circle(1.75)
            extrude(amount=3.50)
    return p.part


def validate_stl(path: str):
    mesh = trimesh.load(path, force="mesh")
    bb = mesh.bounds
    size = bb[1] - bb[0]
    vol_cm3 = abs(mesh.volume) / 1000.0 if mesh.is_volume else 0.0
    print(
        f"  CHECK {os.path.basename(path):30s} | watertight={str(mesh.is_watertight):5s} | "
        f"vol={vol_cm3:5.2f} cm³ | tris={len(mesh.faces):6d} | "
        f"size=({size[0]:.2f}×{size[1]:.2f}×{size[2]:.2f} mm)"
    )
    return mesh.is_watertight


def main():
    case_body = build_case_body_16k()
    cover_slim = build_back_cover_16k(
        "back_cover_slim_250mAh_uv",
        z_out=-16.80,
        cap_label="250mAh",
        pocket_w=20.40, pocket_h=30.40,
        pocket_z_bot=-15.30, pocket_z_top=-11.10,
        pocket_cx=0.60, pocket_cy=1.00,
        cbore_depth=1.30,
        add_header_relief=True,
    )
    cover_600 = build_back_cover_16k(
        "back_cover_600mAh_uv",
        z_out=-20.20,
        cap_label="600mAh",
        pocket_w=35.40, pocket_h=30.25,
        pocket_z_bot=-18.70, pocket_z_top=-13.30,
        pocket_cx=0.00, pocket_cy=1.40,
        cbore_depth=3.00,
        add_header_relief=False,
    )
    buttons = build_buttons_16k()
    coupon = build_uv_fit_coupon_16k()
    board_proxy = build_board_proxy()

    parts = [
        ("case_body_uv", case_body),
        ("back_cover_slim_250mAh_uv", cover_slim),
        ("back_cover_600mAh_uv", cover_600),
        ("buttons_pwr_boot_uv", buttons),
        ("uv_fit_test_coupon", coupon),
    ]

    print("\n=== EXPORTANDO STL / STEP 16K ===")
    all_ok = True
    for name, part in parts:
        stl_p = os.path.join(OUT_DIR, f"{name}.stl")
        step_p = os.path.join(OUT_DIR, f"{name}.step")
        export_stl(part, stl_p, tolerance=STL_TOL, angular_tolerance=STL_ANG_TOL)
        export_step(part, step_p)
        if not validate_stl(stl_p):
            all_ok = False

    asm_path = os.path.join(OUT_DIR, "watch_case_assembly_uv.step")
    export_step(Compound(children=[case_body, cover_slim, buttons, board_proxy]), asm_path)
    print(f"  OK ASM: {asm_path} ({os.path.getsize(asm_path):,} bytes)")
    print(f"\nRESULTADO GLOBAL WATERTIGHT 16K: {'OK' if all_ok else 'REVISAR'}")


if __name__ == "__main__":
    main()
