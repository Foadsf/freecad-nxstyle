# SPDX-License-Identifier: LGPL-2.1-or-later
"""A part made by hand, written as an NXOpen journal and played again (run with freecadcmd; not part of the unit
tests):

    NXSTYLE_OUT=folder freecadcmd -M NXStyle tests/fc_nxopen_record.py

Each case makes features as FreeCAD's own dialogs do, records them, plays the journal in an empty part and compares
the bodies: the same number, volume, area and place. The journals stay in the folder. Prints one line per check,
writes them to results.txt, exits non-zero when one fails.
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
import Sketcher  # noqa: E402

from nxstyle.nxopen import host, play, record  # noqa: E402
from nxstyle.nxopen.session import Session  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []
V, S = App.Vector, Session.GetSession()


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" and not ok else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:                 # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def bodies(part):
    out = []
    for b in part.Bodies:
        s = b._shape()
        out.append([round(x, 4) for x in (s.Volume, s.Area, *s.CenterOfMass)])
    return sorted(out)


def sketch(body, name="Sketch", placement=None):
    s = body.newObject("Sketcher::SketchObject", name)
    s.Placement = placement or App.Placement()
    return s


def rectangle(s, x0, y0, x1, y1, constrain=False):
    n = s.GeometryCount
    p = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
    for i in range(4):
        s.addGeometry(Part.LineSegment(p[i], p[(i + 1) % 4]))
    if constrain:
        for i in range(4):
            s.addConstraint(Sketcher.Constraint("Coincident", n + i, 2, n + (i + 1) % 4, 1))
        for i, kind in enumerate(("Horizontal", "Vertical", "Horizontal", "Vertical")):
            s.addConstraint(Sketcher.Constraint(kind, n + i))
        s.addConstraint(Sketcher.Constraint("Coincident", n, 1, -1, 1))
        s.addConstraint(Sketcher.Constraint("DistanceX", n, 1, n, 2, x1 - x0))
        s.addConstraint(Sketcher.Constraint("DistanceY", n + 1, 1, n + 1, 2, y1 - y0))


def add(body, type_, name, **props):
    o = body.newObject(type_, name)
    for k, v in props.items():
        setattr(o, k, v)
    App.ActiveDocument.recompute()
    if o.isDerivedFrom("PartDesign::Feature"):
        body.Tip = o
    return o


def edges(o, test):
    return [f"Edge{i}" for i, e in enumerate(o.Shape.Edges, 1) if test(e)]


def upright(e):
    return isinstance(e.Curve, Part.Line) and abs(abs(e.tangentAt(e.FirstParameter).z) - 1) < 1e-9


# ---------------------------------------------------------------------------- parts made by hand
def make_plate(doc):
    """Sketch, Pad, Pocket through all, Hole, Fillet, Chamfer."""
    b = doc.addObject("PartDesign::Body", "Body")
    s = sketch(b)
    rectangle(s, 0, 0, 80, 50, True)
    pad = add(b, "PartDesign::Pad", "Pad", Profile=s, Length=12)
    s2 = sketch(b, "Slot", App.Placement(V(0, 0, 12), App.Rotation()))
    rectangle(s2, 30, 20, 50, 30)
    add(b, "PartDesign::Pocket", "Pocket", Profile=s2, Type="ThroughAll")
    s3 = sketch(b, "Points", App.Placement(V(0, 0, 12), App.Rotation()))
    for p in ((10, 10), (70, 40)):
        s3.addGeometry(Part.Circle(V(*p, 0), V(0, 0, 1), 3))
    hole = add(b, "PartDesign::Hole", "Hole", Profile=s3, Diameter=6, DepthType="ThroughAll")
    fillet = add(b, "PartDesign::Fillet", "Fillet", Base=(hole, edges(hole, lambda e: upright(e) and (
        abs(e.CenterOfMass.x) < 1e-6 or abs(e.CenterOfMass.x - 80) < 1e-6))), Radius=5)
    add(b, "PartDesign::Chamfer", "Chamfer", Base=(fillet, edges(fillet, lambda e: isinstance(
        e.Curve, Part.Circle) and abs(e.CenterOfMass.z - 12) < 1e-6 and e.Curve.Radius < 4)), Size=1)
    return pad


def make_turned(doc):
    """A revolution about the sketch's axis, a groove, a polar pattern of pockets."""
    b = doc.addObject("PartDesign::Body", "Body")
    s = sketch(b, "Section", App.Placement(V(), App.Rotation(V(1, 0, 0), 90)))
    rectangle(s, 5, 0, 30, 20)
    add(b, "PartDesign::Revolution", "Revolution", Profile=s, ReferenceAxis=(s, ["V_Axis"]), Angle=360)
    g = sketch(b, "Neck", App.Placement(V(), App.Rotation(V(1, 0, 0), 90)))
    rectangle(g, 27, 8, 35, 12)
    add(b, "PartDesign::Groove", "Groove", Profile=g, ReferenceAxis=(g, ["V_Axis"]), Angle=360)
    h = sketch(b, "Bore", App.Placement(V(0, 0, 20), App.Rotation()))
    h.addGeometry(Part.Circle(V(17, 0, 0), V(0, 0, 1), 3))
    pocket = add(b, "PartDesign::Pocket", "Pocket", Profile=h, Length=6)
    add(b, "PartDesign::PolarPattern", "PolarPattern", Originals=[pocket], Axis=(h, ["N_Axis"]), Angle=360,
        Occurrences=5)


