# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FreeCAD 1.1.4 OCCT verification for Tranche 6 features:
1. Principal Inertia Tensor (on rotated box matching analytical 1/12 m (b^2+c^2)), FEA advisor (1D/2D/3D),
   and Boothroyd-Dewhurst DFA 180-deg symmetry + Poka-Yoke near-symmetry hazard detection
2. Live parametric Derived 3D Curves: Isoparametric U/V on cylinder, multi-plane parallel Section curves,
   and directional Curve Projection onto curved cylinder face
3. Live parametric ISO 10303-42 Clothoid (Euler Spiral) with exact arc length & curvature-bounded 2D offset
   (plus verifying cusp-risk offset >= rho_min is rejected)
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import traceback
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))


class _Dummy:
    def __init__(self, *args, **kwargs):
        pass

    def __call__(self, *args, **kwargs):
        return _Dummy()

    def __getattr__(self, _name):
        return _Dummy()


class _FakeQtMod(types.ModuleType):
    def __getattr__(self, _name):
        return _Dummy


if "nxstyle.qt" not in sys.modules:
    qt_stub = _FakeQtMod("nxstyle.qt")
    qt_stub.QtCore = _FakeQtMod("QtCore")
    qt_stub.QtGui = _FakeQtMod("QtGui")
    qt_stub.QtWidgets = _FakeQtMod("QtWidgets")
    qt_stub.QAction = _Dummy
    qt_stub.Qt = _Dummy
    sys.modules["nxstyle.qt"] = qt_stub
if "FreeCADGui" not in sys.modules:
    sys.modules["FreeCADGui"] = _FakeQtMod("FreeCADGui")

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import (  # noqa: E402
    clothoid_ui,
    derived_curves_ui,
    inertia_dfa_ui,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_tranche6"))
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = OUT / "results.txt"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = ""):
    line = f"{'PASS' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail else "")
    print(line, flush=True)
    with RESULTS.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    if not ok:
        failures.append(f"{name}: {detail}")


