# SPDX-License-Identifier: LGPL-2.1-or-later
"""The sketch dimension dialog and Project Curve on a real sketch (run with freecadcmd; not part of the unit
tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_dimension.py

The dialog is the real one, offscreen; only the main window it floats over is stood in for. Prints one line per
check, writes them to results.txt, exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback
import types
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402
from PySide import QtWidgets  # noqa: E402

sys.modules["FreeCADGui"] = types.SimpleNamespace(getMainWindow=lambda: None)

from nxstyle import sketch_parity_host as host  # noqa: E402
from nxstyle import sketch_parity_ui as ui  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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


def line(sketch, a, b):
    return sketch.addGeometry(Part.LineSegment(App.Vector(*a, 0), App.Vector(*b, 0)))


def three_lines():
    """Three separate lines, each with its length dimensioned: 10, 20, 30."""
    doc = App.newDocument("Dims")
    doc.UndoMode = 1
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    for i, length in enumerate((10, 20, 30)):
        geo = line(sketch, (0, 20 * i + 5), (length, 20 * i + 5))
        sketch.addConstraint(Sketcher.Constraint("Distance", geo, length))
    doc.recompute()
    return doc, sketch


def lengths(sketch):
    return {c.First: round(c.Value, 6) for c in sketch.Constraints}


def set_value(dialog, value):
    real = dialog.widget.values
    dialog.widget.values = lambda: dict(real(), value=value, scale_first=False)


def test_ok_after_an_earlier_relation_is_deleted():
    doc, sketch = three_lines()
    dialog = ui.open_dimension_dialog(sketch, 1)
    set_value(dialog, 25.0)
    sketch.delConstraint(0)
    dialog.accept()
    check(lengths(sketch) == {1: 25.0, 2: 30.0}, "OK edits the dimension it was opened on", lengths(sketch))


def test_ok_after_the_dimension_is_deleted():
    doc, sketch = three_lines()
    dialog = ui.open_dimension_dialog(sketch, 1)
    set_value(dialog, 25.0)
    sketch.delConstraint(1)
    dialog.accept()
    check(lengths(sketch) == {0: 10.0, 2: 30.0}, "OK with its dimension gone changes nothing", lengths(sketch))
    dialog.reject()


def test_cancel_after_an_earlier_relation_is_deleted():
    doc, sketch = three_lines()
    dialog = ui.open_dimension_dialog(sketch, 1, created=True)
    sketch.delConstraint(0)
    dialog.reject()
    check(lengths(sketch) == {2: 30.0}, "Cancel removes the dimension it created", lengths(sketch))


def test_a_second_rapid_dimension_over_an_open_one():
    doc = App.newDocument("Rapid")
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    first, second = line(sketch, (0, 0), (10, 0)), line(sketch, (0, 20), (15, 20))
    doc.recompute()
    with mock.patch.object(ui, "_selection_picks", lambda _sk: (None, [(first, "line")], [first])):
        ui.rapid_dimension(sketch)
    with mock.patch.object(ui, "_selection_picks", lambda _sk: (None, [(second, "line")], [second])):
        dialog = ui.rapid_dimension(sketch)
    check(lengths(sketch) == {second: 15.0}, "the second dimension is the one left", lengths(sketch))
    set_value(dialog, 18.0)
    dialog.accept()
    check(lengths(sketch) == {second: 18.0}, "and the one its dialog edits", lengths(sketch))


def test_picking_another_dimension_over_a_just_created_one():
    doc, sketch = three_lines()
    geo = line(sketch, (0, 70), (40, 70))
    doc.recompute()
    with mock.patch.object(ui, "_selection_picks", lambda _sk: (None, [(geo, "line")], [geo])):
        ui.rapid_dimension(sketch)
    with mock.patch.object(ui, "_selection_picks", lambda _sk: (1, [], [])):
        dialog = ui.rapid_dimension(sketch)
    set_value(dialog, 22.0)
    dialog.accept()
    check(lengths(sketch) == {0: 10.0, 1: 22.0, 2: 30.0}, "the picked dimension is edited", lengths(sketch))


def test_angle_keeps_the_lines_where_they_are():
    """Every order and drawing direction of two lines: a new angle dimension moves nothing."""
    ends = {"clockwise": [((0, 0), (10, 0)), ((0, 0), (5, -8.66))],
            "anticlockwise": [((0, 0), (10, 0)), ((0, 0), (5, 8.66))],
            "drawn towards the corner": [((10, 0), (0, 0)), ((0, 0), (5, 8.66))],
            "obtuse, clockwise": [((0, 0), (10, 0)), ((0, 0), (-7, -7))]}
    for name, lines in ends.items():
        doc = App.newDocument("Angle")
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        a, b = (line(sketch, *pair) for pair in lines)
        doc.recompute()
        before = [(p.StartPoint, p.EndPoint) for p in sketch.Geometry]
        host.create_dimension(sketch, ("Angle", a, b))
        after = [(p.StartPoint, p.EndPoint) for p in sketch.Geometry]
        moved = max((x - y).Length for old, new in zip(before, after) for x, y in zip(old, new))
        value = math.degrees(abs(sketch.Constraints[0].Value))
        check(moved < 1e-6, f"angle, {name}: the lines stay", (moved, value))


def test_project_curve_is_all_or_nothing():
    doc = App.newDocument("Project")
    doc.UndoMode = 1
    doc.addObject("Part::Box", "Box")
    sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
    doc.recompute()
    picks = [("Box", "Edge1", "edge 1"), ("Box", "Edge99", "no such edge")]
    widget_values = {"defining": False, "intersection": False, "region_copy": False, "selected": []}
    with mock.patch.object(ui, "_edited_sketch", lambda: sketch), \
            mock.patch.object(ui, "_project_selection", lambda _sk: picks):
        dialog = ui.open_project_curve()
        dialog.widget.values = lambda: widget_values
        dialog.accept()
    check(host.external_count(sketch) == 0, "a later edge failing leaves none projected",
          host.external_count(sketch))


def test_project_curve_picks_while_its_dialog_is_open():
    """With nothing selected the dialog starts the host's pick tool (a click on the model does nothing without it).
    The tool is stood in for by the projection it makes; OK applies the dialog's options, Cancel leaves nothing."""
    def session(options, end, picks=("Edge6", "Edge10")):        # lines in the sketch; an upright edge is a point
        doc = App.newDocument("Pick")
        doc.UndoMode = 1
        doc.addObject("Part::Box", "Box")
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
        doc.recompute()
        sketch.addExternal("Box", "Edge2")                       # projected before: must stay as it is
        started, stopped = [], []
        with mock.patch.object(ui, "_edited_sketch", lambda: sketch), \
                mock.patch.object(ui, "_project_selection", lambda _sk: []), \
                mock.patch.object(ui, "refresh_relations", lambda: None), \
                mock.patch.object(ui, "_start_project_tool", lambda _sk, defining: started.append(defining) or True), \
                mock.patch.object(ui, "_stop_project_tool", lambda: stopped.append(True)):
            dialog = ui.open_project_curve()
            running = len(started)
            for edge in picks:
                sketch.addExternal("Box", edge, True, False)     # as FreeCAD's tool leaves it: defining
            values = dict({"defining": False, "intersection": False, "region_copy": False}, **options)
            dialog.widget.values = lambda: values
            getattr(dialog, end)()
            state = (host.external_links(sketch), host.external_defining_map(sketch), len(sketch.Geometry),
                     dialog.isVisible(), running, len(started), bool(stopped))
            dialog.on_cancel = None
            dialog.reject()
        App.closeDocument(doc.Name)
        return state
    links = lambda *names: [("Box", name) for name in names]                            # noqa: E731
    got = session({}, "accept")
    check(got == (links("Edge2", "Edge6", "Edge10"), {0: False, 1: False, 2: False}, 0, False, 1, 1, True),
          "two edges picked, OK: both stay, as reference curves", got)
    got = session({"defining": True}, "accept")
    check(got[0] == links("Edge2", "Edge6", "Edge10") and got[1] == {0: False, 1: True, 2: True},
          "Defining chosen: only the picked curves become defining", got)
    got = session({"region_copy": True}, "accept")
    check(got[0] == links("Edge2", "Edge6", "Edge10") and got[2] == 2, "a region copy for each picked curve", got)
    got = session({}, "reject")
    check(got[0] == links("Edge2") and got[1] == {0: False}, "Cancel takes the picked curves back, not the older one", got)
    got = session({}, "accept", picks=())
    check(got[0] == links("Edge2") and got[3] and got[5] == 2, "OK with nothing picked keeps the dialog and the tool", got)


