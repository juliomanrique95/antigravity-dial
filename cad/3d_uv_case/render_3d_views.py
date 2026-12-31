"""
Renderizador 3D offscreen (VTK) — Lámina EDICIÓN 16K UV (4 paneles × 1200×940).
  1. Vista 3/4 Frontal Hero (cushion fillets, bisel 144 dientes, rehaut 12 índices, rejillas 5-7-5 / 3-5-3)
  2. Macro Close-Up 16K (flanco derecho: PWR 5 estrías, 3 ranuras altavoz enmarcadas, BOOT hoyuelo, USB-C 6:00)
  3. Vista Trasera Explosiva + Grabado relojero de la tapa ("ESP32-S3 1.46 / UV 16K • 250mAh")
  4. Corte Seccional YZ (X = 0): escalonamiento real USB-C vs riel Apple Watch + bolsillo LiPo
"""

from __future__ import annotations

import os
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import vtk

OUT_DIR = r"c:\Users\mecan\OneDrive\Documents\S3 circular touch\cad\3d_uv_case"


def make_watchface_texture(path: str, size: int = 768):
    img = Image.new("RGB", (size, size), (8, 28, 62))
    dr = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2
    r = size // 2 - 6
    for i in range(r, 0, -5):
        t = i / r
        col = (int(6 + 18 * (1 - t)), int(22 + 65 * (1 - t)), int(52 + 125 * (1 - t)))
        dr.ellipse((cx - i, cy - i, cx + i, cy + i), fill=col)
    dr.ellipse((cx - r + 20, cy - r + 20, cx + r - 20, cy + r - 20), outline=(40, 130, 220), width=6)
    dr.arc((cx - r + 36, cy - r + 36, cx + r - 36, cy + r - 36), start=225, end=315, fill=(56, 232, 212), width=18)
    dr.rounded_rectangle((cx - 188, cy - 262, cx + 188, cy - 202), radius=30, fill=(24, 118, 178), outline=(120, 220, 255), width=3)
    dr.rounded_rectangle((cx - 225, cy - 188, cx + 225, cy - 132), radius=28, fill=(22, 82, 165), outline=(100, 180, 255), width=3)
    dr.ellipse((cx - 122, cy - 108, cx + 122, cy + 136), fill=(56, 189, 248), outline=(224, 242, 254), width=7)
    dr.ellipse((cx - 96, cy - 82, cx + 96, cy + 110), fill=(14, 145, 225), outline=(190, 240, 255), width=4)
    dr.rounded_rectangle((cx - 146, cy + 162, cx + 146, cy + 252), radius=42, fill=(239, 68, 68), outline=(254, 202, 202), width=6)
    dr.rounded_rectangle((cx - 315, cy - 102, cx - 180, cy + 129), radius=50, fill=(14, 72, 138), outline=(125, 211, 252), width=4)
    dr.rounded_rectangle((cx - 278, cy - 8, cx - 216, cy + 30), radius=18, fill=(240, 250, 255))
    dr.ellipse((cx + 156, cy - 102, cx + 302, cy + 44), fill=(45, 212, 191), outline=(204, 251, 241), width=6)

    try:
        f_lg = ImageFont.truetype("arialbd.ttf", 39)
        f_md = ImageFont.truetype("arialbd.ttf", 33)
        f_sm = ImageFont.truetype("arialbd.ttf", 27)
    except Exception:
        f_lg = f_md = f_sm = ImageFont.load_default()

    dr.text((cx, cy - 232), "SYNC - 16k", fill=(220, 250, 255), anchor="mm", font=f_sm)
    dr.text((cx, cy - 160), "ESP32-S3 USB...", fill=(220, 240, 255), anchor="mm", font=f_sm)
    dr.text((cx, cy + 18), "GRABAR", fill=(255, 255, 255), anchor="mm", font=f_lg)
    dr.text((cx, cy + 207), "PARAR", fill=(255, 255, 255), anchor="mm", font=f_md)
    dr.text((cx + 229, cy - 29), "OK", fill=(10, 48, 52), anchor="mm", font=f_md)
    img.save(path)


