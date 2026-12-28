# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parts to try NX-Style on, the Examples groups of the ribbon (our own designs). The tutorials start from them.

  guide_wheel()   the six loose parts of a guide wheel in an assembly without constraints (Assemblies > Examples)
  bearing_flange() a flange with a bearing bore and six bolt holes, without PMI (PMI > Examples)

Each is an ordinary document: bodies with sketches and features, to look into and change. The piston engine is in
motion_examples.py, beside Motion's other examples."""

import math

import FreeCAD as App
import Part

from . import config, motion_examples
from .pictures import FINISHES

V, R, P = App.Vector, App.Rotation, App.Placement
XZ = P(V(), R(V(1, 0, 0), 90))                  # a sketch's x along X, its y along Z


def line(a, b):
    return Part.LineSegment(V(*a, 0), V(*b, 0))


def closed(*points):
    return [line(points[i], points[(i + 1) % len(points)]) for i in range(len(points))]


def circle(x, y, r):
    return Part.Circle(V(x, y, 0), V(0, 0, 1), r)


def rounded(w, h, r):
    """A w x h rectangle about the origin with corners of radius r."""
    x, y, z = w / 2, h / 2, V(0, 0, 1)
    out = [line((-x + r, -y), (x - r, -y)), line((x, -y + r), (x, y - r)), line((x - r, y), (-x + r, y)),
           line((-x, y - r), (-x, -y + r))]
    for cx, cy, a in ((x - r, -y + r, -90), (x - r, y - r, 0), (-x + r, y - r, 90), (-x + r, -y + r, 180)):
        out.append(Part.ArcOfCircle(Part.Circle(V(cx, cy, 0), z, r), math.radians(a), math.radians(a + 90)))
    return out


class Builder:
    """Features of one body, one after the other."""

    def __init__(self, doc, name):
        self.doc, self.body = doc, doc.addObject("PartDesign::Body", name.replace(" ", ""))
        self.body.Label = name

    def sketch(self, name, geometry, placement=None):
        s = self.body.newObject("Sketcher::SketchObject", f"{name}Sketch")
        s.Placement = placement or P()
        s.addGeometry(geometry, False)
        if App.GuiUp:
            s.Visibility = False
        return s

    def feature(self, kind, name, geometry, placement=None, **values):
        f = self.body.newObject(f"PartDesign::{kind}", name)
        f.Profile = self.sketch(name, geometry, placement)
        if kind in ("Revolution", "Groove"):
            f.ReferenceAxis = (f.Profile[0], [values.pop("axis", "V_Axis")])
            f.Angle = 360
        for key, value in values.items():
            setattr(f, key, value)
        return self.done(f)

    def pattern(self, name, feature, count, axis):
        f = self.body.newObject("PartDesign::PolarPattern", name)
        f.Originals = [feature]
        f.Axis = axis
        f.Occurrences = count
        f.Angle = 360
        return self.done(f)

    def dress(self, kind, name, base, edges, size):
        f = self.body.newObject(f"PartDesign::{kind}", name)
        f.Base = (base, edges)
        setattr(f, "Radius" if kind == "Fillet" else "Size", size)
        return self.done(f)

    def done(self, feature):
        self.body.Tip = feature
        self.doc.recompute()
        if not feature.isValid():
            raise RuntimeError(f"{self.body.Label}: {feature.Label} failed")
        if App.GuiUp:
            for f in self.body.Group:
                if f.isDerivedFrom("PartDesign::Feature"):
                    f.Visibility = f is feature
        return feature


def edges_where(shape, test):
    out = []
    for i, e in enumerate(shape.Edges, 1):
        try:
            if test(e):
                out.append(f"Edge{i}")
        except Exception:
            continue
    return out


def circles_at(radius, z, axis="z"):
    """An edge test: full circles of a radius at a height."""
    return lambda e: isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - radius) < 1e-6 and \
        abs(getattr(e.Curve.Center, axis) - z) < 1e-6


# ------------------------------------------------------------------ the guide wheel
WHEEL = {"axis": 62.0, "gap": 32.0, "ear": 10.0, "axle": 12.0, "bush": 18.0, "wheel": 26.0, "rim": 44.0}


