# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless FreeCAD (freecadcmd) verification of the NX Superior Suite:
- Synchronous Modeling on history-free Part::Feature solids (Pull Face, Offset Region,
  Replace Face parallel + angled, Resize Hole enlarge/shrink & Resize Boss)
- Reuse Library native OCCT solid builders (all 6 ISO hardware categories)
- Assembly Arrangements placement capture/restore & NX Layer Settings persistence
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

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

# Provide a minimal stub for FreeCADGui / nxstyle.qt in headless freecadcmd
if "FreeCADGui" not in sys.modules:
    sys.modules["FreeCADGui"] = types.SimpleNamespace(
        Selection=types.SimpleNamespace(getSelectionEx=lambda *a, **k: [], getSelection=lambda: []),
        Control=types.SimpleNamespace(activeDialog=lambda: False, showDialog=lambda *a: None, closeDialog=lambda: None),
        getMainWindow=lambda: None,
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
    assembly_config_ui,
    layers_core,
    layers_ui,
    part_family_core,
    part_family_ui,
    sync_ui,
)

OUT = Path(os.environ.get("NXSTYLE_OUT", ROOT / "out_superior_suite"))
OUT.mkdir(parents=True, exist_ok=True)
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    line = f"{'PASS' if ok else 'FAIL'} {name}" + (f" ({detail})" if detail else "")
    print(line, flush=True)
    with (OUT / "results.txt").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    if not ok:
        failures.append(line)


def _top_face(shape):
    return max(shape.Faces, key=lambda f: f.CenterOfMass.z)