def make_stl_actor(path: str, color, ambient=0.22, diffuse=0.72, specular=0.40, spec_power=32.0, clip_plane=None):
    rd = vtk.vtkSTLReader()
    rd.SetFileName(path)
    rd.Update()
    poly = rd.GetOutput()
    if clip_plane is not None:
        clipper = vtk.vtkClipPolyData()
        clipper.SetInputData(poly)
        clipper.SetClipFunction(clip_plane)
        clipper.InsideOutOff()
        clipper.Update()
        poly = clipper.GetOutput()
    normals = vtk.vtkPolyDataNormals()
    normals.SetInputData(poly)
    normals.SetFeatureAngle(30.0)
    normals.Update()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(normals.GetOutputPort())
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    p = actor.GetProperty()
    p.SetColor(*color)
    p.SetAmbient(ambient)
    p.SetDiffuse(diffuse)
    p.SetSpecular(specular)
    p.SetSpecularPower(spec_power)
    if clip_plane is not None:
        bf = vtk.vtkProperty()
        bf.SetColor(color[0] * 0.52, color[1] * 0.55, color[2] * 0.62)
        bf.SetAmbient(0.35)
        bf.SetDiffuse(0.65)
        actor.SetBackfaceProperty(bf)
    return actor


def make_box_actor(center, size, color, specular=0.2, spec_power=16.0, clip_plane=None):
    src = vtk.vtkCubeSource()
    src.SetCenter(*center)
    src.SetXLength(size[0])
    src.SetYLength(size[1])
    src.SetZLength(size[2])
    src.Update()
    data = src.GetOutput()
    if clip_plane is not None:
        tri = vtk.vtkTriangleFilter()
        tri.SetInputData(data)
        tri.Update()
        clipper = vtk.vtkClipPolyData()
        clipper.SetInputConnection(tri.GetOutputPort())
        clipper.SetClipFunction(clip_plane)
        clipper.InsideOutOff()
        clipper.Update()
        data = clipper.GetOutput()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(data)
    act = vtk.vtkActor()
    act.SetMapper(mapper)
    act.GetProperty().SetColor(*color)
    act.GetProperty().SetSpecular(specular)
    act.GetProperty().SetSpecularPower(spec_power)
    return act


def make_cyl_actor(center, radius, height, color, res=64, clip_plane=None):
    src = vtk.vtkCylinderSource()
    src.SetRadius(radius)
    src.SetHeight(height)
    src.SetResolution(res)
    src.Update()
    tf = vtk.vtkTransform()
    tf.Translate(*center)
    tf.RotateX(90)
    tpf = vtk.vtkTransformPolyDataFilter()
    tpf.SetTransform(tf)
    tpf.SetInputConnection(src.GetOutputPort())
    tpf.Update()
    data = tpf.GetOutput()
    if clip_plane is not None:
        clipper = vtk.vtkClipPolyData()
        clipper.SetInputData(data)
        clipper.SetClipFunction(clip_plane)
        clipper.InsideOutOff()
        clipper.Update()
        data = clipper.GetOutput()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputData(data)
    act = vtk.vtkActor()
    act.SetMapper(mapper)
    act.GetProperty().SetColor(*color)
    act.GetProperty().SetSpecular(0.32)
    act.GetProperty().SetSpecularPower(24)
    return act


def make_screen_actor(tex_path: str, z: float = 0.05, radius: float = 19.02):
    src = vtk.vtkDiskSource()
    src.SetInnerRadius(0.0)
    src.SetOuterRadius(radius)
    src.SetRadialResolution(4)
    src.SetCircumferentialResolution(128)
    src.Update()
    poly = src.GetOutput()
    pts = poly.GetPoints()
    tcoords = vtk.vtkFloatArray()
    tcoords.SetNumberOfComponents(2)
    tcoords.SetName("TCoords")
    for i in range(pts.GetNumberOfPoints()):
        x, y, _ = pts.GetPoint(i)
        tcoords.InsertNextTuple2(0.5 + x / (2.0 * radius), 0.5 + y / (2.0 * radius))
    poly.GetPointData().SetTCoords(tcoords)

    tf = vtk.vtkTransform()
    tf.Translate(0.0, 0.0, z)
    tpf = vtk.vtkTransformPolyDataFilter()
    tpf.SetTransform(tf)
    tpf.SetInputData(poly)
    tpf.Update()

    pr = vtk.vtkPNGReader()
    pr.SetFileName(tex_path)
    tex = vtk.vtkTexture()
    tex.SetInputConnection(pr.GetOutputPort())
    tex.InterpolateOn()

    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(tpf.GetOutputPort())
    act = vtk.vtkActor()
    act.SetMapper(mapper)
    act.SetTexture(tex)
    act.GetProperty().SetAmbient(0.86)
    act.GetProperty().SetDiffuse(0.24)
    return act