def make_primitives(doc):
    """Primitives in two bodies joined by a Boolean; a linear pattern, a mirror, a shell."""
    b = doc.addObject("PartDesign::Body", "Body")
    add(b, "PartDesign::AdditiveBox", "Box", Length=60, Width=30, Height=20)
    c = add(b, "PartDesign::SubtractiveCylinder", "Cylinder", Radius=3, Height=20,
            Placement=App.Placement(V(10, 8, 0), App.Rotation()))
    line = add(b, "PartDesign::Line", "Line", Placement=App.Placement(V(), App.Rotation(V(0, 0, 1), V(1, 0, 0))))
    add(b, "PartDesign::LinearPattern", "Pattern", Originals=[c], Direction=(line, [""]), Mode="Extent", Length=40,
        Occurrences=3)
    plane = add(b, "PartDesign::Plane", "Plane", Placement=App.Placement(V(0, 15, 0), App.Rotation(
        V(0, 0, 1), V(0, 1, 0))))
    add(b, "PartDesign::Mirrored", "Mirrored", Originals=[c], MirrorPlane=(plane, [""]))
    t = doc.addObject("PartDesign::Body", "Tool")
    add(t, "PartDesign::AdditiveCone", "Cone", Radius1=15, Radius2=8, Height=15,
        Placement=App.Placement(V(30, 15, 20), App.Rotation()))
    add(t, "PartDesign::AdditiveSphere", "Sphere", Radius=8, Placement=App.Placement(V(30, 15, 35), App.Rotation()))
    join = add(b, "PartDesign::Boolean", "Boolean", Type="Fuse", Group=[t])
    return join


def make_shell(doc):
    b = doc.addObject("PartDesign::Body", "Body")
    box = add(b, "PartDesign::AdditiveBox", "Box", Length=60, Width=30, Height=20,
              Placement=App.Placement(V(5, 0, 0), App.Rotation(V(0, 0, 1), 30)))
    top = next(f"Face{i}" for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 20) < 1e-6)
    add(b, "PartDesign::Thickness", "Shell", Base=(box, [top]), Value=2, Reversed=True, Join="Intersection")


def make_driven(doc):
    """Dimensions driven by NX-Style's Expressions sheet; a symmetric and a two-sided extrusion with a draft."""
    sheet = doc.addObject("Spreadsheet::Sheet", "Expressions")
    sheet.set("A1", "Name")
    sheet.set("B1", "Value")
    for row, (name, text) in enumerate((("width", "=40 mm"), ("depth", "=width / 2 + 5 mm")), 2):
        sheet.set(f"A{row}", name)
        sheet.set(f"B{row}", text)
        sheet.setAlias(f"B{row}", name)
    doc.recompute()
    b = doc.addObject("PartDesign::Body", "Body")
    s = sketch(b)
    rectangle(s, 0, 0, 40, 25, True)
    s.setExpression("Constraints[9]", "Expressions.width")
    s.setExpression("Constraints[10]", "Expressions.depth")
    pad = add(b, "PartDesign::Pad", "Pad", Profile=s, Length=10, Length2=6, SideType="Two sides")
    pad.setExpression("Length", "Expressions.width / 4")
    s2 = sketch(b, "Boss", App.Placement(V(20, 12, 10), App.Rotation()))
    s2.addGeometry(Part.Circle(V(0, 0, 0), V(0, 0, 1), 6))
    add(b, "PartDesign::Pad", "Boss", Profile=s2, Length=8, TaperAngle=-5)
    other = doc.addObject("PartDesign::Body", "Other")
    s4 = sketch(other, "Bar", App.Placement(V(100, 0, 0), App.Rotation(V(0, 1, 0), 90)))
    s4.addGeometry(Part.ArcOfCircle(Part.Circle(V(0, 0, 0), V(0, 0, 1), 5), 0, math.pi))
    s4.addGeometry(Part.LineSegment(V(-5, 0, 0), V(5, 0, 0)))
    add(other, "PartDesign::Pad", "Bar", Profile=s4, Length=30, SideType="Symmetric")
    doc.recompute()


