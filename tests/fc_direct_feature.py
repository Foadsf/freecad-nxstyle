# SPDX-License-Identifier: LGPL-2.1-or-later
"""The synchronous and design features as document objects, headless: on a PartDesign Body and on a history-free
solid, after a change upstream, with a feature put in front, suppressed, refused, undone, and saved and reopened.

  $env:NXSTYLE_OUT = "<dir>"; freecadcmd tests/fc_direct_feature.py     (PASS/FAIL lines in <dir>/results.txt)
"""

import math
import os
import shutil
import sys
import traceback

import FreeCAD as App
import Part

try:
    REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:
    REPO = os.getcwd()
sys.path.insert(0, os.path.join(REPO, "NXStyle"))

OUT = os.environ.get("NXSTYLE_OUT") or os.path.join(REPO, "build")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "results.txt"), "w", encoding="utf-8")
failures = 0
V = App.Vector


def check(ok, what, detail=""):
    global failures
    if not ok:
        failures += 1
    LOG.write(f"{'PASS' if ok else 'FAIL'} {what}{'' if ok else '  -- ' + str(detail)}\n")
    LOG.flush()


def close(a, b, tol=1e-4):
    return abs(a - b) <= tol * max(1.0, abs(b))


def refused(call):
    try:
        call()
    except ValueError as e:
        return str(e)
    return ""


def face(shape, normal, at=None):
    """FaceN of the planar face with that outward normal, farthest along it (or through at)."""
    best = None
    for i, f in enumerate(shape.Faces, 1):
        if type(f.Surface).__name__ != "Plane" or (f.normalAt(0, 0) - normal).Length > 1e-6:
            continue
        d = f.CenterOfMass.dot(normal)
        if at is not None:
            if abs(d - at) < 1e-6:
                return f"Face{i}"
        elif best is None or d > best[0]:
            best = d, f"Face{i}"
    return best[1] if best else None


def cylinder(shape, radius):
    return next(f"Face{i}" for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6)


def make_body(doc, size=(40, 30, 10), hole=0.0, at=(10, 15)):
    body = doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Block")
    box.Length, box.Width, box.Height = size
    doc.recompute()
    if hole:
        cyl = body.newObject("PartDesign::SubtractiveCylinder", "Drill")
        cyl.Radius, cyl.Height = hole / 2, size[2]
        cyl.Placement = App.Placement(V(at[0], at[1], 0), App.Rotation())
        doc.recompute()
    return body


