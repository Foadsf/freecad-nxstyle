# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real FreeCAD 1.1.4 (freecadcmd) verification of the Superiority Leapfrog suite:
1. Multi-axis (+Z, +X, +Y) cross-hole Feature Recognition on a dumb B-rep STEP block (DoF 0, 0.000 mm^3 diff).
2. Multi-step Revolved Turned Shaft Feature Recognition on a dumb B-rep STEP shaft + parametric Step2_Dia edit.
3. Live Parametric Synchronous Resize Blend (R=2 -> R=5 -> R=7 mm) on a dumb B-rep STEP filleted block.
4. OCCT Surface Draft Angle (cone frustum exact angle + undercut detection) & Curvature (fillet R_min=3.0 mm).
5. Structural Reuse Library OCCT solid builders (2020 T-Slot extrusion, EN 10219 SHS tube, EN 10056 L-angle).
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import tempfile
import traceback
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

if "FreeCADGui" not in sys.modules:
    sys.modules["FreeCADGui"] = types.SimpleNamespace(
        Selection=types.SimpleNamespace(getSelectionEx=lambda *a, **k: [], getSelection=lambda: []),
        Control=types.SimpleNamespace(activeDialog=lambda: False, showDialog=lambda *a: None, closeDialog=lambda: None),
        getMainWindow=lambda: None,
        SendMsgToActiveView=lambda *a, **k: None,
    )
if "nxstyle.qt" not in sys.modules:
    class _Dummy:
        def __init__(self, *args, **kwargs):
            pass

    class _DummyMod(types.ModuleType):
        def __getattr__(self, name):
            return _Dummy

    sys.modules["nxstyle.qt"] = types.SimpleNamespace(
        QtCore=_DummyMod("QtCore"),
        QtGui=_DummyMod("QtGui"),
        QtWidgets=_DummyMod("QtWidgets"),
        QAction=_Dummy,
        Qt=_DummyMod("Qt"),
    )

