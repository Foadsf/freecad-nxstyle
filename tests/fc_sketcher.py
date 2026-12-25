# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketcher parity host semantics (run with freecadcmd; not unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_sketcher.py

Tranche 5 of the NX parity programme. Pins, on the real FreeCAD kernel:
dynamic-dimension scale-to-first-dimension (a drawn 10x5 profile dimensioned
20 wide becomes 20x10, proportions kept, one undo step), the Relations Browser
model against host constraints (driving/reference, redundant, DoF phrase,
delete/toggle), the dimension dialog apply path (method conversion, tolerance
storage, name, expression-driven value scaling the profile), Project Curve
reference-by-default vs defining (profile Shape membership), conversion
refusing while relations reference the projection, a region-boundary copy
extruding as a half-disc section, and Pattern Curve circular/general geometry.
Prints one line per check, writes them to results.txt, exits non-zero on failure.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402

from nxstyle import expressions_host  # noqa: E402
from nxstyle import sketch_parity_core as core  # noqa: E402
from nxstyle import sketch_parity_host as host  # noqa: E402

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


def make_sketch(body, name, z=0.0):
    sk = body.newObject("Sketcher::SketchObject", name)
    sk.AttachmentSupport = [(xy_plane(body), "")]
    sk.MapMode = "FlatFace"
    if z:
        sk.AttachmentOffset = App.Placement(App.Vector(0, 0, z), App.Rotation())
    return sk


def rect(body, name, w=10.0, h=5.0, origin_held=True):
    sk = make_sketch(body, name)
    pts = [(0, 0), (w, 0), (w, h), (0, h)]
    for i in range(4):
        a, b = pts[i], pts[(i + 1) % 4]
        sk.addGeometry(Part.LineSegment(App.Vector(*a, 0), App.Vector(*b, 0)), False)
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    sk.addConstraint(Sketcher.Constraint("Vertical", 1))
    sk.addConstraint(Sketcher.Constraint("Horizontal", 2))
    sk.addConstraint(Sketcher.Constraint("Vertical", 3))
    if origin_held:
        sk.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
    return sk


def extents(sk):
    xs, ys = [], []
    for g in sk.Geometry:
        for p in (getattr(g, "StartPoint", None), getattr(g, "EndPoint", None)):
            if p is not None:
                xs.append(p.x)
                ys.append(p.y)
    return max(xs) - min(xs), max(ys) - min(ys)


