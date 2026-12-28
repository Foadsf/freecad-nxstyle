# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real FreeCAD 1.1.4 (freecadcmd) end-to-end verification of first-class STEP & .prt workflows:

1. Dumb B-rep STEP -> step_import.open() -> editable PartDesign::Body -> Feature Recognition
   -> DoF-0 sketches + Expressions -> parametric edit (Base_Height + Hole1_Dia) -> exact new volume
   -> save_back_step() -> reopen SAME .step -> full parametric history preserved!
2. Cylindrical turned stock dumb B-rep STEP -> Feature Recognition -> exact volume & parameters.
3. Siemens NX .prt (SPLMSSTR v6) -> nx_prt_import.open() -> editable PartDesign::Body
   -> live parametric NXSyncPullFace (Distance 5 mm -> 15 mm live recompute!)
   -> Feature Recognition on .prt -> save_back_step() writes <stem>.step leaving .prt untouched!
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
sys.path.insert(0, str(ROOT / "tests"))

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

from nxstyle import direct_feature, feature_rec_occt, nx_prt_import, step_import  # noqa: E402
import test_nx_prt as synth  # noqa: E402

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_firstclass_cad"))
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


def _find_top_face_name(shape) -> str:
    best_idx = max(range(len(shape.Faces)), key=lambda i: shape.Faces[i].CenterOfMass.z)
    return f"Face{best_idx + 1}"