def _bracket(doc):
    d = WHEEL
    b = Builder(doc, "Bracket")
    holes = [circle(x, y, 4.5) for x in (-42, 42) for y in (-22, 22)]
    b.feature("Pad", "Base", rounded(108, 68, 10) + holes, Length=10)
    half, z0 = 17.0, 10.0
    ear = [line((-half - 7, z0), (half + 7, z0)), line((half + 7, z0), (half, d["axis"])),
           Part.ArcOfCircle(Part.Circle(V(0, d["axis"], 0), V(0, 0, 1), half), 0, math.pi),
           line((-half, d["axis"]), (-half - 7, z0)), circle(0, d["axis"], d["axle"] / 2)]
    out = d["gap"] / 2 + d["ear"]
    for name, y in (("FrontEar", -d["gap"] / 2), ("BackEar", out)):
        b.feature("Pad", name, ear, P(V(0, y, 0), R(V(1, 0, 0), 90)), Length=d["ear"])
    top = [e for e in edges_where(b.body.Tip.Shape, lambda e: abs(e.CenterOfMass.z - 10) < 1e-6
                                  and abs(abs(e.CenterOfMass.y) - d["gap"] / 2 - (d["ear"] if e.Length > 40 else 5)) < 1e-6
                                  and abs(e.CenterOfMass.x) < 1e-6)]
    if top:
        b.dress("Fillet", "Root", b.body.Tip, top, 4)
    return b.body


def _wheel(doc):
    d = WHEEL
    w, r, c = d["wheel"] / 2, d["rim"], d["bush"] / 2
    b = Builder(doc, "Wheel")
    # along X here; the profile is the half section: hub, web, rim with a round groove
    section = b.feature("Revolution", "Section", [
        line((-w, c), (w, c)), line((w, c), (w, 17)), line((w, 17), (6, 20)), line((6, 20), (6, 30)),
        line((6, 30), (w, 32)), line((w, 32), (w, r)), line((w, r), (8, r)),
        Part.Arc(V(8, r, 0), V(0, r - 8, 0), V(-8, r, 0)), line((-8, r), (-w, r)), line((-w, r), (-w, 32)),
        line((-w, 32), (-6, 30)), line((-6, 30), (-6, 20)), line((-6, 20), (-w, 17)), line((-w, 17), (-w, c))],
        P(), axis="H_Axis")
    hole = b.feature("Pocket", "Lightening", [circle(0, 25, 3.8)], P(V(0, 0, 0), R(V(0, 1, 0), 90) * R(V(0, 0, 1), 90)),
                     Type="ThroughAll", Midplane=True)
    b.pattern("Holes", hole, 8, (section.Profile[0], ["H_Axis"]))
    return b.body


def _revolved(doc, name, points, chamfer=None):
    b = Builder(doc, name)
    f = b.feature("Revolution", "Section", closed(*points), XZ)
    if chamfer:
        radius, z, size = chamfer
        b.dress("Chamfer", "Chamfer", f, edges_where(f.Shape, circles_at(radius, z)), size)
    return b.body


def _bush(doc):
    d = WHEEL
    i, o, t = d["axle"] / 2, d["bush"] / 2, (d["gap"] - d["wheel"]) / 2
    return _revolved(doc, "Bush", [(i, -t), (o + 5, -t), (o + 5, 0), (o, 0), (o, 12), (i, 12)])


def _axle(doc):
    d = WHEEL
    r, long = d["axle"] / 2, d["gap"] + 2 * d["ear"] + 11
    return _revolved(doc, "Axle", [(0, -6), (r + 4, -6), (r + 4, 0), (r, 0), (r, long), (0, long)], (r, long, 1.5))


def _nut(doc):
    d = WHEEL
    r, s = d["axle"] / 2, 9.5
    b = Builder(doc, "Cap Nut")
    pts = [(2 * s / math.sqrt(3) * math.cos(math.radians(60 * k)), 2 * s / math.sqrt(3) * math.sin(math.radians(60 * k)))
           for k in range(6)]
    b.feature("Pad", "Hexagon", closed(*pts), Length=9)
    b.feature("Revolution", "Dome", [line((0, 9), (8, 9)), Part.Arc(V(8, 9, 0), V(5.66, 14.66, 0), V(0, 17, 0)),
                                     line((0, 17), (0, 9))], XZ)
    b.feature("Pocket", "Thread", [circle(0, 0, r)], Length=12, Reversed=True)
    return b.body


GUIDE_WHEEL = {"Bracket": "blue", "Wheel": "orange", "Bush": "brass", "Axle": "steel", "Cap Nut": "graphite"}
# taken apart as a fitter would: the nut and the axle out, the wheel up and out of the bracket, then its bushes
APART = ((("Axle",), "Y", -95.0), (("Cap Nut",), "Y", 45.0), (("Wheel", "Bush", "Second Bush"), "Z", 95.0),
         (("Bush",), "Y", -45.0), (("Second Bush",), "Y", 45.0))