def main():
    from nxstyle import direct_feature as df

    Z = V(0, 0, 1)
    doc = App.newDocument("direct")

    # ------------------------------------------------ in a Body
    body = make_body(doc)
    box = body.Tip
    pull = df.create(df.PullFace, doc, body, [face(box.Shape, Z)], Distance=5)
    check(pull.TypeId == "PartDesign::FeaturePython" and body.Tip is pull and pull.BaseFeature is box,
          "Pull Face on a Body is its new last feature")
    check(close(body.Shape.Volume, 40 * 30 * 15), "the Body has the pulled volume", body.Shape.Volume)
    box.Length = 50
    doc.recompute()
    check(pull.isValid() and close(body.Shape.Volume, 50 * 30 * 15), "it follows the block", body.Shape.Volume)
    pull.Distance = -4
    doc.recompute()
    check(close(body.Shape.Volume, 50 * 30 * 6), "a negative distance cuts in", body.Shape.Volume)
    pull.Distance = -20
    doc.recompute()
    check(not pull.isValid() and "Pull Face" in pull.getStatusString(), "too deep is refused in words",
          pull.getStatusString())
    pull.Distance = 5
    doc.recompute()
    fillet = body.newObject("PartDesign::Fillet", "Fillet")
    edge = next(f"Edge{i}" for i, e in enumerate(pull.Shape.Edges, 1)
                if abs((e.Vertexes[0].Point - e.Vertexes[-1].Point).normalize().z) > 0.9)
    fillet.Base, fillet.Radius = (pull, [edge]), 2
    doc.recompute()
    check(fillet.isValid() and close(body.Shape.Volume, (50 * 30 - 4 + math.pi) * 15),
          "a fillet builds on it", body.Shape.Volume)
    if hasattr(pull, "Suppressed"):
        pull.Suppressed = True
        doc.recompute()
        check(close(pull.Shape.Volume, 50 * 30 * 10), "suppressed it changes nothing", pull.Shape.Volume)
        pull.Suppressed = False
        doc.recompute()
    before = len(doc.Objects)
    why = refused(lambda: df.create(df.PullFace, doc, body, [face(fillet.Shape, Z)], Distance=-40))
    check("Pull Face" in why and len(doc.Objects) == before and body.Tip is fillet,
          "a refused feature leaves nothing behind", (why, len(doc.Objects) - before, body.Tip.Name))

    # a feature inserted in front: the faces are found on the new base
    body2 = make_body(doc)
    first = body2.Tip
    pull2 = df.create(df.PullFace, doc, body2, [face(first.Shape, Z)], Distance=5)
    body2.Tip = first
    hole = body2.newObject("PartDesign::SubtractiveCylinder", "Hole")
    hole.Radius, hole.Height = 4, 10
    hole.Placement = App.Placement(V(20, 15, 0), App.Rotation())
    body2.Tip = pull2
    doc.recompute()
    check(pull2.BaseFeature is hole and pull2.Faces[0] is hole, "an inserted hole becomes the base",
          (getattr(pull2.BaseFeature, "Name", None), pull2.Faces))
    check(pull2.isValid() and close(body2.Shape.Volume, (1200 - 16 * math.pi) * 15),
          "and the pulled face carries it", (body2.Shape.Volume, pull2.getStatusString()))

    body2.removeObject(hole)                 # as Delete does it in the window
    doc.removeObject(hole.Name)
    doc.recompute()
    check(pull2.Faces[0] is first and close(body2.Shape.Volume, 1200 * 15), "deleting the hole again gives the block back",
          (pull2.Faces, body2.Shape.Volume))

    # the other features on a Body
    holed = make_body(doc, hole=6)
    wall = cylinder(holed.Tip.Shape, 3)
    wider = df.create(df.ResizeFace, doc, holed, [wall], Diameter=10)
    check(close(holed.Shape.Volume, (1200 - 25 * math.pi) * 10), "Resize Face opens the hole to 10 mm",
          holed.Shape.Volume)
    deleted = df.create(df.DeleteFace, doc, holed, [cylinder(wider.Shape, 5)])
    check(close(holed.Shape.Volume, 12000) and holed.Tip is deleted, "Delete Face heals it", holed.Shape.Volume)
    moved = make_body(doc, hole=6)
    df.create(df.MoveFace, doc, moved, [cylinder(moved.Tip.Shape, 3)], Distance=12,
              refs={"Vector": [(moved.Tip, face(moved.Tip.Shape, V(1, 0, 0)))]})
    c = moved.Shape.getElement(cylinder(moved.Shape, 3)).Surface.Center
    check(close(c.x, 22) and close(moved.Shape.Volume, (1200 - 9 * math.pi) * 10), "Move Face shifts the hole 12 mm",
          (c, moved.Shape.Volume))
    turned = make_body(doc)
    end = face(turned.Tip.Shape, V(1, 0, 0))
    mid = next(f"Edge{i}" for i, e in enumerate(turned.Tip.Shape.Edges, 1)
               if abs(e.CenterOfMass.x - 40) < 1e-6 and abs(e.CenterOfMass.z) < 1e-6)
    df.create(df.MoveFace, doc, turned, [end], Distance=0, Angle=10, refs={"Axis": [(turned.Tip, mid)]})
    grown = abs(turned.Shape.Volume - 12000)
    check(close(grown, 0.5 * 10 * 10 * math.tan(math.radians(10)) * 30), "Move Face tilts the end about its edge",
          grown)

    copl = make_body(doc)
    step = copl.newObject("PartDesign::AdditiveBox", "Step")
    step.Length, step.Width, step.Height = 10, 30, 16
    doc.recompute()
    df.create(df.MakeCoplanar, doc, copl, [face(step.Shape, Z, 10)],
              refs={"Replacement": [(step, face(step.Shape, Z, 16))]})
    check(close(copl.Shape.Volume, 40 * 30 * 16), "Make Coplanar levels the step", copl.Shape.Volume)
    datum = copl.newObject("PartDesign::Plane", "Datum")
    datum.Placement = App.Placement(V(0, 0, 20), App.Rotation())
    doc.recompute()
    rep = df.create(df.ReplaceFace, doc, copl, [face(copl.Tip.Shape, Z)], refs={"Replacement": [(datum, "")]})
    check(close(copl.Shape.Volume, 40 * 30 * 20), "Replace Face goes up to a datum plane", copl.Shape.Volume)
    datum.Placement = App.Placement(V(0, 0, 25), App.Rotation())
    doc.recompute()
    check(close(copl.Shape.Volume, 40 * 30 * 25), "and follows the datum", (copl.Shape.Volume, rep.getStatusString()))

    # a reference in another, moved Body
    other = make_body(doc, size=(10, 10, 10))
    other.Placement = App.Placement(V(100, 0, 20), App.Rotation())
    mine = make_body(doc)
    mine.Placement = App.Placement(V(0, 0, 3), App.Rotation())
    doc.recompute()
    df.create(df.ReplaceFace, doc, mine, [face(mine.Tip.Shape, Z)],
              refs={"Replacement": [(other.Tip, face(other.Tip.Shape, Z))]})
    check(close(mine.Shape.Volume, 1200 * 27), "a face of another, moved body is used where it is", mine.Shape.Volume)

    # Emboss, Divide Face, Variable Blend, Tube
    em = make_body(doc)
    sk = doc.addObject("Part::Feature", "Outline")
    sk.Shape = Part.makePolygon([V(10, 10, 30), V(20, 10, 30), V(20, 20, 30), V(10, 20, 30), V(10, 10, 30)])
    raised = df.create(df.Emboss, doc, em, [face(em.Tip.Shape, Z)], refs={"Section": [(sk, "")]}, Height=3)
    check(close(em.Shape.Volume, 12300) and em.Tip is raised, "Emboss raises the outline in the Body", em.Shape.Volume)
    raised.Height, raised.Draft = -3, 10
    doc.recompute()
    t = 3 * math.tan(math.radians(10))
    want = 12000 - (100 + (10 - 2 * t) ** 2 + 10 * (10 - 2 * t)) * 3 / 3
    check(close(em.Shape.Volume, want), "recessed with 10 degrees of draft", (em.Shape.Volume, want))
    dv = make_body(doc)
    line = doc.addObject("Part::Feature", "Line")
    line.Shape = Part.makeLine(V(20, -5, 25), V(20, 35, 25))
    parted = df.create(df.DivideFace, doc, dv, [face(dv.Tip.Shape, Z)], refs={"Dividers": [(line, "")]})
    check(len(dv.Shape.Faces) == 7 and close(dv.Shape.Volume, 12000), "Divide Face gives two faces in the Body",
          (len(dv.Shape.Faces), parted.getStatusString()))
    vb = make_body(doc)
    top = next(f"Edge{i}" for i, e in enumerate(vb.Tip.Shape.Edges, 1)
               if abs(e.CenterOfMass.z - 10) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6)
    blend = df.create(df.VariableBlend, doc, vb, [top], StartRadius=2, EndRadius=4)
    k = 1 - math.pi / 4
    check(close(12000 - vb.Shape.Volume, k * 40 * (4 + 8 + 16) / 3, 1e-2), "Variable Radius Blend 2 to 4 mm",
          12000 - vb.Shape.Volume)
    small = [f for f in vb.Shape.Faces if type(f.Surface).__name__ != "Plane"]
    big_x = max(small[0].Vertexes, key=lambda v: 10 - v.Z).X if small else None
    blend.Reversed = True
    doc.recompute()
    now = [f for f in vb.Shape.Faces if type(f.Surface).__name__ != "Plane"]
    check(small and now and max(now[0].Vertexes, key=lambda v: 10 - v.Z).X != big_x,
          "Reversed swaps its ends", big_x)
    tb = make_body(doc)
    path = doc.addObject("Part::Feature", "Path")
    path.Shape = Part.makeLine(V(20, 15, -5), V(20, 15, 15))
    df.create(df.TubeInBody, doc, tb, [], refs={"Path": [(path, "")]}, OuterDiameter=8, Boolean="Subtract")
    check(close(tb.Shape.Volume, (1200 - 16 * math.pi) * 10), "Tube subtracts from the Body", tb.Shape.Volume)

    # ------------------------------------------------ history-free solids
    lump = doc.addObject("Part::Feature", "Imported")
    lump.Shape = Part.makeBox(20, 20, 20)
    lump.Placement = App.Placement(V(5, 6, 7), App.Rotation(Z, 30))
    loose = df.create(df.OffsetRegion, doc, lump, [face(lump.Shape, Z)], Distance=2)
    check(loose.TypeId == "Part::FeaturePython" and close(loose.Shape.Volume, 400 * 22)
          and close(loose.Shape.BoundBox.ZMax, 29), "on an imported, placed solid it lands in place",
          (loose.TypeId, loose.Shape.Volume, loose.Shape.BoundBox))
    again = df.create(df.PullFace, doc, loose, [face(loose.Shape, Z)], Distance=3)
    check(close(again.Shape.Volume, 400 * 25), "a second one builds on the first", again.Shape.Volume)
    pipe = df.create(df.Tube, doc, refs={"Path": [(path, "")]}, OuterDiameter=10, InnerDiameter=6)
    check(close(pipe.Shape.Volume, math.pi * 16 * 20), "a Tube of its own", pipe.Shape.Volume)
    path.Shape = Part.makeLine(V(20, 15, -5), V(20, 15, 25))
    doc.recompute()
    check(close(pipe.Shape.Volume, math.pi * 16 * 30), "follows its path", pipe.Shape.Volume)

    # ------------------------------------------------ curves and sheets
    rod = doc.addObject("Part::Cylinder", "Rod")
    rod.Radius, rod.Height = 10, 40
    doc.recompute()
    side = cylinder(rod.Shape, 10)
    iso = df.create(df.IsoparametricCurve, doc, refs={"Faces": [(rod, side)]}, Direction="V", Number=4)
    check(len(iso.Shape.Edges) == 4 and all(close(e.Length, 20 * math.pi) for e in iso.Shape.Edges),
          "four circles around a cylinder", [e.Length for e in iso.Shape.Edges])
    sec = df.create(df.SectionCurve, doc, refs={"Objects": [(rod, "")]}, Number=3)
    check(len(sec.Shape.Wires) == 3 and all(close(w.Length, 20 * math.pi) for w in sec.Shape.Wires),
          "three sections across it", [w.Length for w in sec.Shape.Wires])
    mark = doc.addObject("Part::Feature", "Mark")
    mark.Shape = Part.makeLine(V(30, -4, 20), V(30, 4, 20))
    proj = df.create(df.ProjectCurve, doc, refs={"Curves": [(mark, "")], "Faces": [(rod, side)]})
    arc = 20 * math.asin(4 / 30 / math.hypot(1, 4 / 30))      # the ends land where they point at the axis
    check(close(proj.Shape.Length, arc, 1e-3), "a line projected square onto it", (proj.Shape.Length, arc))
    ray = doc.addObject("Part::Feature", "Ray")
    ray.Shape = Part.makeLine(V(40, 0, 0), V(30, 0, 0))
    along = df.create(df.ProjectCurve, doc, refs={"Curves": [(mark, "")], "Faces": [(rod, side)], "Vector": [(ray, "Edge1")]})
    check(close(along.Shape.Length, 20 * math.asin(0.4), 1e-3) and along.Shape.BoundBox.XMin > 0,
          "and along a vector, on the near side only", (along.Shape.Length, along.Shape.BoundBox))
    strip = doc.addObject("Part::Box", "Strip")
    strip.Length, strip.Width, strip.Height = 40, 20, 5
    doc.recompute()
    rim = next(f"Edge{i}" for i, e in enumerate(strip.Shape.Edges, 1)
               if abs(e.CenterOfMass.z - 5) < 1e-6 and abs(e.CenterOfMass.x - 40) < 1e-6)
    law = df.create(df.LawExtension, doc, refs={"Curve": [(strip, rim)], "Face": [(strip, face(strip.Shape, Z))]},
                    StartLength=10, EndLength=20, Angle=0)
    check(close(law.Shape.Area, 20 * 15) and law.Shape.BoundBox.XMax > 59.9, "Law Extension runs on from the face",
          (law.Shape.Area, law.Shape.BoundBox))
    law.Angle = 90
    doc.recompute()
    check(close(law.Shape.BoundBox.ZMax, 25) and close(law.Shape.BoundBox.XMax, 40), "90 degrees stands along the normal",
          law.Shape.BoundBox)
    cl = df.create(df.Clothoid, doc, Constant=30, ArcLength=40)
    e = cl.Shape.Edges[0]
    check(close(e.Length, 40) and close(e.curvatureAt(e.LastParameter), 40 / 900, 1e-2),
          "Clothoid: length 40, end curvature s/A²", (e.Length, e.curvatureAt(e.LastParameter)))
    neg = df.create(df.Clothoid, doc, Constant=30, ArcLength=-40, Offset=3)
    a, b = neg.Shape.Edges
    gaps = [b.distToShape(Part.Vertex(a.valueAt(a.FirstParameter + (a.LastParameter - a.FirstParameter) * k / 8)))[0]
            for k in range(1, 8)]
    check(all(close(g, 3, 1e-3) for g in gaps), "the other branch's parallel curve stays 3 mm away", gaps)

    # ------------------------------------------------ undo, and save and reopen
    doc.UndoMode = 1
    ub = make_body(doc)
    tip = ub.Tip
    df.create(df.PullFace, doc, ub, [face(tip.Shape, Z)], Distance=5)
    doc.undo()
    doc.recompute()
    check(ub.Tip is tip and close(ub.Shape.Volume, 12000), "one undo takes it back",
          (getattr(ub.Tip, "Name", None), ub.Shape.Volume))
    want = {o.Name: o.Shape.Volume for o in doc.Objects if df.is_direct(o)}
    path_out = os.path.join(OUT, "direct.FCStd")
    doc.saveAs(path_out)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path_out)
    for o in doc.Objects:
        o.touch()
    doc.recompute()
    bad = [n for n, vol in want.items() if not df.is_direct(doc.getObject(n)) or not doc.getObject(n).isValid()
           or not close(doc.getObject(n).Shape.Volume, vol)]
    check(want and not bad, f"all {len(want)} features reopen and recompute the same",
          [(n, doc.getObject(n).getStatusString()) for n in bad])
    App.closeDocument(doc.Name)

    # ------------------------------------------------ a file saved by version 0.2.0
    copy = os.path.join(OUT, "old.FCStd")
    shutil.copy(os.path.join(REPO, "tests", "data", "features-0.2.0.FCStd"), copy)
    doc = App.openDocument(copy)
    doc.recompute()
    arc = 30 * math.asin(8 / 15)                              # 16 mm across a cylinder of radius 15
    want = {"PullFace": (df.PullFace, 18000), "OffsetRegion": (df.OffsetRegion, 15600),
            "ResizeHole": (df.ResizeFace, (1200 - 41 * math.pi) * 10), "MakeCoplanar": (df.MakeCoplanar, 14800),
            "ReplaceFace": (df.ReplaceFace, 26400), "ResizeBlend": (df.ResizeBlend, 17892.6991),
            "MakeCoaxial": (df.MakeCoaxial, 58931.8585), "DivideFace": (df.DivideFace, 12000),
            "Emboss": (df.Emboss, 12400), "VariableBlend": (df.VariableBlend, 17931.3512),
            "LawExtension": (df.LawExtension, 900)}
    bad = []
    for name, (cls, volume) in want.items():
        o = doc.getObject(name)
        if type(o.Proxy) is not cls or not o.isValid() or not close(o.Shape.Volume, volume):
            bad.append((name, type(o.Proxy).__name__, o.getStatusString(), o.Shape.Volume, volume))
    check(not bad, "the solids of a 0.2.0 file open as today's features, unchanged", bad)
    iso, sec, pro, spiral = (doc.getObject(n) for n in ("DerivedCurves", "DerivedCurves001", "DerivedCurves002",
                                                        "ClothoidCurve"))
    check(close(iso.Shape.Length, 4 * 30 * math.pi) and close(sec.Shape.Length, 403.9230)
          and pro.Shape.Length > arc and close(spiral.Shape.Length, 93.0556, 1e-3), "and its curves",
          [(o.getStatusString(), o.Shape.Length) for o in (iso, sec, pro, spiral)])
    check(dict(doc.getObject("PullFace").ExpressionEngine).get("Distance") is not None
          and "FaceNames" not in doc.getObject("PullFace").PropertiesList,
          "a formula stays on its value, the old properties are gone", doc.getObject("PullFace").ExpressionEngine)
    App.closeDocument(doc.Name)


try:
    main()
except Exception:
    check(False, "ran to the end", traceback.format_exc())
LOG.close()
os._exit(1 if failures else 0)
