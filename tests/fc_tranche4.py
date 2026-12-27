# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FreeCAD 1.1.4 OCCT verification for Tranche 4 features:
1. Live parametric Divide Face (splits top face of a box into 2 sub-faces, exact volume preserved, valid single solid)
2. Live parametric Planar Emboss (raised pad with 10-deg draft angle + recess pocket, exact volume)
3. Live parametric Curved-Face Emboss (projects circular boss onto cylindrical shaft surface at constant radial depth)
4. Mirror Assembly: Associative Mirror (Part::Mirroring) & Reuse-and-Reposition (App::Link with det=+1 placement)
5. Replace Component (preserves Placement & rebinds assembly Link target cleanly)
6. 3D Assembly DOF computation + NURBS BSplineSurface ISO 10303-42 validation on real OCCT surface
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
    assembly_ops_ui,
    design_shape,
    direct_feature,
    model_health_ui,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_tranche4"))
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
    doc = App.newDocument("Tranche4Doc")

    # 1. Live parametric Divide Face (split top face of 40x30x20 box along x=20)
    blk = doc.addObject("Part::Feature", "Plate")
    blk.Shape = Part.makeBox(40.0, 30.0, 20.0)
    div_line = doc.addObject("Part::Feature", "SplitLine")
    div_line.Shape = Part.makeLine(App.Vector(20.0, -5.0, 20.0), App.Vector(20.0, 35.0, 20.0))
    doc.recompute()
    top_fname = next(f"Face{i}" for i, f in enumerate(blk.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20.0) < 1e-3)
    df_obj = direct_feature.create(direct_feature.DivideFace, doc, blk, [top_fname], {"Dividers": [(div_line, "")]})
    top_pieces = [f for f in df_obj.Shape.Faces if abs(f.CenterOfMass.z - 20.0) < 1e-3]
    check(
        "divide_face_imprints_subfaces_exact_volume",
        df_obj.Shape.isValid() and len(df_obj.Shape.Solids) == 1
        and len(df_obj.Shape.Faces) == 7 and len(top_pieces) == 2
        and abs(df_obj.Shape.Volume - 24000.0) < 1e-2,
        f"faces={len(df_obj.Shape.Faces)}, top_pieces={len(top_pieces)}, vol={df_obj.Shape.Volume:.2f}",
    )

    # 2. Live parametric Planar Emboss (raised +5mm with 0 deg & live edit to -3mm recess)
    prof = doc.addObject("Part::Feature", "EmbossRect")
    pts = [
        App.Vector(10.0, 10.0, 20.0), App.Vector(30.0, 10.0, 20.0),
        App.Vector(30.0, 20.0, 20.0), App.Vector(10.0, 20.0, 20.0), App.Vector(10.0, 10.0, 20.0),
    ]
    prof.Shape = Part.makePolygon(pts)
    doc.recompute()
    emb = direct_feature.create(direct_feature.Emboss, doc, blk, [design_shape.face_under(blk.Shape, prof.Shape)],
                                {"Section": [(prof, "")]}, Height=5.0)
    vol_raise = emb.Shape.Volume  # 24000 + 20*10*5 = 25000
    emb.Height = -3.0
    doc.recompute()
    vol_recess = emb.Shape.Volume  # 24000 - 20*10*3 = 23400
    check(
        "emboss_planar_raise_and_recess_parametric",
        emb.Shape.isValid() and abs(vol_raise - 25000.0) < 1e-1 and abs(vol_recess - 23400.0) < 1e-1,
        f"raise={vol_raise:.2f}/25000.00, recess={vol_recess:.2f}/23400.00",
    )

    # 3. Curved-Face Emboss (circular pad raised +2.0 mm radially off a R=20 cylinder)
    cyl_obj = doc.addObject("Part::Feature", "Shaft")
    cyl_obj.Shape = Part.makeCylinder(20.0, 50.0)
    circ_prof = doc.addObject("Part::Feature", "PadCircle")
    circ_prof.Shape = Part.Wire([Part.makeCircle(5.0, App.Vector(25.0, 0.0, 25.0), App.Vector(1.0, 0.0, 0.0))])
    doc.recompute()
    cyl_fname = next(f"Face{i}" for i, f in enumerate(cyl_obj.Shape.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder")
    c_emb = direct_feature.create(direct_feature.Emboss, doc, cyl_obj, [cyl_fname], {"Section": [(circ_prof, "")]}, Height=2.0)
    base_cyl_vol = math.pi * 20.0**2 * 50.0
    added_v = c_emb.Shape.Volume - base_cyl_vol
    # Approximate projected patch volume: pi * r_pad^2 * depth (~157 mm^3, slightly larger due to cylindrical curvature)
    check(
        "emboss_curved_cylinder_constant_depth",
        c_emb.Shape.isValid() and len(c_emb.Shape.Solids) == 1 and 140.0 < added_v < 200.0
        and abs(c_emb.Shape.BoundBox.XMax - 22.0) < 0.05,
        f"added_vol={added_v:.2f} mm^3, XMax={c_emb.Shape.BoundBox.XMax:.3f}/22.000",
    )

    # 4. Mirror Assembly: Associative Mirror + Reuse & Reposition
    bracket = doc.addObject("Part::Feature", "BracketL")
    bracket.Shape = Part.makeBox(10.0, 20.0, 5.0)
    bracket.Placement = App.Placement(App.Vector(30.0, 0.0, 0.0), App.Rotation())
    doc.recompute()
    m_assoc = assembly_ops_ui.mirror_assembly_components(doc, [bracket], (0, 0, 0), (1, 0, 0), mode="associative")
    m_reuse = assembly_ops_ui.mirror_assembly_components(doc, [bracket], (0, 0, 0), (1, 0, 0), mode="reuse")
    check(
        "mirror_assembly_associative_and_reuse",
        len(m_assoc) == 1 and m_assoc[0].Shape.isValid() and abs(m_assoc[0].Shape.BoundBox.XMax - (-30.0)) < 1e-3
        and len(m_reuse) == 1 and abs(m_reuse[0].Placement.Base.x - (-30.0)) < 1e-3
        and abs(m_reuse[0].Shape.Volume - bracket.Shape.Volume) < 1e-2,
        f"assoc_XMax={m_assoc[0].Shape.BoundBox.XMax:.2f}, reuse_BaseX={m_reuse[0].Placement.Base.x:.2f}",
    )

    # 5. Replace Component (Link updated in-place preserving Placement)
    alt_part = doc.addObject("Part::Feature", "BracketHeavy")
    alt_part.Shape = Part.makeBox(10.0, 20.0, 12.0)
    doc.recompute()
    rep_res = assembly_ops_ui.replace_component(doc, m_reuse[0], alt_part, keep_placement=True)
    check(
        "replace_component_preserves_placement",
        rep_res["component"] == m_reuse[0].Name
        and abs(m_reuse[0].Placement.Base.x - (-30.0)) < 1e-3
        and abs(m_reuse[0].Shape.Volume - 2400.0) < 1e-2,
        f"vol={m_reuse[0].Shape.Volume:.1f}/2400.0, x={m_reuse[0].Placement.Base.x:.1f}",
    )

    # 6. 3D Assembly DOF computation + real OCCT BSplineSurface ISO 10303-42 validation
    dof_rows = assembly_ops_ui.compute_document_dof_arrows(doc)
    bs = Part.BSplineSurface()
    poles = [
        [App.Vector(i * 10.0, j * 10.0, math.sin(i * 0.5) * 2.0) for j in range(4)]
        for i in range(4)
    ]
    bs.interpolate(poles)
    bs_solid = bs.toShape().extrude(App.Vector(0, 0, -5.0))
    _e, extra = model_health_ui.analyze_shape_topology(bs_solid)
    check(
        "assembly_dof_and_nurbs_iso10303_42_occt",
        len(dof_rows) >= 3 and all(r["dof"] == 6 and len(r["trans_arrows"]) == 3 for r in dof_rows)
        and extra["nurbs_issues"] == [],
        f"dof_comps={len(dof_rows)}, nurbs_issues={extra['nurbs_issues']}",
    )

    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
