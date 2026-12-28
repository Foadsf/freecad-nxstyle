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

    step_path = os.path.join(OUT, "topopt-result.step")
    checks = tfc.verify_step(shape, step_path, frame, bores,
                             report["density_volume_mm3"])
    check(checks["passed"] and os.path.getsize(step_path) > 0,
          "STEP reopen-and-verify gate", f"drift {checks['volume_drift']:+.2%}, "
          f"bore errors {checks['bore_errors_mm']}")

    obj = tfc.store_result(doc, shape, params, plate.Name, fixed, loads, result, report)
    stored = tfc.stored_parameters(obj)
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
        import Part
        block.Shape = Part.makeBox(40, 40, 40)
        tfc.PlateFrame(block.Shape)
        check(False, "non-plate solid refused")
    except core.TopoptError as exc:
        check("plate" in str(exc), "non-plate solid refused", str(exc))


try:
    main()
except Exception:
    traceback.print_exc()
    check(False, "fc_topopt completed without exception", traceback.format_exc(limit=3))

print(f"{'FAIL' if failures else 'PASS'} fc_topopt: {len(failures)} failure(s)")
os._exit(1 if failures else 0)
