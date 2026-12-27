# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Measure + mass properties on a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_measure.py

Inertia tensor, principal moments/axes and radii of gyration against analytic
box/cylinder values; assembly roll-up over two bodies and over an App::Part
container; selection descriptors + inference on real sub-shapes. This grounds
Shape.MatrixOfInertia (about the centre of mass, unit density) on the host.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import commands, measure_core  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line.encode("ascii", "backslashreplace").decode(), flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(got, want, tol=1e-6):
    return got is not None and abs(got - want) <= tol * max(1.0, abs(want))


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def main():
    doc = App.newDocument("Measure")

    # Box 10x20x30: principal moments (unit density) 250000, 500000, 650000
    box = feature(doc, "Box", Part.makeBox(10, 20, 30))
    text, rows = commands.measure_bodies([box])
    row = rows[0]
    check([round(v) for v in row["principal_moments"]] == [250000, 500000, 650000],
          "box principal moments analytic", row["principal_moments"])
    check(close(abs(row["principal_axes"][0][2]), 1.0), "box smallest principal axis is z",
          row["principal_axes"])
    check(close(row["radii_of_gyration_mm"][0], math.sqrt(500 / 12)),
          "box radius of gyration analytic", row["radii_of_gyration_mm"])
    check("Principal moments" in text and "Radii of gyration" in text
          and "unit density" in text, "box report names inertia and unit density")

    # Cylinder r=5 h=20 along z: Iz = m r^2/2, Ix=Iy = m(3r^2+h^2)/12 at unit density
    cyl = feature(doc, "Cyl", Part.makeCylinder(5, 20))
    _text, rows = commands.measure_bodies([cyl])
    mass = math.pi * 25 * 20
    moments = sorted(rows[0]["principal_moments"])
    check(close(moments[0], mass * 25 / 2, 1e-9), "cylinder axial moment analytic", moments)
    check(close(moments[1], mass * 475 / 12, 1e-9) and close(moments[2], mass * 475 / 12, 1e-9),
          "cylinder transverse moments analytic", moments)
    check(close(abs(rows[0]["principal_axes"][0][2]), 1.0),
          "cylinder smallest principal axis is its axis", rows[0]["principal_axes"])

    # Assembly roll-up: two 10 mm cubes at x=0 and x=20 (centres 5 and 25)
    a = feature(doc, "CubeA", Part.makeBox(10, 10, 10))
    b = feature(doc, "CubeB", Part.makeBox(10, 10, 10, App.Vector(20, 0, 0)))
    text, rows = commands.measure_bodies([a, b])
    roll = commands.last_measure_rollup
    check(roll is not None and close(roll["com"][0], 15.0), "roll-up centre between cubes", roll)
    # Iyy about common centre, unit density: 2*(1000*200/12 + 1000*100)
    check(close(roll["inertia"][1][1], 2 * (1000 * 200 / 12 + 1000 * 100)),
          "roll-up inertia by parallel axis", roll["inertia"])
    check("Assembly roll-up (2 bodies)" in text, "roll-up reported")

    # An App::Part container expands to its solid components
    container = doc.addObject("App::Part", "Assembly")
    container.addObject(a)
    container.addObject(b)
    doc.recompute()
    _text, rows = commands.measure_bodies([container])
    check([r["object"] for r in rows] == ["CubeA", "CubeB"],
          "assembly container expands to components", rows)
    check(commands.last_measure_rollup is not None
          and close(commands.last_measure_rollup["com"][0], 15.0),
          "assembly container roll-up centre", commands.last_measure_rollup)

    # Multi-solid compound: no MatrixOfInertia on the host, composed from solids.
    # Two 10 mm cubes centres x=5/25: Iyy about x=15 is 2*(1000*200/12 + 1000*100).
    compound = feature(doc, "Compound",
                       Part.makeCompound([Part.makeBox(10, 10, 10),
                                          Part.makeBox(10, 10, 10, App.Vector(20, 0, 0))]))
    _text, rows = commands.measure_bodies([compound])
    check(close(rows[0]["inertia"][1][1], 2 * (1000 * 200 / 12 + 1000 * 100)),
          "compound inertia composed from solids", rows[0]["inertia"])

    # Descriptors + inference on real sub-shapes
    face = next(f for f in box.Shape.Faces
                if f.Surface.__class__.__name__ == "Plane" and close(f.CenterOfMass.z, 30))
    d = commands._descriptor(face)
    check(d["kind"] == "face" and d.get("normal") is not None, "planar face descriptor", d)
    vertex = Part.Vertex(5, 10, 45)
    rows = measure_core.infer([commands._descriptor(vertex), d])
    check(rows[0][0] == "Distance (point to plane)" and close(rows[0][1], 15.0),
          "point-to-plane inference on host shapes", rows)
    circle = Part.makeCircle(7)
    rows = measure_core.infer([commands._descriptor(circle)])
    check(rows[0] == ("Radius", 7.0, "mm") and rows[1] == ("Diameter", 14.0, "mm"),
          "circle radius/diameter inference", rows)
    solid_rows = measure_core.infer([commands._descriptor(box.Shape)])
    check(solid_rows[0] == ("Volume", 6000.0, "mm³"), "solid volume inference", solid_rows)

    for name in list(App.listDocuments()):
        App.closeDocument(name)


try:
    main()
except Exception:
    import traceback
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
