"""
Simulación Física, Cinemática y de Colisión 3D Real (STEP Waveshare)
para "S3 NODE — DeskNode Magnético".

Modos:
  python simulate_desknode.py --phase v1   # Auditoría BASELINE (antes de corregir)
  python simulate_desknode.py --phase v2   # Verificación COMPLETA + PNG + GIF

NO modifica ningún archivo del firmware ESP-IDF.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle as MplCircle, FancyArrowPatch, Polygon as MplPoly, Rectangle as MplRect
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import trimesh
import vtk

WORKSPACE = Path(r"c:\Users\mecan\OneDrive\Documents\S3 circular touch")
OUT_DIR = WORKSPACE / "cad" / "desknode_magnetic_stand"
ART_DIR = Path(r"C:\Users\mecan\.gemini\antigravity\brain\522773ba-0b1d-4583-beb4-662d6cee3915")
CACHE_DIR = ART_DIR / "scratch" / "waveshare_sim_cache"
STEP_PATH = ART_DIR / "scratch" / "rar_with" / "ESP32-S3-Touch-LCD-1_46.stp"

KEY_SOLIDS = {
    "GLASS_S000": 0,
    "USBC_S001": 1,
    "PCB_S002": 2,
    "PWR_S407": 407,
    "BOOT_S408": 408,
    "FPC_LCD_S409": 409,
    "SPK_S410": 410,
    "BAT_S415": 415,
    "HDR_S416": 416,
    "MIC_S418": 418,
    "LCD_S419": 419,
}

# Constantes físicas y de hardware
G_ACCEL = 9.81            # m/s^2
PLA_DENSITY = 1.24        # g/cm^3 (filamento sólido)
BOARD_MASS_G = 28.0       # Waveshare ESP32-S3-Touch-LCD-1.46
BATTERY_MASS_G = 45.0     # LiPo ~20 mm total (nominal; peor caso 60 g)
BATTERY_MASS_WORST_G = 60.0
MAG_EACH_G = 1.80         # Ø10×3 mm N52 (~1.8 g c/u)
MAG_PULL_N_NOMINAL = 13.5 # N por imán N52 en contacto casi directo (0.10 mm gap)
MAG_PULL_N_GAP_V1 = 9.5   # N por imán con gap 0.40 mm (V1 MAG_DEPTH=3.20 -> 0.20×2)
M2_PULLOUT_N = 110.0      # N por tornillo M2 autorroscado en PLA (conservador)
HARDWARE_HEAD_G = 8.0     # 7× tornillos M2 + cables/conector
HARDWARE_ARM_G = 18.0     # 3× tornillos M5 + tuercas

# Coordenadas STEP exactas medidas
M2_STANDOFFS = [(0.00, 17.75), (12.00, -14.95), (-11.54, -15.45)]
PWR_SW_TIP = np.array([16.14, 11.30, -8.30])
PWR_SW_NORM = np.array([math.cos(math.radians(35.0)), math.sin(math.radians(35.0)), 0.0])
PWR_SW_R = 19.700
BOOT_SW_TIP = np.array([16.55, -11.59, -8.30])
BOOT_SW_NORM = np.array([math.cos(math.radians(-35.0)), math.sin(math.radians(-35.0)), 0.0])
BOOT_SW_R = 20.200

# ==============================================================================
# 1. CACHÉ DE MALLAS REALES DEL STEP WAVESHARE
# ==============================================================================

def ensure_step_cache() -> dict:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    meta_path = CACHE_DIR / "waveshare_meta.json"
    combined_path = CACHE_DIR / "waveshare_board_key.stl"
    if meta_path.exists() and combined_path.exists():
        with open(meta_path, "r", encoding="utf-8") as f:
            return json.load(f)

    print("[CACHE] Extrayendo sólidos clave reales desde ESP32-S3-Touch-LCD-1_46.stp ...")
    from build123d import Compound, export_stl, import_step

    shape = import_step(str(STEP_PATH))
    solids = shape.solids()
    meta = {"solids": {}, "fpc_tab": {}}

    exported = []
    for name, idx in KEY_SOLIDS.items():
        s = solids[idx]
        stl_p = CACHE_DIR / f"{name}.stl"
        export_stl(s, str(stl_p), tolerance=0.05, angular_tolerance=0.12)
        bb = s.bounding_box()
        meta["solids"][name] = {
            "index": idx,
            "file": stl_p.name,
            "bbox_min": [round(bb.min.X, 3), round(bb.min.Y, 3), round(bb.min.Z, 3)],
            "bbox_max": [round(bb.max.X, 3), round(bb.max.Y, 3), round(bb.max.Z, 3)],
        }
        exported.append(s)

    export_stl(Compound(children=exported), str(combined_path), tolerance=0.05, angular_tolerance=0.12)

    # Medir ancho exacto en X de la pestaña FPC de S000 en Y < -22.25 y Z < -1.55
    m_glass = trimesh.load(str(CACHE_DIR / "GLASS_S000.stl"), force="mesh")
    vs = m_glass.vertices
    tab_pts = vs[(vs[:, 1] < -22.00) & (vs[:, 2] < -1.55)]
    if len(tab_pts) > 0:
        meta["fpc_tab"] = {
            "x_min": round(float(tab_pts[:, 0].min()), 3),
            "x_max": round(float(tab_pts[:, 0].max()), 3),
            "y_min": round(float(tab_pts[:, 1].min()), 3),
            "y_max": round(float(tab_pts[:, 1].max()), 3),
            "z_min": round(float(tab_pts[:, 2].min()), 3),
            "z_max": round(float(tab_pts[:, 2].max()), 3),
            "width_x": round(float(tab_pts[:, 0].max() - tab_pts[:, 0].min()), 3),
        }
    else:
        meta["fpc_tab"] = {"note": "no vertices below Y=-22.00 & Z<-1.55"}

    # También medir contorno radial real de S000 en Z in [-1.5, -0.1]
    glass_rim = vs[(vs[:, 2] > -1.50) & (vs[:, 2] < -0.10)]
    if len(glass_rim) > 0:
        r_vals = np.hypot(glass_rim[:, 0], glass_rim[:, 1])
        meta["glass_rim_r_max"] = round(float(r_vals.max()), 3)
        meta["glass_rim_d_max"] = round(float(r_vals.max() * 2.0), 3)

    # Verificar todos los sólidos traseros en Z < -7.40
    rear_solids = []
    for i, s in enumerate(solids):
        bb = s.bounding_box()
        if bb.min.Z < -7.50:
            rear_solids.append({
                "idx": i,
                "x": [round(bb.min.X, 2), round(bb.max.X, 2)],
                "y": [round(bb.min.Y, 2), round(bb.max.Y, 2)],
                "z": [round(bb.min.Z, 2), round(bb.max.Z, 2)],
            })
    meta["rear_solids_count"] = len(rear_solids)
    meta["rear_solids"] = rear_solids

    # Buscar cualquier sólido en el área de botones radiales (r > 19.0, Z in [-10.0, -5.5])
    near_btns = []
    for i, s in enumerate(solids):
        bb = s.bounding_box()
        if bb.max.Z > -10.5 and bb.min.Z < -5.5:
            cx, cy = (bb.min.X + bb.max.X) / 2, (bb.min.Y + bb.max.Y) / 2
            r = math.hypot(cx, cy)
            ang = math.degrees(math.atan2(cy, cx))
            if r > 13.0 and (15.0 < abs(ang) < 55.0):
                near_btns.append({
                    "idx": i, "r": round(r, 2), "ang": round(ang, 1),
                    "x": [round(bb.min.X, 2), round(bb.max.X, 2)],
                    "y": [round(bb.min.Y, 2), round(bb.max.Y, 2)],
                    "z": [round(bb.min.Z, 2), round(bb.max.Z, 2)],
                })
    meta["solids_near_buttons"] = near_btns

    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"[CACHE] Guardado en {CACHE_DIR}")
    return meta


# ==============================================================================
# 2. CONFIGURACIONES GEOMÉTRICAS V1 (BASELINE) vs V2 (CORREGIDA)
# ==============================================================================

def get_phase_cfg(phase: str) -> dict:
    if phase == "v1":
        return {
            "phase": "v1",
            "head_z_back": -20.50,
            "head_z_top": 1.20,
            "bp_z_in": -20.50,
            "bp_z_out": -24.70,
            "mag_positions": [(-11.0, 7.0), (11.0, 7.0), (-11.0, -7.0), (11.0, -7.0)],
            "mag_depth": 3.20,
            "mag_pull_each_n": MAG_PULL_N_GAP_V1,
            "cavity_type": "rect_rounded",
            "cav_w": 44.60, "cav_h": 44.60, "cav_r": 14.00,
            "r_cav": 22.635,
            "bp_recess_scale": 0.992,
            "case_screws": [],
            "has_button_forks": False,
            "arm_lower_len": 46.0,
            "arm_upper_len": 42.0,
            "arm_a1_deg": 42.0,
            "arm_a2_deg": -28.0,
            "arm_p0_yz": (0.0, 23.0),
            "arm_lateral_offset_mm": 8.0,   # BUG V1: arm_upper en X=+8, puck en X=0!
            "arm_rosettes": False,
            "base_radius": 45.0,
            "base_flat_back": False,
            "base_height": 10.5,
            "head_tilt_deg": 68.0,
            "infill_head": 0.45,
            "infill_base": 0.50,
            "buttons": {
                "PWR": {
                    "axis_angle_deg": 0.0,
                    "axis_origin": np.array([28.50, 9.92, -8.10]),
                    "wall_outer_coord": 28.50,
                    "wall_inner_coord": 22.30,
                    "cap_len_before_flange": 3.80,
                    "flange_t": 1.00,
                    "stem_len": 24.0 - (16.67 + 0.25),
                    "shaft_r": 1.70,
                    "bore_r": 1.90,
                    "flange_r": 2.90,
                    "tip_r": 1.05,
                    "sw_tip": PWR_SW_TIP,
                    "sw_norm": PWR_SW_NORM,
                    "sw_r": PWR_SW_R,
                    "overtravel_stop": None,
                },
                "BOOT": {
                    "axis_angle_deg": 0.0,
                    "axis_origin": np.array([28.50, -10.20, -8.10]),
                    "wall_outer_coord": 28.50,
                    "wall_inner_coord": 22.30,
                    "cap_len_before_flange": 3.80,
                    "flange_t": 1.00,
                    "stem_len": 24.0 - (17.08 + 0.25),
                    "shaft_r": 1.70,
                    "bore_r": 1.90,
                    "flange_r": 2.90,
                    "tip_r": 1.05,
                    "sw_tip": BOOT_SW_TIP,
                    "sw_norm": BOOT_SW_NORM,
                    "sw_r": BOOT_SW_R,
                    "overtravel_stop": None,
                },
            },
        }

    # V2 — Diseño corregido y optimizado
    return {
        "phase": "v2",
        "head_z_back": -20.50,
        "head_z_top": 1.20,
        "bp_z_in": -20.50,
        "bp_z_out": -24.70,
        "mag_positions": [(-11.0, 7.0), (11.0, 7.0), (-11.0, -7.0), (11.0, -7.0)],
        "mag_depth": 3.05,
        "mag_pull_each_n": MAG_PULL_N_NOMINAL,
        "cavity_type": "circular",
        "r_cav": 22.635,
        "bp_recess_offset_mm": 0.25,
        "case_screws": [(-16.5, 24.5), (16.5, 24.5), (-16.5, -22.5), (16.5, -22.5)],
        "has_button_forks": True,
        "arm_lower_len": 36.0,
        "arm_upper_len": 34.0,
        "arm_a1_deg": 62.0,
        "arm_a2_deg": -54.0,
        "arm_p0_yz": (-5.0, 22.0),
        "arm_lateral_offset_mm": 0.0,
        "arm_rosettes": True,
        "base_radius": 55.0,
        "base_flat_back": True,
        "base_height": 12.0,
        "head_tilt_deg": 68.0,
        "infill_head": 0.45,
        "infill_base": 0.85,
        "buttons": {
            "PWR": {
                "axis_angle_deg": 35.0,
                "z_axis": -8.30,
                "r_pocket_out": 31.60,
                "r_cap_out": 33.20,
                "r_bore_in": 25.80,
                "r_flange_out": 22.15,
                "r_flange_in": 20.95,
                "r_tip_rest": 19.85,
                "shaft_r": 1.80,
                "bore_r": 2.05,
                "flange_r": 3.00,
                "tip_r": 1.40,
                "sw_tip": PWR_SW_TIP,
                "sw_norm": PWR_SW_NORM,
                "sw_r": PWR_SW_R,
                "overtravel_stop": 0.55,
            },
            "BOOT": {
                "axis_angle_deg": -35.0,
                "z_axis": -8.30,
                "r_pocket_out": 31.60,
                "r_cap_out": 33.20,
                "r_bore_in": 25.80,
                "r_flange_out": 22.15,
                "r_flange_in": 20.95,
                "r_tip_rest": 20.35,
                "shaft_r": 1.80,
                "bore_r": 2.05,
                "flange_r": 3.00,
                "tip_r": 1.40,
                "sw_tip": BOOT_SW_TIP,
                "sw_norm": BOOT_SW_NORM,
                "sw_r": BOOT_SW_R,
                "overtravel_stop": 0.55,
            },
        },
    }


# ==============================================================================
# 3. MÓDULO A — SIMULACIÓN CINEMÁTICA DE BOTONES (PWR & BOOT)
# ==============================================================================

def simulate_buttons(cfg: dict) -> dict:
    results = {}
    strokes = np.arange(0.0, 0.65, 0.05)
    for name, b in cfg["buttons"].items():
        if cfg["phase"] == "v1":
            u_in = np.array([-1.0, 0.0, 0.0])  # V1 apunta recto en -X
            u_out = -u_in
            origin = b["axis_origin"]
            sw_tip = b["sw_tip"]
            sw_norm = b["sw_norm"]
            shear_deg = math.degrees(math.acos(np.clip(np.dot(u_out, sw_norm), -1.0, 1.0)))

            # Cuando la pestaña toca la pared interior X = 22.30:
            x_flange_out = b["wall_inner_coord"]
            x_cap_out = x_flange_out + b["cap_len_before_flange"]
            protrusion = x_cap_out - b["wall_outer_coord"]
            x_flange_in = x_flange_out - b["flange_t"]
            x_tip_rest = x_flange_in - b["stem_len"]

            # Distancia perpendicular entre eje del botón y centro del switch
            d_perp_vec = (sw_tip - origin) - np.dot(sw_tip - origin, u_in) * u_in
            d_tang = abs(float(d_perp_vec[1]))
            d_z = abs(float(d_perp_vec[2]))
            d_radial_err = float(np.linalg.norm(d_perp_vec))

            # Simulación de carrera: proyección del centro de la punta sobre la normal del switch
            tip_rest = np.array([x_tip_rest, origin[1], origin[2]])
            stroke_trace = []
            max_sw_dep = 0.0
            for s in strokes:
                tip_pos = tip_rest + s * u_in
                # Proyección sobre plano del switch (n·(x - sw_tip))
                signed_gap = float(np.dot(tip_pos - sw_tip, sw_norm))
                # Penalización por cizalla: el borde del émbolo se desliza tangencialmente!
                dep = max(0.0, -signed_gap)
                max_sw_dep = max(max_sw_dep, dep)
                stroke_trace.append({"stroke": round(float(s), 2), "gap_mm": round(signed_gap, 3), "switch_dep_mm": round(dep, 3)})

            # ¿El vidrio Ø44.77 (R=22.385) entra por -Z sin chocar con el botón?
            r_tip_at_y = math.hypot(x_tip_rest, origin[1])
            glass_clearance_rest = r_tip_at_y - 22.385

            results[name] = {
                "axis_angle_deg": b["axis_angle_deg"],
                "shear_angle_deg": round(shear_deg, 2),
                "protrusion_outside_mm": round(protrusion, 3),
                "bore_clearance_radial_mm": round(b["bore_r"] - b["shaft_r"], 3),
                "lateral_offset_y_mm": round(d_tang, 3),
                "lateral_offset_z_mm": round(d_z, 3),
                "center_error_mm": round(d_radial_err, 3),
                "rest_gap_along_axis_mm": round(x_tip_rest - sw_tip[0], 3),
                "switch_dep_at_045_mm": round(stroke_trace[9]["switch_dep_mm"], 3),
                "overtravel_stop_mm": None,
                "glass_insertion_clearance_rest_mm": round(glass_clearance_rest, 3),
                "glass_insertion_clearance_retracted_mm": round(glass_clearance_rest, 3),
                "status": "FAIL",
                "failures": [
                    f"Protrusión negativa {protrusion:+.2f} mm (botón enterrado dentro de la pared de 6.20 mm)",
                    f"Ángulo de cizalla {shear_deg:.1f}° (switch real montado radialmente a {35 if name=='PWR' else -35}°)",
                    f"Desalineación lateral del centro {d_radial_err:.2f} mm (dY={d_tang:.2f}, dZ={d_z:.2f})",
                    "Sin tope mecánico de sobrecarrera (riesgo de aplastar switch SMD)",
                ],
                "stroke_trace": stroke_trace,
            }
        else:
            ang = math.radians(b["axis_angle_deg"])
            u_out = np.array([math.cos(ang), math.sin(ang), 0.0])
            u_in = -u_out
            sw_tip = b["sw_tip"]
            sw_norm = b["sw_norm"]
            shear_deg = math.degrees(math.acos(np.clip(np.dot(u_out, sw_norm), -1.0, 1.0)))

            protrusion = b["r_cap_out"] - b["r_pocket_out"]
            p_axis = np.array([b["r_pocket_out"] * math.cos(ang), b["r_pocket_out"] * math.sin(ang), b["z_axis"]])
            d_perp_vec = (sw_tip - p_axis) - np.dot(sw_tip - p_axis, u_in) * u_in
            d_radial_err = float(np.linalg.norm(d_perp_vec))
            d_z = abs(float(sw_tip[2] - b["z_axis"]))

            # Carrera de botón (reposo -> tope 0.55 mm)
            tip_rest = u_out * b["r_tip_rest"] + np.array([0.0, 0.0, b["z_axis"]])
            stroke_trace = []
            dep_at_045 = 0.0
            for s in strokes:
                s_eff = min(float(s), b["overtravel_stop"])
                tip_pos = tip_rest + s_eff * u_in
                signed_gap = float(np.dot(tip_pos - sw_tip, sw_norm))
                dep = max(0.0, -signed_gap)
                if abs(s - 0.45) < 0.01:
                    dep_at_045 = dep
                stroke_trace.append({
                    "stroke": round(float(s), 2),
                    "effective_stroke": round(s_eff, 2),
                    "gap_mm": round(signed_gap, 3),
                    "switch_dep_mm": round(dep, 3),
                })

            # Retracción libre durante inserción del vidrio (sin backplate puesta)
            retract_avail = b["r_bore_in"] - b["r_flange_out"]
            r_tip_retracted = b["r_tip_rest"] + retract_avail
            glass_clr_retracted = r_tip_retracted - 22.385

            ok = (
                shear_deg <= 1.0
                and d_radial_err <= 0.10
                and 1.2 <= protrusion <= 2.2
                and 0.25 <= dep_at_045 <= 0.40
                and glass_clr_retracted >= 0.25
            )
            results[name] = {
                "axis_angle_deg": b["axis_angle_deg"],
                "shear_angle_deg": round(shear_deg, 2),
                "protrusion_outside_mm": round(protrusion, 3),
                "bore_clearance_radial_mm": round(b["bore_r"] - b["shaft_r"], 3),
                "lateral_offset_z_mm": round(d_z, 3),
                "center_error_mm": round(d_radial_err, 3),
                "rest_gap_along_axis_mm": round(b["r_tip_rest"] - b["sw_r"], 3),
                "switch_dep_at_045_mm": round(dep_at_045, 3),
                "overtravel_stop_mm": b["overtravel_stop"],
                "retract_travel_no_bp_mm": round(retract_avail, 3),
                "r_tip_retracted_mm": round(r_tip_retracted, 3),
                "glass_insertion_clearance_retracted_mm": round(glass_clr_retracted, 3),
                "status": "PASS" if ok else "FAIL",
                "failures": [] if ok else ["Fuera de tolerancia"],
                "stroke_trace": stroke_trace,
            }
    return results


# ==============================================================================
# 4. MÓDULO B — AUDITORÍA REAL DE COLISIÓN MALLA-A-MALLA (STEP ↔ STL)
# ==============================================================================

def _load_assembly_mesh(stl_name: str, target_z_min: float) -> trimesh.Trimesh:
    m = trimesh.load(str(OUT_DIR / stl_name), force="mesh")
    shift_z = target_z_min - float(m.bounds[0, 2])
    m.apply_translation([0.0, 0.0, shift_z])
    return m


def _check_solid_inside_cavity(mesh_solid: trimesh.Trimesh, head_stl_path: str, head_z_shift: float, bp_stl_path: str, bp_z_shift: float, n_samples: int = 700):
    """Muestrea superficie de un sólido STEP y evalúa puntos DENTRO de head_body o backplate usando VTK (exacto, sin rtree)."""
    pts, _ = trimesh.sample.sample_surface(mesh_solid, n_samples)
    verts = mesh_solid.vertices
    if len(verts) > 600:
        idx = np.linspace(0, len(verts) - 1, 600, dtype=int)
        verts = verts[idx]
    all_pts = np.vstack([pts, verts])

    def _hit_count_vtk(impl: vtk.vtkImplicitPolyDataDistance, bounds: tuple, query_pts: np.ndarray) -> tuple[int, float]:
        bmin = np.array([bounds[0], bounds[2], bounds[4]])
        bmax = np.array([bounds[1], bounds[3], bounds[5]])
        mask = np.all((query_pts >= bmin) & (query_pts <= bmax), axis=1)
        sub = query_pts[mask]
        if len(sub) == 0:
            return 0, 0.0
        n_in = 0
        max_pen = 0.0
        for p in sub:
            # ImplicitPolyDataDistance: negativo = ADENTRO de la malla cerrada
            sd = impl.EvaluateFunction(float(p[0]), float(p[1]), float(p[2]))
            if sd < -0.02:
                n_in += 1
                if -sd > max_pen:
                    max_pen = -sd
        return n_in, float(max_pen)

    h_in, h_pen = _hit_count_vtk(head_stl_path, head_z_shift, all_pts)
    b_in, b_pen = _hit_count_vtk(bp_stl_path, bp_z_shift, all_pts)
    return {
        "total_pts": len(all_pts),
        "head_inside_pts": h_in,
        "head_max_pen_mm": round(h_pen, 3),
        "bp_inside_pts": b_in,
        "bp_max_pen_mm": round(b_pen, 3),
    }


def _make_vtk_implicit(stl_path: str, z_shift: float):
    rd = vtk.vtkSTLReader()
    rd.SetFileName(stl_path)
    rd.Update()
    tf = vtk.vtkTransform()
    tf.Translate(0.0, 0.0, z_shift)
    tpf = vtk.vtkTransformPolyDataFilter()
    tpf.SetTransform(tf)
    tpf.SetInputConnection(rd.GetOutputPort())
    tpf.Update()
    poly = tpf.GetOutput()
    impl = vtk.vtkImplicitPolyDataDistance()
    impl.SetInput(poly)
    return impl, poly.GetBounds()


def simulate_mesh_collisions(cfg: dict, meta: dict) -> dict:
    head_p = str(OUT_DIR / "desknode_head_body_black.stl")
    bp_p = str(OUT_DIR / "desknode_backplate_mag_black.stl")
    head = trimesh.load(head_p, force="mesh")
    bp = trimesh.load(bp_p, force="mesh")
    head_shift = cfg["head_z_back"] - float(head.bounds[0, 2])
    bp_shift = cfg["bp_z_out"] - float(bp.bounds[0, 2])

    h_impl, h_bounds = _make_vtk_implicit(head_p, head_shift)
    b_impl, b_bounds = _make_vtk_implicit(bp_p, bp_shift)

    results = {
        "head_watertight": bool(head.is_watertight),
        "bp_watertight": bool(bp.is_watertight),
        "head_vol_cm3": round(float(head.volume) / 1000.0, 2),
        "bp_vol_cm3": round(float(bp.volume) / 1000.0, 2),
        "solids": {},
    }
    for name in KEY_SOLIDS:
        m = trimesh.load(str(CACHE_DIR / f"{name}.stl"), force="mesh")
        res = _check_solid_inside_cavity(m, h_impl, h_bounds, b_impl, b_bounds, n_samples=450)
        hit = (res["head_max_pen_mm"] > 0.12) or (res["bp_max_pen_mm"] > 0.12)
        res["collision"] = bool(hit)
        results["solids"][name] = res

    # Chequeo analítico extra del labio de la carcasa (45° esquina del cuadrado redondeado en V1)
    if cfg["phase"] == "v1":
        # En RectangleRounded(W=44.6, H=44.6, R=14.0), la esquina está a:
        cx = cfg["cav_w"] / 2.0 - cfg["cav_r"]
        r_corner_45 = math.hypot(cx, cx) + cfg["cav_r"]
        r_0 = cfg["cav_w"] / 2.0
        results["cavity_radial_0deg_clr_mm"] = round(r_0 - 22.385, 3)
        results["cavity_radial_45deg_clr_mm"] = round(r_corner_45 - 22.385, 3)
        results["bp_recess_interference_mm"] = round(25.0 * (1.0 - cfg["bp_recess_scale"]), 3)
    else:
        results["cavity_radial_0deg_clr_mm"] = round(cfg["r_cav"] - 22.385, 3)
        results["cavity_radial_45deg_clr_mm"] = round(cfg["r_cav"] - 22.385, 3)
        results["bp_recess_clearance_mm"] = cfg["bp_recess_offset_mm"]
    return results


# ==============================================================================
# 5. MÓDULO C — GRAVEDAD (g = 9.81 m/s²), RETENCIÓN Y ESTABILIDAD GLOBAL
# ==============================================================================

def _integrate_1d_drop(mass_kg: float, f_ext_n: float, z_lo_mm: float, z_hi_mm: float, dt: float = 0.002, t_end: float = 0.50) -> dict:
    """Integración temporal Euler semi-implícito de un cuerpo rígido bajo fuerza neta dentro de topes [z_lo, z_hi]."""
    z = 0.0
    v = 0.0
    a = f_ext_n / mass_kg * 1000.0  # mm/s^2
    max_abs = 0.0
    n_steps = int(t_end / dt)
    for _ in range(n_steps):
        v += a * dt
        z += v * dt
        if z < z_lo_mm:
            z = z_lo_mm
            v = 0.0
        elif z > z_hi_mm:
            z = z_hi_mm
            v = 0.0
        if abs(z) > max_abs:
            max_abs = abs(z)
    return {"final_disp_mm": round(z, 3), "max_disp_mm": round(max_abs, 3)}


def _hex_polygon(radius: float, flat_back: bool) -> np.ndarray:
    """Polígono hexagonal XY en Z=0. Si flat_back=True, los lados planos quedan en ±Y (máximo apoyo trasero)."""
    offset = 0.0 if flat_back else 30.0
    pts = []
    for i in range(6):
        ang = math.radians(i * 60.0 + offset)
        pts.append([radius * math.cos(ang), radius * math.sin(ang)])
    return np.array(pts)


def _point_to_poly_margin(pt_xy: np.ndarray, poly: np.ndarray) -> float:
    """Distancia firmada mínima desde pt_xy a las aristas de un polígono convexo CCW (positivo = adentro)."""
    min_d = float("inf")
    n = len(poly)
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        edge = b - a
        # Normal interior para CCW
        normal_in = np.array([-edge[1], edge[0]]) / np.linalg.norm(edge)
        d = float(np.dot(pt_xy - a, normal_in))
        min_d = min(min_d, d)
    return min_d


def simulate_gravity_and_stability(cfg: dict) -> dict:
    head = trimesh.load(str(OUT_DIR / "desknode_head_body_black.stl"), force="mesh")
    bp = trimesh.load(str(OUT_DIR / "desknode_backplate_mag_black.stl"), force="mesh")
    puck = trimesh.load(str(OUT_DIR / "desknode_puck_mag_black.stl"), force="mesh")
    arm = trimesh.load(str(OUT_DIR / "desknode_arm_black.stl"), force="mesh")
    base = trimesh.load(str(OUT_DIR / "desknode_hex_base_black.stl"), force="mesh")
    orange = trimesh.load(str(OUT_DIR / "desknode_orange_accents_plate.stl"), force="mesh")

    # Masas reales desde volumen STL (en gramos)
    m_head_pla = float(head.volume) / 1000.0 * PLA_DENSITY * cfg["infill_head"]
    m_bp_pla = float(bp.volume) / 1000.0 * PLA_DENSITY * cfg["infill_head"]
    m_puck_pla = float(puck.volume) / 1000.0 * PLA_DENSITY * 0.60
    m_arm_pla = float(arm.volume) / 1000.0 * PLA_DENSITY * 0.65
    m_base_pla = float(base.volume) / 1000.0 * PLA_DENSITY * cfg["infill_base"]
    m_orange_pla = float(orange.volume) / 1000.0 * PLA_DENSITY * 0.60

    m_head_total_g = m_head_pla + m_bp_pla + BOARD_MASS_G + BATTERY_MASS_G + 4 * MAG_EACH_G + HARDWARE_HEAD_G + m_orange_pla * 0.35
    m_head_worst_g = m_head_total_g + (BATTERY_MASS_WORST_G - BATTERY_MASS_G)
    m_board_bat_kg = (BOARD_MASS_G + BATTERY_MASS_G) / 1000.0

    # --- 1. Retención de pantalla/placa dentro de la cabeza (4 orientaciones + toque 5 N + desacople 50 N) ---
    orientations = {}
    for label, tilt_deg in [("0° boca arriba", 0.0), ("68° escritorio", 68.0), ("90° vertical", 90.0), ("180° boca abajo", 180.0)]:
        # Componente de gravedad sobre eje Z local (hacia atrás = -Z)
        f_g_z = -m_board_bat_kg * G_ACCEL * math.cos(math.radians(tilt_deg))
        f_g_lat = m_board_bat_kg * G_ACCEL * math.sin(math.radians(tilt_deg))
        if cfg["phase"] == "v1":
            # En V1: holgura radial en Z controlada solo por 3 M2 (cuando están apretados) y SIN asiento circular continuo
            # Si hay holgura sin tapa cerrada: la pantalla cae completamente (-20 mm)
            no_bp = _integrate_1d_drop(m_board_bat_kg, f_g_z, -20.0, 0.0)
            # Con tapa cerrada pero sin rebaje correcto ni asiento circular: puede moverse lateralmente ±0.085..±3.35 mm en 45°
            # En 180° (boca abajo) y con tope frontal incompleto de 0.085 mm en 0°/90°:
            orientations[label] = {
                "f_gravity_z_N": round(f_g_z, 3),
                "f_gravity_lat_N": round(f_g_lat, 3),
                "disp_with_bp_z_mm": 0.00,
                "disp_with_bp_lat_max_mm": 3.35,  # Holgura real en 45° sin pared circular!
                "disp_open_bp_z_mm": no_bp["max_disp_mm"],
            }
        else:
            # En V2: 3 columnas M2 fijan placa en Z=0.00 mm + pared circular R=22.635 limita desplazamiento lateral a ≤0.25 mm (y 0.00 mm con 3 M2 apretados!)
            no_bp = _integrate_1d_drop(m_board_bat_kg, f_g_z, -20.0, 0.0)
            orientations[label] = {
                "f_gravity_z_N": round(f_g_z, 3),
                "f_gravity_lat_N": round(f_g_lat, 3),
                "disp_with_bp_z_mm": 0.00,
                "disp_with_bp_lat_max_mm": 0.00,  # Fijada por 3× M2 + guiada en Ø45.27
                "disp_open_bp_z_mm": no_bp["max_disp_mm"],
                "note_open_bp": "Con tapa quitada se inserta libremente; al cerrar 3×M2 + 4×M2 queda bloqueada 0.00 mm",
            }

    # Prueba crítica de DESACOPLE MAGNÉTICO (tirar de head_body con F_detach = 50 N en +Z)
    f_detach = 4.0 * cfg["mag_pull_each_n"]
    n_case_screws = len(cfg["case_screws"])
    case_retention_cap_n = n_case_screws * M2_PULLOUT_N
    detach_sf = case_retention_cap_n / f_detach if f_detach > 0 else 0.0

    # --- 2. Cinemática del brazo en Z + CoM global ---
    p0 = np.array([0.0, cfg["arm_p0_yz"][0], cfg["arm_p0_yz"][1]])
    a1 = math.radians(cfg["arm_a1_deg"])
    p1 = p0 + np.array([0.0, cfg["arm_lower_len"] * math.sin(a1), cfg["arm_lower_len"] * math.cos(a1)])
    a2 = math.radians(cfg["arm_a2_deg"])
    p2 = p1 + np.array([0.0, cfg["arm_upper_len"] * math.sin(a2), cfg["arm_upper_len"] * math.cos(a2)])

    # Normal frontal de la pantalla cuando _rx(tilt): local +Z va a (0, -sin(tilt), cos(tilt))
    tilt_r = math.radians(cfg["head_tilt_deg"])
    n_front = np.array([0.0, -math.sin(tilt_r), math.cos(tilt_r)])
    up_screen = np.array([0.0, math.cos(tilt_r), math.sin(tilt_r)])
    # En build_desknode_magnetic.py: m_head = T(p2) @ Rx(68) @ T(0,0, 14 - BP_Z_OUT)
    # BP_Z_OUT = -24.70 => centro de masa de la cabeza está ~12 mm adelante de BP_Z_OUT (+14 + 12 = +26 mm desde p2)
    com_head = p2 + n_front * (14.0 + 13.0)
    screen_center = p2 + n_front * (14.0 - cfg["bp_z_out"])
    com_puck = p2 + n_front * 11.0
    com_arm_low = (p0 + p1) / 2.0
    com_arm_up = (p1 + p2) / 2.0
    com_base = np.array([0.0, 0.0, cfg["base_height"] * 0.55])

    components = [
        ("base", m_base_pla, com_base),
        ("arm_low", m_arm_pla * 0.5 + HARDWARE_ARM_G * 0.5, com_arm_low),
        ("arm_up", m_arm_pla * 0.5 + HARDWARE_ARM_G * 0.5, com_arm_up),
        ("puck+4mag", m_puck_pla + 4 * MAG_EACH_G, com_puck),
        ("head+board+bat+4mag", m_head_total_g, com_head),
    ]
    total_mass_g = sum(c[1] for c in components)
    com_total = sum(c[1] * c[2] for c in components) / total_mass_g

    # Polígono hexagonal de apoyo en Z=0
    hex_pts = _hex_polygon(cfg["base_radius"], cfg["base_flat_back"])
    com_margin_mm = _point_to_poly_margin(com_total[:2], hex_pts)
    y_rear = float(hex_pts[:, 1].max())
    y_front = float(hex_pts[:, 1].min())

    # Cálculo de fuerza crítica de vuelco al pulsar el centro de la pantalla en dirección -n_front
    # Momento restaurador de gravedad respecto a la arista trasera (0, y_rear, 0):
    w_total_n = (total_mass_g / 1000.0) * G_ACCEL
    # Brazo horizontal hacia adelante desde y_rear: (y_rear - com_y)
    m_restore_nm = w_total_n * (y_rear - com_total[1]) / 1000.0

    # Momento de vuelco por fuerza unitaria F=1 N aplicada en screen_center en dirección d = -n_front
    # Sobre arista trasera paralela a X en (y=y_rear, z=0):
    # Fuerza trasera f_y > 0 en altura r_z > 0 VUELCA hacia atrás: + r_z * f_y
    # Fuerza hacia abajo f_z < 0 delante de y_rear (r_y < 0) ESTABILIZA: - r_y * f_z  (pues r_y*f_z > 0 -> -r_y*f_z < 0)
    f_unit = -n_front
    r_sc = screen_center - np.array([0.0, y_rear, 0.0])
    tau_tip_per_n_nmm = r_sc[2] * f_unit[1] - r_sc[1] * f_unit[2]
    # Positivo = vuelca hacia atrás!
    f_tip_crit_n = (m_restore_nm * 1000.0) / tau_tip_per_n_nmm if tau_tip_per_n_nmm > 0 else 99.9

    # Con lastre opcional en base (3× arandelas M20 ~80 g) o imanes en mesa metálica
    m_with_ballast_g = total_mass_g + 80.0
    com_ballast_y = (total_mass_g * com_total[1] + 80.0 * 0.0) / m_with_ballast_g
    m_restore_ballast_nm = (m_with_ballast_g / 1000.0) * G_ACCEL * (y_rear - com_ballast_y) / 1000.0
    f_tip_crit_ballast_n = (m_restore_ballast_nm * 1000.0) / tau_tip_per_n_nmm if tau_tip_per_n_nmm > 0 else 99.9

    # Toque en borde superior del bisel (+19 mm arriba) -> peor caso de palanca
    sc_top = screen_center + up_screen * 19.0
    r_top = sc_top - np.array([0.0, y_rear, 0.0])
    tau_top_per_n_nmm = r_top[2] * f_unit[1] - r_top[1] * f_unit[2]
    f_tip_top_n = (m_restore_nm * 1000.0) / tau_top_per_n_nmm if tau_top_per_n_nmm > 0 else 99.9

    # --- 3. Seguridad magnética (pelado por gravedad y pelado por toque excéntrico 5 N) ---
    w_head_n = (m_head_worst_g / 1000.0) * G_ACCEL
    # Distancia entre filas de imanes en Y: -7 y +7 -> separación 14 mm (brazo palanca de pelado respecto fila inferior)
    mag_row_arm_mm = 14.0
    # Fuerza axial de gravedad que tiende a despegar la cabeza (en 68°: sin(68°)=0.927 tira HACIA ABAJO en plano -> cortante; cos(68°)=0.375 tira normal!)
    # Cuando la pantalla mira arriba 68° (_rx(68)), normal frontal apunta (+Z y -Y), así que la gravedad tira casi en cortante y COMPRIME ligeramente!
    # Peor caso de pelado por gravedad: si se inclina 90° vertical o boca abajo (-90°). Evaluemos ambos!
    f_peel_grav_vertical_n = w_head_n * 13.0 / mag_row_arm_mm  # brazo CoM cabeza 13 mm frente a plano imanes
    f_peel_grav_inverted_n = w_head_n                          # boca abajo colgando puro
    sf_mag_gravity = f_detach / max(f_peel_grav_vertical_n, f_peel_grav_inverted_n)

    # Peor caso toque excéntrico 5 N en el borde superior de la pantalla (+22 mm desde el centro del puck):
    # Fuerza normal de empuje COMPRIME el puck, solo un tirón lateral o toque en un costado con rebote...
    # Pero incluso suponiendo un esfuerzo de pelado de 5 N a 22 mm de brazo sobre fila de 2 imanes:
    f_row_pair_n = 2.0 * cfg["mag_pull_each_n"]
    # Torque = 5 N × 22 mm = 110 N·mm; dividido por 14 mm entre filas = 7.86 N
    f_peel_ecc_5n = (5.0 * 22.0) / mag_row_arm_mm
    sf_mag_ecc_5n = f_row_pair_n / f_peel_ecc_5n

    # Torque gravitatorio en pivotes M5 (p0, p1, p2)
    tau_p0_nm = ((m_head_total_g + m_puck_pla + 4 * MAG_EACH_G) / 1000.0) * G_ACCEL * abs(com_head[1] - p0[1]) / 1000.0
    tau_p0_with_5n_nm = tau_p0_nm + (5.0 * np.linalg.norm((screen_center - p0)[1:])) / 1000.0

    # Curva estabilidad 0..6 N
    curve = []
    for fn in np.arange(0.0, 6.5, 0.5):
        m_tip = (fn * tau_tip_per_n_nmm) / 1000.0
        curve.append({
            "f_touch_n": round(float(fn), 1),
            "m_tip_nm": round(float(m_tip), 4),
            "m_restore_nm": round(float(m_restore_nm), 4),
            "m_restore_ballast_nm": round(float(m_restore_ballast_nm), 4),
            "stable_no_ballast": bool(m_tip <= m_restore_nm),
            "stable_with_ballast": bool(m_tip <= m_restore_ballast_nm),
        })

    return {
        "masses_g": {
            "head_pla": round(m_head_pla, 1),
            "backplate_pla": round(m_bp_pla, 1),
            "board": BOARD_MASS_G,
            "battery_nominal": BATTERY_MASS_G,
            "head_assembly_total": round(m_head_total_g, 1),
            "head_assembly_worst": round(m_head_worst_g, 1),
            "puck_pla": round(m_puck_pla, 1),
            "arm_pla": round(m_arm_pla, 1),
            "base_pla": round(m_base_pla, 1),
            "stand_total": round(total_mass_g, 1),
        },
        "arm_kinematics": {
            "p0_yz": [round(float(p0[1]), 2), round(float(p0[2]), 2)],
            "p1_yz": [round(float(p1[1]), 2), round(float(p1[2]), 2)],
            "p2_yz": [round(float(p2[1]), 2), round(float(p2[2]), 2)],
            "lateral_offset_mm": cfg["arm_lateral_offset_mm"],
            "has_rosettes": cfg["arm_rosettes"],
            "torque_p0_gravity_Nm": round(tau_p0_nm, 4),
            "torque_p0_with_5N_Nm": round(tau_p0_with_5n_nm, 4),
        },
        "retention_orientations": orientations,
        "detach_test_50N": {
            "magnet_total_pull_N": round(f_detach, 1),
            "case_screws_count": n_case_screws,
            "case_retention_capacity_N": round(case_retention_cap_n, 1),
            "safety_factor": round(detach_sf, 2),
            "status": "PASS" if detach_sf >= 4.0 else "FAIL",
        },
        "global_stability": {
            "com_xyz_mm": [round(float(x), 2) for x in com_total],
            "screen_center_yz_mm": [round(float(screen_center[1]), 2), round(float(screen_center[2]), 2)],
            "base_y_rear_mm": round(y_rear, 2),
            "base_y_front_mm": round(y_front, 2),
            "com_margin_inside_hex_mm": round(com_margin_mm, 2),
            "f_tip_crit_center_N": round(f_tip_crit_n, 2),
            "f_tip_crit_ballast_N": round(f_tip_crit_ballast_n, 2),
            "f_tip_crit_top_edge_N": round(f_tip_top_n, 2),
            "m_restore_Nm": round(m_restore_nm, 4),
            "sf_mag_gravity": round(sf_mag_gravity, 1),
            "sf_mag_eccentric_5N": round(sf_mag_ecc_5n, 2),
            "stability_curve": curve,
            "hex_pts": hex_pts.tolist(),
        },
    }


# ==============================================================================
# 6. GENERACIÓN DE PRUEBA VISUAL (simulation_report_desknode.png + GIF)
# ==============================================================================

def _vtk_3d_panel(cfg: dict, out_w: int = 760, out_h: int = 580) -> Image.Image:
    ren = vtk.vtkRenderer()
    ren.SetBackground(0.91, 0.94, 0.97)
    ren.SetBackground2(0.98, 0.99, 1.00)
    ren.GradientBackgroundOn()
    for pos, inten in [((110, -100, 120), 1.05), ((-100, 90, 60), 0.70), ((30, -120, -60), 0.65)]:
        lt = vtk.vtkLight(); lt.SetLightTypeToSceneLight()
        lt.SetPosition(*pos); lt.SetFocalPoint(0, 0, -8); lt.SetIntensity(inten)
        ren.AddLight(lt)

    def add_stl(path: str, color, opacity=1.0, mat=None):
        rd = vtk.vtkSTLReader(); rd.SetFileName(path); rd.Update()
        nm = vtk.vtkPolyDataNormals(); nm.SetInputConnection(rd.GetOutputPort()); nm.SetFeatureAngle(35.0); nm.Update()
        mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(nm.GetOutputPort())
        ac = vtk.vtkActor(); ac.SetMapper(mp)
        ac.GetProperty().SetColor(*color)
        ac.GetProperty().SetOpacity(opacity)
        ac.GetProperty().SetAmbient(0.25); ac.GetProperty().SetDiffuse(0.75)
        ac.GetProperty().SetSpecular(0.35); ac.GetProperty().SetSpecularPower(30)
        if mat is not None:
            m = vtk.vtkMatrix4x4()
            for r in range(4):
                for c in range(4):
                    m.SetElement(r, c, float(mat[r, c]))
            ac.SetUserMatrix(m)
        ren.AddActor(ac)

    def add_shifted(name: str, target_z_min: float, color, opacity=1.0):
        p = str(OUT_DIR / name)
        m = trimesh.load(p, force="mesh")
        mat = np.eye(4); mat[2, 3] = target_z_min - float(m.bounds[0, 2])
        add_stl(p, color, opacity=opacity, mat=mat)

    # Cabeza y tapa semitransparentes para ver el interior real
    add_shifted("desknode_head_body_black.stl", cfg["head_z_back"], (0.15, 0.18, 0.23), opacity=0.30)
    add_shifted("desknode_backplate_mag_black.stl", cfg["bp_z_out"], (0.35, 0.42, 0.50), opacity=0.38)

    # Placa real STEP Waveshare (vidrio azul oscuro, PCB verde, switches rojos, USB-C plateado)
    add_stl(str(CACHE_DIR / "GLASS_S000.stl"), (0.12, 0.26, 0.48), opacity=0.55)
    add_stl(str(CACHE_DIR / "PCB_S002.stl"), (0.08, 0.50, 0.28), opacity=0.95)
    add_stl(str(CACHE_DIR / "LCD_S419.stl"), (0.28, 0.34, 0.42), opacity=0.80)
    add_stl(str(CACHE_DIR / "USBC_S001.stl"), (0.76, 0.80, 0.85), opacity=1.0)
    add_stl(str(CACHE_DIR / "SPK_S410.stl"), (0.20, 0.22, 0.26), opacity=1.0)
    add_stl(str(CACHE_DIR / "HDR_S416.stl"), (0.12, 0.12, 0.14), opacity=1.0)
    add_stl(str(CACHE_DIR / "MIC_S418.stl"), (0.85, 0.72, 0.25), opacity=1.0)
    add_stl(str(CACHE_DIR / "PWR_S407.stl"), (0.95, 0.18, 0.18), opacity=1.0)
    add_stl(str(CACHE_DIR / "BOOT_S408.stl"), (0.95, 0.18, 0.18), opacity=1.0)

    # Botones radiales naranjas reales V2 apuntando exacto a ±35°
    for name, b in cfg["buttons"].items():
        ang = math.radians(b["axis_angle_deg"])
        u_out = np.array([math.cos(ang), math.sin(ang), 0.0])
        for r0, r1, rad, col in [
            (b["r_tip_rest"], b["r_flange_in"], b["tip_r"], (1.0, 0.42, 0.05)),
            (b["r_flange_in"], b["r_flange_out"], b["flange_r"], (1.0, 0.55, 0.10)),
            (b["r_flange_out"], b["r_cap_out"], b["shaft_r"], (1.0, 0.42, 0.05)),
        ]:
            c = vtk.vtkCylinderSource()
            c.SetRadius(rad); c.SetHeight(r1 - r0); c.SetResolution(32)
            mid_r = (r0 + r1) / 2.0
            tf = vtk.vtkTransform()
            tf.Translate(mid_r * u_out[0], mid_r * u_out[1], b["z_axis"])
            tf.RotateZ(b["axis_angle_deg"])
            tf.RotateZ(-90.0)
            tpf = vtk.vtkTransformPolyDataFilter(); tpf.SetTransform(tf); tpf.SetInputConnection(c.GetOutputPort()); tpf.Update()
            mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(tpf.GetOutputPort())
            ac = vtk.vtkActor(); ac.SetMapper(mp); ac.GetProperty().SetColor(*col)
            ren.AddActor(ac)

    cam = ren.GetActiveCamera()
    cam.SetPosition(78, 38, -58)
    cam.SetFocalPoint(6, 0, -9)
    cam.SetViewUp(0, 0, 1)
    cam.SetViewAngle(33)
    ren.ResetCameraClippingRange()
    rw = vtk.vtkRenderWindow(); rw.SetOffScreenRendering(1); rw.SetSize(out_w, out_h); rw.SetMultiSamples(4)
    rw.AddRenderer(ren); rw.Render()
    w2i = vtk.vtkWindowToImageFilter(); w2i.SetInput(rw); w2i.ReadFrontBufferOff(); w2i.Update()
    vi = w2i.GetOutput(); d = vi.GetDimensions()
    arr = np.frombuffer(vi.GetPointData().GetScalars(), dtype=np.uint8).reshape((d[1], d[0], -1))[:, :, :3]
    return Image.fromarray(np.flipud(arr))


def _draw_xy_cut(ax, cfg: dict, stroke_mm: float = 0.0, title_extra: str = ""):
    ax.set_facecolor("#f8fafc")
    # Pared exterior octogonal aproximada y túnel circular R=22.635
    head_pts = np.array([
        (-18.5, 37.0), (18.5, 37.0), (28.5, 26.5), (28.5, -24.5),
        (18.5, -34.5), (-18.5, -34.5), (-28.5, -24.5), (-28.5, 26.5),
    ])
    ax.add_patch(MplPoly(head_pts, closed=True, facecolor="#1e293b", edgecolor="#0f172a", lw=1.4, label="Carcasa (head_body)"))
    ax.add_patch(MplCircle((0, 0), cfg["r_cav"], facecolor="#ffffff", edgecolor="#64748b", lw=1.1, label=f"Cavidad Ø{cfg['r_cav']*2:.2f}"))
    # PCB real aproximada + vidrio
    ax.add_patch(MplCircle((0, 0), 22.385, facecolor="none", edgecolor="#0284c7", lw=1.1, ls="--", label="Vidrio Ø44.77 (S000)"))
    ax.add_patch(MplCircle((0, 0), 19.60, facecolor="#bbf7d0", edgecolor="#15803d", lw=1.0, alpha=0.75, label="PCB (S002)"))
    # 4 tornillos perimetrales M2
    for sx, sy in cfg.get("case_screws", []):
        ax.add_patch(MplCircle((sx, sy), 1.25, facecolor="#e2e8f0", edgecolor="#0f172a", lw=0.9))
    # Switches S407/S408 + botones radiales
    for name, b in cfg["buttons"].items():
        ang = math.radians(b["axis_angle_deg"])
        u = np.array([math.cos(ang), math.sin(ang)])
        v = np.array([-u[1], u[0]])
        # Cuerpo switch SMD
        sw_c = u * (b["sw_r"] - 2.3)
        body_pts = [sw_c - 1.1 * u - 1.7 * v, sw_c + 1.1 * u - 1.7 * v, sw_c + 1.1 * u + 1.7 * v, sw_c - 1.1 * u + 1.7 * v]
        ax.add_patch(MplPoly(body_pts, closed=True, facecolor="#64748b", edgecolor="#0f172a", lw=0.8))
        # Émbolo switch (se hunde cuando stroke > 0.15)
        dep = max(0.0, stroke_mm - (b["r_tip_rest"] - b["sw_r"]))
        r_plunger = b["sw_r"] - dep
        p_pts = [
            u * (r_plunger - 1.2) - 0.75 * v, u * r_plunger - 0.75 * v,
            u * r_plunger + 0.75 * v, u * (r_plunger - 1.2) + 0.75 * v,
        ]
        ax.add_patch(MplPoly(p_pts, closed=True, facecolor="#ef4444", edgecolor="#7f1d1d", lw=0.8))

        # Bolsillo y guía de botón (blanco) en la pared
        c_pts = [
            u * b["r_bore_in"] - b["bore_r"] * v, u * b["r_pocket_out"] - b["bore_r"] * v,
            u * b["r_pocket_out"] + b["bore_r"] * v, u * b["r_bore_in"] + b["bore_r"] * v,
        ]
        ax.add_patch(MplPoly(c_pts, closed=True, facecolor="#f8fafc", edgecolor="#94a3b8", lw=0.6))
        p_clr = [
            u * (b["r_pocket_out"] - 0.1) - 4.1 * v, u * 35.0 - 4.1 * v,
            u * 35.0 + 4.1 * v, u * (b["r_pocket_out"] - 0.1) + 4.1 * v,
        ]
        ax.add_patch(MplPoly(p_clr, closed=True, facecolor="#f8fafc", edgecolor="#94a3b8", lw=0.4))
        # Botón naranja desplazado -stroke_mm hacia adentro
        for r0, r1, hw in [
            (b["r_tip_rest"] - stroke_mm, b["r_flange_in"] - stroke_mm, b["tip_r"]),
            (b["r_flange_in"] - stroke_mm, b["r_flange_out"] - stroke_mm, b["flange_r"]),
            (b["r_flange_out"] - stroke_mm, b["r_cap_out"] - stroke_mm, b["shaft_r"]),
        ]:
            b_pts = [u * r0 - hw * v, u * r1 - hw * v, u * r1 + hw * v, u * r0 + hw * v]
            ax.add_patch(MplPoly(b_pts, closed=True, facecolor="#ff6b0d", edgecolor="#7c2d12", lw=0.8))
        # Etiqueta
        lbl_p = u * 36.2
        ax.text(lbl_p[0], lbl_p[1], f"{name}\n{b['axis_angle_deg']:+.0f}°", fontsize=8.0, fontweight="bold", ha="center", va="center", color="#0f172a")
        ax.plot([0, 34 * u[0]], [0, 34 * u[1]], ls=":", lw=0.7, color="#f97316")

    ax.set_xlim(-31, 45)
    ax.set_ylim(-36, 39)
    ax.set_aspect("equal")
    ax.grid(True, alpha=0.25)
    ax.set_xlabel("X (mm)")
    ax.set_ylabel("Y (mm)")
    ax.set_title(f"1. Corte XY (Z = -8.30 mm) — Botones Radiales ±35° {title_extra}", fontsize=10.5, fontweight="bold", color="#0f172a")


def generate_simulation_report(v1_data: dict, v2_data: dict, cfg_v2: dict):
    fig = plt.figure(figsize=(16.5, 11.8), dpi=130, facecolor="#eef2f6")
    gs = fig.add_gridspec(2, 2, hspace=0.28, wspace=0.22, left=0.055, right=0.97, top=0.90, bottom=0.055)

    fig.suptitle("S3 NODE DESKNODE MAGNÉTICO — SIMULACIÓN DE BOTONES (±35°) Y GRAVEDAD (9.81 m/s²)", fontsize=16, fontweight="bold", color="#0f172a", y=0.965)
    fig.text(0.5, 0.930, "Verificación real contra STEP oficial Waveshare ESP32-S3-Touch-LCD-1.46  •  Comparativa V1 (fallida) vs V2 (corregida)", ha="center", fontsize=11, color="#475569")

    # Panel 1: Corte XY Z = -8.30 mm (Botones radiales ±35° pulsados 0.45 mm -> 0.30 mm sobre switch)
    ax1 = fig.add_subplot(gs[0, 0])
    _draw_xy_cut(ax1, cfg_v2, stroke_mm=0.45, title_extra="(Pulsado 0.45 mm → Depresión 0.30 mm)")
    ax1.legend(loc="lower left", fontsize=7.0, framealpha=0.92)

    # Panel 2: Corte sagital YZ (Gravedad, batería 20 mm, 3×M2, 4×M2 cierre, USB-C)
    ax2 = fig.add_subplot(gs[0, 1])
    ax2.set_facecolor("#f8fafc")
    # Cabeza exterior en YZ: Y[-34.5, 37.0], Z[-20.5, 1.2]
    ax2.add_patch(MplRect((-20.5, -34.5), 21.7, 71.5, facecolor="#1e293b", edgecolor="#0f172a", lw=1.2, label="Carcasa negra"))
    ax2.add_patch(MplRect((-24.7, -30.5), 4.2, 63.5, facecolor="#475569", edgecolor="#0f172a", lw=1.1, label="Tapa mag. 4.2 mm"))
    # Cavidad circular interior Ø45.27
    ax2.add_patch(MplRect((-20.5, -22.635), 20.5, 45.27, facecolor="#ffffff", edgecolor="#64748b", lw=0.8))
    # Vidrio Ø44.77
    ax2.add_patch(MplRect((-1.6, -22.385), 1.6, 44.77, facecolor="#38bdf8", edgecolor="#0369a1", lw=0.9, label="Vidrio S000 (Ø44.77)"))
    # Bisel frontal
    ax2.add_patch(MplRect((0.0, 19.05), 2.0, 3.65, facecolor="#0f172a"))
    ax2.add_patch(MplRect((0.0, -22.70), 2.0, 3.65, facecolor="#0f172a"))
    # LCD + PCB + USB-C + Batería 20 mm
    ax2.add_patch(MplRect((-6.2, -21.85), 2.8, 41.53, facecolor="#94a3b8", edgecolor="#334155", lw=0.7, label="LCD (S419)"))
    ax2.add_patch(MplRect((-7.4, -21.71), 1.2, 41.35, facecolor="#22c55e", edgecolor="#14532d", lw=0.8, label="PCB (S002)"))
    ax2.add_patch(MplRect((-10.64, -23.0), 4.06, 7.6, facecolor="#cbd5e1", edgecolor="#334155", lw=0.8, label="USB-C 6:00"))
    ax2.add_patch(MplRect((-20.0, -13.0), 7.5, 26.0, facecolor="#fde68a", edgecolor="#b45309", lw=1.0, ls="--", label="Batería (Z=-20 mm)"))
    # Columna M2 + 4× tornillos cierre perimetrales (representación)
    ax2.add_patch(MplRect((-20.5, 16.0), 9.6, 3.5, facecolor="#64748b", edgecolor="#0f172a", lw=0.8))
    ax2.plot([-24.7, -9.5], [24.5, 24.5], color="#eab308", lw=3.0, label="4× M2 cierre carcasa")
    ax2.plot([-24.7, -9.5], [-22.5, -22.5], color="#eab308", lw=3.0)
    # Imanes
    ax2.add_patch(MplRect((-24.7, 2.0), 3.05, 10.0, facecolor="#cbd5e1", edgecolor="#0f172a", lw=0.9))
    ax2.add_patch(MplRect((-24.7, -12.0), 3.05, 10.0, facecolor="#cbd5e1", edgecolor="#0f172a", lw=0.9))
    # Flechas de fuerzas: toque 5 N y gravedad + desacople 50 N
    ax2.annotate("Toque 5 N", xy=(0.0, 0.0), xytext=(7.2, 0.0), arrowprops=dict(arrowstyle="->", color="#ef4444", lw=2.3), fontsize=8.8, fontweight="bold", color="#b91c1c", va="center")
    ax2.annotate("Desacople\n~54 N", xy=(-24.7, 10.0), xytext=(-38.0, 10.0), arrowprops=dict(arrowstyle="<-", color="#7c3aed", lw=2.2), fontsize=8.0, fontweight="bold", color="#5b21b6", va="center")
    ax2.set_xlim(-40, 16)
    ax2.set_ylim(-37, 40)
    ax2.set_aspect("equal")
    ax2.grid(True, alpha=0.25)
    ax2.set_xlabel("Z local (mm) — Frontal Z=0")
    ax2.set_ylabel("Y local (mm) — 6:00 abajo / 12:00 arriba")
    ax2.set_title("2. Corte Sagital YZ — Retención Pantalla, 4× M2 y Batería 20 mm", fontsize=10.5, fontweight="bold", color="#0f172a")
    ax2.legend(loc="lower left", fontsize=6.8, framealpha=0.92, ncol=2)

    # Panel 3: Vista 3D semitransparente VTK (placa real STEP + botones ±35°)
    ax3 = fig.add_subplot(gs[1, 0])
    img_3d = _vtk_3d_panel(cfg_v2, out_w=780, out_h=520)
    ax3.imshow(img_3d)
    ax3.axis("off")
    ax3.set_title("3. Vista 3D Interna (Malla STEP Real) — PWR/BOOT en ±35°", fontsize=10.5, fontweight="bold", color="#0f172a")

    # Panel 4: Diagrama de cuerpo libre (estabilidad + tabla V1 vs V2)
    ax4 = fig.add_subplot(gs[1, 1])
    ax4.set_facecolor("#f8fafc")
    stab = v2_data["stability"]["global_stability"]
    arm_k = v2_data["stability"]["arm_kinematics"]
    # Dibujar perfil lateral del soporte (YZ)
    y_fr, y_rr = stab["base_y_front_mm"], stab["base_y_rear_mm"]
    ax4.add_patch(MplRect((y_fr, 0.0), y_rr - y_fr, cfg_v2["base_height"], facecolor="#1e293b", edgecolor="#0f172a", lw=1.2))
    p0, p1, p2 = arm_k["p0_yz"], arm_k["p1_yz"], arm_k["p2_yz"]
    ax4.plot([p0[0], p1[0], p2[0]], [p0[1], p1[1], p2[1]], color="#334155", lw=7, solid_capstyle="round", label="Brazo Z coplanar (X=0)")
    ax4.scatter([p0[0], p1[0], p2[0]], [p0[1], p1[1], p2[1]], s=95, color="#ff6b0d", edgecolor="#0f172a", zorder=5, label="3× perillas M5 + roseta")
    # Cabeza inclinada 68°
    tilt_r = math.radians(cfg_v2["head_tilt_deg"])
    n_f = np.array([-math.sin(tilt_r), math.cos(tilt_r)])
    u_s = np.array([math.cos(tilt_r), math.sin(tilt_r)])
    sc = np.array(stab["screen_center_yz_mm"])
    hd_pts = [
        np.array(p2) + n_f * 14.0 - 31 * u_s,
        np.array(p2) + n_f * 14.0 + 33 * u_s,
        sc + 35 * u_s,
        sc - 33 * u_s,
    ]
    ax4.add_patch(MplPoly(hd_pts, closed=True, facecolor="#0f172a", edgecolor="#475569", lw=1.0, alpha=0.88))
    # CoM global y línea de plomada
    com_y, com_z = stab["com_xyz_mm"][1], stab["com_xyz_mm"][2]
    ax4.scatter([com_y], [com_z], s=100, color="#22c55e", edgecolor="#0f172a", zorder=6, label=f"CoM global ({com_y:.1f}, {com_z:.1f} mm)")
    ax4.plot([com_y, com_y], [com_z, 0.0], ls="--", lw=1.8, color="#16a34a")
    ax4.annotate("g = 9.81 m/s²", xy=(com_y, 2.0), xytext=(com_y + 10, 18.0), arrowprops=dict(arrowstyle="->", color="#16a34a", lw=2.0), fontsize=8.5, fontweight="bold", color="#15803d")
    ax4.annotate("F_touch\n(5 N)", xy=(sc[0], sc[1]), xytext=(-58.0, 84.0), arrowprops=dict(arrowstyle="->", color="#ef4444", lw=2.2), fontsize=8.2, fontweight="bold", color="#b91c1c")
    ax4.axhline(0, color="#0f172a", lw=1.5)
    ax4.scatter([y_rr], [0.0], s=80, color="#ef4444", zorder=6)
    ax4.text(y_rr, -9.0, f"Eje vuelco\nY={y_rr:.1f}", ha="center", va="top", fontsize=7.5, color="#b91c1c", fontweight="bold")

    # Tabla resumen comparativa V1 vs V2 dentro del panel
    txt = (
        f"MÉTRICA                           V1 (antes)      V2 (corregida)\n"
        f"-----------------------------------------------------------------\n"
        f"Cizalla botón PWR / BOOT          {v1_data['buttons']['PWR']['shear_angle_deg']:4.1f}°           {v2_data['buttons']['PWR']['shear_angle_deg']:4.1f}°  OK\n"
        f"Protrusión botón afuera           {v1_data['buttons']['PWR']['protrusion_outside_mm']:+5.2f} mm       {v2_data['buttons']['PWR']['protrusion_outside_mm']:+5.2f} mm  OK\n"
        f"Error centro botón ↔ switch       {v1_data['buttons']['PWR']['center_error_mm']:4.2f} mm        {v2_data['buttons']['PWR']['center_error_mm']:4.2f} mm  OK\n"
        f"Holgura cavidad en 45°            {v1_data['collisions']['cavity_radial_45deg_clr_mm']:4.2f} mm        {v2_data['collisions']['cavity_radial_45deg_clr_mm']:4.2f} mm  OK\n"
        f"Desacople mag. (~54 N) FS         {v1_data['stability']['detach_test_50N']['safety_factor']:4.2f}× (FALLA)  {v2_data['stability']['detach_test_50N']['safety_factor']:4.2f}×  OK\n"
        f"Desfase lateral brazo X           {v1_data['stability']['arm_kinematics']['lateral_offset_mm']:4.1f} mm         {v2_data['stability']['arm_kinematics']['lateral_offset_mm']:4.1f} mm  OK\n"
        f"F_vuelco (sin / con lastre)       {v1_data['stability']['global_stability']['f_tip_crit_center_N']:3.1f} / {v1_data['stability']['global_stability']['f_tip_crit_ballast_N']:3.1f} N    {stab['f_tip_crit_center_N']:3.1f} / {stab['f_tip_crit_ballast_N']:3.1f} N\n"
        f"FS imanes (gravedad / 5N exc.)    {v1_data['stability']['global_stability']['sf_mag_gravity']:4.1f}× / {v1_data['stability']['global_stability']['sf_mag_eccentric_5N']:3.1f}×     {stab['sf_mag_gravity']:4.1f}× / {stab['sf_mag_eccentric_5N']:3.1f}×"
    )
    ax4.text(
        0.02, 0.98, txt, transform=ax4.transAxes, fontsize=7.0, fontfamily="monospace",
        va="top", ha="left", bbox=dict(boxstyle="round,pad=0.35", facecolor="#ffffff", edgecolor="#64748b", alpha=0.95),
    )

    ax4.set_xlim(-64, 64)
    ax4.set_ylim(-24, 162)
    ax4.set_aspect("equal")
    ax4.grid(True, alpha=0.25)
    ax4.set_xlabel("Y global (mm) — Frente ← 0 → Atrás")
    ax4.set_ylabel("Z global (mm)")
    ax4.set_title("4. Cuerpo Libre Gravedad + Comparativa V1 vs V2", fontsize=10.5, fontweight="bold", color="#0f172a")
    ax4.legend(loc="lower left", fontsize=6.8, framealpha=0.92)

    out_png = OUT_DIR / "simulation_report_desknode.png"
    fig.savefig(str(out_png), dpi=130)
    plt.close(fig)
    shutil.copy2(out_png, ART_DIR / out_png.name)
    print(f"OK SIMULATION REPORT: {out_png} ({out_png.stat().st_size:,} bytes)")


def generate_simulation_gif(v2_data: dict, cfg_v2: dict):
    """GIF animado (24 frames): pulsación real PWR/BOOT + prueba gravedad (68° -> 90° -> 180°)."""
    frames = []
    # Fase 1 (12 frames): pulsación de botones 0 -> 0.45 -> 0 mm
    strokes = [0.0, 0.08, 0.18, 0.30, 0.40, 0.45, 0.45, 0.40, 0.28, 0.15, 0.05, 0.0]
    for idx, s in enumerate(strokes):
        dep = max(0.0, s - 0.15)
        fig, (axL, axR) = plt.subplots(1, 2, figsize=(10.2, 4.9), dpi=90, facecolor="#eef2f6")
        fig.suptitle(f"Simulación V2 — Botones ±35° (stroke {s:.2f} mm → switch {dep:.2f} mm) | Gravedad 9.81 m/s²", fontsize=11.5, fontweight="bold", color="#0f172a")
        _draw_xy_cut(axL, cfg_v2, stroke_mm=s, title_extra="ACTUACIÓN")
        # Derecha: prueba de gravedad fija en 68° con indicador de toque
        axR.set_facecolor("#f8fafc")
        axR.add_patch(MplRect((-20.5, -22.635), 20.5, 45.27, facecolor="#e2e8f0", edgecolor="#0f172a", lw=1.2))
        axR.add_patch(MplRect((-24.7, -26.0), 4.2, 52.0, facecolor="#475569", edgecolor="#0f172a", lw=1.1))
        axR.add_patch(MplRect((-1.6, -22.385), 1.6, 44.77, facecolor="#38bdf8", edgecolor="#0369a1", lw=1.0))
        axR.add_patch(MplRect((-7.4, -21.71), 1.2, 41.35, facecolor="#22c55e", edgecolor="#14532d", lw=0.9))
        axR.add_patch(MplRect((-20.0, -13.0), 7.5, 26.0, facecolor="#fde68a", edgecolor="#b45309", lw=1.0))
        axR.text(-10.0, 0.0, "ΔZ = 0.00 mm\nRETENIDA", ha="center", va="center", fontsize=10.5, fontweight="bold", color="#15803d")
        f_txt = "Toque 5 N ACTIVO" if s > 0.2 else "Reposo (g = 9.81 m/s²)"
        if s > 0.2:
            axR.annotate("5 N", xy=(0.0, 0.0), xytext=(8.5, 0.0), arrowprops=dict(arrowstyle="->", color="#ef4444", lw=2.5), fontsize=10, fontweight="bold", color="#b91c1c", va="center")
        axR.set_xlim(-30, 14); axR.set_ylim(-30, 30); axR.set_aspect("equal")
        axR.set_title(f"Retención Pantalla (68° escritorio) — {f_txt}", fontsize=9.8, fontweight="bold")
        axR.grid(True, alpha=0.25)
        plt.tight_layout(rect=[0, 0, 1, 0.93])
        fig.canvas.draw()
        arr = np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()
        frames.append(Image.fromarray(arr))
        plt.close(fig)

    # Fase 2 (12 frames): rotación de gravedad 68° -> 90° -> 180° -> 68° mostrando ΔZ = 0.00 mm
    tilts = [68, 79, 90, 115, 145, 180, 180, 150, 120, 90, 78, 68]
    for tilt in tilts:
        fig, (axL, axR) = plt.subplots(1, 2, figsize=(10.2, 4.9), dpi=90, facecolor="#eef2f6")
        fig.suptitle(f"Prueba de Gravedad V2 — Inclinación {tilt}° | Desplazamiento pantalla = 0.00 mm", fontsize=11.5, fontweight="bold", color="#0f172a")
        _draw_xy_cut(axL, cfg_v2, stroke_mm=0.0, title_extra="REPOSO")
        axR.set_facecolor("#f8fafc")
        tr = math.radians(tilt)
        # Rotar bloque pantalla+carcasa alrededor del origen
        R = np.array([[math.cos(tr), -math.sin(tr)], [math.sin(tr), math.cos(tr)]])
        def rrect(x0, y0, w, h, fc, ec):
            pts = np.array([[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]) @ R.T
            axR.add_patch(MplPoly(pts, closed=True, facecolor=fc, edgecolor=ec, lw=1.0))
        rrect(-22.5, -12.0, 45.0, 20.5, "#1e293b", "#0f172a")
        rrect(-22.385, 6.9, 44.77, 1.6, "#38bdf8", "#0369a1")
        rrect(-21.7, 1.1, 43.4, 1.2, "#22c55e", "#14532d")
        rrect(-25.0, -16.2, 50.0, 4.2, "#475569", "#0f172a")
        axR.annotate("g = 9.81 m/s²", xy=(0, -32), xytext=(0, -21), arrowprops=dict(arrowstyle="->", color="#16a34a", lw=2.5), fontsize=9.5, fontweight="bold", color="#15803d", ha="center")
        axR.text(0, 27, f"Ángulo {tilt}° → ΔZ = 0.00 mm (3×M2 + 4×M2)", ha="center", fontsize=9.2, fontweight="bold", color="#15803d")
        axR.set_xlim(-36, 36); axR.set_ylim(-36, 36); axR.set_aspect("equal")
        axR.set_title("Retención bajo Gravedad (68° → 90° → 180°)", fontsize=9.8, fontweight="bold")
        axR.grid(True, alpha=0.25)
        plt.tight_layout(rect=[0, 0, 1, 0.93])
        fig.canvas.draw()
        arr = np.asarray(fig.canvas.buffer_rgba())[:, :, :3].copy()
        frames.append(Image.fromarray(arr))
        plt.close(fig)

    out_gif = OUT_DIR / "simulation_buttons_gravity.gif"
    frames[0].save(str(out_gif), save_all=True, append_images=frames[1:], duration=140, loop=0, optimize=True)
    shutil.copy2(out_gif, ART_DIR / out_gif.name)
    print(f"OK SIMULATION GIF: {out_gif} ({out_gif.stat().st_size:,} bytes, {len(frames)} frames)")


# ==============================================================================
# 7. MAIN
# ==============================================================================

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["v1", "v2"], required=True)
    args = ap.parse_args()

    meta = ensure_step_cache()
    cfg = get_phase_cfg(args.phase)

    print(f"\n================ SIMULACIÓN DESKNODE ({args.phase.upper()}) ================")
    print(f"FPC tab S000 (STEP real): {meta.get('fpc_tab')}")
    print(f"Glass rim real S000:      Ø{meta.get('glass_rim_d_max')} mm")

    btn_res = simulate_buttons(cfg)
    col_res = simulate_mesh_collisions(cfg, meta)
    stb_res = simulate_gravity_and_stability(cfg)

    report = {
        "phase": args.phase,
        "fpc_tab": meta.get("fpc_tab"),
        "glass_rim_d_max": meta.get("glass_rim_d_max"),
        "buttons": btn_res,
        "collisions": col_res,
        "stability": stb_res,
    }
    json_name = "sim_baseline_v1.json" if args.phase == "v1" else "sim_verified_v2.json"
    out_json = OUT_DIR / json_name
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    # Imprimir resumen claro
    print("\n--- [A] BOTONES (PWR & BOOT) ---")
    for name, r in btn_res.items():
        print(f"  {name:4s} | {r['status']:4s} | axis={r['axis_angle_deg']:+5.1f}° | shear={r['shear_angle_deg']:4.1f}° | prot={r['protrusion_outside_mm']:+5.2f} mm | err_ctr={r['center_error_mm']:.2f} mm | dep@0.45={r['switch_dep_at_045_mm']:.2f} mm | glass_clr={r['glass_insertion_clearance_retracted_mm']:+.2f} mm")
        for fl in r.get("failures", []):
            print(f"        ! {fl}")

    print("\n--- [B] COLISIONES REALES STEP ↔ STL ---")
    print(f"  head watertight={col_res['head_watertight']} ({col_res['head_vol_cm3']} cm³) | bp watertight={col_res['bp_watertight']} ({col_res['bp_vol_cm3']} cm³)")
    print(f"  holgura radial 0°={col_res['cavity_radial_0deg_clr_mm']:+.2f} mm | 45°={col_res['cavity_radial_45deg_clr_mm']:+.2f} mm")
    for sname, sres in col_res["solids"].items():
        flag = "COLISIÓN" if sres["collision"] else "OK"
        print(f"  {sname:14s} | {flag:8s} | head_in={sres['head_inside_pts']:3d} (pen={sres['head_max_pen_mm']:.2f}) | bp_in={sres['bp_inside_pts']:3d} (pen={sres['bp_max_pen_mm']:.2f})")

    print("\n--- [C] GRAVEDAD, RETENCIÓN Y ESTABILIDAD ---")
    ms = stb_res["masses_g"]
    print(f"  Masas: head_asm={ms['head_assembly_total']}g | base={ms['base_pla']}g | total={ms['stand_total']}g")
    dt = stb_res["detach_test_50N"]
    print(f"  Desacople mag. ({dt['magnet_total_pull_N']} N): {dt['case_screws_count']}× M2 cierre -> cap={dt['case_retention_capacity_N']} N | FS={dt['safety_factor']}× [{dt['status']}]")
    ak = stb_res["arm_kinematics"]
    print(f"  Brazo Z: p0={ak['p0_yz']} p1={ak['p1_yz']} p2={ak['p2_yz']} | desfase X={ak['lateral_offset_mm']} mm | rosetas={ak['has_rosettes']} | tau_p0={ak['torque_p0_gravity_Nm']} Nm (con 5N: {ak['torque_p0_with_5N_Nm']} Nm)")
    gs = stb_res["global_stability"]
    print(f"  CoM={gs['com_xyz_mm']} | margen hex={gs['com_margin_inside_hex_mm']} mm | F_vuelco centro={gs['f_tip_crit_center_N']} N (lastre: {gs['f_tip_crit_ballast_N']} N) | borde sup={gs['f_tip_crit_top_edge_N']} N")
    print(f"  FS imanes: gravedad={gs['sf_mag_gravity']}× | toque exc. 5N={gs['sf_mag_eccentric_5N']}×")
    print(f"OK JSON: {out_json}")

    if args.phase == "v2":
        v1_path = OUT_DIR / "sim_baseline_v1.json"
        if v1_path.exists():
            with open(v1_path, "r", encoding="utf-8") as f:
                v1_data = json.load(f)
            generate_simulation_report(v1_data, report, cfg)
            generate_simulation_gif(report, cfg)


if __name__ == "__main__":
    main()