from nxstyle import (  # noqa: E402
    feature_rec_occt,
    part_family_core,
    part_family_ui,
    step_import,
    surface_analysis_ui,
    direct_feature,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_leapfrog"))
OUT.mkdir(parents=True, exist_ok=True)
RESULTS = OUT / "results.txt"
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    line = f"{'PASS' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail else "")
    print(line, flush=True)
    with RESULTS.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    if not ok:
        failures.append(line)


def main() -> None:
    RESULTS.write_text("", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)

        # 1. Multi-axis cross-holes (+Z through, +X through, +Y blind) on 60x40x30 STEP manifold
        block = Part.makeBox(60.0, 40.0, 30.0)
        hz = Part.makeCylinder(5.0, 40.0, App.Vector(15.0, 20.0, -5.0), App.Vector(0, 0, 1))
        hx = Part.makeCylinder(4.0, 70.0, App.Vector(-5.0, 30.0, 15.0), App.Vector(1, 0, 0))
        hy = Part.makeCylinder(3.0, 14.0, App.Vector(45.0, 28.0, 15.0), App.Vector(0, 1, 0))  # blind depth 12 from +Y
        manifold = block.cut(hz).cut(hx).cut(hy).removeSplitter()

        m_step = tmp / "manifold.step"
        manifold.exportStep(str(m_step))
        doc_m = step_import.open(str(m_step))
        mbodies = [o for o in doc_m.Objects if o.TypeId == "PartDesign::Body"]
        mrec = feature_rec_occt.rebuild_parametric_body(doc_m, mbodies[0])
        check(
            "rec_multiaxis_cross_holes_dof0",
            mrec["ok"] and all(d == 0 for d in mrec["sketches_dof"].values()) and mrec["diff_mm3"] < 1e-2 and len(mrec["plan"].holes) == 3,
            f"holes={len(mrec['plan'].holes)} diff={mrec['diff_mm3']:.6f}",
        )
        App.closeDocument(doc_m.Name)

        # 2. Multi-step Revolved Turned Shaft STEP + parametric Step2_Dia edit
        s1 = Part.makeCylinder(18.0, 15.0, App.Vector(0, 0, 0))
        s2 = Part.makeCylinder(12.0, 25.0, App.Vector(0, 0, 15.0))
        s3 = Part.makeCylinder(7.0, 18.0, App.Vector(0, 0, 40.0))
        bore = Part.makeCylinder(4.0, 64.0, App.Vector(0, 0, -3.0))
        shaft = s1.fuse(s2).fuse(s3).cut(bore).removeSplitter()

        sh_step = tmp / "stepped_shaft.step"
        shaft.exportStep(str(sh_step))
        doc_s = step_import.open(str(sh_step))
        sbodies = [o for o in doc_s.Objects if o.TypeId == "PartDesign::Body"]
        srec = feature_rec_occt.rebuild_parametric_body(doc_s, sbodies[0])
        check(
            "rec_stepped_shaft_revolve_dof0",
            srec["ok"] and srec["plan"].stock.kind == "stepped_shaft" and all(d == 0 for d in srec["sketches_dof"].values()) and srec["diff_mm3"] < 1e-2,
            f"steps={srec['plan'].stock.steps} diff={srec['diff_mm3']:.6f}",
        )
        # Parametrically edit Step2_Dia: 24 -> 30 mm!
        sh_sheet = srec["sheet"]
        for cell in sh_sheet.getUsedCells():
            if sh_sheet.getAlias(cell) == "Step2_Dia":
                sh_sheet.set(cell, "30.0 mm")
        doc_s.recompute()
        exp_shaft_mod = math.pi * (18.0**2 * 15.0 + 15.0**2 * 25.0 + 7.0**2 * 18.0 - 4.0**2 * 58.0)
        got_shaft_mod = srec["body"].Shape.Volume
        check(
            "rec_stepped_shaft_parametric_edit",
            srec["body"].Shape.isValid() and abs(got_shaft_mod - exp_shaft_mod) < 1e-1,
            f"vol={got_shaft_mod:.3f} expected={exp_shaft_mod:.3f}",
        )
        App.closeDocument(doc_s.Name)

        # 3. Live Parametric Synchronous Resize Blend (R=2 -> R=5 -> R=7 mm) on imported STEP solid
        raw_box = Part.makeBox(30.0, 30.0, 20.0)
        v_edge = next(
            e for e in raw_box.Edges
            if abs(e.CenterOfMass.x - 30.0) < 1e-4 and abs(e.CenterOfMass.y - 30.0) < 1e-4
        )
        filleted = raw_box.makeFillet(2.0, [v_edge])
        b_step = tmp / "filleted_block.step"
        filleted.exportStep(str(b_step))
        doc_b = step_import.open(str(b_step))
        bbodies = [o for o in doc_b.Objects if o.TypeId == "PartDesign::Body"]
        b_idx = next(i for i, f in enumerate(bbodies[0].Shape.Faces) if f.Surface.__class__.__name__ == "Cylinder")
        rb = direct_feature.create(direct_feature.ResizeBlend, doc_b, bbodies[0], [f"Face{b_idx + 1}"], Radius=5.0)
        exp_r5 = 30.0 * 30.0 * 20.0 - (5.0**2 - math.pi * 5.0**2 / 4.0) * 20.0
        v_r5 = rb.Shape.Volume
        rb.Radius = 7.0
        doc_b.recompute()
        exp_r7 = 30.0 * 30.0 * 20.0 - (7.0**2 - math.pi * 7.0**2 / 4.0) * 20.0
        v_r7 = rb.Shape.Volume
        check(
            "sync_live_parametric_resize_blend",
            rb.Shape.isValid() and abs(v_r5 - exp_r5) < 1e-2 and abs(v_r7 - exp_r7) < 1e-2,
            f"R5={v_r5:.3f} (exp {exp_r5:.3f}), R7={v_r7:.3f} (exp {exp_r7:.3f})",
        )
        App.closeDocument(doc_b.Name)

        # 4. OCCT Surface Draft Angle & Curvature Analysis
        cone = Part.makeCone(20.0, 15.0, 20.0)  # tapered wall draft = atan(5/20) = 14.036 deg relative to +Z
        d_res = surface_analysis_ui.analyze_draft(cone, pull_dir=(0.0, 0.0, 1.0), min_draft_deg=2.0)
        d_inv = surface_analysis_ui.analyze_draft(cone, pull_dir=(0.0, 0.0, -1.0), min_draft_deg=2.0)
        # the head of a T-slot is trapped pulling up, and free along the slot
        tee = Part.makeBox(40, 40, 20).cut(Part.makeBox(8, 40, 10, App.Vector(16, 0, 10))).cut(
            Part.makeBox(20, 40, 6, App.Vector(10, 0, 4))).removeSplitter()
        slot = surface_analysis_ui.analyze_draft(tee, (0, 0, 1))
        across = surface_analysis_ui.analyze_draft(tee, (0, 1, 0))
        wall_ang = next(r["angle_deg"] for r in d_res["rows"] if 5.0 < r["angle_deg"] < 80.0)
        exp_ang = math.degrees(math.atan(5.0 / 20.0))
        check(
            "surface_draft_angle_and_undercut",
            abs(wall_ang - exp_ang) < 0.1 and d_inv["counts"]["undercut"] == 0 and d_inv["counts"]["away"] == 2
            and slot["counts"]["undercut"] == 5 and across["counts"]["undercut"] == 0,
            f"wall={wall_ang:.3f} deg (exp {exp_ang:.3f}), the cone pulled the other way {d_inv['counts']}, "
            f"a T-slot along Z {slot['counts']} and along itself {across['counts']}",
        )
        filleted3 = raw_box.makeFillet(3.0, [v_edge])
        c_res = surface_analysis_ui.analyze_curvature(filleted3, min_radius_mm=1.0)
        check(
            "surface_curvature_min_radius",
            abs(c_res["global_min_radius_mm"] - 3.0) < 1e-4,
            f"R_min={c_res['global_min_radius_mm']:.4f} mm",
        )

        # 5. Structural Reuse Library OCCT solid builders (T-Slot 2020/3030/4040, EN 10219 SHS, EN 10056 Angle)
        ts_solids = [
            part_family_ui.build_reuse_solid(part_family_core.reuse_spec("tslot", sz, 100.0))
            for sz in ("2020", "3030", "4040")
        ]
        shs_solid = part_family_ui.build_reuse_solid(part_family_core.reuse_spec("en10219", "40x40x3", 150.0))
        ang_solid = part_family_ui.build_reuse_solid(part_family_core.reuse_spec("en10056", "30x30x3", 120.0))
        exp_shs = (40.0**2 - 34.0**2) * 150.0
        exp_ang_v = (30.0 * 3.0 + 27.0 * 3.0) * 120.0
        check(
            "reuse_structural_profiles_exact",
            all(s.isValid() and len(s.Solids) == 1 for s in ts_solids)
            and shs_solid.isValid() and abs(shs_solid.Volume - exp_shs) < 1e-2
            and ang_solid.isValid() and abs(ang_solid.Volume - exp_ang_v) < 1e-2,
            f"tslot_vols={[round(s.Volume, 1) for s in ts_solids]}, shs={shs_solid.Volume:.1f}/{exp_shs:.1f}, angle={ang_solid.Volume:.1f}/{exp_ang_v:.1f}",
        )


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
