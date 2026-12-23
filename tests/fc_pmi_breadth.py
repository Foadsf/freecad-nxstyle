# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 8 PMI breadth in a real FreeCAD (run with freecadcmd):

    NXSTYLE_OUT=folder freecadcmd tests/fc_pmi_breadth.py

Angular and coordinate PMI dimensions measured from the model and following an edit, datum
targets in the DRF and inspection plan, frame modifiers (projected/free-state/tangent/CZ/UZ,
datum translation) round-tripping through save/load, surface texture / weld / edge condition
objects, click placement and drag, AP242 write + read-back asserting what survives (descriptions
for envelope/count/general, DATUM_TARGET, PROJECTED_ZONE_DEFINITION, modifier enums, datum
translation, angular location) and what is itemised as lost, assembly PMI surviving a component
move and exporting, and inherit-to-drawing of the new kinds. Prints PASS/FAIL to results.txt.
"""

import math
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import Part  # noqa: E402

from nxstyle import ap242, pmi, pmi_ui  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
if os.path.exists(os.path.join(OUT, "results.txt")):
    os.remove(os.path.join(OUT, "results.txt"))
failures = []


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail and not ok else "")
    print(line.encode("ascii", "replace").decode(), flush=True)
    with open(os.path.join(OUT, "results.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def close(a, b, tol=1e-6):
    return a is not None and abs(a - b) <= tol


def face(obj, pred):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if pred(f):
            return f"Face{i}"
    return None


def plane(normal):
    return lambda f: f.Surface.__class__.__name__ == "Plane" and \
        all(abs(a - b) < 0.01 for a, b in zip(f.normalAt(0.5, 0.5), normal))


def wedge(rise):
    pts = [App.Vector(0, 0, 0), App.Vector(40, 0, 0), App.Vector(40, 0, 10 + rise), App.Vector(0, 0, 10)]
    wire = Part.makePolygon(pts + [pts[0]])
    return Part.Face(wire).extrude(App.Vector(0, 30, 0))


def main():
    doc = App.newDocument("FcPmiBreadth")
    plate_shape = Part.makeBox(60, 40, 10).cut(
        Part.makeCylinder(5, 20, App.Vector(15, 20, -5))).fuse(
        Part.makeCylinder(4, 18, App.Vector(45, 20, 10)))
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = plate_shape
    doc.recompute()
    bottom = face(plate, plane((0, 0, -1)))
    top = face(plate, lambda f: plane((0, 0, 1))(f) and f.CenterOfMass.z > 9.9)
    side = face(plate, plane((-1, 0, 0)))
    bore = face(plate, lambda f: f.Surface.__class__.__name__ == "Cylinder" and abs(f.Surface.Radius - 5) < 0.01)
    check(all([bottom, top, side, bore]), "plate faces found", f"{bottom} {top} {side} {bore}")
    for other, want, what in ((top, 90.0, "a face across the hole and its axis"),
                              (side, 0.0, "a face alongside the hole and its axis")):
        dim = pmi_ui.create("Dimension", [(plate, other), (plate, bore)], doc, DimensionType="Angle")
        check(close(dim.Nominal, want), f"angle between {what}", dim.Nominal)
        doc.removeObject(dim.Name)

    # ---------------------------------------------------------- datum targets + DRF
    pmi_ui.folder(doc).GeneralTolerance = "ISO 2768-mK"
    for n, x, y, kind, size in ((1, 10, 10, "Area", 8.0), (2, 50, 10, "Point", 0.0),
                                (3, 10, 30, "Point", 0.0)):
        pmi_ui.create("Datum Target", [(plate, bottom)], doc, Letter="A", TargetNumber=n,
                      TargetType=kind, TargetSize=size, Movable=(n == 3),
                      TargetLocation=App.Vector(x, y, 0))
    picks = [(plate, bottom)]
    check(pmi_ui.target_problem(doc, picks, "A", App.Vector(30, 30, 0)) is None,
          "a free point on the face takes a datum target")
    check("already there" in str(pmi_ui.target_problem(doc, picks, "A", App.Vector(50, 10, 0))),
          "two targets of one letter cannot share a point")
    check("off the selected face" in str(pmi_ui.target_problem(doc, picks, "A", App.Vector(30, 30, 3))),
          "a location off the face is refused")
    at_origin = pmi_ui.create("Datum Target", picks, doc, Letter="B", TargetNumber=1,
                              TargetLocation=App.Vector(0, 0, 0), TargetLocated=True)
    check(at_origin.Anchor.Length < 1e-9, "a target located at the model origin stays there",
          str(at_origin.Anchor))
    doc.removeObject(at_origin.Name)
    rod = doc.addObject("Part::Cylinder", "Rod")
    rod.Radius, rod.Height = 4, 30
    doc.recompute()
    on_rod = pmi_ui.create("Datum Target", [(rod, "Face1")], doc, Letter="C", TargetNumber=1,
                           TargetLocation=App.Vector(4, 0, 27), TargetLocated=True)
    normal = pmi_ui.datum_targets(doc, "C")[1][0][2]
    check(close(normal[0], 1.0) and close(normal[2], 0.0),
          "a target near the end of a cylinder keeps a radial normal", str(normal))
    doc.removeObject(on_rod.Name)
    doc.removeObject(rod.Name)
    frames = pmi_ui.frames(doc)
    check(not frames, "no frames yet, no DRF rows", str(frames))
    pos = pmi_ui.create("Feature Control Frame", [(plate, bore)], doc, Characteristic="Position",
                        Tolerance=0.05, ZoneDiameter=True, MaterialCondition="MMC",
                        DatumReferences=["A"], FrameModifiers=["Projected Zone", "Free State"],
                        ProjectedHeight=12.0)
    check("Ⓟ 12.000" in pos.Callout and "Ⓕ" in pos.Callout, "projected/free-state callout", pos.Callout)
    drf_rows = pmi_ui.frames(doc)
    check(drf_rows and "A arrests 3 of 6" in drf_rows[0][2],
          "datum targets A1-A3 arrest 3 DOF in the DRF", str(drf_rows))
    plan = pmi_ui.plan_text(doc)
    check("datum target A1" in plan and "datum target pad" in plan,
          "datum targets in inspection plan and gauge list")

    # ---------------------------------------------------------- dimensions, modifiers, kinds
    pmi_ui.create("Dimension", [(plate, bore)], doc, DimensionType="Diameter", Fit="H7",
                        Envelope=True, Quantity=4)
    pmi_ui.create("Dimension", [(plate, top), (plate, bottom)], doc, DimensionType="Distance")
    coord = pmi_ui.create("Dimension", [(plate, bore), (plate, side)], doc, DimensionType="Coordinate",
                          Axis="X", Origin="A", UpperDeviation=0.1, LowerDeviation=0.1)
    check(close(coord.Nominal, 15.0), "coordinate dimension measured from origin face", coord.Callout)
    prof = pmi_ui.create("Feature Control Frame", [(plate, top)], doc,
                         Characteristic="Profile Of A Surface", Tolerance=0.2, DatumReferences=["A"],
                         FrameModifiers=["Combined Zone", "Unequally Disposed Zone"], UnequalOffset=0.05)
    flat = pmi_ui.create("Feature Control Frame", [(plate, top)], doc, Characteristic="Flatness",
                         Tolerance=0.02, FrameModifiers=["Tangent Plane", "Free State"])
    check("CZ UZ 0.050" in prof.Callout and "Ⓣ" in flat.Callout, "CZ/UZ and tangent-plane callouts",
          f"{prof.Callout} / {flat.Callout}")
    surf = pmi_ui.create("Surface Texture", [(plate, top)], doc, Value=0.8, Lay="=", Process="ground")
    weld = pmi_ui.create("Weld", [(plate, top)], doc, WeldType="Fillet", WeldSize=5.0,
                         WeldLength=50.0, WeldPitch=100.0, Contour="Convex", OtherSide=True)
    edge = pmi_ui.create("Edge Condition", [(plate, top)], doc, Condition="Chamfer",
                         SizeMin=0.2, SizeMax=0.5)
    for obj, what in ((surf, "surface texture"), (weld, "weld"), (edge, "edge condition")):
        svg, w, h = pmi_ui.label_svg(obj)
        check(obj.Valid and "<svg" in svg and w > 0, f"{what} object with symbol", obj.Callout)
    anns = pmi_ui.annotations(doc)
    check(not [m for s, _, m in pmi.check(anns) if s == "error"], "breadth set checks clean",
          str(pmi.check(anns)))

    # ---------------------------------------------------------- click placement + drag
    placed = pmi_ui.create("Note", [(plate, top)], doc, Text=["PLACED"], place_at=App.Vector(-25, 0, 35))
    at = placed.Anchor + placed.LabelOffset
    check(close(at.x, -25.0) and close(at.z, 35.0), "click placement puts the label at the click",
          f"{at}")
    session = pmi_ui.PlacementSession(placed)
    session.press(App.Vector(-10, 0, 40))
    session.move(App.Vector(-5, 0, 45))
    session.release(App.Vector(-5, 0, 45))
    at = placed.Anchor + placed.LabelOffset
    check(close(at.x, -5.0) and close(at.z, 45.0), "drag-to-move after placement", f"{at}")
    doc.UndoMode = 1
    before = App.Vector(placed.LabelOffset)
    session = pmi_ui.PlacementSession(placed)
    session.press(App.Vector(-30, 0, 30))
    session.release(App.Vector(-35, 0, 30))
    moved = (placed.LabelOffset - before).Length > 1.0
    doc.undo()
    check(moved and (placed.LabelOffset - before).Length < 1e-9, "a label move is one undo step",
          f"{before} / {placed.LabelOffset}")

    # ---------------------------------------------------------- save / load round trip
    path = os.path.join(OUT, "breadth.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path)
    doc.recompute()
    pos2 = next(o for o in pmi_ui.all_pmi(doc) if o.PMIType == "Feature Control Frame"
                and o.Characteristic == "Position")
    check(pos2.FrameModifiers == ["Projected Zone", "Free State"] and close(pos2.ProjectedHeight, 12.0),
          "modifiers round-trip through save/load", f"{pos2.FrameModifiers} {pos2.ProjectedHeight}")
    check(any(o.PMIType == "Datum Target" and o.Movable for o in pmi_ui.all_pmi(doc)),
          "movable datum target round-trips")
    plate = doc.getObject("Plate")

    # ---------------------------------------------------------- AP242 write + read back
    step = os.path.join(OUT, "breadth.step")
    text = pmi_ui.export_step(doc, step)
    with open(step, encoding="latin-1") as f:
        summary = ap242.summary(f.read())
    check(summary["datum_targets"] == ["A1", "A2", "A3"], "AP242 DATUM_TARGET entities", str(summary))
    check(summary["projected_zones"] == 1, "AP242 PROJECTED_ZONE_DEFINITION", str(summary))
    check("FREE_STATE" in summary["modifiers"] and "COMMON_ZONE" in summary["modifiers"]
          and "TANGENT_PLANE" in summary["modifiers"], "AP242 modifier enums", str(summary["modifiers"]))
    for desc in ("ISO 14405 envelope (E)", "4X", "ISO 2768-m general tolerance"):
        check(desc in summary["descriptions"], f"AP242 description carries {desc}", str(summary["descriptions"]))
    check("unequally disposed zone offset" in text, "UZ offset itemised as AP242 loss")
    check("surface texture" in text and "weld" in text and "edge condition" in text,
          "surface/weld/edge itemised as AP242 losses")
    back = ap242.read(step)
    fcf = [r for r in back["records"] if r["kind"] == "fcf"]
    pos_rec = next((r for r in fcf if r["type"] == "Position"), None)
    check(pos_rec is not None and pos_rec.get("modifiers") == ["F"]
          and close(pos_rec.get("projected_height"), 12.0),
          "AP242 read-back: free state + projected height", str(pos_rec))
    check(back["summary"]["plus_minus"] >= 3, "general-tolerance limits written as plus-minus",
          str(back["summary"]))

    # ---------------------------------------------------------- angular dimension follows an edit
    wdoc = App.newDocument("FcPmiAngle")
    w = wdoc.addObject("Part::Feature", "Wedge")
    w.Shape = wedge(10.0)
    wdoc.recompute()
    wbottom = face(w, plane((0, 0, -1)))
    wtop = face(w, lambda f: f.Surface.__class__.__name__ == "Plane" and f.normalAt(0.5, 0.5).z > 0.9
                and abs(f.normalAt(0.5, 0.5).x) > 0.1)
    ang = pmi_ui.create("Dimension", [(w, wbottom), (w, wtop)], wdoc, DimensionType="Angle",
                        UpperDeviation=0.5, LowerDeviation=0.5)
    check(close(ang.Nominal, math.degrees(math.atan2(10, 40)), 1e-6), "angular dimension measured",
          ang.Callout)
    w.Shape = wedge(20.0)
    wdoc.recompute()
    check(close(ang.Nominal, math.degrees(math.atan2(20, 40)), 1e-6),
          "angular nominal follows the model edit", ang.Callout)
    # angular AP242
    atext = pmi_ui.export_step(wdoc, os.path.join(OUT, "angle.step"))
    check("locations: 1" in atext, "angular dimension written as AP242 angular location", atext)

    # ---------------------------------------------------------- assembly PMI
    adoc = App.newDocument("FcPmiAssembly")
    asm = adoc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.newObject("Assembly::JointGroup", "Joints")
    plate_src = adoc.addObject("Part::Box", "PlateSrc")
    plate_src.Length, plate_src.Width, plate_src.Height = 60, 40, 10
    pin_src = adoc.addObject("Part::Cylinder", "PinSrc")
    pin_src.Radius, pin_src.Height = 5, 20
    adoc.recompute()

    def link(name, src, at):
        lk = adoc.addObject("App::Link", name)
        lk.LinkedObject = src
        lk.Label = name
        lk.Placement.Base = App.Vector(*at)
        asm.addObject(lk)
        return lk

    link("Plate", plate_src, (0, 0, 0))
    pin = link("Pin", pin_src, (30, 20, 10))
    adoc.recompute()
    cyl = face(pin, lambda f: f.Surface.__class__.__name__ == "Cylinder")
    adia = pmi_ui.create("Dimension", [(pin, cyl)], adoc, DimensionType="Diameter",
                         UpperDeviation=0.05, LowerDeviation=0.05)
    acoord = pmi_ui.create("Dimension", [(pin, cyl)], adoc, DimensionType="Coordinate", Axis="X",
                           Origin="plate edge", UpperDeviation=0.1, LowerDeviation=0.1)
    check(adia.Component == "Pin" and close(acoord.Nominal, 30.0), "assembly PMI on a component face",
          f"{adia.Component} {acoord.Callout}")
    pin.Placement.Base = App.Vector(45, 20, 15)
    adoc.recompute()
    check(close(acoord.Nominal, 45.0) and adia.Valid, "assembly PMI follows the component move",
          acoord.Callout)
    atext = pmi_ui.export_step(adoc, os.path.join(OUT, "assembly.step"))
    check("sizes: 1 diameter" in atext and "assembly structure" in atext,
          "assembly PMI exports, structure loss itemised", atext)

    # ---------------------------------------------------------- inherit to drawing
    page = doc.addObject("TechDraw::DrawPage", "Page")
    tpl = doc.addObject("TechDraw::DrawSVGTemplate", "PageTemplate")
    page.Template = tpl
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source = [plate]
    view.Direction = App.Vector(0, -1, 0)
    view.XDirection = App.Vector(1, 0, 0)
    doc.recompute()
    objs = [o for o in pmi_ui.all_pmi(doc) if o.PMIType in
            ("Surface Texture", "Weld", "Edge Condition", "Datum Target", "Feature Control Frame")]
    made, skipped = pmi_ui.inherit(view, objs)
    check(len(made) >= 4, "new PMI kinds inherit to the drawing", f"made {len(made)} skipped {skipped}")

    check(not failures, "fc_pmi_breadth failures", str(failures))


try:
    main()
except Exception:
    import traceback
    check(False, "the test ran to its end", traceback.format_exc())
print("FAILED: %s" % failures if failures else "ALL PASSED", flush=True)
sys.stdout.flush()
os._exit(1 if failures else 0)