def add_ocean_band_props(ren, clip_plane=None):
    orange = (0.97, 0.42, 0.12)
    orange_dark = (0.82, 0.30, 0.07)
    z_slot = -15.55
    for sy in (1.0, -1.0):
        # Lengüeta redondeada en cuña real (3.21 mm -> 2.75 mm, centrada en Z=-15.55)
        ren.AddActor(make_box_actor((0.0, sy * 27.15, z_slot), (33.5, 3.0, 2.70), (0.66, 0.69, 0.74), specular=0.65, clip_plane=clip_plane))
        ren.AddActor(make_box_actor((0.0, sy * 29.8, z_slot), (26.0, 2.8, 2.4), orange, specular=0.12, clip_plane=clip_plane))
        for k in range(4):
            yk = sy * (32.6 + k * 3.1)
            ren.AddActor(make_box_actor((0.0, yk, z_slot), (25.6, 2.3, 2.9), orange, specular=0.12, clip_plane=clip_plane))
            ren.AddActor(make_box_actor((0.0, yk + sy * 1.45, z_slot), (24.6, 0.9, 2.1), orange_dark, specular=0.08, clip_plane=clip_plane))


def add_usbc_plug_prop(ren, clip_plane=None):
    ren.AddActor(make_box_actor((0.0, -24.6, -8.61), (8.4, 3.6, 2.6), (0.78, 0.80, 0.84), specular=0.75, spec_power=45, clip_plane=clip_plane))
    ren.AddActor(make_box_actor((0.0, -32.3, -8.61), (11.6, 12.2, 5.8), (0.12, 0.13, 0.15), specular=0.45, spec_power=32, clip_plane=clip_plane))
    ren.AddActor(make_box_actor((0.0, -39.8, -8.61), (6.4, 3.0, 4.6), (0.10, 0.11, 0.13), specular=0.2, clip_plane=clip_plane))
    src = vtk.vtkCylinderSource()
    src.SetRadius(2.0)
    src.SetHeight(16.0)
    src.SetResolution(36)
    tf = vtk.vtkTransform()
    tf.Translate(0.0, -48.5, -8.61)
    tpf = vtk.vtkTransformPolyDataFilter()
    tpf.SetTransform(tf)
    tpf.SetInputConnection(src.GetOutputPort())
    tpf.Update()
    data = tpf.GetOutput()
    if clip_plane is not None:
        clipper = vtk.vtkClipPolyData()
        clipper.SetInputData(data)
        clipper.SetClipFunction(clip_plane)
        clipper.InsideOutOff()
        clipper.Update()
        data = clipper.GetOutput()
    m = vtk.vtkPolyDataMapper()
    m.SetInputData(data)
    a = vtk.vtkActor()
    a.SetMapper(m)
    a.GetProperty().SetColor(0.14, 0.14, 0.16)
    ren.AddActor(a)


def make_renderer(bg1=(0.91, 0.94, 0.97), bg2=(0.76, 0.81, 0.88)):
    ren = vtk.vtkRenderer()
    ren.SetBackground(*bg2)
    ren.SetBackground2(*bg1)
    ren.GradientBackgroundOn()
    for pos, col, intensity in [
        ((75, -80, 115), (1.0, 0.99, 0.97), 1.00),
        ((-90, 50, 80),  (0.86, 0.92, 1.0), 0.58),
        ((60, 85, -85),  (0.95, 0.96, 1.0), 0.55),
        ((-50, -65, -90),(0.88, 0.92, 0.98), 0.40),
    ]:
        lt = vtk.vtkLight()
        lt.SetLightTypeToSceneLight()
        lt.SetPosition(*pos)
        lt.SetFocalPoint(0, 0, -8)
        lt.SetColor(*col)
        lt.SetIntensity(intensity)
        ren.AddLight(lt)
    return ren


def render_panel(ren, cam_pos, focal, view_up, parallel_scale=None, w=1200, h=940, angle=30.0) -> Image.Image:
    cam = ren.GetActiveCamera()
    cam.SetPosition(*cam_pos)
    cam.SetFocalPoint(*focal)
    cam.SetViewUp(*view_up)
    if parallel_scale is not None:
        cam.ParallelProjectionOn()
        cam.SetParallelScale(parallel_scale)
    else:
        cam.SetViewAngle(angle)
    ren.ResetCameraClippingRange()

    rw = vtk.vtkRenderWindow()
    rw.SetOffScreenRendering(1)
    rw.SetSize(w, h)
    rw.SetMultiSamples(4)
    rw.AddRenderer(ren)
    rw.Render()

    w2i = vtk.vtkWindowToImageFilter()
    w2i.SetInput(rw)
    w2i.ReadFrontBufferOff()
    w2i.Update()
    vtk_img = w2i.GetOutput()
    dims = vtk_img.GetDimensions()
    arr = np.frombuffer(vtk_img.GetPointData().GetScalars(), dtype=np.uint8)
    arr = arr.reshape((dims[1], dims[0], -1))[:, :, :3]
    arr = np.flipud(arr)
    return Image.fromarray(arr)


