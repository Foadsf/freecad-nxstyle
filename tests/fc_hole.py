# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Hole dialog's tapered form on a real PartDesign::Hole (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_hole.py

The dialog's Taper Angle is measured from the hole's axis; FreeCAD's TaperedAngle is measured from the face, so
90 is cylindrical and 88 narrows by 2 degrees a side. Prints one line per check, writes them to results.txt,
exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import hole_core  # noqa: E402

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


def drilled():
    """A 30 x 30 x 20 block in a Body, a circle on its top face, and a Hole not yet set."""
    doc = App.newDocument("Hole")
    body = doc.addObject("PartDesign::Body", "Body")
    stock = doc.addObject("Part::Box", "Stock")
    stock.Length, stock.Width, stock.Height = 30, 30, 20
    body.BaseFeature = stock
    sketch = body.newObject("Sketcher::SketchObject", "Sketch")
    sketch.Placement.Base = App.Vector(0, 0, 20)
    sketch.addGeometry(Part.Circle(App.Vector(15, 15, 0), App.Vector(0, 0, 1), 3))
    doc.recompute()
    hole = body.newObject("PartDesign::Hole", "Hole")
    hole.Profile = sketch
    return doc, hole


def removed(hole):
    return 30 * 30 * 20 - hole.Shape.Volume


def frustum(top, half_angle, depth):
    bottom = top - depth * math.tan(math.radians(half_angle))
    return math.pi * depth / 3 * (top * top + top * bottom + bottom * bottom)


def test_dialog_taper_builds():
    doc, hole = drilled()
    params = {"form": "tapered", "diameter": 6.0, "depth": 12.0, "drill_point": "flat"}
    half = hole_core.DEFAULTS["tapered_angle"]
    check(hole_core.validate(params) == [], "the default tapered hole is accepted")
    hole_core.apply_to_feature(hole, params)
    doc.recompute()
    status = hole.getStatusString()
    check(status == "Valid", "the default tapered hole builds", status)
    want = frustum(3.0, half, 12.0)
    check(abs(removed(hole) - want) < 0.01, "it narrows by the Taper Angle a side", (removed(hole), want))


def test_stock_taper_is_read_and_kept():
    for stock_angle, half in ((88.0, 2.0), (92.0, -2.0), (30.0, 60.0)):
        doc, hole = drilled()
        hole.Diameter, hole.Depth, hole.DrillPoint = 40 if half > 45 else 6, 12 if half < 45 else 3, "Flat"
        hole.Tapered = True
        hole.TaperedAngle = stock_angle
        doc.recompute()
        params = hole_core.params_from_feature(hole)
        check(abs(params["tapered_angle"] - half) < 1e-6, f"a stock {stock_angle} degree hole reads as {half}",
              params["tapered_angle"])
        check(hole_core.validate(params) == [], f"a stock {stock_angle} degree hole can be edited",
              hole_core.validate(params))
        hole_core.apply_to_feature(hole, params)
        check(abs(hole.TaperedAngle.Value - stock_angle) < 1e-6, f"OK leaves its {stock_angle} degrees",
              hole.TaperedAngle.Value)


def main():
    for test in (test_dialog_taper_builds, test_stock_taper_is_read_and_kept):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_hole.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
