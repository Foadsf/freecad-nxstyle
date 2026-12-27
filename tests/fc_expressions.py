# SPDX-License-Identifier: LGPL-2.1-or-later
"""Expressions + Part Navigator host semantics (run with freecadcmd; not unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_expressions.py

Tranche 3 of the NX parity programme. Pins, on the real FreeCAD kernel, what the
Expressions dialog and NXStyle's Part Navigator rely on: the Expressions sheet as
storage with '=Expressions.name' driving a Pad, rename rewriting references,
circular / unit-mismatch / unit-symbol refusals leaving the document unchanged,
interpart links between saved parts, suppression by expression, and the navigator
operations (timeline rows, Make Current rollback, drag-reorder rewiring the
BaseFeature chain, a reorder the host cannot build refused with the history
unchanged, delete repairing the chain). Prints one line per check, writes them to
results.txt, exits non-zero when one fails.
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import expressions_host as host  # noqa: E402
from nxstyle import navigator_core as nav  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(a, b, tol=1e-6):
    return abs(a - b) < tol


def xy_plane(body):
    return next(f for f in body.Origin.OriginFeatures
                if getattr(f, "Role", "") == "XY_Plane")


def rect_sketch(body, name, w=10.0, offset=0.0):
    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(xy_plane(body), "")]
    sk.MapMode = "FlatFace"
    if offset:
        sk.AttachmentOffset = App.Placement(App.Vector(0, 0, offset), App.Rotation())
    pts = [App.Vector(0, 0, 0), App.Vector(w, 0, 0), App.Vector(w, w, 0),
           App.Vector(0, w, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
    return sk


def main():
    doc = App.newDocument("ExpressionsCheck")
    doc.UndoMode = 1
    sheet = host.ensure_sheet(doc)
    check(sheet.Name == "Expressions", "ensure_sheet creates the Expressions sheet",
          sheet.Name)

    body = doc.addObject("PartDesign::Body", "Body")
    sk = rect_sketch(body, "Sketch")
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = 10
    doc.recompute()
    check(close(body.Shape.Volume, 1000.0), "base pad volume", body.Shape.Volume)

    # create expressions through the staged-apply path the dialog uses
    staged = [{"name": "width", "formula": "40 mm", "cell": None},
              {"name": "derived", "formula": "width / 2", "cell": None},
              {"name": "flag", "formula": "1", "cell": None}]
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(ok, "apply creates width/derived/flag", problems)
    rows = {r["name"]: r for r in host.read_rows(sheet)}
    check(rows["width"]["value"] == "40 mm" and rows["width"]["unit"] == "Length",
          "value/unit read back through the host quantity system", rows.get("width"))
    check(rows["derived"]["value"] == "20 mm", "derived expression evaluates",
          rows.get("derived"))

    pad.setExpression("Length", "Expressions.width")
    doc.recompute()
    check(close(pad.Length.Value, 40.0) and close(body.Shape.Volume, 4000.0),
          "=Expressions.width drives the Pad length", (pad.Length, body.Shape.Volume))
    bindings = host.driven_bindings(doc, sheet)
    check(("Pad", "Length", "Expressions.width") in bindings,
          "driven dimension found for p-naming", bindings)

    # edit through staging: the driven geometry follows
    staged = [dict(r, cell=r["cell"]) for r in host.read_rows(sheet)]
    for r in staged:
        if r["name"] == "width":
            r["formula"] = "15 mm"
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(ok and close(pad.Length.Value, 15.0), "editing width drives the Pad",
          (problems, pad.Length))

    # rename: host rewrites the binding and the sheet formula
    staged = [dict(r) for r in host.read_rows(sheet)]
    for r in staged:
        if r["name"] == "width":
            r["name"] = "breadth"
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(ok and pad.ExpressionEngine == [("Length", "Expressions.breadth")],
          "rename rewrites ExpressionEngine references", (problems, pad.ExpressionEngine))
    check(close(sheet.derived.Value, 7.5), "rename rewrites sheet formulas", sheet.derived)

    # refusals leave the document unchanged
    before = (sheet.getContents(sheet.getCellFromAlias("breadth")), pad.Length.Value,
              list(doc.UndoNames))
    staged = [dict(r) for r in host.read_rows(sheet)]
    for r in staged:
        if r["name"] == "breadth":
            r["formula"] = "derived + 1 mm"          # circular: derived = breadth / 2
    problems = host.validate_staged(doc, sheet, staged)
    check(any("circular" in p for p in problems), "circular definition refused", problems)
    ok, problems = host.apply_rows(doc, sheet, staged)
    after = (sheet.getContents(sheet.getCellFromAlias("breadth")), pad.Length.Value,
             list(doc.UndoNames))
    check(not ok and before == after, "circular apply aborted, document unchanged",
          (problems, before, after))

    staged = [dict(r) for r in host.read_rows(sheet)]
    for r in staged:
        if r["name"] == "breadth":
            r["formula"] = "40 mm + 5"               # unit mismatch
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(not ok and any("mismatch" in p.lower() or "unit" in p.lower() for p in problems),
          "unit mismatch refused in the host's words", problems)
    check(close(pad.Length.Value, 15.0), "unit mismatch left the Pad unchanged", pad.Length)

    staged = [dict(r) for r in host.read_rows(sheet)]
    staged.append({"name": "N", "formula": "5", "cell": None})
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(not ok and any("unit symbol" in p for p in problems),
          "unit-symbol name refused", problems)

    # an edit that leaves a driven feature failed is refused, not committed
    for what, edit in (
            ("deleting the expression that drives the Pad",
             lambda rows: [r for r in rows if r["name"] != "breadth"
                           and r["name"] != "derived"]),
            ("a value the Pad cannot build",
             lambda rows: [dict(r, formula="0 mm") if r["name"] == "breadth" else r
                           for r in rows])):
        before = (pad.Length.Value, body.Shape.Volume, list(doc.UndoNames))
        ok, problems = host.apply_rows(doc, sheet, edit(host.read_rows(sheet)))
        after = (pad.Length.Value, body.Shape.Volume, list(doc.UndoNames))
        check(not ok and any(p.startswith("Pad: ") for p in problems)
              and before == after and "Invalid" not in pad.State,
              what + " is refused and undone", (problems, before, after, pad.State))

    # second feature + suppression by expression
    sk2 = body.newObject("Sketcher::SketchObject", "Sketch2")
    sk2.AttachmentSupport = [(xy_plane(body), "")]
    sk2.MapMode = "FlatFace"
    sk2.AttachmentOffset = App.Placement(App.Vector(0, 0, 15), App.Rotation())
    sk2.addGeometry(Part.Circle(App.Vector(5, 5, 0), App.Vector(0, 0, 1), 2), False)
    boss = body.newObject("PartDesign::Pad", "Boss")
    boss.Profile = sk2
    boss.Length = 5
    doc.recompute()
    full = body.Shape.Volume
    ok, problems = host.set_suppression_expression(doc, boss, "Expressions.flag")
    check(ok and boss.Suppressed and body.Shape.Volume < full,
          "suppression by expression (flag=1 suppresses)", (problems, body.Shape.Volume))
    staged = [dict(r) for r in host.read_rows(sheet)]
    for r in staged:
        if r["name"] == "flag":
            r["formula"] = "0"
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(ok and not boss.Suppressed and close(body.Shape.Volume, full),
          "flag=0 unsuppresses through the expression", (problems, body.Shape.Volume))
    ok, problems = nav.toggle_suppress(doc, boss)
    check(not ok and "suppressed by expression" in problems[0],
          "navigator refuses manual toggle of an expression-driven feature", problems)
    ok, problems = host.set_suppression_expression(doc, boss, None)
    check(ok and not boss.Suppressed, "unbinding suppression keeps the state", problems)

    # navigator: timeline, dependencies, details
    rows = nav.timeline_rows(body)
    check([r["name"] for r in rows] == ["Sketch", "Pad", "Sketch2", "Boss"],
          "timeline rows in history order", [r["name"] for r in rows])
    check(rows[-1]["current"] and rows[-1]["type"] == "Extrude",
          "tip marked current with NX type name", rows[-1])
    parents, children = nav.dependencies(pad)
    check([p["name"] for p in parents] == ["Sketch", "Expressions"]
          or set(p["name"] for p in parents) == {"Sketch", "Expressions"},
          "dependencies: parents from OutList", parents)
    check([c["name"] for c in children] == ["Boss"],
          "dependencies: children from InList", children)
    details = {r[0]: r for r in nav.detail_rows(pad)}
    check(details.get("Length", (None, None, ""))[2] == "Expressions.breadth",
          "details show the driving expression", details.get("Length"))

    # Make Current rollback and back
    ok, problems = nav.make_current(doc, body, pad)
    check(ok and body.Tip is pad and close(body.Shape.Volume, 1500.0),
          "Make Current rolls back to the Pad", (problems, body.Shape.Volume))
    rows = {r["name"]: r for r in nav.timeline_rows(body)}
    check(rows["Boss"]["rolled_back"], "feature below the bar marked rolled back", rows["Boss"])
    ok, problems = nav.make_current(doc, body, boss)
    check(ok and close(body.Shape.Volume, full), "Make Current forward restores", problems)

    # drag-reorder: Boss before Pad (both build; chain rewired, tip object kept)
    order, problem = nav.plan_move(nav.timeline_rows(body), "Boss", "Pad", after=False)
    ok, problems = nav.apply_reorder(doc, body, order)
    check(ok and boss.BaseFeature is None and pad.BaseFeature is boss
          and body.Tip is pad and close(body.Shape.Volume, full),
          "reorder rewires the BaseFeature chain and the Tip follows the end", (problems, order, body.Shape.Volume))
    check([o.Name for o in body.Group] == ["Sketch2", "Boss", "Sketch", "Pad"],
          "reorder moves profile sketches with their features",
          [o.Name for o in body.Group])
    doc.undo()
    doc.recompute()
    check(pad.BaseFeature is None and boss.BaseFeature is pad,
          "reorder is one undo step", [o.Name for o in body.Group])

    # delete repairs the chain and the tip
    ok, problems = nav.delete_feature(doc, body, boss)
    check(ok and body.Tip is pad and doc.getObject("Boss") is None
          and doc.getObject("Sketch2") is not None,
          "delete repairs tip, keeps the sketch", problems)

    # interpart: another saved part's expression drives this one
    other = App.newDocument("OtherPart")
    other.UndoMode = 1
    other_sheet = host.ensure_sheet(other)
    ok, problems = host.apply_rows(other, other_sheet,
                                   [{"name": "other_len", "formula": "25 mm", "cell": None}])
    check(ok, "other part expression created", problems)
    staged = [dict(r) for r in host.read_rows(sheet)]
    staged.append({"name": "linked", "formula": "<<OtherPart>>#Expressions.other_len * 2",
                   "cell": None})
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(not ok and any("saved" in p for p in problems),
          "interpart link to an unsaved part refused with the reason", problems)
    tmp = tempfile.mkdtemp()
    other.saveAs(os.path.join(tmp, "other_part.FCStd"))
    doc.saveAs(os.path.join(tmp, "main_part.FCStd"))
    # after saving, the linked document's label is its file name
    staged = [dict(r) for r in host.read_rows(sheet)]
    staged.append({"name": "linked",
                   "formula": "<<other_part>>#Expressions.other_len * 2", "cell": None})
    ok, problems = host.apply_rows(doc, sheet, staged)
    check(ok and close(sheet.linked.Value, 50.0),
          "interpart expression evaluates across saved parts",
          (problems, getattr(sheet, "linked", None)))
    staged = [dict(r) for r in host.read_rows(other_sheet)]
    staged[0]["formula"] = "30 mm"
    ok, problems = host.apply_rows(other, other_sheet, staged)
    doc.recompute()
    check(ok and close(sheet.linked.Value, 60.0),
          "interpart value follows the other part", (problems, sheet.linked))

    App.closeDocument(other.Name)
    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    check(False, "fc_expressions completed without exception")
print(f"{'FAIL' if failures else 'PASS'} fc_expressions: {len(failures)} failure(s)")
os._exit(1 if failures else 0)
