# SPDX-License-Identifier: LGPL-2.1-or-later
"""Topology optimization in a real FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_topopt.py

Example plate -> rasterise -> SIMP run -> volume-matched extraction -> STEP
export gated on reopen-and-verify (validity, single solid, volume drift, bore
fidelity) -> result body with stored parameters -> Edit Parameters round-trip
of the stored state. Prints one line per check, writes them to results.txt,
exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import topopt_core as core  # noqa: E402
from nxstyle import topopt_fc as tfc  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def main():
    doc = App.newDocument("TopoptCheck")
    plate = tfc.make_example_plate(doc)
    frame = tfc.PlateFrame(plate.Shape)
    check(abs(frame.length_u - 120.0) < 1e-9 and abs(frame.thickness - 8.0) < 1e-9,
          "plate frame from bounding box", f"{frame.length_u}x{frame.length_v}x{frame.thickness}")
    names = tfc.bore_face_names(plate, frame)
    check(len(names) == 3, "three through-bores detected", str(names))
    fixed = [(plate.Name, names[0]), (plate.Name, names[1])]
    loads = [(plate.Name, names[2])]
    params = dict(tfc.DEFAULT_PARAMS, iterations=70, cells=48)
    problem, frame, bores, info = tfc.build_problem(doc, plate.Name, fixed, loads, params)
    check(info["fixed_nodes"] > 0 and info["load_nodes"] > 0,
          "bore-rim BC mapping found nodes",
          f"fixed {info['fixed_nodes']}, load {info['load_nodes']}")
    check(int(problem.passive_solid.sum()) > 0, "protected collars are passive solid",
          f"{int(problem.passive_solid.sum())} cells")

    previews = []
    result = core.solve(problem, callback=lambda i: previews.append(i["iteration"]) or True)
    from nxstyle.topopt_ui import editable
    check(len(previews) == result.iterations, "live callback per iteration",
          f"{len(previews)} callbacks")
    check(result.compliance < 0.4 * result.history[0]["compliance"],
          "compliance far below uniform start",
          f"{result.history[0]['compliance']:,.4g} -> {result.compliance:,.4g} N*mm")
    check(abs(result.volfrac - params["volfrac"]) < 2e-3, "volume fraction met",
          f"{result.volfrac:.4f} vs {params['volfrac']}")
    check(result.checkerboard == 0.0, "no checkerboarding", f"{result.checkerboard}")

    shape, report = tfc.extract_solid(result, frame, bores, info)
    check(shape.isValid() and len(shape.Solids) == 1, "extracted single valid solid")
    check(abs(report["volume_drift"]) < 0.03, "extraction volume drift within 3%",
          f"{report['volume_drift']:+.2%}")
    outside = shape.cut(plate.Shape).Volume
    check(outside < 1e-3, "nothing sticks out of the plate", f"{outside:.4f} mm3")
    for bore in bores:
        rim = Part.makeCylinder(bore["radius"] + 2.0, 8.0, frame.point(bore["u"], bore["v"])).cut(
            Part.makeCylinder(bore["radius"], 8.0, frame.point(bore["u"], bore["v"])))
        check(abs(shape.common(rim).Volume / rim.Volume - 1) < 1e-6, "the wall of a bore is whole", str(bore))

    step_path = os.path.join(OUT, "topopt-result.step")
    checks = tfc.verify_step(shape, step_path, frame, bores,
                             report["density_volume_mm3"])
    check(checks["passed"] and os.path.getsize(step_path) > 0,
          "STEP reopen-and-verify gate", f"drift {checks['volume_drift']:+.2%}, "
          f"bore errors {checks['bore_errors_mm']}")
    size = os.path.getsize(step_path)
    try:
        tfc.verify_step(shape, step_path, frame, bores, 2 * report["density_volume_mm3"])
        check(False, "a STEP file that fails its check is refused")
    except core.TopoptError as exc:
        check("drift" in str(exc) and os.path.getsize(step_path) == size
              and not [n for n in os.listdir(OUT) if "unverified" in n],
              "a STEP file that fails its check is refused, and the one there before stays", str(exc))

    obj = tfc.store_result(doc, shape, params, plate.Name, fixed, loads, result, report)
    stored = editable(obj)
    check(stored is not None and stored["domain"] == plate.Name
          and stored["params"]["volfrac"] == params["volfrac"],
          "result body stores its parameters for Edit Parameters")
    check(abs(obj.TopoptCompliance - result.compliance) < 1e-9,
          "compliance recorded on the result body")

    # refusals are named, not silent
    try:
        tfc.build_problem(doc, plate.Name, [], loads, params)
        check(False, "empty fixed collector refused")
    except core.TopoptError as exc:
        check("lock" in str(exc), "empty fixed collector refused", str(exc))
    try:
        block = doc.addObject("Part::Feature", "Block")
        block.Shape = Part.makeBox(40, 40, 40)
        tfc.PlateFrame(block.Shape)
        check(False, "non-plate solid refused")
    except core.TopoptError as exc:
        check("plate" in str(exc), "non-plate solid refused", str(exc))
    more(doc, plate, fixed, loads, params)


def refused(word, what, call):
    try:
        call()
        check(False, what, "accepted")
    except core.TopoptError as exc:
        check(word in str(exc), what, str(exc))


def more(doc, plate, fixed, loads, params):
    """The plate is what it says it is, and all of the force arrives."""
    def solid(name, shape):
        o = doc.addObject("Part::Feature", name)
        o.Shape = shape
        return o

    # a face, an edge along the thickness and an edge around the plate all find their nodes
    left = [f"Face{i}" for i, f in enumerate(plate.Shape.Faces, 1) if f.BoundBox.XMax < 1e-6]
    rim = [f"Edge{i}" for i, e in enumerate(plate.Shape.Edges, 1)
           if e.BoundBox.XMax < 1e-6 and e.BoundBox.YLength > 1]
    counts = [tfc.build_problem(doc, plate.Name, [(plate.Name, n)], loads, params)[3]["fixed_nodes"]
              for n in left + rim]
    check(len(counts) == 3 and len(set(counts)) == 1 and counts[0] > 20,
          "a narrow face and the edges around it lock the same nodes", str(counts))
    top = next(f"Face{i}" for i, f in enumerate(plate.Shape.Faces, 1) if f.BoundBox.ZMin > 7.9)
    refused("flat side", "a flat side of the plate is refused as a place to lock",
            lambda: tfc.build_problem(doc, plate.Name, [(plate.Name, top)], loads, params))
    refused("locked in the direction", "a load on locked faces is refused",
            lambda: tfc.build_problem(doc, plate.Name, fixed, fixed, params))
    for cells in (24, 36, 60):
        problem = tfc.build_problem(doc, plate.Name, fixed, loads, dict(params, cells=cells))[0]
        acting = float(problem.load_cases[0][0][core._Solver(problem).free].sum())
        check(abs(acting + 4000.0) < 1e-6, f"all of the force arrives at {cells} cells", acting)

    # rounded corners and rims are no bores; steps and tilts are no plates
    corners = [e for e in plate.Shape.Edges if e.Length == 8.0 and type(e.Curve).__name__ == "Line"
               and min(abs(e.BoundBox.XMin), abs(e.BoundBox.XMin - 120)) < 1e-6]
    rounded = plate.Shape.makeFillet(10.0, corners)
    frame = tfc.PlateFrame(rounded)
    check(len(corners) == 4 and len(tfc.detect_bores(rounded, frame)) == 3, "rounded corners are not taken for bores",
          str(tfc.detect_bores(rounded, frame)))
    disc = Part.makeCylinder(40, 6).cut(Part.makeCylinder(8, 6))
    check([round(b["radius"], 6) for b in tfc.detect_bores(disc, tfc.PlateFrame(disc))] == [8.0],
          "the rim of a disc is not taken for a bore")
    tilted = Part.makeBox(120, 80, 8)
    tilted.rotate(App.Vector(), App.Vector(0, 1, 0), 3)
    stepped = Part.makeBox(120, 80, 8).cut(Part.makeBox(60, 80, 3.5, App.Vector(60, 0, 4.5)))
    for name, shape in (("tilted", tilted), ("stepped", stepped)):
        refused("one thickness", f"a {name} plate is refused",
                lambda s=shape: tfc.section(s, tfc.PlateFrame(s)))

    # an outline with a slope and a hole, standing upright, moved by its body
    profile = Part.makePolygon([App.Vector(*p) for p in ((0, 0, 0), (100, 0, 0), (100, 30, 0), (40, 70, 0), (0, 70, 0),
                                                         (0, 0, 0))])
    upright = Part.Face(profile).extrude(App.Vector(0, 0, 6)).cut(
        Part.makeCylinder(9, 6, App.Vector(25, 40, 0)))
    upright.rotate(App.Vector(), App.Vector(1, 0, 0), 90)
    upright.translate(App.Vector(500, 20, -30))
    frame = tfc.PlateFrame(upright)
    _nu, _nv, hu, hv, mask = tfc.rasterize(upright, frame, 100)
    check(abs(mask.sum() * hu * hv * frame.thickness / upright.Volume - 1) < 0.005,
          "the cells of a sloping outline add up to its volume", mask.sum() * hu * hv * frame.thickness / upright.Volume)
    points, triangles = tfc.preview_mesh(frame, {"nelu": 10, "nelv": 7, "hu": 10.0, "hv": 10.0})
    import numpy as np
    a, b, c = (points[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    outward = ((a + b + c) / 3 - np.array(tuple(upright.BoundBox.Center)))[:, frame.w_axis] * normals[:, frame.w_axis]
    check(len(triangles) == 280 and outward.min() > 0, "the colours lie on both sides of the plate, facing out")

    body = doc.addObject("PartDesign::Body", "Body")
    feature = body.newObject("PartDesign::AdditiveBox", "Box")
    feature.Length, feature.Width, feature.Height = 90, 60, 5
    body.Placement.Base = App.Vector(0, 0, 200)
    doc.recompute()
    target = tfc.plate(doc, (body.Name, ""))
    check(abs(target.shape.BoundBox.ZMin - 200) < 1e-6 and abs(tfc.PlateFrame(target.shape).origin.z - 200) < 1e-6,
          "a body is taken where it stands in the model")


try:
    main()
except Exception:
    traceback.print_exc()
    check(False, "fc_topopt completed without exception", traceback.format_exc(limit=3))

print(f"{'FAIL' if failures else 'PASS'} fc_topopt: {len(failures)} failure(s)")
os._exit(1 if failures else 0)