def make_unrecordable(doc):
    b = doc.addObject("PartDesign::Body", "Body")
    add(b, "PartDesign::AdditiveBox", "Box", Length=10, Width=10, Height=10)
    add(b, "PartDesign::AdditiveTorus", "Torus", Radius1=8, Radius2=2)


def make_framed(doc):
    """A pad of loose curves with a hole in it, and a disc in the hole: FreeCAD holds them in a binder."""
    b = doc.addObject("PartDesign::Body", "Body")
    b.AllowCompound = True
    p = [V(0, 0, 0), V(30, 0, 0), V(30, 30, 0), V(0, 30, 0)]
    shapes = [Part.makeLine(p[i], p[(i + 1) % 4]) for i in range(4)]
    shapes += [Part.makeCircle(r, V(15, 15, 0)) for r in (10, 5)]
    section = []
    for s in shapes:
        c = doc.addObject("Part::Feature", "Curve")
        c.Shape = s
        section.append((c, ("",)))
    binder = add(b, "PartDesign::SubShapeBinder", "Section", Support=section, MakeFace=True)
    doc.recompute()
    add(b, "PartDesign::Pad", "Pad", Profile=host.regions(binder), Length=10)


# ---------------------------------------------------------------------------- record, play, compare
def round_trip(name, make):
    doc = App.newDocument(name)
    make(doc)
    doc.recompute()
    bad = [o.Name for o in doc.Objects if not o.isValid()]
    check(not bad, f"{name}: the fixture is sound", bad)
    part = S.Parts._of(doc)
    text, lost = record.journal(part, (), name)
    path = os.path.join(OUT, name + ".py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    want = bodies(part)
    copy = App.newDocument(name + "Played")
    result = play.play(path)
    check(result.ok, f"{name}: the journal plays", result.text())
    got = bodies(S.Parts._of(copy))
    check(want and got == want, f"{name}: the same bodies", f"\n  made {want}\n  played {got}")
    return text, lost, part, S.Parts._of(copy)


def main():
    for name, make in (("Plate", make_plate), ("Turned", make_turned), ("Primitives", make_primitives),
                       ("Shell", make_shell), ("Driven", make_driven), ("Framed", make_framed)):
        try:
            text, lost, _part, played = round_trip(name, make)
            check(not lost and "NOT RECORDED" not in text, f"{name}: every feature is written", lost)
            if name == "Driven":
                x = played.Expressions
                x.Edit(x.FindObject("width"), "60")
                S.UpdateManager.DoUpdate(0)
                v = max(b[0] for b in bodies(played))
                boss = v - 60 * 35 * (15 + 6)
                check(200 < boss < 1200, "Driven: the played part follows its expressions", (v, boss))
        except BaseException as err:
            check(False, f"{name} runs to its end", f"{type(err).__name__}: {err}")
            traceback.print_exc()
            with open(os.path.join(OUT, "tracebacks.txt"), "a", encoding="utf-8") as f:
                f.write(f"== {name}\n{traceback.format_exc()}\n")
        for d in list(App.listDocuments()):
            App.closeDocument(d)
    doc = App.newDocument("Lost")
    make_unrecordable(doc)
    text, lost = record.journal(S.Parts._of(doc), (), "Lost")
    check(len(lost) == 1 and "Torus" in lost[0] and "NOT RECORDED: Torus" in text and "1 of its features" in text,
          "a feature that cannot be written is named in the journal", (lost, text))
    before = record.names_of(S.Parts._of(doc))
    b = doc.Body
    add(b, "PartDesign::AdditiveBox", "Later", Length=30, Width=5, Height=5)
    text, lost = record.journal(S.Parts._of(doc), before, "Later")
    check(text.count("CommitFeature") == 1 and "FindObject(" in text and not lost,
          "a recording writes only what was made since it began", text)
    print(f"{len(failures)} failed", flush=True)


try:
    main()
except Exception:
    check(False, "the script ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)