def main():
    tex_path = os.path.join(OUT_DIR, "_watchface_tex.png")
    make_watchface_texture(tex_path)

    body_stl = os.path.join(OUT_DIR, "case_body_uv.stl")
    slim_stl = os.path.join(OUT_DIR, "back_cover_slim_250mAh_uv.stl")
    btn_stl = os.path.join(OUT_DIR, "buttons_pwr_boot_uv.stl")

    titanium = (0.30, 0.33, 0.37)
    titanium_btn = (0.19, 0.21, 0.25)
    cover_col = (0.28, 0.31, 0.36)

    # --- PANEL 1: Vista 3/4 Frontal Hero ---
    r1 = make_renderer()
    r1.AddActor(make_stl_actor(body_stl, titanium, ambient=0.22, diffuse=0.72, specular=0.45, spec_power=36))
    r1.AddActor(make_stl_actor(slim_stl, cover_col, specular=0.3))
    r1.AddActor(make_stl_actor(btn_stl, titanium_btn, specular=0.52, spec_power=42))
    r1.AddActor(make_screen_actor(tex_path, z=0.05, radius=19.02))
    add_ocean_band_props(r1)
    add_usbc_plug_prop(r1)
    img1 = render_panel(r1, (22, -74, 96), (0, -3, -5), (0, 0.70, 0.71))

    # --- PANEL 2: Macro 16K (perfil curvo Apple, botón liberación trasero + flanco derecho + USB-C 6:00) ---
    r2 = make_renderer()
    r2.AddActor(make_stl_actor(body_stl, titanium, ambient=0.23, diffuse=0.74, specular=0.48, spec_power=38))
    r2.AddActor(make_stl_actor(slim_stl, cover_col, specular=0.3))
    r2.AddActor(make_stl_actor(btn_stl, (0.22, 0.25, 0.30), specular=0.58, spec_power=48))
    r2.AddActor(make_screen_actor(tex_path, z=0.05, radius=19.02))
    add_usbc_plug_prop(r2)
    img2 = render_panel(r2, (62, -52, -16), (6, -24, -15), (0, 0, 1), angle=28.0)

    # --- PANEL 3: Vista Trasera (botón liberación cápsula Apple en 12H/6H + grabado relojero tapa) ---
    r3 = make_renderer()
    # Luz rasante fuerte para resaltar los botones cápsula (U-slot) y el grabado relojero
    lt_rake = vtk.vtkLight()
    lt_rake.SetLightTypeToSceneLight()
    lt_rake.SetPosition(85, 60, -32)
    lt_rake.SetFocalPoint(0, 0, -17)
    lt_rake.SetColor(1.0, 0.98, 0.95)
    lt_rake.SetIntensity(1.35)
    r3.AddLight(lt_rake)
    r3.AddActor(make_stl_actor(body_stl, (0.33, 0.36, 0.41), ambient=0.18, diffuse=0.78, specular=0.45, spec_power=30))
    r3.AddActor(make_stl_actor(btn_stl, (0.20, 0.22, 0.26), specular=0.42))
    cov_back = make_stl_actor(slim_stl, (0.50, 0.54, 0.60), ambient=0.18, diffuse=0.80, specular=0.48, spec_power=34)
    r3.AddActor(cov_back)
    img3 = render_panel(r3, (-28, -32, -110), (0, 0, -16), (0, 1, 0), angle=31.0)

    # --- PANEL 4: Corte Seccional YZ en X = 0 (sin correa mock para ver el perfil lágrima REAL!) ---
    clip = vtk.vtkPlane()
    clip.SetOrigin(0.0, 0.0, 0.0)
    clip.SetNormal(1.0, 0.0, 0.0)
    r4 = make_renderer()
    r4.AddActor(make_stl_actor(body_stl, (0.34, 0.38, 0.44), ambient=0.28, diffuse=0.70, specular=0.3, clip_plane=clip))
    r4.AddActor(make_stl_actor(slim_stl, (0.50, 0.56, 0.64), ambient=0.28, diffuse=0.70, specular=0.25, clip_plane=clip))
    r4.AddActor(make_cyl_actor((0, 0, -0.8), 22.38, 1.6, (0.12, 0.16, 0.22), clip_plane=clip))
    r4.AddActor(make_cyl_actor((0, 0, -3.9), 19.2, 4.6, (0.32, 0.38, 0.46), clip_plane=clip))
    r4.AddActor(make_box_actor((0, -1.0, -6.8), (38.0, 41.3, 1.2), (0.05, 0.38, 0.55), clip_plane=clip))
    r4.AddActor(make_box_actor((0, -19.2, -8.61), (8.94, 7.6, 4.06), (0.78, 0.80, 0.84), clip_plane=clip))
    r4.AddActor(make_box_actor((0.6, 1.0, -13.2), (20.0, 30.0, 4.0), (0.18, 0.72, 0.38), clip_plane=clip))
    add_usbc_plug_prop(r4, clip_plane=clip)
    img4 = render_panel(r4, (-115, -4, -10), (0, -4, -10), (0, 0, 1), parallel_scale=33.5)

    pw, ph = img1.size
    pad, hdr_h, ftr_h, sub_h = 26, 98, 56, 46
    W = 2 * pw + 3 * pad
    H = hdr_h + 2 * (ph + sub_h) + 3 * pad + ftr_h
    sheet = Image.new("RGB", (W, H), (233, 239, 245))
    dr = ImageDraw.Draw(sheet)

    try:
        f_title = ImageFont.truetype("arialbd.ttf", 36)
        f_sub = ImageFont.truetype("arial.ttf", 22)
        f_pan = ImageFont.truetype("arialbd.ttf", 22)
        f_ftr = ImageFont.truetype("arial.ttf", 20)
    except Exception:
        f_title = f_sub = f_pan = f_ftr = ImageFont.load_default()

    dr.text((W // 2, 36), "EDICIÓN 16K UV — MECANISMO OFICIAL APPLE WATCH (R32, PÁG. 210–214)",
            fill=(15, 23, 42), anchor="mm", font=f_title)
    dr.text((W // 2, 74), "Perfil en lágrima/cuña 3.21→2.75 mm (+0.07/lado)  •  Curva oficial 49 mm (35.66 mm)  •  Botón de liberación cápsula 12H/6H  •  USB-C 6:00 libre",
            fill=(51, 65, 85), anchor="mm", font=f_sub)

    panels = [
        (img1, pad, hdr_h + pad, "1. VISTA 3/4 FRONTAL — CUSHION + 144 DIENTES + CURVA OFICIAL APPLE"),
        (img2, 2 * pad + pw, hdr_h + pad, "2. MACRO 6:00 — CANAL REAL LÁGRIMA/CUÑA + CURVA + HOLGURA USB-C"),
        (img3, pad, hdr_h + 2 * pad + ph + sub_h, "3. VISTA TRASERA — BOTONES DE LIBERACIÓN CÁPSULA (12H/6H) + GRABADO"),
        (img4, 2 * pad + pw, hdr_h + 2 * pad + ph + sub_h, "4. CORTE SECCIONAL YZ (X = 0) — PERFIL REAL SECTION B-B + BOLSILLO PESTILLO"),
    ]
    for im, x0, y0, title in panels:
        dr.rounded_rectangle((x0 - 2, y0 - 2, x0 + pw + 2, y0 + sub_h + ph + 2), radius=8, fill=(255, 255, 255), outline=(100, 116, 139), width=2)
        dr.rectangle((x0, y0, x0 + pw, y0 + sub_h), fill=(15, 23, 42))
        dr.text((x0 + 18, y0 + sub_h // 2), title, fill=(241, 245, 249), anchor="lm", font=f_pan)
        sheet.paste(im, (x0, y0 + sub_h))

    dr.text((W // 2, H - 28),
            "STL/STEP ultra finos (tol=0.006 mm, ang=0.03) en cad/3d_uv_case/  •  Resina Tough/ABS-Like 16K  •  Firmware ESP-IDF sin modificar",
            fill=(51, 65, 85), anchor="mm", font=f_ftr)

    out_png = os.path.join(OUT_DIR, "render_3d_uv_case.png")
    sheet.save(out_png)
    print(f"OK RENDER 16K: {out_png} ({os.path.getsize(out_png):,} bytes)")


if __name__ == "__main__":
    main()
