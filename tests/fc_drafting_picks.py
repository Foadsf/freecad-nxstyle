# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rapid Dimension, hole callouts and the auxiliary view on real drawings (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_drafting_picks.py

Prints one line per check, writes them to results.txt, exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import time
import traceback
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
from PySide import QtWidgets  # noqa: E402

sys.modules["FreeCADGui"] = types.SimpleNamespace()

from nxstyle import drafting_dim_core as core  # noqa: E402
from nxstyle import drafting_dim_ui as ui  # noqa: E402
from nxstyle import drafting_host as host  # noqa: E402
from nxstyle import hole_core  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def settle(view):
    """With a Qt application the hidden-line removal runs in a thread: let its result arrive."""
    for _ in range(200):
        APP.processEvents()
        if host.view_edges(view):
            return
        time.sleep(0.05)


def drawing(shape, direction=(0, 0, 1), xdirection=(1, 0, 0)):
    doc = App.newDocument("Sheet")
    doc.UndoMode = 1
    part = doc.addObject("Part::Feature", "Part")
    part.Shape = shape
    page = doc.addObject("TechDraw::DrawPage", "Page")
    page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source = [part]
    view.Direction, view.XDirection = App.Vector(*direction), App.Vector(*xdirection)
    view.X, view.Y = 150, 120
    doc.recompute()
    settle(view)
    return doc, page, view


def test_rapid_dimension_on_one_circle():
    plate = Part.makeBox(40, 30, 5).cut(Part.makeCylinder(4, 5, App.Vector(20, 15, 0)))
    _doc, page, view = drawing(plate)
    circle = next(f"Edge{i}" for i, e in host.view_edges(view) if host.is_circle_edge(e))
    said = []
    with mock.patch.object(ui, "_selection", lambda: (page, view, [circle], None)), \
            mock.patch.object(ui, "_prefs", lambda _page: core.normalize_prefs({})), \
            mock.patch.object(ui, "_run_dialog", lambda _d: True), \
            mock.patch.object(ui, "_warn", said.append):
        ui.DimensionCommand().Activated()
    made = [o for o in view.Document.Objects if o.isDerivedFrom("TechDraw::DrawViewDimension")]
    check(len(made) == 1 and made[0].Type == "Diameter", "Rapid Dimension on a circle makes its diameter",
          said or [o.Type for o in made])


def holes():
    """(Hole, its dialog parameters) for each kind of screw-standard cut."""
    for cut in ("ISO 4762", "ISO 10642"):
        doc = App.newDocument("Callout")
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
        hole.Threaded = True
        hole.ThreadType, hole.ThreadSize = "ISOMetricProfile", "M6x1.0"
        hole.Threaded = False
        hole.HoleCutType = cut
        hole.Depth = 12
        doc.recompute()
        yield cut, hole


def test_callout_states_a_standard_cut():
    for cut, hole in holes():
        lines = core.hole_callout_lines(hole_core.params_from_feature(hole))
        diameter = f"Ø{hole.HoleCutDiameter.Value:.2f}"
        second = lines[1] if len(lines) > 1 else ""
        if cut == "ISO 4762":
            want = f"⌴ {diameter} ↧{hole.HoleCutDepth.Value:.2f}"
        else:
            want = f"⌵ {diameter} x {hole.HoleCutCountersinkAngle.Value:.0f}°"
        check(second == want, f"the callout states the {cut} cut", (lines, want))
        hole.Tapered, hole.TaperedAngle = True, 88
        lines = core.hole_callout_lines(hole_core.params_from_feature(hole))
        check(want in lines and "Taper 2.0°" in lines, f"a tapered hole keeps its {cut} cut", lines)


def test_auxiliary_view_looks_at_its_edge():
    """A wedge whose slope is on the right, then on the left: the view must come from that side."""
    for side in (1, -1):
        points = [App.Vector(side * x, 0, z) for x, z in ((0, 0), (40, 0), (20, 30), (0, 30))]
        wedge = Part.Face(Part.makePolygon(points + points[:1])).extrude(App.Vector(0, 10, 0))
        _doc, _page, view = drawing(wedge, (0, -1, 0), (1, 0, 0))
        slope = next(i for i, _e in host.view_edges(view)
                     if all(abs(c) > 1e-6 for c in host.edge_paper_direction(view, i)))
        aux = host.auxiliary_view(view, f"Edge{slope}")
        check(aux.Direction.x * side > 0.5 and aux.Direction.z > 0.3,
              f"the auxiliary view looks from the {'right' if side > 0 else 'left'}", aux.Direction)


def main():
    for test in (test_rapid_dimension_on_one_circle, test_callout_states_a_standard_cut,
                 test_auxiliary_view_looks_at_its_edge):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_drafting_picks.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
