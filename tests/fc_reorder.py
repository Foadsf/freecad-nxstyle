# SPDX-License-Identifier: LGPL-2.1-or-later
"""Drag-reorder in the Part Navigator on a real Body: where the Tip ends up (run with freecadcmd; not part of
the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_reorder.py

Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import navigator_core as nav  # noqa: E402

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


def history():
    """Pad, then a Fillet of one top edge, then a Hole through the top."""
    doc = App.newDocument("Reorder")
    doc.UndoMode = 1
    body = doc.addObject("PartDesign::Body", "Body")

    def sketch(name, z, shapes):
        s = body.newObject("Sketcher::SketchObject", name)
        s.Placement.Base = App.Vector(0, 0, z)
        for g in shapes:
            s.addGeometry(g)
        return s

    corners = [App.Vector(0, 0, 0), App.Vector(20, 0, 0), App.Vector(20, 20, 0), App.Vector(0, 20, 0)]
    base = sketch("Sketch", 0, [Part.LineSegment(a, b) for a, b in zip(corners, corners[1:] + corners[:1])])
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile, pad.Length = base, 10
    doc.recompute()
    fillet = body.newObject("PartDesign::Fillet", "Fillet")
    edge = 3         # a top edge the topological naming follows onto the Hole's shape
    fillet.Base, fillet.Radius = (pad, ["Edge%d" % edge]), 4
    doc.recompute()
    circle = sketch("Sketch2", 10, [Part.Circle(App.Vector(10, 10, 0), App.Vector(0, 0, 1), 3)])
    hole = body.newObject("PartDesign::Hole", "Hole")
    hole.Profile, hole.Diameter, hole.Depth, hole.DrillPoint = circle, 6, 5, "Flat"
    doc.recompute()
    return doc, body, pad, fillet, hole


def test_tip_follows_the_end():
    doc, body, _pad, fillet, hole = history()
    full = body.Shape.Volume
    order, _problem = nav.plan_move(nav.timeline_rows(body), "Hole", "Fillet", after=False)
    ok, problems = nav.apply_reorder(doc, body, order)
    check(ok, "the Hole moves above the Fillet", problems)
    check(body.Tip is fillet, "the Tip is the feature now last", body.Tip.Name)
    check(abs(body.Shape.Volume - full) < 1e-6, "the solid still has both", (body.Shape.Volume, full))
    doc.undo()
    doc.recompute()
    check(body.Tip is hole and abs(body.Shape.Volume - full) < 1e-6, "one undo step brings it back",
          body.Tip.Name)


def test_rollback_is_kept():
    doc, body, pad, _fillet, _hole = history()
    nav.make_current(doc, body, pad)
    order, _problem = nav.plan_move(nav.timeline_rows(body), "Hole", "Fillet", after=False)
    ok, problems = nav.apply_reorder(doc, body, order)
    check(ok and body.Tip is pad, "a Make Current position stays", (problems, body.Tip.Name))


def main():
    for test in (test_tip_follows_the_end, test_rollback_is_kept):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_reorder.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