def main():
    doc = App.newDocument("SketcherCheck")
    doc.UndoMode = 1
    body = doc.addObject("PartDesign::Body", "Body")

    # ---- scale to first dimension: 10x5 drawn, 20 wide dimensioned -> 20x10
    sk = rect(body, "Profile")
    doc.recompute()
    undo_before = len(doc.UndoNames)
    report = host.create_dimension(
        sk, ("DistanceX", 0),
        {"type": "DistanceX", "method": "horizontal", "value": 20.0,
         "driving": True, "name": "width", "expression": "",
         "tolerance_type": "bilateral", "upper": 0.1, "lower": -0.05})
    w, h = extents(sk)
    check(close(w, 20.0) and close(h, 10.0),
          "first dimension scales the whole profile (10x5 -> 20x10)", (w, h, report))
    check(report.get("scaled") == 2.0, "scale factor reported", report)
    check(len(doc.UndoNames) == undo_before + 1,
          "create + dialog apply is one undo step", doc.UndoNames)
    values = host.dimension_values(sk, report["index"])
    check(values["name"] == "width" and values["tolerance_type"] == "bilateral"
          and close(values["upper"], 0.1),
          "name and tolerance stored beside the dimension", values)

    # second dimension does not scale: height 10 -> 8 distorts only height
    report2 = host.create_dimension(
        sk, ("DistanceY", 1),
        {"type": "DistanceY", "method": "vertical", "value": 8.0, "driving": True})
    w, h = extents(sk)
    check(report2.get("scaled") is None and close(w, 20.0) and close(h, 8.0),
          "second dimension does not scale", (w, h, report2))

    # ---- relations model vs host
    rows = host.constraint_rows(sk)
    dims = [r for r in rows if core.is_dimension(r["type"])]
    check(len(dims) == 2 and all(r["driving"] for r in dims),
          "relations model lists both driving dimensions", dims)
    status = host.dof_status(sk)
    check("under-constrained" in status["phrase"] or "fully constrained" in status["phrase"],
          "DoF status in NX phrasing", status)
    host.set_relation_driving(sk, dims[1]["index"], False)
    rows = host.constraint_rows(sk)
    check(not [r for r in rows if r["index"] == dims[1]["index"]][0]["driving"],
          "toggle to reference reaches the host", rows[dims[1]["index"]])
    host.set_relation_driving(sk, dims[1]["index"], True)

    # redundant relation surfaces in the model, delete removes it
    dup = sk.addConstraint(Sketcher.Constraint("Horizontal", 0))
    doc.recompute()
    rows = host.constraint_rows(sk)
    check(any(r["redundant"] or r["partially_redundant"] for r in rows),
          "redundant relation flagged in the model",
          [(r["index"], r["type"]) for r in rows if r["redundant"]])
    host.delete_relation(sk, dup)
    check(all(not r["redundant"] for r in host.constraint_rows(sk)),
          "delete from the browser removes the redundant relation")

    # ---- dimension dialog: method conversion radius -> diameter
    circ = make_sketch(body, "CircleSketch")
    circ.addGeometry(Part.Circle(App.Vector(30, 30, 0), App.Vector(0, 0, 1), 4), False)
    doc.recompute()
    rep = host.create_dimension(circ, ("Radius", 0),
                                {"type": "Radius", "method": "diameter",
                                 "value": 20.0, "driving": True})
    geo = circ.Geometry[0]
    check(circ.Constraints[rep["index"]].Type == "Diameter" and close(geo.Radius, 10.0),
          "method conversion radius->diameter with scale-to-first (R4 -> D20)",
          (circ.Constraints[rep["index"]].Type, geo.Radius, rep))

    # ---- expression-driven first dimension scales to the evaluated value
    sheet = expressions_host.ensure_sheet(doc)
    ok, problems = expressions_host.apply_rows(
        doc, sheet, [{"name": "plate_width", "formula": "30 mm", "cell": None}])
    check(ok, "expression created for the dimension dialog", problems)
    sk2 = rect(body, "ExprProfile", w=10.0, h=5.0)
    doc.recompute()
    rep = host.create_dimension(
        sk2, ("DistanceX", 0),
        {"type": "DistanceX", "method": "horizontal", "value": 10.0,
         "driving": True, "expression": "Expressions.plate_width"})
    w, h = extents(sk2)
    check(close(w, 30.0) and close(h, 15.0) and rep.get("scaled") == 3.0,
          "expression-driven first dimension scales the profile (10x5 -> 30x15)",
          (w, h, rep))
    check(host.dimension_values(sk2, rep["index"])["expression"]
          == "Expressions.plate_width",
          "expression binding reads back in the dialog values",
          host.dimension_values(sk2, rep["index"]))

    # reference + expression is refused before anything changes
    try:
        host.apply_dimension(sk2, rep["index"],
                             {"type": "DistanceX", "value": 30.0, "driving": False,
                              "expression": "Expressions.plate_width"})
        refused = False
    except ValueError:
        refused = True
    check(refused, "reference dimension with an expression is refused")

    # ---- Project Curve: reference by default, defining on request
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sk
    pad.Length = 3
    doc.recompute()
    check(not pad.Shape.isNull() and pad.Shape.Volume > 0, "base pad builds",
          pad.Shape.Volume if not pad.Shape.isNull() else None)
    top_edge = None
    for i, edge in enumerate(pad.Shape.Edges):
        pts = [v.Point for v in edge.Vertexes]
        if len(pts) == 2 and close(pts[0].z, 3.0) and close(pts[1].z, 3.0) \
                and close(pts[0].y, 0.0) and close(pts[1].y, 0.0):
            top_edge = f"Edge{i + 1}"
            break
    check(top_edge is not None, "found the pad's top front edge to project", top_edge)

    proj = make_sketch(body, "Projected", z=3.0)
    proj.addGeometry(Part.Circle(App.Vector(10, 0, 0), App.Vector(0, 0, 1), 4), False)
    doc.recompute()
    geo_id = host.project_curve(proj, "Pad", top_edge)   # reference by default
    doc.recompute()
    check(geo_id == -3 and len(proj.Shape.Edges) == 1,
          "projected curve is reference by default (not in the profile Shape)",
          (geo_id, len(proj.Shape.Edges), proj.ExternalGeometry))
    check(host.external_defining_map(proj) == {0: False},
          "defining map reads reference from the Shape", host.external_defining_map(proj))
    host.convert_projected(proj, 0, True)
    doc.recompute()
    check(len(proj.Shape.Edges) == 2 and host.external_defining_map(proj) == {0: True},
          "converting to defining joins the profile", len(proj.Shape.Edges))
    host.convert_projected(proj, 0, False)
    doc.recompute()
    check(len(proj.Shape.Edges) == 1, "converting back to reference leaves the profile")

    # conversion refuses while a relation references the projection
    proj.addConstraint(Sketcher.Constraint("PointOnObject", 0, 3, -3))
    doc.recompute()
    try:
        host.convert_projected(proj, 0, True)
        refused = False
    except ValueError as e:
        refused = "delete them" in str(e)
    check(refused, "conversion refuses while relations reference the projection")
    proj.delConstraint(len(proj.Constraints) - 1)
    doc.recompute()
    proj.addConstraint(Sketcher.Constraint("Radius", 0, 4.0))   # not on the projection
    doc.recompute()
    host.convert_projected(proj, 0, True)
    check(host.external_defining_map(proj) == {0: True},
          "an unrelated relation does not block conversion")

    # a second and third edge of the same solid: ExternalGeometry groups them
    many = make_sketch(body, "Many", z=3.0)
    top = [f"Edge{i}" for i, e in enumerate(pad.Shape.Edges, 1)
           if len(e.Vertexes) == 2 and all(close(v.Point.z, 3.0) for v in e.Vertexes)]
    ids = [host.project_curve(many, "Pad", name, defining=n == 1)
           for n, name in enumerate(top[:3])]
    check(ids == [-3, -4, -5] and host.external_count(many) == 3
          and host.external_defining_map(many) == {0: False, 1: True, 2: False},
          "several edges of one solid project one after another",
          (ids, host.external_defining_map(many), many.ExternalGeometry))
    host.set_defining(many, 2, True)
    host.set_defining(many, 1, False)
    check(host.external_defining_map(many) == {0: False, 1: False, 2: True},
          "each projected curve converts on its own", host.external_defining_map(many))

    # a cleared formula unbinds; a method change starts from the measured size
    sk3 = make_sketch(body, "Clear")
    sk3.addGeometry(Part.LineSegment(App.Vector(0, 0, 0), App.Vector(30, 40, 0)), False)
    doc.recompute()
    rep = host.create_dimension(sk3, ("Distance", 0))
    i = rep["index"]
    values = host.dimension_values(sk3, i)
    check(values["method_values"] == {"point_to_point": 50.0, "horizontal": 30.0,
                                      "vertical": 40.0},
          "each method offers its own measured value", values["method_values"])
    host.apply_dimension(sk3, i, dict(values, expression="60 mm", name="span"))
    check(close(sk3.Constraints[i].Value, 60.0), "formula drives the dimension",
          sk3.ExpressionEngine)
    host.apply_dimension(sk3, i, dict(host.dimension_values(sk3, i), expression="",
                                      value=45.0))
    check(not sk3.ExpressionEngine and close(sk3.Constraints[i].Value, 45.0),
          "a cleared formula unbinds and the typed value holds",
          (sk3.ExpressionEngine, sk3.Constraints[i].Value))

    # ---- region boundary copy: arc + projected chord extrudes as a half-disc
    region = make_sketch(body, "Region", z=3.0)
    host.project_curve(region, "Pad", top_edge)          # reference line y=0
    chord = host.region_boundary_copy(region, -3)
    region.addGeometry(
        Part.ArcOfCircle(Part.Circle(App.Vector(10, 0, 0), App.Vector(0, 0, 1), 10),
                         0, math.pi), False)
    # trim the chord copy to the arc ends by relation (coincident to arc ends)
    arc = len(region.Geometry) - 1
    region.addConstraint(Sketcher.Constraint("Coincident", arc, 1, chord, 2))
    region.addConstraint(Sketcher.Constraint("Coincident", arc, 2, chord, 1))
    doc.recompute()
    region.solve()
    wires = region.Shape.Wires
    check(any(w.isClosed() for w in wires),
          "region boundary copy plus arc forms a closed section wire",
          [(w.isClosed(), w.Length) for w in wires])

    # ---- Pattern Curve: circular and general geometry asserted
    pat = make_sketch(body, "Pattern")
    pat.addGeometry(Part.Circle(App.Vector(10, 0, 0), App.Vector(0, 0, 1), 2), False)
    doc.recompute()
    transforms, problems = core.pattern_transforms(
        "circular", {"count": 4, "total_angle": 360, "centre": (0.0, 0.0)})
    made = host.pattern_curve(pat, [0], transforms)
    centres = sorted((round(pat.Geometry[g].Center.x, 6),
                      round(pat.Geometry[g].Center.y, 6)) for g in made)
    check(not problems and centres == [(-10.0, 0.0), (0.0, -10.0), (0.0, 10.0)],
          "circular pattern places copies at 90/180/270 degrees", centres)
    transforms, _ = core.pattern_transforms("general", {"points": "20,5; -5,15"})
    made = host.pattern_curve(pat, [0], transforms)
    centres = sorted((pat.Geometry[g].Center.x, pat.Geometry[g].Center.y) for g in made)
    check(centres == [(5.0, 15.0), (30.0, 5.0)],
          "general pattern places copies at the point set", centres)
    transforms, _ = core.pattern_transforms(
        "rectangular", {"columns": 2, "rows": 2, "dx": 7, "dy": 9})
    made = host.pattern_curve(pat, [0], transforms)
    check(len(made) == 3, "rectangular pattern still works in the same dialog", made)

    # ---- inference gate is the core's (host paths filter through it)
    kept, dropped = core.filter_inferred(
        ["Coincident", "Tangent"], {"coincident": False})
    check(kept == ["Tangent"] and dropped == ["Coincident"],
          "inference settings gate inferred relations", (kept, dropped))

try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    check(False, "fc_sketcher completed without exception")
print(f"{'FAIL' if failures else 'PASS'} fc_sketcher: {len(failures)} failure(s)")
os._exit(1 if failures else 0)
