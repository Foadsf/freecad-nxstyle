# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Measure Bodies on multi-solid compounds, in a real FreeCAD (run with freecadcmd; not part
of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_measure_compound.py

Regression check for the compound centre-of-mass crash: in FreeCAD 1.1.4 a
Part.Compound has CenterOfGravity, not CenterOfMass, so measuring an object
whose shape is a multi-solid compound raised AttributeError. Covers the
equal-size compound, an unequal compound (volume-weighted centre, so a plain
average of the solids' centres would fail), and the single-solid path.
Prints one line per check, writes them to results.txt, exits non-zero when
one fails.
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import commands  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:   # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(got, want, tol=1e-6):
    return got is not None and all(abs(g - w) <= tol for g, w in zip(got, want))


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def main():
    doc = App.newDocument("MeasureCompound")

    # Two 10 mm cubes at x=0 and x=20: volume 2000, centre (15, 5, 5).
    equal = feature(doc, "EqualCompound",
                    Part.makeCompound([Part.makeBox(10, 10, 10),
                                       Part.makeBox(10, 10, 10, App.Vector(20, 0, 0))]))
    text, rows = commands.measure_bodies([equal])
    check(len(rows) == 1, "multi-solid compound: one row, no crash", rows)
    if rows:
        check(abs(rows[0]["volume_mm3"] - 2000.0) <= 1e-6,
              "multi-solid compound: volume is both solids", rows[0]["volume_mm3"])
        check(abs(rows[0]["area_mm2"] - 1200.0) <= 1e-6,
              "multi-solid compound: area is both solids", rows[0]["area_mm2"])
        check(close(rows[0]["com"], (15.0, 5.0, 5.0)),
              "multi-solid compound: centre of mass between the cubes", rows[0]["com"])
    check("Centre of mass" in text, "multi-solid compound: report names the centre of mass", text)

    # 10 mm cube (1000 mm3, centre x=5) + 20x10x10 block at x=20 (2000 mm3,
    # centre x=30): volume-weighted centre x = (1000*5 + 2000*30)/3000.
    unequal = feature(doc, "UnequalCompound",
                      Part.makeCompound([Part.makeBox(10, 10, 10),
                                         Part.makeBox(20, 10, 10, App.Vector(20, 0, 0))]))
    _, rows = commands.measure_bodies([unequal])
    check(len(rows) == 1 and abs(rows[0]["volume_mm3"] - 3000.0) <= 1e-6,
          "unequal compound: volume is both solids", rows)
    if rows:
        check(close(rows[0]["com"], (65000.0 / 3000.0, 5.0, 5.0)),
              "unequal compound: centre of mass is volume-weighted, not averaged", rows[0]["com"])

    # Single-solid path unchanged.
    single = feature(doc, "Single", Part.makeBox(10, 10, 10))
    _, rows = commands.measure_bodies([single])
    check(len(rows) == 1 and abs(rows[0]["volume_mm3"] - 1000.0) <= 1e-6
          and close(rows[0]["com"], (5.0, 5.0, 5.0)),
          "single solid: volume and centre unchanged", rows)

    # Both together, and the empty selection.
    _, rows = commands.measure_bodies([equal, single])
    check([r["object"] for r in rows] == ["EqualCompound", "Single"],
          "compound and single measured together, in order", rows)
    text, rows = commands.measure_bodies([])
    check(rows == [] and "Select a solid body" in text,
          "empty selection: prompt, no rows", (text, rows))

    for d in list(App.listDocuments()):
        App.closeDocument(d)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    import traceback
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
