# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FreeCAD 1.1.4 OCCT verification for Tranche 3 superiority features:
1. ISO 10303-42 Euler-Poincare manifold check (box genus=0, holed genus=1, open shell fail)
2. G0/G1/G2 continuity, BORN fragility audit, per-feature rebuild profiler, FEA dress-up simplify
3. Live parametric Synchronous Make Coplanar (Offset=0 and Offset=-3)
4. Live parametric Synchronous Make Coaxial (cylindrical hole relocation onto target axis)
5. Analytical Face Finder batch Resize Equal Holes (4x M6 -> 4x M8, leaving M10 untouched)
6. 3D Edge Curvature Comb sampling on real OCCT filleted edge (R=4.0 mm)
7. Part Navigator Edit with Rollback + Restore Rollback Tip on real PartDesign::Body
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
import Sketcher  # noqa: E402

from nxstyle import (  # noqa: E402
    model_health_ui,
    navigator_core,
    surface_analysis_ui,
    direct_feature,
    face_finder_core,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_tranche3"))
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
    # 1. ISO 10303-42 Euler-Poincare manifold check on real OCCT solids & open shell
    box = Part.makeBox(40.0, 30.0, 20.0)
    e_box, _ = model_health_ui.analyze_shape_topology(box)

    holed = box.cut(Part.makeCylinder(5.0, 30.0, App.Vector(20.0, 15.0, -5.0))).removeSplitter()
    e_hole, _ = model_health_ui.analyze_shape_topology(holed)

    open_shell = Part.makeShell(box.Faces[:5])
    e_open, _ = model_health_ui.analyze_shape_topology(open_shell)

    check(
        "model_health_euler_manifold_and_genus",
        e_box.manifold_solid_ok and abs(e_box.genus - 0.0) < 1e-6
        and e_hole.manifold_solid_ok and abs(e_hole.genus - 1.0) < 1e-6
        and (not e_open.manifold_solid_ok) and e_open.open_edges == 4,
        f"box_genus={e_box.genus}, hole_genus={e_hole.genus}, open_edges={e_open.open_edges}",
    )

    # 2. Model Health: G1 fillet seams, BORN audit, rebuild profiler, FEA dress-up simplify
    doc_h = App.newDocument("HealthDoc")
    body = doc_h.addObject("PartDesign::Body", "Body")
    xy = next(f for f in body.Origin.OriginFeatures if f.Role == "XY_Plane")
    sk = body.newObject("Sketcher::SketchObject", "BaseSketch")
    sk.AttachmentSupport = [(xy, "")]
    sk.MapMode = "FlatFace"
    sk.addGeometry([
        Part.LineSegment(App.Vector(0, 0, 0), App.Vector(40, 0, 0)),
        Part.LineSegment(App.Vector(40, 0, 0), App.Vector(40, 30, 0)),
        Part.LineSegment(App.Vector(40, 30, 0), App.Vector(0, 30, 0)),
        Part.LineSegment(App.Vector(0, 30, 0), App.Vector(0, 0, 0)),
    ], False)
    sk.addConstraint([
        Sketcher.Constraint("Coincident", 0, 2, 1, 1),
        Sketcher.Constraint("Coincident", 1, 2, 2, 1),
        Sketcher.Constraint("Coincident", 2, 2, 3, 1),
        Sketcher.Constraint("Coincident", 3, 2, 0, 1),
        Sketcher.Constraint("Coincident", 0, 1, -1, 1),
        Sketcher.Constraint("Horizontal", 0),
        Sketcher.Constraint("Vertical", 1),
        Sketcher.Constraint("Horizontal", 2),
        Sketcher.Constraint("Vertical", 3),
        Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 40.0),
        Sketcher.Constraint("DistanceY", 1, 1, 1, 2, 30.0),
    ])
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = 20.0
    doc_h.recompute()

    # Add a B-rep face-attached sketch (intentionally fragile for BORN test) + small fillet (R=1.5)
    sk2 = body.newObject("Sketcher::SketchObject", "FragileSketch")
    top_face = next(f"Face{i}" for i, f in enumerate(pad.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20.0) < 1e-3)
    sk2.AttachmentSupport = [(pad, top_face)]
    sk2.MapMode = "FlatFace"
    sk2.addGeometry(Part.Circle(App.Vector(20, 15, 0), App.Vector(0, 0, 1), 4.0), False)
    sk2.addConstraint([
        Sketcher.Constraint("DistanceX", -1, 1, 0, 3, 20.0),
        Sketcher.Constraint("DistanceY", -1, 1, 0, 3, 15.0),
        Sketcher.Constraint("Diameter", 0, 8.0),
    ])
    pocket = body.newObject("PartDesign::Pocket", "Pocket")
    pocket.Profile = sk2
    pocket.Type = "ThroughAll"
    doc_h.recompute()

    fil = body.newObject("PartDesign::Fillet", "SmallFillet")
    top_edges = [f"Edge{i}" for i, e in enumerate(pocket.Shape.Edges, 1) if abs(e.CenterOfMass.z - 20.0) < 1e-3 and e.Curve.__class__.__name__ == "Line"]
    fil.Base = (pocket, top_edges[:1])
    fil.Radius = 1.5
    doc_h.recompute()

    rep = model_health_ui.run_model_health(doc_h, target_obj=body, run_profiler=True)
    vol_with_fillet = body.Shape.Volume
    sup_list = model_health_ui.simplify_for_fea(doc_h, max_dressup_radius=2.0, suppress=True)
    vol_simplified = body.Shape.Volume
    res_list = model_health_ui.simplify_for_fea(doc_h, max_dressup_radius=2.0, suppress=False)
    vol_restored = body.Shape.Volume
    check(
        "model_health_g1_born_profiler_and_fea_simplify",
        rep["euler"]["manifold_solid_ok"]
        and rep["continuity"]["G1"] >= 2
        and any(f["name"] == "FragileSketch" for f in rep["fragile_born_links"])
        and len(rep["rebuild_timings"]) >= 3
        and sup_list == ["SmallFillet"] and res_list == ["SmallFillet"]
        and vol_simplified > vol_with_fillet + 1.0
        and abs(vol_restored - vol_with_fillet) < 1e-3,
        f"score={rep['score']}, G1={rep['continuity']['G1']}, born_flags={len(rep['fragile_born_links'])}, "
        f"timings={len(rep['rebuild_timings'])}, dV_fea={vol_simplified - vol_with_fillet:.2f}",
    )

    # 3. Part Navigator Edit with Rollback + Restore Rollback Tip
    ok_rb, pr_rb = navigator_core.begin_edit_with_rollback(doc_h, body, pad)
    vol_at_pad = body.Shape.Volume  # 40*30*20 = 24000 (no pocket/fillet)
    pad.Length = 25.0
    doc_h.recompute()
    ok_rs, pr_rs = navigator_core.finish_edit_with_rollback(doc_h, body)
    exp_final_25 = 40.0 * 30.0 * 25.0 - math.pi * 4.0**2 * 25.0 - (vol_simplified - vol_with_fillet)
    check(
        "navigator_edit_with_rollback_occt",
        ok_rb and ok_rs and body.Tip is fil
        and abs(vol_at_pad - 24000.0) < 1e-2
        and abs(body.Shape.Volume - exp_final_25) < 0.2,
        f"vol_at_pad={vol_at_pad:.1f}, tip={body.Tip.Name}, vol_final={body.Shape.Volume:.2f}/{exp_final_25:.2f}",
    )
    App.closeDocument(doc_h.Name)

    # 4. Live parametric Synchronous Make Coplanar (L-stepped block: lower shelf z=10 -> z=20 -> z=17)
    doc_s = App.newDocument("SyncRelDoc")
    step_solid = Part.makeBox(40.0, 20.0, 10.0).fuse(Part.makeBox(20.0, 20.0, 20.0)).removeSplitter()
    step_obj = doc_s.addObject("Part::Feature", "SteppedBlock")
    step_obj.Shape = step_solid
    doc_s.recompute()
    low_face = next(f"Face{i}" for i, f in enumerate(step_obj.Shape.Faces, 1)
                    if f.Surface.__class__.__name__ == "Plane" and abs(f.CenterOfMass.z - 10.0) < 1e-3 and f.CenterOfMass.x > 25.0)
    top_face = next(f"Face{i}" for i, f in enumerate(step_obj.Shape.Faces, 1)
                    if f.Surface.__class__.__name__ == "Plane" and abs(f.CenterOfMass.z - 20.0) < 1e-3)
    mc = direct_feature.create(direct_feature.MakeCoplanar, doc_s, step_obj, [low_face],
                               {"Replacement": [(step_obj, top_face)]})
    vol_0 = mc.Shape.Volume  # full 40*20*20 = 16000
    mc.Offset = -3.0
    doc_s.recompute()
    vol_m3 = mc.Shape.Volume  # 20*20*20 + 20*20*17 = 14800
    check(
        "sync_make_coplanar_live_parametric",
        abs(vol_0 - 16000.0) < 1e-2 and abs(vol_m3 - 14800.0) < 1e-2,
        f"vol(0)={vol_0:.2f}/16000.00, vol(-3)={vol_m3:.2f}/14800.00",
    )

    # 5. Live parametric Synchronous Make Coaxial (relocate offset hole onto reference cylinder axis)
    base_blk = Part.makeBox(60.0, 50.0, 10.0).fuse(Part.makeBox(60.0, 50.0, 10.0, App.Vector(0, 0, 10.0))).removeSplitter()
    # Reference D=10 bore in upper half at (25, 25), offset D=6 bore in lower half at (36, 30)
    ref_bore = Part.makeCylinder(5.0, 12.0, App.Vector(25.0, 25.0, 10.0))
    off_bore = Part.makeCylinder(3.0, 10.5, App.Vector(36.0, 30.0, -0.5))
    coax_src = base_blk.cut(ref_bore).cut(off_bore).removeSplitter()
    coax_obj = doc_s.addObject("Part::Feature", "MisalignedBlock")
    coax_obj.Shape = coax_src
    doc_s.recompute()
    move_cyl = next(f"Face{i}" for i, f in enumerate(coax_obj.Shape.Faces, 1)
                    if f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - 3.0) < 1e-2)
    ref_cyl = next(f"Face{i}" for i, f in enumerate(coax_obj.Shape.Faces, 1)
                   if f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - 5.0) < 1e-2)
    coax_feat = direct_feature.create(direct_feature.MakeCoaxial, doc_s, coax_obj, [move_cyl],
                                      {"Stationary": [(coax_obj, ref_cyl)]})
    r3_faces = [f for f in coax_feat.Shape.Faces if f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - 3.0) < 1e-2]
    radial_err = math.hypot(r3_faces[0].Surface.Center.x - 25.0, r3_faces[0].Surface.Center.y - 25.0) if r3_faces else 999.0
    check(
        "sync_make_coaxial_live_parametric",
        coax_feat.Shape.isValid() and len(r3_faces) == 1 and radial_err < 1e-4,
        f"radial_err={radial_err:.6f} mm, vol={coax_feat.Shape.Volume:.2f}",
    )

    # 6. Analytical Face Finder + batch Resize Equal Holes (4x D=6 -> D=8, 1x D=10 untouched)
    plate = Part.makeBox(80.0, 60.0, 10.0)
    for cx, cy in ((15.0, 15.0), (65.0, 15.0), (15.0, 45.0), (65.0, 45.0)):
        plate = plate.cut(Part.makeCylinder(3.0, 12.0, App.Vector(cx, cy, -1.0)))
    plate = plate.cut(Part.makeCylinder(5.0, 12.0, App.Vector(40.0, 30.0, -1.0))).removeSplitter()
    seed_m6 = next(f"Face{i}" for i, f in enumerate(plate.Faces, 1)
                   if f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - 3.0) < 1e-2)
    descs = face_finder_core.extract_face_descriptors_occt(plate)
    seed = next(d for d in descs if d.name == seed_m6)
    matched = face_finder_core.find_equal_radius_faces(seed, descs, match_concavity=True, holes_only=True)
    plate_obj = doc_s.addObject("Part::Feature", "Plate")
    plate_obj.Shape = plate
    resized, count = direct_feature.create(direct_feature.ResizeFace, doc_s, plate_obj, matched, Diameter=8.0).Shape, len(matched)
    exp_plate_v = 80.0 * 60.0 * 10.0 - (4.0 * math.pi * 4.0**2 + math.pi * 5.0**2) * 10.0
    check(
        "face_finder_batch_resize_equal_holes",
        len(matched) == 4 and count == 4 and resized.isValid() and abs(resized.Volume - exp_plate_v) < 1e-2,
        f"matched={len(matched)}, resized_count={count}, vol={resized.Volume:.2f}/{exp_plate_v:.2f}",
    )

    # 7. 3D Edge Curvature Comb sampling on real OCCT filleted edge (R=4.0 mm)
    fblk = Part.makeBox(30.0, 30.0, 15.0)
    z_edge = next(e for e in fblk.Edges if abs(e.CenterOfMass.x - 30.0) < 1e-3 and abs(e.CenterOfMass.y - 30.0) < 1e-3)
    fblk = fblk.makeFillet(4.0, [z_edge])
    arc_edges = [e for e in fblk.Edges if e.Curve.__class__.__name__ == "Circle"]
    comb = surface_analysis_ui.analyze_edge_curvature_comb(arc_edges, samples=24, scale=10.0)
    check(
        "surface_edge_curvature_comb_occt",
        len(arc_edges) >= 2 and abs(comb["global_min_radius_mm"] - 4.0) < 1e-4 and len(comb["edges"][0]["needles"]) == 24,
        f"arcs={len(arc_edges)}, R_min={comb['global_min_radius_mm']:.4f} mm",
    )
    App.closeDocument(doc_s.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