def test_the_tutorials_project_curve_step_knows_which_edge_came():
    """Tutorial E's step on a sketch that already refers to the solid: ExternalGeometry then gains no entry."""
    from nxstyle import tutorial
    for name, clicked, want in (("the right edge", "Edge2", tutorial.SAME), ("another edge", "Edge3", tutorial.DIFFERS),
                                ("nothing", None, tutorial.DIFFERS)):
        for linked in ((), ("Edge1",)):
            doc = App.newDocument("Step")
            box = doc.addObject("Part::Box", "Box")
            sketch = doc.addObject("Sketcher::SketchObject", "Sketch")
            doc.recompute()
            for sub in linked:
                sketch.addExternal(box.Name, sub)
            steps = []
            replay = types.SimpleNamespace(
                click_ribbon=lambda _n: (None, ""), nav=lambda: types.SimpleNamespace(sketch_tool_active=lambda: True),
                screen_point=lambda _s, *_p: None, mb2_click=lambda _p: None, step=lambda *a: steps.append(a),
                mb1_click=lambda _p, s=sketch, c=clicked: c and s.addExternal("Box", c),
                end_project_curve=lambda: None, ext_count=lambda s: tutorial.Replay.ext_count(None, s))
            geo = tutorial.Replay.project_edge(replay, sketch, box, "Edge2", (0, 0), (1, 1), "Project Curve")
            doc.recompute()
            made = host.external_links(sketch)
            check(steps[0][2] == want and sorted(made) == sorted(("Box", s) for s in (*linked, "Edge2"))
                  and geo == -3 - len(linked) and host.external_count(sketch) == len(linked) + 1,
                  f"the tutorial's Project Curve, {name} clicked, {len(linked)} projected before", (steps[0][2:], made, geo))
            App.closeDocument(doc.Name)


def main():
    for test in (test_project_curve_picks_while_its_dialog_is_open,
                 test_the_tutorials_project_curve_step_knows_which_edge_came,
                 test_ok_after_an_earlier_relation_is_deleted, test_ok_after_the_dimension_is_deleted,
                 test_cancel_after_an_earlier_relation_is_deleted, test_a_second_rapid_dimension_over_an_open_one,
                 test_picking_another_dimension_over_a_just_created_one,
                 test_angle_keeps_the_lines_where_they_are, test_project_curve_is_all_or_nothing):
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())


try:
    main()
except BaseException:
    check(False, "fc_dimension.py ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