def main() -> None:
    RESULTS.write_text("", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)

        # ------------------------------------------------------------------
        # 1. Plain dumb B-rep STEP: 60x40x15 plate + through hole + blind hole + counterbore + pocket
        # ------------------------------------------------------------------
        plate = Part.makeBox(60.0, 40.0, 15.0)
        h_thru = Part.makeCylinder(4.0, 20.0, App.Vector(15.0, 20.0, -2.0))          # D=8 through
        h_blind = Part.makeCylinder(3.0, 10.0, App.Vector(45.0, 20.0, 7.0))          # D=6 depth 8 from +Z
        h_cb_top = Part.makeCylinder(7.0, 6.0, App.Vector(30.0, 10.0, 11.0))         # CB D=14 depth 4 from +Z
        h_cb_bore = Part.makeCylinder(4.0, 20.0, App.Vector(30.0, 10.0, -2.0))       # bore D=8 through
        pocket = Part.makeBox(16.0, 10.0, 7.0, App.Vector(22.0, 26.0, 10.0))         # 16x10 depth 5 from +Z
        machined = plate.cut(h_thru).cut(h_blind).cut(h_cb_top).cut(h_cb_bore).cut(pocket).removeSplitter()

        exp_orig_vol = (
            60.0 * 40.0 * 15.0
            - math.pi * 4.0 ** 2 * 15.0
            - math.pi * 3.0 ** 2 * 8.0
            - (math.pi * 7.0 ** 2 * 4.0 + math.pi * 4.0 ** 2 * 11.0)
            - 16.0 * 10.0 * 5.0
        )
        check(
            "machined_reference_solid",
            machined.isValid() and abs(machined.Volume - exp_orig_vol) < 1e-2,
            f"vol={machined.Volume:.4f} expected={exp_orig_vol:.4f}",
        )

        step_path = tmp / "machined_plate.step"
        machined.exportStep(str(step_path))

        # Open plain B-rep STEP via first-class step_import.open()
        doc = step_import.open(str(step_path))
        bodies = [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]
        meta = step_import.get_exchange_meta(doc)
        check(
            "step_open_editable_body",
            len(bodies) == 1 and bodies[0].BaseFeature is not None and meta is not None and meta["source_format"] == "step",
            f"bodies={len(bodies)} meta={meta}",
        )

        # Recognize analytical features -> rebuild full DoF-0 parametric Body + Expressions
        rec = feature_rec_occt.rebuild_parametric_body(doc, bodies[0])
        all_dof_zero = all(dof == 0 for dof in rec["sketches_dof"].values())
        check(
            "step_recognize_dof0_and_exact_match",
            rec["ok"] and all_dof_zero and rec["diff_mm3"] < 1e-2 and len(rec["plan"].holes) == 3 and len(rec["plan"].pockets) == 1,
            f"sketches={rec['sketches_dof']} diff={rec['diff_mm3']:.6f} params={len(rec['parameters'])}",
        )

        # Parametrically modify the imported STEP part via Expressions!
        # Change Base_Height 15 -> 25 and Hole1_Dia (at x=15, y=20, sorted first!) 8 -> 12
        sheet = rec["sheet"]
        for cell in sheet.getUsedCells():
            alias = sheet.getAlias(cell)
            if alias == "Base_Height":
                sheet.set(cell, "25.0 mm")
            elif alias == "Hole1_Dia":
                sheet.set(cell, "12.0 mm")
        doc.recompute()
        pbody = rec["body"]
        # After changing Base_Height from 15 to 25 (stock extends from z=0 to z=25) and Hole1_Dia from 8 to 12:
        # Note: Hole1 (through) and Hole2 (counterbore through) cut through the full 25 mm height;
        # counterbore/blind/pocket sketches sit at z=15 (original top face offset), so their cut depth is unchanged.
        # Compute exact expected analytical volume:
        #   Base 60*40*25 = 60000
        #   Hole1 (D=12 through 25): pi*6^2*25
        #   Hole2 (CB D=14 at z=15 downward 4mm + bore D=8 through 25): pi*7^2*4 + pi*4^2*(25-4)
        #   Hole3 (D=6 at z=15 downward 8mm): pi*3^2*8
        #   Pocket (16x10 at z=15 downward 5mm): 16*10*5
        exp_mod_vol = (
            60.0 * 40.0 * 25.0
            - math.pi * 6.0 ** 2 * 25.0
            - (math.pi * 7.0 ** 2 * 4.0 + math.pi * 4.0 ** 2 * 21.0)
            - math.pi * 3.0 ** 2 * 8.0
            - 16.0 * 10.0 * 5.0
        )
        check(
            "step_parametric_edit_updates_solid",
            pbody.Shape.isValid() and abs(pbody.Shape.Volume - exp_mod_vol) < 1e-1,
            f"vol={pbody.Shape.Volume:.4f} expected={exp_mod_vol:.4f}",
        )

        # Save modified part BACK to the SAME .step file (atomic dual-model ISO 10303-42 + 55/108!)
        saved_path, save_msg = step_import.save_back_step(doc)
        check(
            "step_save_back_same_file",
            Path(saved_path).resolve() == step_path.resolve() and "Verified ISO 10303-21" in save_msg,
            save_msg.splitlines()[-1],
        )
        App.closeDocument(doc.Name)

        # Reopen the saved .step file -> must automatically rebuild parametric history!
        doc2 = step_import.open(str(step_path))
        meta2 = step_import.get_exchange_meta(doc2)
        bodies2 = [o for o in doc2.Objects if o.TypeId == "PartDesign::Body"]
        reopened_vol = bodies2[0].Shape.Volume if bodies2 else 0.0
        check(
            "step_reopen_preserves_parametric_history",
            meta2 is not None and meta2["has_parametric"] and len(bodies2) >= 1 and abs(reopened_vol - exp_mod_vol) < 1e-1,
            f"has_param={meta2['has_parametric'] if meta2 else None} vol={reopened_vol:.4f}",
        )
        App.closeDocument(doc2.Name)

        # ------------------------------------------------------------------
        # 2. Cylindrical turned stock dumb B-rep STEP -> Feature Recognition
        # ------------------------------------------------------------------
        flange = Part.makeCylinder(20.0, 20.0).cut(Part.makeCylinder(6.0, 24.0, App.Vector(0, 0, -2.0))).removeSplitter()
        cyl_step = tmp / "turned_flange.step"
        flange.exportStep(str(cyl_step))
        doc_c = step_import.open(str(cyl_step))
        cbodies = [o for o in doc_c.Objects if o.TypeId == "PartDesign::Body"]
        crec = feature_rec_occt.rebuild_parametric_body(doc_c, cbodies[0])
        check(
            "step_cylinder_stock_recognized",
            crec["ok"] and crec["plan"].stock.kind == "cylinder" and crec["diff_mm3"] < 1e-2,
            f"stock={crec['plan'].stock.kind} D={crec['plan'].stock.diameter:.2f} diff={crec['diff_mm3']:.6f}",
        )
        App.closeDocument(doc_c.Name)

        # ------------------------------------------------------------------
        # 3. Siemens NX .prt -> editable Body -> live Parametric PullFace -> Feature Rec -> Save STEP
        # ------------------------------------------------------------------
        sch_path = tmp / "sch_99999.sch_txt"
        sch_path.write_text(synth.SCHEMA_TEXT, encoding="utf-8")
        xb = synth.build_synthetic_cube_xb(0.025)  # 25 mm cube -> 15625 mm^3
        prt_path = tmp / "nx_cube.prt"
        orig_prt_bytes = synth.build_synthetic_prt(xb)
        prt_path.write_bytes(orig_prt_bytes)

        doc_p = nx_prt_import.open(str(prt_path), schema_path=str(sch_path))
        pbodies = [o for o in doc_p.Objects if o.TypeId == "PartDesign::Body"]
        pmeta = step_import.get_exchange_meta(doc_p)
        check(
            "prt_open_editable_body_and_meta",
            len(pbodies) == 1 and pbodies[0].BaseFeature is not None and pmeta is not None and pmeta["source_format"] == "splmsstr",
            f"bodies={len(pbodies)} meta={pmeta}",
        )

        # Live parametric Synchronous Pull Face on the .prt Body (Distance 5 mm -> 15 mm live recompute!)
        top_name = _find_top_face_name(pbodies[0].Shape)
        pull = direct_feature.create(direct_feature.PullFace, doc_p, pbodies[0], [top_name], Distance=5.0)
        vol_5 = pull.Shape.Volume
        pull.Distance = 15.0
        doc_p.recompute()
        vol_15 = pull.Shape.Volume
        check(
            "prt_live_parametric_sync_pull_recomputes",
            abs(vol_5 - 18750.0) < 1e-3 and abs(vol_15 - 25000.0) < 1e-3 and pull.Shape.isValid(),
            f"vol(5mm)={vol_5:.3f} vol(15mm)={vol_15:.3f}",
        )

        # Feature recognition directly on the imported .prt solid
        prec = feature_rec_occt.rebuild_parametric_body(doc_p, pbodies[0])
        check(
            "prt_feature_recognition_dof0",
            prec["ok"] and all(d == 0 for d in prec["sketches_dof"].values()) and prec["diff_mm3"] < 1e-4,
            f"params={prec['parameters']} diff={prec['diff_mm3']:.6f}",
        )

        # Save modified .prt part to STEP beside .prt without modifying proprietary .prt bytes
        prt_step_path, _msg = step_import.save_back_step(doc_p)
        check(
            "prt_save_to_step_preserves_original_prt",
            Path(prt_step_path).name == "nx_cube.step"
            and Path(prt_step_path).is_file()
            and prt_path.read_bytes() == orig_prt_bytes,
            f"saved={Path(prt_step_path).name}",
        )
        App.closeDocument(doc_p.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
