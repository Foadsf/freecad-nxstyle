# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FreeCAD 1.1.4 OCCT verification for Tranche 5 features:
1. 3D Model Compare (exact Added/Removed/Common boolean volumes, IoU, CoM shift, overlay group)
2. CNC & Molding DFM Analyzer (Buy-to-Fly ratio, deep-hole L/D + non-standard drill, thin-wall detection, sharp internal edges)
3. Live parametric Variable-Radius Edge Blend (R=1 -> R=5 linear taper, then live edit R=2 -> R=6)
4. Live parametric Surface Law Extension (tapered 10->20 mm at 30 deg sheet + Thicken=2.0 mm solid)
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
    dfm_check_ui,
    model_compare_ui,
    direct_feature,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_tranche5"))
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
    doc = App.newDocument("Tranche5Doc")

    # 1. 3D Model Compare (Rev A = 40x30x20 box; Rev B adds a 10x10x5 boss (+500) and cuts a 10x10x10 notch (-1000))
    rev_a = Part.makeBox(40.0, 30.0, 20.0)
    rev_b = (
        Part.makeBox(40.0, 30.0, 20.0)
        .fuse(Part.makeBox(10.0, 10.0, 5.0, App.Vector(5.0, 5.0, 20.0)))
        .cut(Part.makeBox(10.0, 10.0, 10.0, App.Vector(30.0, 20.0, 10.0)))
        .removeSplitter()
    )
    rep, solids = model_compare_ui.compare_shapes(rev_a, rev_b, "RevA", "RevB")
    grp = model_compare_ui.show_compare_overlay(doc, solids)
    v = rep["volume"]
    check(
        "model_compare_exact_added_removed_and_overlay",
        (not v["identical"])
        and abs(v["added_volume_mm3"] - 500.0) < 1e-2
        and abs(v["removed_volume_mm3"] - 1000.0) < 1e-2
        and abs(v["common_volume_mm3"] - 23000.0) < 1e-2
        and len(grp.Group) == 3,
        f"added={v['added_volume_mm3']:.2f}/500, removed={v['removed_volume_mm3']:.2f}/1000, common={v['common_volume_mm3']:.2f}",
    )
    model_compare_ui.clear_compare_overlay(doc)

    # 2. CNC & Molding DFM Analyzer (thin wall 0.6 mm + deep non-standard hole D=3.73, depth=24 -> L/D=6.43 + sharp internal pocket)
    dfm_part = (
        Part.makeBox(50.0, 40.0, 24.0)
        .cut(Part.makeBox(30.0, 38.8, 22.0, App.Vector(0.6, 0.6, 2.0)))
        .cut(Part.makeCylinder(3.73 / 2.0, 28.0, App.Vector(40.0, 20.0, -2.0)))
        .removeSplitter()
    )
    dfm_res = dfm_check_ui.analyze_shape_dfm(dfm_part, min_wall_mm=1.0, max_hole_ld=5.0)
    check(
        "dfm_analyzer_thin_wall_deep_hole_and_sharp_edges",
        dfm_res["wall_thickness"]["measured_min_mm"] is not None
        and abs(dfm_res["wall_thickness"]["measured_min_mm"] - 0.6) < 0.05
        and len(dfm_res["wall_thickness"]["thin_faces"]) >= 2
        and len(dfm_res["holes"]) == 1
        and dfm_res["holes"][0]["ld_ratio"] > 6.0
        and (not dfm_res["holes"][0]["standard_drill"])
        and dfm_res["sharp_internal_edges"] >= 4
        and dfm_res["buy_to_fly"]["buy_to_fly_ratio"] > 1.5,
        f"min_wall={dfm_res['wall_thickness']['measured_min_mm']}, thin={len(dfm_res['wall_thickness']['thin_faces'])}, "
        f"hole_ld={dfm_res['holes'][0]['ld_ratio']}, sharp_int={dfm_res['sharp_internal_edges']}, btf={dfm_res['buy_to_fly']['buy_to_fly_ratio']}",
    )

    # 3. Live parametric Variable-Radius Edge Blend (R=1 -> R=5 on 30 mm edge, then R=2 -> R=6)
    vb_base = doc.addObject("Part::Feature", "VBBlock")
    vb_base.Shape = Part.makeBox(30.0, 30.0, 20.0)
    doc.recompute()
    top_edge = next(
        f"Edge{i}" for i, e in enumerate(vb_base.Shape.Edges, 1)
        if abs(e.CenterOfMass.z - 20.0) < 1e-3 and abs(e.CenterOfMass.y - 30.0) < 1e-3
    )
    vb = direct_feature.create(direct_feature.VariableBlend, doc, vb_base, [top_edge], StartRadius=1.0, EndRadius=5.0)
    v_1_5 = vb.Shape.Volume
    has_blend_1_5 = any(f.Surface.__class__.__name__ == "BSplineSurface" for f in vb.Shape.Faces)
    vb.StartRadius = 2.0
    vb.EndRadius = 6.0
    doc.recompute()
    v_2_6 = vb.Shape.Volume
    has_blend_2_6 = any(f.Surface.__class__.__name__ == "BSplineSurface" for f in vb.Shape.Faces)
    # Exact delta between linear R=1..5 and R=2..6 (same slope dR/dx=4/30): (1 - pi/4) * 30 * (R2^2 - R1^2) avg = 45.066 mm^3
    exp_dv = (1.0 - math.pi / 4.0) * 30.0 * (((2.0**2 + 2.0 * 6.0 + 6.0**2) - (1.0**2 + 1.0 * 5.0 + 5.0**2)) / 3.0)
    got_dv = v_1_5 - v_2_6
    check(
        "variable_radius_blend_live_parametric",
        vb.Shape.isValid() and has_blend_1_5 and has_blend_2_6
        and abs(got_dv - exp_dv) < 0.05 and v_2_6 < v_1_5 < 18000.0,
        f"V(1->5)={v_1_5:.2f}, V(2->6)={v_2_6:.2f}, dV={got_dv:.3f}/{exp_dv:.3f}",
    )

    # 4. Live parametric Surface Law Extension (10->20 mm linear law at 30 deg on 30 mm edge -> trapezoid area 450 mm^2; then Thicken=2.0 -> 900 mm^3)
    top_face = next(f"Face{i}" for i, f in enumerate(vb_base.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20.0) < 1e-3)
    le = direct_feature.create(
        direct_feature.LawExtension, doc, refs={"Curve": [(vb_base, top_edge)], "Face": [(vb_base, top_face)]},
        StartLength=10.0, EndLength=20.0, Angle=30.0)
    sheet_area = le.Shape.Area  # trapezoid of width 30, heights 10..20 = 450.0 mm^2
    le.Thickness = 2.0
    doc.recompute()
    thick_vol = le.Shape.Volume  # 450.0 * 2.0 = 900.0 mm^3
    check(
        "law_extension_linear_law_and_thicken_parametric",
        le.Shape.isValid() and len(le.Shape.Solids) == 1
        and abs(sheet_area - 450.0) < 0.5 and abs(thick_vol - 900.0) < 1.0,
        f"sheet_area={sheet_area:.2f}/450.00, thick_vol={thick_vol:.2f}/900.00",
    )

    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
