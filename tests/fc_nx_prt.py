# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native NX .prt import & NX Tube in a real FreeCAD kernel (freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_nx_prt.py

Verifies bottom-up OCCT solid construction from a synthetic SPLMSSTR v6 .prt
carrying a Parasolid X_B cube against a pure-Python divergence-theorem volume
oracle, verifies a perturbed vertex fails instead of silently sewing, and
verifies solid and hollow Tube sweeps against analytical cylinder/annulus volumes.
"""

import io
import math
import os
from pathlib import Path
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
sys.path.insert(0, HERE)

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import nx_prt_core as core, nx_prt_import, nx_prt_occt as occt, tube_ui  # noqa: E402
import test_nx_prt as synth  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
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
    with tempfile.TemporaryDirectory() as tmp:
        sch_path = Path(tmp) / "sch_99999.sch_txt"
        sch_path.write_text(synth.SCHEMA_TEXT, encoding="utf-8")

        xb = synth.build_synthetic_cube_xb(0.025)  # 25 mm cube -> 15625 mm^3
        prt_path = Path(tmp) / "synthetic_cube.prt"
        prt_path.write_bytes(synth.build_synthetic_prt(xb))

        # Independent pure-Python oracle before OCCT runs
        schema = core.parse_text_schema(io.StringIO(synth.SCHEMA_TEXT))
        oracle_vol = core.planar_volume_oracle(
            core.build_entity_graph(core.decode_xb_records(io.BytesIO(xb), schema)),
            scale=1000.0,
        )

        # Native FreeCAD open() hook: wraps decoded solid in an editable PartDesign Body
        doc = nx_prt_import.open(str(prt_path), schema_path=str(sch_path))
        bodies = [o for o in doc.Objects if o.TypeId == "PartDesign::Body"]
        check(
            len(bodies) == 1 and bodies[0].BaseFeature is not None,
            "native .prt open creates one editable PartDesign Body",
            len(bodies),
        )
        solid = bodies[0].Shape.Solids[0]
        check(solid.isValid() and solid.Shells[0].isClosed(), "decoded solid is valid and closed")
        check(
            len(solid.Faces) == 6 and len(solid.Edges) == 12 and len(solid.Vertexes) == 8,
            "decoded topology counts match 6/12/8",
            (len(solid.Faces), len(solid.Edges), len(solid.Vertexes)),
        )
        vol_err = abs(solid.Volume - oracle_vol)
        check(vol_err < 1e-6, "OCCT volume matches pure-Python oracle", f"{solid.Volume:.6f} vs {oracle_vol:.6f}")
        check(
            getattr(bodies[0], "NXSourceFile", "") == "synthetic_cube.prt"
            and getattr(bodies[0], "NXContainerFormat", "") == "SPLMSSTR",
            "NX metadata properties attached",
        )
        App.closeDocument(doc.Name)

        # Negative control: perturbing one vertex off its plane must fail, never sew
        decoded = core.decode_xb_records(io.BytesIO(xb), schema)
        graph = core.build_entity_graph(decoded)
        graph._values[11]["pvec"] = (0.005, 0.005, 0.005)
        failed_as_required = False
        try:
            occt.build_solids(graph)
        except Exception:
            failed_as_required = True
        check(failed_as_required, "negative control: perturbed vertex refuses to build")

        # Real OCCT Tube sweep (solid and hollow)
        line_edge = Part.LineSegment(App.Vector(0, 0, 0), App.Vector(0, 0, 50)).toShape()
        rod = tube_ui.build_tube_shape([line_edge], outer_diameter=10.0, inner_diameter=0.0)
        want_rod = math.pi * 5.0 * 5.0 * 50.0
        check(
            rod.isValid() and abs(rod.Volume - want_rod) / want_rod < 1e-4,
            "Tube solid rod volume matches pi*R^2*L",
            f"{rod.Volume:.3f} vs {want_rod:.3f}",
        )
        pipe = tube_ui.build_tube_shape([line_edge], outer_diameter=10.0, inner_diameter=6.0)
        want_pipe = math.pi * (5.0 * 5.0 - 3.0 * 3.0) * 50.0
        check(
            pipe.isValid() and abs(pipe.Volume - want_pipe) / want_pipe < 1e-4,
            "Tube hollow pipe volume matches pi*(Ro^2-Ri^2)*L",
            f"{pipe.Volume:.3f} vs {want_pipe:.3f}",
        )

    print(f"{len(failures)} failed" if failures else "all passed", flush=True)


try:
    main()
except Exception:
    check(False, "unhandled", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
