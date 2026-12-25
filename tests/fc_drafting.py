# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 7 Drafting dimensioning in a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_drafting.py

Against FreeCAD 1.1.4 semantics measured in the tranche probes: centre
snapping without cosmetic vertices (a diameter and centre distances that
follow a model edit), the dimension dialog's stored values (tolerance,
decimals, prefix/suffix, reference/basic presentation), ordinate/chain/
baseline sets with exact values from construction, a chamfer dimension,
angular, parts list + balloon numbering against an assembly (renumbering
in sync), auxiliary view true length, revolved section geometry, sheet
preference override, and a hole callout from a real Hole feature whose
caption expression and refreshed text follow an edit. Prints PASS/FAIL
lines to results.txt.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

from nxstyle import drafting_dim_core as core  # noqa: E402
from nxstyle import drafting_host as host  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line, flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def make_page(doc, name="Page"):
    page = doc.addObject("TechDraw::DrawPage", name)
    tpl = doc.addObject("TechDraw::DrawSVGTemplate", name + "Template")
    page.Template = tpl
    return page


def make_view(page, source, direction, xdirection, x=150.0, y=120.0, name="View"):
    view = page.Document.addObject("TechDraw::DrawViewPart", name)
    page.addView(view)
    view.Source = list(source)
    view.Direction = App.Vector(*direction)
    view.XDirection = App.Vector(*xdirection)
    view.X, view.Y = x, y
    page.Document.recompute()
    return view


def vertex_at(view, x, y):
    for index, point in host.view_vertices(view):
        if abs(point[0] - x) < 1e-6 and abs(point[1] - y) < 1e-6:
            return f"Vertex{index}"
    return None


def circle_edge(view):
    for index, edge in host.view_edges(view):
        if host.is_circle_edge(edge):
            return f"Edge{index}"
    return None