def main():
    RESULTS.write_text("", encoding="utf-8")
    doc = App.newDocument("Tranche6Doc")

    # 1. Principal Inertia Tensor + FEA Advisor + DFA Symmetry & Poka-Yoke
    # Rotated 40 x 20 x 10 mm steel box (density=7850 kg/m^3 -> mass = 8000 * 7850e-9 = 0.0628 kg)
    box = Part.makeBox(40.0, 20.0, 10.0)
    box.rotate(App.Vector(0, 0, 0), App.Vector(1, 1, 1), 37.0)
    res_sym = inertia_dfa_ui.analyze_inertia_fea_dfa(box, density_kg_m3=7850.0, run_dfa_symmetry=True)
    m_kg = 40.0 * 20.0 * 10.0 * 7850.0 * 1e-9
    exp_I = sorted([
        m_kg * (20.0**2 + 10.0**2) / 12.0,
        m_kg * (40.0**2 + 10.0**2) / 12.0,
        m_kg * (40.0**2 + 20.0**2) / 12.0,
    ])
    got_I = res_sym["inertia"]["principal_moments_kg_mm2"]
    max_rel_err = max(abs(g - e) / e for g, e in zip(got_I, exp_I))
    check(
        "inertia_principal_moments_rotated_box_and_symmetric_dfa",
        max_rel_err < 1e-4
        and res_sym["dfa_symmetry"]["symmetric_axes_count"] == 3
        and len(res_sym["dfa_symmetry"]["poka_yoke_hazards"]) == 0
        and res_sym["fea_advisor"]["recommended_element"].startswith("3D Solid"),
        f"max_rel_err={max_rel_err:.2e}, sym={res_sym['dfa_symmetry']['symmetric_axes_count']}/3, fea={res_sym['fea_advisor']['recommended_element']}",
    )

    # Poka-Yoke hazard test: 40x20x10 box with a small off-center hole (R=2.5 mm, vol ~196 mm^3 = 2.45% asymmetry)
    box_hole = Part.makeBox(40.0, 20.0, 10.0).cut(Part.makeCylinder(2.5, 12.0, App.Vector(8.0, 6.0, -1.0)))
    res_py = inertia_dfa_ui.analyze_inertia_fea_dfa(box_hole, density_kg_m3=7850.0, run_dfa_symmetry=True)
    check(
        "dfa_poka_yoke_near_symmetry_hazard_detected",
        len(res_py["dfa_symmetry"]["poka_yoke_hazards"]) >= 2
        and res_py["dfa_symmetry"]["symmetric_axes_count"] <= 1,
        f"sym={res_py['dfa_symmetry']['symmetric_axes_count']}/3, hazards={len(res_py['dfa_symmetry']['poka_yoke_hazards'])}",
    )

    # FEA element dimensionality advisor on thin plate (2D Shell) and slender rod (1D Beam)
    plate_res = inertia_dfa_ui.analyze_inertia_fea_dfa(Part.makeBox(120.0, 80.0, 2.0), run_dfa_symmetry=False)
    rod_res = inertia_dfa_ui.analyze_inertia_fea_dfa(Part.makeBox(200.0, 10.0, 10.0), run_dfa_symmetry=False)
    check(
        "fea_advisor_distinguishes_1d_beam_and_2d_shell",
        plate_res["fea_advisor"]["recommended_element"].startswith("2D Shell")
        and rod_res["fea_advisor"]["recommended_element"].startswith("1D Beam"),
        f"plate={plate_res['fea_advisor']['recommended_element']}, rod={rod_res['fea_advisor']['recommended_element']}",
    )

    # 2. Live parametric Derived 3D Curves (Iso-U, Iso-V, Parallel Sections, Curved Face Projection)
    cyl_obj = doc.addObject("Part::Feature", "CylTarget")
    cyl_obj.Shape = Part.makeCylinder(15.0, 40.0)
    doc.recompute()
    cyl_face = next(
        f"Face{i}" for i, f in enumerate(cyl_obj.Shape.Faces, 1)
        if f.Surface.__class__.__name__ == "Cylinder"
    )
    iso_u = derived_curves_ui.create_parametric_derived_curves(doc, "iso_u", cyl_obj, face_name=cyl_face, count=6)
    iso_v = derived_curves_ui.create_parametric_derived_curves(doc, "iso_v", cyl_obj, face_name=cyl_face, count=4)
    sec_z = derived_curves_ui.create_parametric_derived_curves(doc, "section", cyl_obj, count=5, direction=(0.0, 0.0, 1.0))
    sec_x = derived_curves_ui.create_parametric_derived_curves(doc, "section", cyl_obj, count=3, direction=(1.0, 0.0, 0.0))
    # Project a 20 mm line at x=25 onto the curved cylindrical face along -X
    line_obj = doc.addObject("Part::Feature", "SourceLine")
    line_obj.Shape = Part.makeLine(App.Vector(25.0, -8.0, 10.0), App.Vector(25.0, 8.0, 30.0))
    doc.recompute()
    proj = derived_curves_ui.create_parametric_derived_curves(
        doc, "project", cyl_obj, face_name=cyl_face, curve_source=line_obj, direction=(-1.0, 0.0, 0.0)
    )
    # Every point on projected edge must lie on radius R=15 cylinder
    proj_radii = [math.hypot(p.x, p.y) for p in proj.Shape.Edges[0].discretize(15)]
    max_rad_err = max(abs(r - 15.0) for r in proj_radii)
    # Live parametric edit on iso_u Count: 6 -> 8
    iso_u.Count = 8
    doc.recompute()
    check(
        "derived_3d_curves_iso_section_and_curved_projection",
        len(iso_u.Shape.Edges) == 8
        and len(iso_v.Shape.Edges) == 4
        and len(sec_z.Shape.Edges) == 5
        and len(sec_x.Shape.Edges) >= 3
        and len(proj.Shape.Edges) >= 1
        and max_rad_err < 1e-3,
        f"iso_u={len(iso_u.Shape.Edges)}, iso_v={len(iso_v.Shape.Edges)}, sec_z={len(sec_z.Shape.Edges)}, sec_x={len(sec_x.Shape.Edges)}, proj_rad_err={max_rad_err:.2e}",
    )

    # 3. Live parametric ISO 10303-42 Clothoid (Euler Spiral) & Curvature-Bounded Offset Guard
    cl = clothoid_ui.create_parametric_clothoid(doc, clothoid_constant=30.0, arc_length=40.0, offset_d=0.0, samples=41)
    len_40 = cl.Shape.Edges[0].Length
    # Live parametric edit: add valid 2D offset d=5.0 mm (< rho_min=22.5 mm) and lengthen to 50.0 mm
    cl.ArcLength = 50.0
    cl.OffsetDistance = 5.0
    doc.recompute()
    len_50 = cl.Shape.Edges[0].Length
    # Verify cusp-risk offset >= rho_min (A^2/s = 900/50 = 18.0 mm) is rejected
    rejected = False
    try:
        clothoid_ui.build_clothoid_shape(30.0, 50.0, samples=41, offset_d=18.5)
    except ValueError:
        rejected = True
    check(
        "clothoid_euler_spiral_parametric_length_and_offset_guard",
        abs(len_40 - 40.0) < 0.05
        and len(cl.Shape.Edges) == 2
        and abs(len_50 - 50.0) < 0.05
        and rejected,
        f"L40={len_40:.3f}, L50={len_50:.3f}, edges={len(cl.Shape.Edges)}, cusp_rejected={rejected}",
    )

    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