def guide_wheel(doc=None):
    """Bracket, wheel, two bushes, axle and cap nut, loose beside each other. Returns (assembly, {name: component})."""
    doc = doc or App.newDocument("GuideWheel")
    parts = doc.addObject("App::DocumentObjectGroup", "Parts")
    bodies = {}
    for make in (_bracket, _wheel, _bush, _axle, _nut):
        body = make(doc)
        bodies[body.Label] = body
        body.Label = f"{body.Label} Part"               # the component has the name
        parts.addObject(body)
    asm = motion_examples.new_assembly(doc, "Guide wheel")
    # loose on the table, turned as they go in: Fit wants the axes of pin and hole roughly parallel, as NX does
    along, against = R(V(1, 0, 0), -90), R(V(1, 0, 0), 90)
    at = {"Bracket": P(), "Wheel": P(V(125, 0, WHEEL["rim"]), R(V(0, 0, 1), 90)), "Axle": P(V(-95, -40, 10), along),
          "Bush": P(V(-95, 45, 14), along), "Second Bush": P(V(-130, 45, 14), against),
          "Cap Nut": P(V(-130, -20, 11), along)}
    links = {}
    for name, placement in at.items():
        links[name] = motion_examples._link(asm, bodies["Bush" if name == "Second Bush" else name], name.replace(" ", ""),
                                            placement)
        links[name].Label = name
    for name, body in bodies.items():
        body.Visibility = False
        paint(body, GUIDE_WHEEL[name])
    doc.recompute()
    return asm, links


# ------------------------------------------------------------------ the bearing flange
FLANGE = {"plate": 100.0, "thick": 12.0, "boss": 56.0, "height": 40.0, "bore": 35.0, "pitch": 80.0, "hole": 9.0}


def bearing_flange(doc=None):
    """Ø100 x 12 with a Ø56 boss 40 high, a Ø35 bore and six Ø9 holes on Ø80, blended and chamfered. Returns the body."""
    d = FLANGE
    doc = doc or App.newDocument("BearingFlange")
    b = Builder(doc, "Bearing Flange")
    bore, boss, plate = d["bore"] / 2, d["boss"] / 2, d["plate"] / 2
    f = b.feature("Revolution", "Section", closed((bore, 0), (plate, 0), (plate, d["thick"]), (boss, d["thick"]),
                                                  (boss, d["height"]), (bore, d["height"])), XZ)
    hole = b.feature("Pocket", "BoltHole", [circle(d["pitch"] / 2, 0, d["hole"] / 2)], Type="ThroughAll", Reversed=True)
    ring = b.pattern("BoltHoles", hole, 6, (f.Profile[0], ["V_Axis"]))
    blend = b.dress("Fillet", "Blend", ring, edges_where(ring.Shape, circles_at(boss, d["thick"])), 4)
    b.dress("Chamfer", "Lead", blend, edges_where(blend.Shape, circles_at(boss, d["height"])), 1.5)
    paint(b.body, "blue")
    return b.body


def paint(body, finish):
    from .pictures import colour
    assert finish in FINISHES
    motion_examples._paint(body, colour(finish))


# ------------------------------------------------------------------ the commands
class Example:
    def __init__(self, title, tip, icon, make):
        self.title, self.tip, self.icon, self.make = title, tip, icon, make

    def GetResources(self):
        return {"MenuText": self.title, "ToolTip": self.tip, "Pixmap": config.resource("icons", self.icon)}

    def IsActive(self):
        import FreeCADGui as Gui
        return not Gui.Control.activeDialog()

    def Activated(self):
        import FreeCADGui as Gui
        doc = App.newDocument(self.title.replace(" ", ""))
        doc.openTransaction(self.title)
        try:
            self.make(doc)
        except Exception:
            doc.abortTransaction()
            raise
        doc.commitTransaction()
        Gui.activeDocument().activeView().viewIsometric()
        Gui.SendMsgToActiveView("ViewFit")


COMMANDS = {
    "NXStyle_ExampleGuideWheel": Example(
        "Guide Wheel Parts", "A new assembly with the six loose parts of a guide wheel, to constrain and explode",
        "example_guide_wheel.svg", guide_wheel),
    "NXStyle_ExampleFlange": Example(
        "Bearing Flange", "A new part to document with PMI: a flange with a bearing bore and six bolt holes",
        "example_flange.svg", bearing_flange),
}