def main() -> None:
    (OUT / "results.txt").write_text("", encoding="utf-8")

    # 1. Synchronous Modeling: Pull Face (+5 mm and -4 mm) on 20x20x20 box
    box = Part.makeBox(20.0, 20.0, 20.0)
    pulled_up = sync_ui.apply_pull_face(box, [_top_face(box)], 5.0)
    check(
        "sync_pull_face_extend",
        pulled_up.isValid() and abs(pulled_up.Volume - 10000.0) < 1e-4,
        f"vol={pulled_up.Volume:.4f} expected=10000.0",
    )
    pulled_dn = sync_ui.apply_pull_face(box, [_top_face(box)], -4.0)
    check(
        "sync_pull_face_recede",
        pulled_dn.isValid() and abs(pulled_dn.Volume - 6400.0) < 1e-4,
        f"vol={pulled_dn.Volume:.4f} expected=6400.0",
    )

    # 2. Offset Region (+3 mm on planar face)
    offset_res = sync_ui.apply_offset_region(box, [_top_face(box)], 3.0)
    check(
        "sync_offset_region",
        offset_res.isValid() and abs(offset_res.Volume - 9200.0) < 1e-4,
        f"vol={offset_res.Volume:.4f} expected=9200.0",
    )

    # 3. Replace Face: parallel extend (z=28), parallel trim (z=12), and angled plane through z=20 midline
    plane_hi = Part.makePlane(40.0, 40.0, App.Vector(-10, -10, 28.0), App.Vector(0, 0, 1))
    rep_ext = sync_ui.apply_replace_face(box, _top_face(box), plane_hi.Faces[0])
    check(
        "sync_replace_face_extend",
        rep_ext.isValid() and abs(rep_ext.Volume - 11200.0) < 1e-4,
        f"vol={rep_ext.Volume:.4f} expected=11200.0",
    )
    plane_lo = Part.makePlane(40.0, 40.0, App.Vector(-10, -10, 12.0), App.Vector(0, 0, 1))
    rep_trim = sync_ui.apply_replace_face(box, _top_face(box), plane_lo.Faces[0])
    check(
        "sync_replace_face_trim",
        rep_trim.isValid() and abs(rep_trim.Volume - 4800.0) < 1e-4,
        f"vol={rep_trim.Volume:.4f} expected=4800.0",
    )
    # Angled plane passing through (10, 10, 20) with normal (0.2, 0, 1): symmetric cut+add preserves volume=8000!
    n_ang = App.Vector(0.2, 0.0, 1.0)
    n_ang.normalize()
    plane_ang = Part.makePlane(60.0, 60.0, App.Vector(10, 10, 20.0), n_ang)
    # Re-center plane_ang around (10, 10, 20)
    plane_ang.translate(App.Vector(10, 10, 20) - plane_ang.Faces[0].CenterOfMass)
    rep_ang = sync_ui.apply_replace_face(box, _top_face(box), plane_ang.Faces[0])
    check(
        "sync_replace_face_angled",
        rep_ang.isValid() and abs(rep_ang.Volume - 8000.0) < 1e-2 and abs(rep_ang.BoundBox.ZMax - 22.0) < 0.05,
        f"vol={rep_ang.Volume:.4f} zmax={rep_ang.BoundBox.ZMax:.3f}",
    )

    # 4. Resize Hole (enlarge D=6 -> D=10, then shrink D=10 -> D=6) on 30x30x10 plate
    plate = Part.makeBox(30.0, 30.0, 10.0)
    hole6 = Part.makeCylinder(3.0, 12.0, App.Vector(15, 15, -1.0))
    holed = plate.cut(hole6)
    cyl_face = next(f for f in holed.Faces if f.Surface.__class__.__name__ == "Cylinder")
    enlarged = sync_ui.apply_resize_cylinder(holed, cyl_face, 10.0)
    exp_d10 = 30.0 * 30.0 * 10.0 - math.pi * 25.0 * 10.0
    check(
        "sync_resize_hole_enlarge",
        enlarged.isValid() and abs(enlarged.Volume - exp_d10) < 1e-2,
        f"vol={enlarged.Volume:.4f} expected={exp_d10:.4f}",
    )
    cyl_face10 = next(f for f in enlarged.Faces if f.Surface.__class__.__name__ == "Cylinder")
    shrunk = sync_ui.apply_resize_cylinder(enlarged, cyl_face10, 6.0)
    exp_d6 = 30.0 * 30.0 * 10.0 - math.pi * 9.0 * 10.0
    check(
        "sync_resize_hole_shrink",
        shrunk.isValid() and abs(shrunk.Volume - exp_d6) < 1e-2,
        f"vol={shrunk.Volume:.4f} expected={exp_d6:.4f}",
    )

    # 5. Reuse Library OCCT builders: all 6 ISO categories + exact analytical checks
    cases = [
        ("iso4762", "M6", 20.0, None),
        ("iso4017", "M8", 25.0, None),
        ("iso4032", "M8", 0.0, None),
        ("iso7089", "M6", 0.0, math.pi * (6.0 ** 2 - 3.2 ** 2) * 1.6),
        ("iso2338", "6 mm", 20.0, math.pi * 3.0 ** 2 * 20.0),
        ("iso15", "608", 0.0, None),
    ]
    for cat, sz, length, exp_vol in cases:
        spec = part_family_core.reuse_spec(cat, sz, length or 20.0)
        solid = part_family_ui.build_reuse_solid(spec)
        vol_ok = True if exp_vol is None else abs(solid.Volume - exp_vol) < 1e-2
        check(
            f"reuse_{cat}_{sz.replace(' ', '')}",
            solid.isValid() and len(solid.Solids) >= 1 and vol_ok,
            f"solids={len(solid.Solids)} vol={solid.Volume:.3f}",
        )

    # 6. Assembly Arrangements placement capture/restore & NX Layer Settings persistence
    doc = App.newDocument("SuperiorSuiteDoc")
    part_obj = doc.addObject("Part::Feature", "Slider")
    part_obj.Shape = Part.makeBox(10, 10, 10)
    part_obj.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation())
    doc.recompute()

    st = assembly_config_ui.capture_arrangement(doc, "Closed")
    part_obj.Placement = App.Placement(App.Vector(45.0, 12.5, 0.0), App.Rotation())
    assembly_config_ui.capture_arrangement(doc, "Open", st)
    assembly_config_ui.restore_arrangement(doc, "Closed")
    check(
        "arrangement_restore_closed",
        abs(part_obj.Placement.Base.x) < 1e-6 and abs(part_obj.Placement.Base.y) < 1e-6,
        f"pos=({part_obj.Placement.Base.x}, {part_obj.Placement.Base.y})",
    )
    assembly_config_ui.restore_arrangement(doc, "Open")
    check(
        "arrangement_restore_open",
        abs(part_obj.Placement.Base.x - 45.0) < 1e-6 and abs(part_obj.Placement.Base.y - 12.5) < 1e-6,
        f"pos=({part_obj.Placement.Base.x}, {part_obj.Placement.Base.y})",
    )

    layers_ui.auto_assign_layers(doc)
    mgr = layers_core.LayerManager(work_layer=1)
    mgr.set_category_state("Datums", "invisible")
    layers_ui.save_layers(doc, mgr)
    reloaded_mgr = layers_ui.load_layers(doc)
    check(
        "layers_doc_persistence",
        layers_ui.object_layer(part_obj) == 1 and not reloaded_mgr.is_visible(61),
        f"obj_layer={layers_ui.object_layer(part_obj)} datum61_vis={reloaded_mgr.is_visible(61)}",
    )
    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    traceback.print_exc()
    failures.append("uncaught exception")
os._exit(1 if failures else 0)