def main():
    doc = App.newDocument("FcDrafting")
    doc.UndoMode = 1

    # ------------------------------------------------ plate + boss, top view
    box = doc.addObject("Part::Box", "Plate")
    box.Length, box.Width, box.Height = 80, 50, 20
    cyl = doc.addObject("Part::Cylinder", "Boss")
    cyl.Radius, cyl.Height = 10, 20
    cyl.Placement.Base = App.Vector(40, 25, 0)
    doc.recompute()
    page = make_page(doc)
    top = make_view(page, [box, cyl], (0, 0, 1), (1, 0, 0))
    prefs = core.normalize_prefs({"standard": "ISO", "decimals": 2})

    edge = circle_edge(top)
    check(edge is not None, "top view has a circle edge", host.view_edges(top))
    centre = host.centre_vertex(top, int(edge[4:]))
    check(centre is not None and close(centre[1][0], 0) and close(centre[1][1], 0),
          "arc centre is a geometry vertex at the circle centre", centre)
    check(not list(top.CosmeticVertexes or []),
          "no cosmetic vertices were needed", top.CosmeticVertexes)
    snapped, kind, point = host.snap_sub(top, edge)
    check(kind == "point" and snapped == f"Vertex{centre[0]}",
          "circle pick snaps to its centre vertex", (snapped, kind, point))

    # a straight edge picked alone dimensions between its two ends, the view's first vertex (Vertex0) included
    for index, outline in host.view_edges(top):
        if not host.is_circle_edge(outline):
            try:
                one = host.create_dimension(page, top, {"method": "linear"}, host.resolve_picks(top, [f"Edge{index}"]),
                                            prefs)
            except ValueError as e:
                check(False, f"linear dimension on straight Edge{index}", str(e))
                continue
            check(close(host.dimension_value(one), outline.Length), f"linear dimension on straight Edge{index}",
                  (host.dimension_value(one), outline.Length))
            doc.removeObject(one.Name)
    doc.recompute()

    left_top = vertex_at(top, -40, 25)
    right_top = vertex_at(top, 40, 25)
    check(left_top and right_top, "plate corner vertices found", (left_top, right_top))

    # diameter with dialog values: bilateral tolerance, prefix, decimals
    picks = host.resolve_picks(top, [edge], snap_centres=False)
    dia = host.create_dimension(page, top,
                                {"method": "diameter", "tolerance_type": "bilateral",
                                 "upper": 0.1, "lower": -0.05, "decimals": 3,
                                 "prefix": "2X "},
                                picks, prefs)
    check(close(host.dimension_value(dia), 20.0), "diameter measures 20", dia.getText())
    check(dia.FormatSpec == "2X ⌀%.3w", "prefix, diameter sign and decimals stored in FormatSpec",
          ascii(dia.FormatSpec))
    check(dia.getText().startswith("2X ⌀20"), "the drawing shows the diameter sign", ascii(dia.getText()))
    radial = host.create_dimension(page, top, {"method": "radial"}, picks, prefs)
    check(radial.getText().startswith("R10"), "a radial dimension shows its R", ascii(radial.getText()))
    doc.removeObject(radial.Name)
    plain = doc.addObject("TechDraw::DrawViewDimension", "Plain")
    page.addView(plain)
    plain.Type = "Diameter"
    plain.References2D = [(top, (edge,))]
    doc.recompute()
    host.edit_dimension(plain, host.params_from_dimension(plain), prefs)
    check(plain.getText().count("⌀") == 1, "editing FreeCAD's own dimension keeps one sign", ascii(plain.getText()))
    doc.removeObject(plain.Name)
    check(close(float(dia.OverTolerance.Value), 0.1)
          and close(float(dia.UnderTolerance.Value), -0.05)
          and not dia.EqualTolerance,
          "bilateral tolerance stored on the host dimension",
          (dia.OverTolerance, dia.UnderTolerance))
    params = host.params_from_dimension(dia)
    check(params["method"] == "diameter" and params["decimals"] == 3
          and params["prefix"] == "2X " and params["tolerance_type"] == "bilateral",
          "edit reopens with the dialog values", params)

    # centre distances (centre-snapped picks)
    centre_x = host.create_dimension(
        page, top, {"method": "horizontal"},
        host.resolve_picks(top, [left_top, edge], snap_centres=True), prefs)
    check(close(host.dimension_value(centre_x), 40.0),
          "centre distance X measures 40 from the left edge", centre_x.getText())
    centre_y = host.create_dimension(
        page, top, {"method": "vertical", "presentation": "reference"},
        host.resolve_picks(top, [left_top, edge], snap_centres=True), prefs)
    check(close(host.dimension_value(centre_y), 25.0),
          "centre distance Y measures 25", centre_y.getText())
    check(centre_y.FormatSpec == "(%.2w)", "reference dimension parenthesised",
          centre_y.FormatSpec)

    # basic presentation + symmetric tolerance via edit, one transaction
    doc.openTransaction("Edit Dimension")
    host.edit_dimension(centre_x, {"method": "horizontal",
                                   "tolerance_type": "symmetric", "upper": 0.2}, prefs)
    doc.commitTransaction()
    check(centre_x.EqualTolerance
          and close(float(centre_x.OverTolerance.Value), 0.2),
          "symmetric tolerance stored on edit", centre_x.getText())
    host.edit_dimension(centre_y, {"method": "vertical", "presentation": "basic"}, prefs)
    check(centre_y.TheoreticalExact, "basic presentation stored (theoretical exact)",
          centre_y.getText())
    try:
        host.edit_dimension(centre_x, {"method": "diameter"}, prefs)
        check(False, "method change on edit is refused")
    except ValueError:
        check(True, "method change on edit is refused")

    # ordinate set: datum left-top corner, then centre, then right-top
    set_id, dims = host.create_set(page, top, "ordinate", "horizontal",
                                   [left_top, edge, right_top], {}, prefs)
    values = [host.dimension_value(d) for d in dims]
    check(values == [40.0, 80.0], "ordinate set values exact from construction", values)
    check([d.Type for d in dims] == ["DistanceX", "DistanceX"],
          "ordinate members are host horizontal dimensions")
    # chain and baseline over the same points
    _cid, chain = host.create_set(page, top, "chain", "horizontal",
                                  [left_top, edge, right_top], {}, prefs)
    check([host.dimension_value(d) for d in chain] == [40.0, 40.0],
          "chain set values exact", [host.dimension_value(d) for d in chain])
    _bid, baseline = host.create_set(page, top, "baseline", "horizontal",
                                     [left_top, edge, right_top], {}, prefs)
    check([host.dimension_value(d) for d in baseline] == [40.0, 80.0],
          "baseline set values exact", [host.dimension_value(d) for d in baseline])
    check(set(host.sets_on_sheet(page)) == {set_id, _cid, _bid},
          "three sets on the sheet", host.sets_on_sheet(page).keys())

    # model edit: boss moves and grows; centre-snapped dims and set follow
    cyl.Placement.Base = App.Vector(50, 30, 0)
    cyl.Radius = 12
    doc.recompute()
    check(close(host.dimension_value(dia), 24.0),
          "diameter follows the model edit to 24", dia.getText())
    check(close(host.dimension_value(centre_x), 50.0),
          "centre distance follows the move to 50", centre_x.getText())
    check(close(host.dimension_value(centre_y), 20.0),
          "centre Y follows the move to 20", centre_y.getText())
    check([host.dimension_value(d) for d in dims] == [50.0, 80.0],
          "ordinate set follows the model edit",
          [host.dimension_value(d) for d in dims])
    check(not list(top.CosmeticVertexes or []),
          "still no cosmetic vertices after the edit")

    # delete one set member, edit the rest
    remaining = host.delete_set_member(page, dims[0])
    check(len(remaining) == 1 and close(host.dimension_value(remaining[0]), 80.0),
          "deleting a set member leaves the rest", remaining)
    host.edit_set(page, set_id, {"decimals": 1}, prefs)
    check(remaining[0].FormatSpec == "%.1w", "set edit applies to members",
          remaining[0].FormatSpec)

    # ------------------------------------------------ angular + chamfer
    front = make_view(page, [box], (0, -1, 0), (1, 0, 0), x=90, y=60, name="Front")
    upright = [abs(e.BoundBox.XLength) < 1e-6 for _i, e in host.view_edges(front)]
    lines = [f"Edge{upright.index(False)}", f"Edge{upright.index(True)}"]      # one level, one upright
    ang = host.create_dimension(page, front, {"method": "angular"},
                                host.resolve_picks(front, lines, snap_centres=False),
                                prefs)
    check(close(host.dimension_value(ang), 90.0), "angular dimension measures 90",
          ang.getText())

    import Part
    profile = Part.makePolygon([App.Vector(0, 0, 0), App.Vector(60, 0, 0),
                                App.Vector(60, 40, 0), App.Vector(50, 50, 0),
                                App.Vector(0, 50, 0), App.Vector(0, 0, 0)])
    chamfered = doc.addObject("Part::Feature", "Chamfered")
    chamfered.Shape = Part.Face(profile).extrude(App.Vector(0, 0, 10))
    doc.recompute()
    cview = make_view(page, [chamfered], (0, 0, 1), (1, 0, 0), x=240, y=60,
                      name="ChamferView")
    chamfer_sub = None
    for index, edge_obj in host.view_edges(cview):
        ends = host.edge_endpoints(cview, index)
        if ends and abs(abs(ends[1][0] - ends[0][0]) - 10) < 1e-6 \
                and abs(abs(ends[1][1] - ends[0][1]) - 10) < 1e-6:
            chamfer_sub = f"Edge{index}"
    check(chamfer_sub is not None, "45-degree chamfer edge found in view")
    cham = host.create_dimension(page, cview, {"method": "chamfer"},
                                 host.resolve_picks(cview, [chamfer_sub],
                                                    snap_centres=False), prefs)
    check(close(host.dimension_value(cham), 10.0), "chamfer leg measures 10",
          cham.getText())
    check(cham.FormatSpec == "%.2w x 45°", "chamfer angle in the suffix",
          cham.FormatSpec)

    # ------------------------------------------------ auxiliary view
    wedge = doc.addObject("Part::Wedge", "Wedge")
    wedge.Xmin, wedge.Ymin, wedge.Zmin = 0, 0, 0
    wedge.Xmax, wedge.Ymax, wedge.Zmax = 60, 40, 30
    wedge.X2min, wedge.X2max = 30, 60
    wedge.Z2min, wedge.Z2max = 30, 30
    doc.recompute()
    wfront = make_view(page, [wedge], (0, -1, 0), (1, 0, 0), x=90, y=200,
                       name="WedgeFront")
    wfront.HardHidden = True          # the slope edge is hidden in this view
    doc.recompute()
    slope = None
    for index, _e in host.view_edges(wfront):
        direction = host.edge_paper_direction(wfront, index)
        if direction and abs(abs(direction[0]) - abs(direction[1])) < 1e-6 \
                and abs(direction[0]) > 0.1:
            slope = f"Edge{index}"
    check(slope is not None, "inclined edge found in wedge front view")
    aux = host.auxiliary_view(wfront, slope, at=(240, 200))
    verts = [point for _i, point in host.view_vertices(aux)]
    width = max(p[0] for p in verts) - min(p[0] for p in verts)
    lengths = [edge.Length for _i, edge in host.view_edges(aux)]
    check(any(close(n, math.hypot(30, 30), 1e-4) for n in lengths) and close(width, 90 / math.sqrt(2), 1e-4),
          "auxiliary view shows the inclined face at true length 42.426, the whole wedge 63.640 wide",
          (width, lengths))
    direction = tuple(aux.Direction)
    check(close(math.sqrt(sum(a * a for a in direction)), 1.0),
          "auxiliary direction is a unit vector", direction)

    # ------------------------------------------------ revolved section
    plate = doc.addObject("Part::Box", "HoledPlate")
    plate.Length, plate.Width, plate.Height = 80, 50, 10
    cutter = doc.addObject("Part::Cylinder", "Cutter")
    cutter.Radius, cutter.Height = 6, 30
    cutter.Placement.Base = App.Vector(40, 25, -10)
    cut = doc.addObject("Part::Cut", "Holed")
    cut.Base, cut.Tool = plate, cutter
    doc.recompute()
    hfront = make_view(page, [cut], (0, -1, 0), (1, 0, 0), x=90, y=270,
                       name="HoledFront")
    hfront.HardHidden = True
    doc.recompute()
    wall = None
    for index, _e in host.view_edges(hfront):
        ends = host.edge_endpoints(hfront, index)
        if ends and abs(ends[0][0] - 6) < 1e-6 and abs(ends[1][0] - 6) < 1e-6:
            wall = f"Edge{index}"
    check(wall is not None, "hidden hole wall edge available as axis pick",
          host.view_edges(hfront))
    if wall:
        rev = host.revolved_view(hfront, wall, at=(240, 270))
        rverts = [point for _i, point in host.view_vertices(rev)]
        ys = sorted({round(p[1], 4) for p in rverts})
        check(any(abs(y - 6) < 1e-4 for y in ys) and any(abs(y + 6) < 1e-4 for y in ys),
              "revolved section cuts through the hole axis (walls at +/-6)",
              (ys, rverts))
        check(close(float(rev.SectionOrigin.x), 40.0),
              "section origin is on the hole axis x=40", rev.SectionOrigin)
        # near the right and the bottom edge of an A3 sheet the new view goes to the other side of its parent
        from nxstyle.smoke_drafting import template
        sheet = make_page(doc, "A3")
        sheet.Template.Template = template("A3_Landscape_blank.svg")
        corner = make_view(sheet, [cut], (0, -1, 0), (1, 0, 0), x=350, y=60, name="Corner")
        corner.HardHidden = True
        doc.recompute()
        below, right = host.revolved_view(corner, wall), host.auxiliary_view(corner, wall)
        at = [round(float(v)) for v in (below.X, below.Y, right.X, right.Y)]
        check(at == [350, 170, 240, 60], "a new view stays on the sheet", (host.sheet_size(sheet), at))
        check(host.beside(90, 110.0, 420) == 200 and host.beside(90, 110.0, 0) == 200
              and 0 < host.beside(100, 110.0, 200) < 200, "beside: the usual side, an unknown and a small sheet")

    # ------------------------------------------------ preferences / sheet override
    host.set_sheet_prefs(page, {"standard": "ASME", "projection": "Third angle",
                                "decimals": 3})
    check(page.ProjectionType == "Third angle",
          "sheet override applies its projection to the sheet", page.ProjectionType)
    effective = core.effective_prefs({"standard": "ISO", "decimals": 2},
                                     host.sheet_prefs(page))
    check(effective["standard"] == "ASME" and effective["decimals"] == 3,
          "sheet override wins over the profile", effective)

    # ------------------------------------------------ parts list + balloons
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    plate_src = doc.addObject("Part::Box", "PlateSrc")
    plate_src.Length, plate_src.Width, plate_src.Height = 40, 40, 5
    pin_src = doc.addObject("Part::Cylinder", "PinSrc")
    pin_src.Radius, pin_src.Height = 5, 20
    doc.recompute()

    def link(name, source, at, material=""):
        obj = doc.addObject("App::Link", name)
        obj.LinkedObject = source
        obj.Label = name
        obj.Placement.Base = App.Vector(*at)
        asm.addObject(obj)
        if material:
            from nxstyle import assembly_host
            assembly_host.set_occurrence_attribute(doc, obj,
                                                   "NXOccurrenceMaterial", material)
        return obj

    plate_c = link("PlateComp", plate_src, (0, 0, 0), material="Steel")
    pin_a = link("PinA", pin_src, (10, 10, 5))
    pin_b = link("PinB", pin_src, (30, 10, 5))
    doc.recompute()
    rows = core.parts_list_rows(host.component_dicts(doc, asm))
    check([(r["item"], r["label"], r["qty"]) for r in rows]
          == [(1, "PlateSrc", 1), (2, "PinSrc", 2)],
          "parts list groups by source with quantities", rows)
    check(rows[0]["material"] == "Steel", "occurrence material in the row", rows)
    aview = make_view(page, [asm], (0, 0, 1), (1, 0, 0), x=150, y=330, name="AsmView")
    points = {c.Name: host.component_balloon_point(aview, c)
              for c in (plate_c, pin_a, pin_b)}
    table_view, balloons = host.create_parts_list(page, rows, view=aview,
                                                  balloon_points=points, prefs=prefs)
    check(sorted(b.Text for b in balloons) == ["1", "2", "2"],
          "balloons numbered from the parts list rows", [b.Text for b in balloons])
    sheet = table_view.Source
    check(sheet.getContents("A1").lstrip("'") == "Item"
          and sheet.getContents("C3").lstrip("'") == "PinSrc"
          and sheet.getContents("B3") == "2",
          "parts list table on the sheet", sheet.getContents("A1"))
    check(all(abs(float(b.X)) < 100 and abs(float(b.Y)) < 100 for b in balloons),
          "balloon bubbles sit beside their view (X/Y relative to it)",
          [(float(b.X), float(b.Y)) for b in balloons])
    comp_name, row = host.balloon_component(page, balloons[1])
    check(comp_name == "PinA" and row["item"] == 2,
          "balloon resolves to its component and row", (comp_name, row))
    renumbered = core.renumber(rows, [rows[1]["source"], rows[0]["source"]])
    kept = host.update_parts_list(page, renumbered)
    check(sorted(b.Text for b in kept) == ["1", "1", "2"],
          "renumbering the list renumbers the balloons in sync",
          [b.Text for b in kept])
    check(sheet.getContents("C2").lstrip("'") == "PinSrc",
          "table rewritten in the new order", sheet.getContents("C2"))

    # ------------------------------------------------ hole callout
    body = doc.addObject("PartDesign::Body", "Body")
    sketch = body.newObject("Sketcher::SketchObject", "Sketch")
    sketch.AttachmentSupport = (body.Origin.OriginFeatures[3], [""])
    sketch.MapMode = "FlatFace"
    import Part as _Part
    geo = [ _Part.LineSegment(App.Vector(0, 0, 0), App.Vector(60, 0, 0)),
            _Part.LineSegment(App.Vector(60, 0, 0), App.Vector(60, 40, 0)),
            _Part.LineSegment(App.Vector(60, 40, 0), App.Vector(0, 40, 0)),
            _Part.LineSegment(App.Vector(0, 40, 0), App.Vector(0, 0, 0))]
    for g in geo:
        sketch.addGeometry(g, False)
    for a, b in ((0, 1), (1, 2), (2, 3), (3, 0)):
        sketch.addConstraint(__import__("Sketcher").Constraint(
            "Coincident", a, 2, b, 1))
    pad = body.newObject("PartDesign::Pad", "Pad")
    pad.Profile = sketch
    pad.Length = 10
    doc.recompute()
    hole_sketch = body.newObject("Sketcher::SketchObject", "HoleSketch")
    hole_sketch.AttachmentSupport = (body.Origin.OriginFeatures[3], [""])
    hole_sketch.MapMode = "FlatFace"
    hole_sketch.AttachmentOffset = App.Placement(App.Vector(0, 0, 10), App.Rotation())
    hole_sketch.addGeometry(_Part.Circle(App.Vector(30, 20, 0),
                                         App.Vector(0, 0, 1), 3), False)
    doc.recompute()
    hole = body.newObject("PartDesign::Hole", "Hole")
    hole.Profile = hole_sketch
    hole.Diameter = 6
    hole.Depth = 8
    doc.recompute()
    check(hole.Shape is not None and not hole.Shape.isNull(),
          "real Hole feature built", hole.State)
    note, leader = host.hole_callout(page, top, hole, tip=(180.0, 140.0),
                                     count=1, prefs=prefs)
    check(list(note.Text) == ["Ø6.00 ↧8.00"],
          "callout text from the Hole feature", list(note.Text))
    check(leader is not None, "callout leader placed")
    check("6" in str(note.Caption), "live diameter in the caption expression",
          note.Caption)
    hole.Diameter = 8
    doc.recompute()
    check("8" in str(note.Caption),
          "caption follows the hole edit without refresh", note.Caption)
    updated = host.refresh_hole_callouts(page)
    check(updated and list(note.Text) == ["Ø8.00 ↧8.00"],
          "refreshed callout text follows the edit", list(note.Text))

def new_sheet_projection():
    doc = App.newDocument("Projection")
    for wanted in ("Third angle", "First angle"):
        host.set_new_sheet_projection({"projection": wanted})
        page = doc.addObject("TechDraw::DrawPage", "Page")
        check(page.ProjectionType == wanted,
              "profile projection reaches a new sheet: " + wanted,
              page.ProjectionType)
    App.closeDocument(doc.Name)


try:
    main()
    new_sheet_projection()
except Exception:
    import traceback
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
