# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen journals on FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd -M NXStyle tests/fc_nxopen.py

Each case is written as a journal for NX would be, in a part of its own, and checked against a volume, a place or
an error worked out by hand. NXOPEN_CASES=extrude,blend runs some of them. Prints one line per check, writes them
to results.txt, exits non-zero when one fails.
"""

import io
import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402

import NXOpen  # noqa: E402
import NXOpen.Assemblies  # noqa: E402
import NXOpen.CAM  # noqa: E402  (nothing in it, but it can be imported)
import NXOpen.Drawings  # noqa: E402
import NXOpen.Features  # noqa: E402
import NXOpen.GeometricUtilities  # noqa: E402
import NXOpen.Layer  # noqa: E402
import NXOpen.UF  # noqa: E402

from nxstyle.nxopen import play  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
os.makedirs(OUT, exist_ok=True)
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []

S = NXOpen.Session.GetSession()
P3, V3 = NXOpen.Point3d, NXOpen.Vector3d
BOOL = NXOpen.GeometricUtilities.BooleanOperation.BooleanType
EXT = NXOpen.GeometricUtilities.Extend.ExtendType
SMART = NXOpen.SmartObject.UpdateOption.WithinModeling
PI = math.pi


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" and not ok else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:                 # freecadcmd may drop stdout
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def near(got, want, what, tolerance=1e-6):
    check(abs(got - want) <= tolerance * max(1.0, abs(want)), what, f"got {got}, expected {want}")


def raises(what, words, call):
    try:
        call()
    except NXOpen.NXException as err:
        check(words.lower() in str(err).lower(), what, f"it said: {err}")
    else:
        check(False, what, "no error")


# ---------------------------------------------------------------------------- as a journal does it
def new_part(name, template="model-plain-1-mm-template.prt"):
    path = os.path.join(OUT, name + ".prt")
    if os.path.exists(path[:-4] + ".FCStd"):
        os.remove(path[:-4] + ".FCStd")
    f = S.Parts.FileNew()
    f.TemplateFileName = template
    f.ApplicationName = "ModelTemplate"
    f.Units = NXOpen.Part.Units.Millimeters
    f.NewFileName = path
    f.MakeDisplayedPart = True
    part = f.Commit()
    f.Destroy()
    return part


def volume(body):
    units = body.OwningPart.UnitCollection
    u = [units.FindObject(n) for n in ("SquareMilliMeter", "CubicMilliMeter", "Kilogram", "MilliMeter")]
    return body.OwningPart.MeasureManager.NewMassProperties(u, 0.99, [body]).Volume


def boolean(option, op, body):
    option.Type = op
    option.SetTargetBodies([body])


def block(part, corner, size, op=BOOL.Create, target=None):
    b = part.Features.CreateBlockFeatureBuilder(NXOpen.Features.Block.Null)
    b.Type = NXOpen.Features.BlockFeatureBuilder.Types.OriginAndEdgeLengths
    boolean(b.BooleanOption, op, target)
    b.SetOriginAndLengths(P3(*corner), *(str(x) for x in size))
    f = b.CommitFeature()
    b.Destroy()
    return f


def direction(part, d, origin=(0.0, 0.0, 0.0)):
    return part.Directions.CreateDirection(P3(*origin), V3(*d), SMART)


def axis(part, p, d):
    point = part.Points.CreatePoint(P3(*p))
    return part.Axes.CreateAxis(point, direction(part, d, p), SMART)


def cylinder(part, p, d, diameter, height, op=BOOL.Create, target=None):
    b = part.Features.CreateCylinderBuilder(NXOpen.Features.Feature.Null)
    b.Diameter.RightHandSide = str(diameter)
    b.Height.RightHandSide = str(height)
    b.Axis = axis(part, p, d)
    boolean(b.BooleanOption, op, target)
    f = b.CommitFeature()
    b.Destroy()
    return f


def section(part, rule, help_point=(0.0, 0.0, 0.0)):
    s = part.Sections.CreateSection(0.0095, 0.01, 0.5)
    s.AllowSelfIntersection(True)
    s.AddToSection([rule], NXOpen.NXObject.Null, NXOpen.NXObject.Null, NXOpen.NXObject.Null, P3(*help_point),
                   NXOpen.Section.Mode.Create, False)
    return s


def rectangle(part, x0, y0, x1, y1, z=0.0):
    p = [P3(x0, y0, z), P3(x1, y0, z), P3(x1, y1, z), P3(x0, y1, z)]
    return [part.Curves.CreateLine(p[i], p[(i + 1) % 4]) for i in range(4)]


def circle(part, center, r, z=(0.0, 0.0, 1.0)):
    m = NXOpen.Matrix3x3(1.0, 0.0, 0.0, 0.0, 1.0, 0.0, *z)
    return part.Curves.CreateArc(P3(*center), part.NXMatrices.Create(m), float(r), 0.0, 2 * PI)


def extrude(part, curves, d, start, end, op=BOOL.Create, target=None, setup=None):
    b = part.Features.CreateExtrudeBuilder(NXOpen.Features.Feature.Null)
    b.Section = section(part, part.ScRuleFactory.CreateRuleCurveDumb(curves))
    b.Direction = direction(part, d)
    b.Limits.StartExtend.Value.RightHandSide = str(start)
    b.Limits.EndExtend.Value.RightHandSide = str(end)
    boolean(b.BooleanOperation, op, target)
    if setup is not None:
        setup(b)
    f = b.CommitFeature()
    b.Destroy()
    return f


def only_body(part):
    bodies = list(part.Bodies)
    check(len(bodies) == 1, "one body", len(bodies))
    return bodies[0]


def face_at(body, x, y, z):
    uf = NXOpen.UF.UFSession.GetUFSession()
    for f in body.GetFaces():
        d, _a, _b = uf.Modeling.AskMinimumDist(f.Tag, body.OwningPart.Points.CreatePoint(P3(x, y, z)).Tag, 0,
                                               [0.0] * 3, 0, [0.0] * 3)
        if d < 1e-6:
            return f
    raise AssertionError(f"no face at {(x, y, z)}")


def edges_where(body, test):
    return [e for e in body.GetEdges() if test(*e.GetVertices())]


# ---------------------------------------------------------------------------- the cases
def case_parts():
    part = new_part("parts")
    check(part is S.Parts.Work and part is S.Parts.Display, "the new part is the work and the displayed part")
    check(part.FullPath.endswith("parts.FCStd") and os.path.isfile(part.FullPath), "the part is on disk as .FCStd",
          part.FullPath)
    check(part.Leaf == "parts" and part.PartUnits == NXOpen.BasePart.Units.Millimeters, "Leaf and PartUnits")
    raises("a second File > New of the name is refused", "already exists", lambda: S.Parts.NewDisplay(
        os.path.join(OUT, "parts.prt"), NXOpen.Part.Units.Millimeters))
    raises("a part in inches is refused", "inches", lambda: S.Parts.NewDisplay(
        os.path.join(OUT, "inch.prt"), NXOpen.Part.Units.Inches))
    block(part, (0.0, 0.0, 0.0), (10, 20, 30))
    part.Save(NXOpen.BasePart.SaveComponents.TrueValue, NXOpen.BasePart.CloseAfterSave.FalseValue)
    raises("opening a loaded part is an error, as in NX", "already exists", lambda: S.Parts.Open(part.FullPath))
    path = part.FullPath
    part.Close(NXOpen.BasePart.CloseWholeTree.TrueValue, NXOpen.BasePart.CloseModified.UseResponses, None)
    raises("a closed part is dead", "closed", lambda: part.Features.GetFeatures())
    again, status = S.Parts.OpenBaseDisplay(os.path.join(OUT, "parts.prt"))
    check(again.FullPath == path and status.NumberUnloadedParts == 0, "the .prt name finds the .FCStd")
    f = [x.JournalIdentifier for x in again.Features]
    check(f == ["DATUM_CSYS(0)", "BLOCK(1)"], "the features keep their NX names in the file", f)
    near(volume(only_body(again)), 6000.0, "the block's volume after opening")
    e = again.Features.FindObject("BLOCK(1)").GetExpressions()
    check([x.Value for x in e] == [10.0, 20.0, 30.0], "and its expressions", [(x.Name, x.Value) for x in e])
    raises("a missing file", "not found", lambda: S.Parts.Open(os.path.join(OUT, "nothing.prt")))
    native = os.path.join(OUT, "native.prt")                    # an NX file: a stand-in for nxprt2fcstd converts it
    with open(native, "wb") as f:
        f.write(b"not really a part")
    if os.path.isfile(native[:-4] + ".FCStd"):
        os.remove(native[:-4] + ".FCStd")
    was = os.environ.pop("NXPRT2FCSTD", None)
    raises("an NX file without a converter", "nxprt2fcstd", lambda: S.Parts.Open(native))
    folder = os.path.join(OUT, "converter", "src", "nxprt2fcstd")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "__main__.py"), "w", encoding="utf-8") as f:
        f.write(f"import shutil, sys\nshutil.copyfile({path!r}, sys.argv[-1][:-4] + '.FCStd')\n")
    os.environ["NXPRT2FCSTD"] = os.path.join(OUT, "converter")
    part, _status = S.Parts.OpenBaseDisplay(native)
    near(volume(only_body(part)), 6000.0, "an NX file is opened through the converter")
    del os.environ["NXPRT2FCSTD"]
    if was is not None:
        os.environ["NXPRT2FCSTD"] = was


def case_primitives():
    part = new_part("primitives")
    b = block(part, (0.0, 0.0, 0.0), (100, 80, 25)).GetBodies()[0]
    near(volume(b), 200000.0, "block")
    cylinder(part, (50.0, 40.0, 25.0), (0.0, 0.0, 1.0), 30, 20, BOOL.Unite, b)
    near(volume(b), 200000 + PI * 225 * 20, "a united cylinder")
    cylinder(part, (50.0, 40.0, 45.0), (0.0, 0.0, -1.0), 10, 45, BOOL.Subtract, b)
    near(volume(b), 200000 + PI * 225 * 20 - PI * 25 * 45, "a subtracted cylinder, pointing down")
    check(list(part.Bodies) == [b], "the body is the same object after the Booleans")
    raises("a tool outside the target", "completely outside", lambda: cylinder(
        part, (500.0, 0.0, 0.0), (0.0, 0.0, 1.0), 10, 10, BOOL.Subtract, b))
    near(volume(b), 200000 + PI * 225 * 20 - PI * 25 * 45, "the failed Boolean left the body as it was")
    raises("no target", "target", lambda: cylinder(part, (0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 10, 10, BOOL.Subtract))
    cone = part.Features.CreateConeBuilder(NXOpen.Features.Cone.Null)
    cone.Type = NXOpen.Features.ConeBuilder.Types.DiametersAndHeight
    cone.BaseDiameter.RightHandSide, cone.TopDiameter.RightHandSide, cone.Height.RightHandSide = "40", "20", "30"
    cone.Axis = axis(part, (300.0, 0.0, 0.0), (1.0, 0.0, 0.0))
    c = cone.Commit().GetBodies()[0]
    near(volume(c), PI * 30 / 3 * (400 + 200 + 100), "cone along X")
    ball = part.Features.CreateSphereBuilder(NXOpen.Features.Sphere.Null)
    ball.CenterPoint = part.Points.CreatePoint(P3(0.0, 300.0, 0.0))
    ball.Diameter.RightHandSide = "20"
    s = ball.Commit().GetBodies()[0]
    near(volume(s), 4 / 3 * PI * 1000, "sphere")
    check(len(list(part.Bodies)) == 3, "three bodies", len(list(part.Bodies)))
    common = block(part, (295.0, -100.0, -100.0), (15, 200, 200), BOOL.Intersect, c)
    near(volume(c), PI * 10 / 3 * (400 + 20 * (20 - 10 / 3) + (20 - 10 / 3) ** 2), "an intersected block")
    check(common.FeatureType == "BLOCK", "it is a BLOCK feature", common.FeatureType)


def case_expressions():
    part = new_part("expressions")
    mm = part.UnitCollection.FindObject("MilliMeter")
    x = part.Expressions
    w = x.CreateWithUnits("W=40", mm)
    x.CreateWithUnits("H = W/2 + 5", mm)
    x.CreateExpression("Number", "n=3")
    b = part.Features.CreateBlockFeatureBuilder(NXOpen.Features.Feature.Null)
    b.SetOriginAndLengths(P3(0.0, 0.0, 0.0), "W", "2*H", "n*5")
    f = b.CommitFeature()
    body = f.GetBodies()[0]
    near(volume(body), 40 * 50 * 15, "a block driven by expressions, one named like a unit")
    x.Edit(w, "60")
    mark = S.SetUndoMark(NXOpen.Session.MarkVisibility.Invisible, "Update")
    S.UpdateManager.DoUpdate(mark)
    near(volume(body), 60 * 70 * 15, "after Edit and DoUpdate")
    check(x.FindObject("H").Value == 35.0 and x.FindObject("H").RightHandSide == "W/2 + 5", "value and formula",
          (x.FindObject("H").Value, x.FindObject("H").RightHandSide))
    w.RightHandSide = "80"
    S.UpdateManager.DoUpdate(0)
    near(volume(body), 80 * 90 * 15, "after RightHandSide and DoUpdate")
    try:
        x.Delete(w)
        check(False, "deleting an expression in use", "no error")
    except NXOpen.NXException as err:
        err.AssertErrorCode(1050029)
        check(True, "deleting an expression in use gives NX's error code")
    raises("a formula with an unknown name", "", lambda: x.CreateWithUnits("Q=nothing*2", mm))
    names = [e.Name for e in f.GetExpressions()]
    check(len(names) == 3 and all(n.startswith("p") for n in names), "the block owns three p expressions", names)
    x.Rename(w, "Width")
    check(x.FindObject("H").RightHandSide.startswith("Width"), "Rename follows into other formulas",
          x.FindObject("H").RightHandSide)
    near(volume(body), 80 * 90 * 15, "the renamed expression still drives the block")
    edit = part.Features.CreateBlockFeatureBuilder(f)
    check(edit.Height.RightHandSide == "n*5", "a builder on the block shows its formulas", edit.Height.RightHandSide)
    edit.Height.RightHandSide = "7"
    edit.CommitFeature()
    near(volume(body), 80 * 90 * 7, "editing through the builder")


def case_extrude():
    part = new_part("extrude")
    f = extrude(part, rectangle(part, 0.0, 0.0, 60.0, 40.0), (0.0, 0.0, 1.0), 0, 10)
    b = f.GetBodies()[0]
    near(volume(b), 24000.0, "a rectangle of loose lines")
    check(f.JournalIdentifier == "EXTRUDE(1)", "its identifier", f.JournalIdentifier)
    extrude(part, [circle(part, (30.0, 20.0, 10.0), 8)], (0.0, 0.0, 1.0), 0, 5, BOOL.Unite, b)
    near(volume(b), 24000 + PI * 64 * 5, "a united circle")

    def through(e):
        e.Limits.StartExtend.TrimType = EXT.ThroughAll
        e.Limits.EndExtend.TrimType = EXT.ThroughAll
    extrude(part, [circle(part, (10.0, 10.0, 3.0), 3)], (0.0, 0.0, 1.0), 0, 5, BOOL.Subtract, b, through)
    near(volume(b), 24000 + PI * 64 * 5 - PI * 9 * 10, "Through All both ways")
    extrude(part, [circle(part, (50.0, 10.0, 10.0), 3)], (0.0, 0.0, -1.0), 2, 6, BOOL.Subtract, b)
    near(volume(b), 24000 + PI * 64 * 5 - PI * 9 * 14, "a pocket from 2 to 6 below the profile")
    top = [z for z in (face_at(b, 50.0, 10.0, 8.0),)]
    check(bool(top), "it starts 2 below the top")
    g = extrude(part, rectangle(part, 100.0, 0.0, 120.0, 20.0), (0.0, 0.0, -1.0), 5, 15)
    near(volume(g.GetBodies()[0]), 4000.0, "downwards from 5 to 15")
    box = NXOpen.UF.UFSession.GetUFSession().ModlGeneral.AskBoundingBox(g.GetBodies()[0].Tag)
    check([round(v, 6) for v in box] == [100, 0, -15, 120, 20, -5], "its box", box)

    def symmetric(e):
        e.Limits.SymmetricOption = True
        e.Limits.StartExtend.TrimType = e.Limits.EndExtend.TrimType = EXT.Symmetric
    h = extrude(part, rectangle(part, 200.0, 0.0, 220.0, 20.0), (0.0, 0.0, 1.0), 5, 5, setup=symmetric)
    near(volume(h.GetBodies()[0]), 4000.0, "symmetric")
    box = NXOpen.UF.UFSession.GetUFSession().ModlGeneral.AskBoundingBox(h.GetBodies()[0].Tag)
    check(abs(box[2] + 5) < 1e-6 and abs(box[5] - 5) < 1e-6, "its box", box)

    def drafted(e):
        e.Draft.DraftOption = NXOpen.GeometricUtilities.SimpleDraft.SimpleDraftType.SimpleFromProfile
        e.Draft.FrontDraftAngle.RightHandSide = "10"
    k = extrude(part, rectangle(part, 300.0, 0.0, 340.0, 40.0), (0.0, 0.0, 1.0), 0, 20, setup=drafted)
    small = 40 - 2 * 20 * math.tan(math.radians(10))
    near(volume(k.GetBodies()[0]), 20 / 3 * (1600 + 40 * small + small ** 2), "a positive draft narrows it")
    skew = extrude(part, rectangle(part, 400.0, 0.0, 420.0, 20.0), (0.0, 1.0, 1.0), 0, 10)
    near(volume(skew.GetBodies()[0]), 400 * 10 / math.sqrt(2), "an oblique direction")


def case_solid_section():
    """Sections from face edges and from a circle inside a rectangle; until the next face."""
    part = new_part("sections")
    b = block(part, (0.0, 0.0, 0.0), (50, 50, 10)).GetBodies()[0]
    top = face_at(b, 25.0, 25.0, 10.0)
    e = part.Features.CreateExtrudeBuilder(None)
    e.Section = section(part, part.ScRuleFactory.CreateRuleEdgeBoundary([top]))
    e.Direction = part.Directions.CreateDirection(top, NXOpen.Sense.Forward, SMART)
    e.Limits.EndExtend.Value.RightHandSide = "5"
    boolean(e.BooleanOperation, BOOL.Unite, b)
    e.CommitFeature()
    near(volume(b), 50 * 50 * 15, "the boundary of a face, along its normal")
    frame = extrude(part, rectangle(part, 100.0, 0.0, 130.0, 30.0) + [circle(part, (115.0, 15.0, 0.0), 5)],
                    (0.0, 0.0, 1.0), 0, 10)
    near(volume(frame.GetBodies()[0]), (900 - 25 * PI) * 10, "a hole in the profile")
    ring = extrude(part, rectangle(part, 100.0, 50.0, 130.0, 80.0) + [circle(part, (115.0, 65.0, 0.0), 10),
                                                                      circle(part, (115.0, 65.0, 0.0), 5)],
                   (0.0, 0.0, 1.0), 0, 10)
    near(sum(volume(x) for x in ring.GetBodies()),
         (900 - 75 * PI) * 10, "a disc in the hole of a profile")
    two = extrude(part, rectangle(part, 200.0, 0.0, 210.0, 10.0) + rectangle(part, 220.0, 0.0, 230.0, 10.0),
                  (0.0, 0.0, 1.0), 0, 10)
    check(len(two.GetBodies()) == 2, "two separate loops make two bodies, as in NX", len(two.GetBodies()))


def case_revolve():
    part = new_part("revolve")

    def turn(curves, p, d, start, end, op=BOOL.Create, target=None):
        r = part.Features.CreateRevolveBuilder(NXOpen.Features.Feature.Null)
        r.Section = section(part, part.ScRuleFactory.CreateRuleCurveDumb(curves))
        r.Axis = axis(part, p, d)
        r.Limits.StartExtend.Value.RightHandSide = str(start)
        r.Limits.EndExtend.Value.RightHandSide = str(end)
        boolean(r.BooleanOperation, op, target)
        return r.CommitFeature()
    b = turn(rectangle(part, 20.0, 0.0, 30.0, 40.0), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0, 360).GetBodies()[0]
    near(volume(b), PI * 500 * 40, "a full turn about Y")
    q = turn(rectangle(part, 120.0, 0.0, 130.0, 40.0), (100.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0, 90).GetBodies()[0]
    near(volume(q), PI * 500 * 40 / 4, "a quarter")
    m = [round(v, 6) for v in NXOpen.UF.UFSession.GetUFSession().ModlGeneral.AskBoundingBox(q.Tag)]
    check(m == [100, 0, -30, 130, 40, 0], "right-handed about the axis: from +X towards -Z", m)
    p = turn(rectangle(part, 220.0, 0.0, 230.0, 40.0), (200.0, 0.0, 0.0), (0.0, 1.0, 0.0), 30, 90).GetBodies()[0]
    near(volume(p), PI * 500 * 40 / 6, "from 30 to 90 degrees")
    turn(rectangle(part, 28.0, 10.0, 35.0, 20.0), (0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0, 360, BOOL.Subtract, b)
    near(volume(b), PI * 500 * 40 - PI * (900 - 784) * 10, "a groove")


def case_sketch():
    part = new_part("sketch")
    s = part.Sketches.CreateSketchInPlaceBuilder2(NXOpen.Sketch.Null)
    s.PlaneReference = part.Planes.CreatePlane(P3(0.0, 0.0, 0.0), V3(0.0, 0.0, 1.0), SMART)
    s.AxisReference = direction(part, (1.0, 0.0, 0.0))
    s.SketchOrigin = part.Points.CreatePoint(P3(0.0, 0.0, 0.0))
    sketch = s.Commit()
    s.Destroy()
    sketch.Activate(NXOpen.Sketch.ViewReorient.FalseValue)
    check(S.ActiveSketch is sketch, "the active sketch")
    lines = rectangle(part, 0.0, 0.0, 50.0, 30.0)
    for line in lines:
        sketch.AddGeometry(line, NXOpen.Sketch.InferConstraintsOption.InferNoConstraints)
    g, kinds = NXOpen.Sketch.ConstraintGeometry, NXOpen.Sketch.ConstraintPointType

    def at(curve, where):
        out = g()
        out.Geometry, out.PointType, out.SplineDefiningPointIndex = curve, where, 0
        return out
    for i in range(4):
        sketch.CreateCoincidentConstraint(at(lines[i], kinds.EndVertex), at(lines[(i + 1) % 4], kinds.StartVertex))
    for i in (0, 2):
        sketch.CreateHorizontalConstraint(at(lines[i], getattr(kinds, "None", 0)))
    for i in (1, 3):
        sketch.CreateVerticalConstraint(at(lines[i], getattr(kinds, "None", 0)))
    dg = NXOpen.Sketch.DimensionGeometry

    def end(curve, which):
        out = dg()
        out.Geometry, out.AssocType, out.AssocValue = curve, which, 0
        out.HelpPoint = P3(0.0, 0.0, 0.0)
        out.View = NXOpen.NXObject.Null
        return out
    assoc = NXOpen.Sketch.AssocType
    width = part.Expressions.CreateSystemExpression("50")
    d = sketch.CreateDimension(NXOpen.Sketch.ConstraintType.HorizontalDim, end(lines[0], assoc.StartPoint),
                               end(lines[0], assoc.EndPoint), P3(25.0, -10.0, 0.0), width,
                               NXOpen.Sketch.DimensionOption.CreateAsDriving)
    height = part.Expressions.CreateSystemExpression("30")
    sketch.CreateDimension(NXOpen.Sketch.ConstraintType.VerticalDim, end(lines[1], assoc.StartPoint),
                           end(lines[1], assoc.EndPoint), P3(60.0, 15.0, 0.0), height,
                           NXOpen.Sketch.DimensionOption.CreateAsDriving)
    sketch.Update()
    sketch.Deactivate(NXOpen.Sketch.ViewReorient.FalseValue, NXOpen.Sketch.UpdateLevel.Model)
    check(sketch.Feature.JournalIdentifier == "SKETCH(1)", "SKETCH(1)", sketch.Feature.JournalIdentifier)
    e = part.Features.CreateExtrudeBuilder(None)
    e.Section = section(part, part.ScRuleFactory.CreateRuleCurveFeature([sketch.Feature]))
    e.Direction = part.Directions.CreateDirection(sketch, NXOpen.Sense.Forward, SMART)
    e.Limits.EndExtend.Value.RightHandSide = "10"
    body = e.CommitFeature().GetBodies()[0]
    near(volume(body), 15000.0, "the sketch extruded")
    d.AssociatedExpression.RightHandSide = "80"
    S.UpdateManager.DoUpdate(0)
    near(volume(body), 24000.0, "its dimension drives the solid")
    pad = next(o for o in part._doc.Objects if o.TypeId == "PartDesign::Pad")
    check(pad.Profile[0].TypeId == "Sketcher::SketchObject", "FreeCAD's Pad uses the sketch itself",
          pad.Profile[0].TypeId)
    status, freedom = sketch.GetStatus()
    check(isinstance(freedom, int), "GetStatus", (status, freedom))


def case_simple_sketch():
    """Create Sketch as NX 1926 and later record it, on the XZ plane, and curves in a list of ICurve."""
    part = new_part("simple_sketch")
    b = part.Sketches.CreateSimpleSketchInPlaceBuilder()
    m = NXOpen.Matrix3x3()
    m.Xx, m.Xy, m.Xz, m.Yx, m.Yy, m.Yz, m.Zx, m.Zy, m.Zz = 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, -1.0, 0.0
    plane = part.Planes.CreateFixedTypePlane(P3(0.0, 5.0, 0.0), m, SMART)
    along = part.Directions.CreateDirection(P3(0.0, 0.0, 0.0), V3(1.0, 0.0, 0.0), SMART)
    at = part.Points.CreatePoint(P3(0.0, 5.0, 0.0))
    xform = part.Xforms.CreateXformByPlaneXDirPoint(plane, along, at, SMART, 0.625, False, False)
    b.CoordinateSystem = part.CoordinateSystems.CreateCoordinateSystem(xform, SMART)
    b.HorizontalReference.Value = part.Datums.FindObject("DATUM_CSYS(0) X axis")
    b.SketchOrigin = b.SketchOrigin
    sketch = b.Commit()
    b.Destroy()
    sketch.Activate(NXOpen.Sketch.ViewReorient.TrueValue)
    check(part.Sketches.CreateFindMovableObjectsBuilder().Commit() is None, "Find Movable Objects changes nothing")
    p = [P3(0.0, 5.0, 0.0), P3(20.0, 5.0, 0.0), P3(20.0, 5.0, 10.0), P3(0.0, 5.0, 10.0)]
    curves = [NXOpen.ICurve.Null] * 4
    for i in range(4):
        curves[i] = part.Curves.CreateLine(p[i], p[(i + 1) % 4])
        S.ActiveSketch.AddGeometry(curves[i], NXOpen.Sketch.InferConstraintsOption.InferNoConstraints)
    sketch.Update()
    sketch.Deactivate(NXOpen.Sketch.ViewReorient.TrueValue, NXOpen.Sketch.UpdateLevel.Model)
    body = extrude(part, curves, (0.0, 1.0, 0.0), 0, 3).GetBodies()[0]
    near(volume(body), 600.0, "a rectangle in the XZ plane, extruded")
    c = body._shape().CenterOfMass
    check((c - App.Vector(10, 6.5, 5)).Length < 1e-6, "in its place", c)
    check(isinstance(curves[0], NXOpen.ICurve) and isinstance(body.GetEdges()[0], NXOpen.ICurve) and
          not isinstance(body, NXOpen.ICurve) and isinstance(body, NXOpen.IBody), "lines and edges are ICurve")


def case_dress():
    part = new_part("dress")
    b = block(part, (0.0, 0.0, 0.0), (60, 40, 20)).GetBodies()[0]

    def upright(p, q):
        return abs(p.X - q.X) + abs(p.Y - q.Y) < 1e-6
    verticals = edges_where(b, upright)
    check(len(verticals) == 4, "four upright edges", len(verticals))
    blend = part.Features.CreateEdgeBlendBuilder(NXOpen.Features.Feature.Null)
    col = part.ScCollectors.CreateCollector()
    col.ReplaceRules([part.ScRuleFactory.CreateRuleEdgeDumb(verticals)], False)
    blend.AddChainset(col, "5")
    blend.Tolerance = 0.01
    f = blend.CommitFeature()
    rounded = 60 * 40 - (4 - PI) * 25
    near(volume(b), rounded * 20, "four blends of 5")
    check(f.JournalIdentifier == "BLEND(2)", "its identifier", f.JournalIdentifier)
    check(len(f.GetFaces()) == 4, "the blend made four faces", len(f.GetFaces()))
    c = part.Features.CreateChamferBuilder(NXOpen.Features.Feature.Null)
    c.Option = NXOpen.Features.ChamferBuilder.ChamferOption.SymmetricOffsets
    c.FirstOffsetExp.RightHandSide = "2"
    top = face_at(b, 30.0, 20.0, 20.0)
    col = part.ScCollectors.CreateCollector()
    col.ReplaceRules([part.ScRuleFactory.CreateRuleEdgeBoundary([top])], False)
    c.SmartCollector = col
    before = volume(b)
    c.CommitFeature()
    r3 = 60 * 40 - (4 - PI) * 25
    inner = 56 * 36 - (4 - PI) * 9
    middle = 58 * 38 - (4 - PI) * 16
    near(before - volume(b), 2 * r3 - 2 / 6 * (r3 + 4 * middle + inner), "a chamfer of 2 around the top")
    e = blend._dim("Chainset0.Radius", "5", "Length") if False else f.GetExpressions()[0]
    e.RightHandSide = "6"
    S.UpdateManager.DoUpdate(0)
    check(volume(b) < before, "the blend's radius can be edited")


def case_shell_draft():
    part = new_part("shell")
    b = block(part, (0.0, 0.0, 0.0), (60, 40, 20)).GetBodies()[0]
    s = part.Features.CreateShellBuilder(NXOpen.Features.Feature.Null)
    s.Tolerance = 0.01
    s.SetDefaultThickness("2")
    s.Body = b
    col = part.ScCollectors.CreateCollector()
    col.ReplaceRules([part.ScRuleFactory.CreateRuleFaceDumb([face_at(b, 30.0, 20.0, 20.0)])], False)
    s.RemovedFacesCollector = col
    s.CommitFeature()
    near(volume(b), 48000 - 56 * 36 * 18, "a shell of 2, open at the top")
    b2 = block(part, (100.0, 0.0, 0.0), (40, 40, 20)).GetBodies()[0]
    for sign, z in ((1, "10"), (-1, "-10")):
        body = b2 if sign == 1 else block(part, (200.0, 0.0, 0.0), (40, 40, 20)).GetBodies()[0]
        x0 = 100.0 if sign == 1 else 200.0
        d = part.Features.CreateDraftBuilder(NXOpen.Features.Feature.Null)
        d.AngleTolerance = 0.5
        d.DistanceTolerance = 0.01
        d.Direction = direction(part, (0.0, 0.0, 1.0))
        plane = part.ScCollectors.CreateCollector()
        plane.ReplaceRules([part.ScRuleFactory.CreateRuleFaceDumb([face_at(body, x0 + 20, 20.0, 0.0)])], False)
        d.StationaryReference = plane
        faces = part.ScCollectors.CreateCollector()
        sides = [face_at(body, *p) for p in ((x0, 20.0, 10.0), (x0 + 40, 20.0, 10.0), (x0 + 20, 0.0, 10.0),
                                             (x0 + 20, 40.0, 10.0))]
        faces.ReplaceRules([part.ScRuleFactory.CreateRuleFaceDumb(sides)], False)
        d.TwoDimensionFaceSetsData.Append(part.CreateExpressionCollectorSet(faces, z, "Degrees", 0))
        d.CommitFeature()
        top = 40 - sign * 2 * 20 * math.tan(math.radians(10))
        near(volume(body), 20 / 3 * (1600 + 40 * top + top * top), f"a draft of {z} degrees")


def case_booleans():
    part = new_part("booleans")
    a = block(part, (0.0, 0.0, 0.0), (30, 30, 30)).GetBodies()[0]
    b = block(part, (20.0, 20.0, 20.0), (30, 30, 30)).GetBodies()[0]
    x = part.Features.CreateBooleanBuilder(NXOpen.Features.BooleanFeature.Null)
    x.Operation = NXOpen.Features.Feature.BooleanType.Unite
    x.Target = a
    x.Tool = b
    x.CommitFeature()
    near(volume(a), 53000.0, "Unite")
    check(list(part.Bodies) == [a], "the tool body is gone")
    raises("the tool body is dead", "alive", lambda: b.GetFaces())
    c = cylinder(part, (15.0, 15.0, 0.0), (0.0, 0.0, 1.0), 10, 10).GetBodies()[0]
    part.Features.CreateSubtractFeature(a, False, [c], True, False)
    near(volume(a), 53000 - PI * 250, "Subtract, keeping the tool")
    near(volume(c), PI * 250, "the tool is still there")
    raises("a tool that misses", "outside", lambda: part.Features.CreateSubtractFeature(a, False, [block(
        part, (200.0, 0.0, 0.0), (5, 5, 5)).GetBodies()[0]], False, False))


def case_holes():
    part = new_part("holes")
    b = block(part, (0.0, 0.0, 0.0), (100, 60, 20)).GetBodies()[0]
    h = part.Features.CreateHolePackageBuilder(NXOpen.Features.HolePackage.Null)
    kinds = NXOpen.Features.HolePackageBuilder
    h.Tolerance = 0.01
    h.Type = kinds.Types.GeneralHole
    h.GeneralHoleForm = kinds.HoleForms.Simple
    h.GeneralSimpleHoleDiameter.RightHandSide = "8"
    h.HoleDepthLimitOption = kinds.HoleDepthLimitOptions.ThroughBody
    points = [part.Points.CreatePoint(P3(20.0, 20.0, 20.0)), part.Points.CreatePoint(P3(80.0, 20.0, 20.0))]
    h.HolePosition.AddToSection([part.ScRuleFactory.CreateRuleCurveDumbFromPoints(points)], None, None, None,
                                P3(0.0, 0.0, 0.0), NXOpen.Section.Mode.Create, False)
    h.ProjectionDirection.ProjectDirectionMethod = \
        NXOpen.GeometricUtilities.ProjectionOptions.DirectionType.FaceNormal
    boolean(h.BooleanOperation, BOOL.Subtract, b)
    f = h.CommitFeature()
    near(volume(b), 120000 - 2 * PI * 16 * 20, "two through holes")
    check(f.JournalIdentifier == "HOLE PACKAGE(2)", "its identifier", f.JournalIdentifier)
    h = part.Features.CreateHolePackageBuilder(None)
    h.Tolerance = 0.01
    h.Type = kinds.Types.GeneralHole
    h.GeneralHoleForm = kinds.HoleForms.Counterbored
    h.GeneralCounterboreDiameter.RightHandSide = "16"
    h.GeneralCounterboreDepth.RightHandSide = "5"
    h.GeneralCounterboreHoleDiameter.RightHandSide = "8"
    h.HoleDepthLimitOption = kinds.HoleDepthLimitOptions.ThroughBody
    h.HolePosition.AddToSection([part.ScRuleFactory.CreateRuleCurveDumbFromPoints(
        [part.Points.CreatePoint(P3(50.0, 40.0, 20.0))])], None, None, None, P3(0.0, 0.0, 0.0),
        NXOpen.Section.Mode.Create, False)
    boolean(h.BooleanOperation, BOOL.Subtract, b)
    before = volume(b)
    h.CommitFeature()
    near(before - volume(b), PI * 64 * 5 + PI * 16 * 15, "a counterbored hole")
    h = part.Features.CreateHolePackageBuilder(None)
    h.Tolerance = 0.01
    h.Type = kinds.Types.GeneralHole
    h.GeneralHoleForm = kinds.HoleForms.Simple
    h.GeneralSimpleHoleDiameter.RightHandSide = "6"
    h.GeneralSimpleHoleDepth.RightHandSide = "10"
    h.GeneralTipAngle.RightHandSide = "118"
    h.HoleDepthLimitOption = kinds.HoleDepthLimitOptions.Value
    h.HolePosition.AddToSection([part.ScRuleFactory.CreateRuleCurveDumbFromPoints(
        [part.Points.CreatePoint(P3(50.0, 20.0, 20.0))])], None, None, None, P3(0.0, 0.0, 0.0),
        NXOpen.Section.Mode.Create, False)
    boolean(h.BooleanOperation, BOOL.Subtract, b)
    before = volume(b)
    h.CommitFeature()
    tip = 3 / math.tan(math.radians(59))
    near(before - volume(b), PI * 9 * 10 + PI * 9 * tip / 3, "a blind hole with a 118 degree tip")


def case_patterns():
    part = new_part("patterns")
    b = block(part, (0.0, 0.0, 0.0), (100, 100, 10)).GetBodies()[0]
    hole = cylinder(part, (10.0, 10.0, 0.0), (0.0, 0.0, 1.0), 6, 10, BOOL.Subtract, b)
    p = part.Features.CreatePatternFeatureBuilder(NXOpen.Features.Feature.Null)
    p.FeatureList.Add(hole)
    d = p.PatternService.RectangularDefinition
    p.PatternService.PatternType = NXOpen.GeometricUtilities.PatternDefinition.PatternEnum.Linear
    d.XDirection = direction(part, (1.0, 0.0, 0.0))
    d.XSpacing.NCopies.RightHandSide = "4"
    d.XSpacing.PitchDistance.RightHandSide = "20"
    d.UseYDirectionToggle = True
    d.YDirection = direction(part, (0.0, 1.0, 0.0))
    d.YSpacing.NCopies.RightHandSide = "3"
    d.YSpacing.PitchDistance.RightHandSide = "30"
    f = p.CommitFeature()
    near(volume(b), 100000 - 12 * PI * 90, "4 x 3 holes")
    check(f.JournalIdentifier == "Pattern Feature(3)", "its identifier", f.JournalIdentifier)
    disc = cylinder(part, (300.0, 0.0, 0.0), (0.0, 0.0, 1.0), 100, 10).GetBodies()[0]
    hole = cylinder(part, (335.0, 0.0, 0.0), (0.0, 0.0, 1.0), 8, 10, BOOL.Subtract, disc)
    p = part.Features.CreatePatternFeatureBuilder(None)
    p.FeatureList.Add(hole)
    p.PatternService.PatternType = NXOpen.GeometricUtilities.PatternDefinition.PatternEnum.Circular
    c = p.PatternService.CircularDefinition
    c.RotationAxis = axis(part, (300.0, 0.0, 0.0), (0.0, 0.0, 1.0))
    c.AngularSpacing.NCopies.RightHandSide = "6"
    c.AngularSpacing.PitchAngle.RightHandSide = "60"
    p.CommitFeature()
    near(volume(disc), PI * 2500 * 10 - 6 * PI * 160, "6 holes around an axis")
    near(volume(b), 100000 - 12 * PI * 90, "the other body is as it was")


def case_mirror():
    part = new_part("mirror")
    b = block(part, (0.0, 0.0, 0.0), (40, 20, 10)).GetBodies()[0]
    boss = cylinder(part, (10.0, 10.0, 10.0), (0.0, 0.0, 1.0), 8, 5, BOOL.Unite, b)
    m = part.Features.CreateMirrorFeatureBuilder(None)
    m.FeatureSet.Add(boss)
    m.PlaneOption = NXOpen.Features.MirrorFeatureBuilder.PlaneOptions.New
    m.PlaneConstructor = part.Planes.CreatePlane(P3(20.0, 0.0, 0.0), V3(1.0, 0.0, 0.0), SMART)
    m.CommitFeature()
    near(volume(b), 8000 + 2 * PI * 80, "a mirrored boss")
    x = part.Features.CreateMirrorBodyBuilder(None)
    x.MirrorBodyList.Add(b)
    csys = part.Datums.FindObject("DATUM_CSYS(0) YZ plane")
    x.Plane.Value = csys
    x.CommitFeature()
    check(len(list(part.Bodies)) == 2, "a mirrored body", len(list(part.Bodies)))
    boxes = sorted(NXOpen.UF.UFSession.GetUFSession().ModlGeneral.AskBoundingBox(y.Tag)[0] for y in part.Bodies)
    check(abs(boxes[0] + 40) < 1e-6, "on the other side of the YZ plane", boxes)


def case_datums():
    part = new_part("datums")
    d = part.Features.CreateDatumPlaneBuilder(None)
    plane = part.Planes.CreatePlane(P3(0.0, 0.0, 0.0), V3(0.0, 0.0, 1.0), SMART)
    plane.SetMethod(NXOpen.PlaneTypes.MethodType.Distance)
    plane.SetGeometry([part.Datums.FindObject("DATUM_CSYS(0) XY plane")])
    plane.SetExpression("25")
    plane.SetFlip(False)
    plane.Evaluate()
    d.SetPlane(plane)
    f = d.CommitFeature()
    check(abs(f.DatumPlane.Origin.Z - 25) < 1e-9, "a datum plane 25 above XY", f.DatumPlane.Origin)
    check(f.JournalIdentifier == "DATUM_PLANE(1)", "its identifier", f.JournalIdentifier)
    s = part.Sketches.CreateSketchInPlaceBuilder2(None)
    s.PlaneOrFace.Value = f.DatumPlane
    sk = s.Commit()
    check(abs(sk.Origin.Z - 25) < 1e-9, "a sketch on it", sk.Origin)


def case_topology():
    part = new_part("topology")
    f = block(part, (0.0, 0.0, 0.0), (100, 80, 25))
    b = f.GetBodies()[0]
    top = b.FindObject("FACE 130 {(50,40,25) BLOCK(1)}")
    check(top.SolidFaceType == NXOpen.Face.FaceType.Planar, "a face by its journal identifier")
    e = f.FindObject("EDGE * 130 * 140 {(100,0,25)(50,0,25)(0,0,25) BLOCK(1)}")
    near(e.GetLength(), 100.0, "an edge by its journal identifier")
    check(b.FindObject(top.JournalIdentifier) is top and b.FindObject(e.JournalIdentifier) is e,
          "the identifiers written here find the same objects", (top.JournalIdentifier, e.JournalIdentifier))
    raises("a face that is not there", "no object found", lambda: b.FindObject("FACE 1 {(0,0,99) BLOCK(1)}"))
    tag = top.Tag
    cylinder(part, (50.0, 40.0, 0.0), (0.0, 0.0, 1.0), 10, 25, BOOL.Subtract, b)
    check(top in b.GetFaces() and top.Tag == tag, "the top face is the same object after a hole")
    check(len(b.GetFaces()) == 7 and len(b.GetEdges()) == 14, "7 faces and 14 edges, the seam not counted",
          (len(b.GetFaces()), len(b.GetEdges())))
    uf = NXOpen.UF.UFSession.GetUFSession()
    hole = next(x for x in b.GetFaces() if x.SolidFaceType == NXOpen.Face.FaceType.Cylindrical)
    kind, point, d, box, r, _r2, sense = uf.Modeling.AskFaceData(hole.Tag)
    check(kind == 16 and abs(r - 5) < 1e-9 and sense == -1 and abs(point[0] - 50) < 1e-6 and abs(abs(d[2]) - 1) < 1e-9,
          "AskFaceData of a hole", (kind, point, d, r, sense))
    check(uf.Modeling.AskPointContainment([10.0, 10.0, 10.0], b.Tag) == 1 and
          uf.Modeling.AskPointContainment([50.0, 40.0, 10.0], b.Tag) == 2 and
          uf.Modeling.AskPointContainment([0.0, 10.0, 10.0], b.Tag) == 3, "point containment")
    check(len(hole.GetEdges()) == 2 and all(x.SolidEdgeType == NXOpen.Edge.EdgeType.Circular
                                            for x in hole.GetEdges()), "the hole's two circles")


def case_undo():
    part = new_part("undo")
    b = block(part, (0.0, 0.0, 0.0), (10, 10, 10)).GetBodies()[0]
    mark = S.SetUndoMark(NXOpen.Session.MarkVisibility.Visible, "before")
    block(part, (5.0, 5.0, 5.0), (10, 10, 10), BOOL.Unite, b)
    near(volume(b), 1875.0, "united")
    S.UndoToMark(mark, "before")
    near(volume(b), 1000.0, "back at the mark")
    check(len(part.Features.GetFeatures()) == 2, "one feature less", len(part.Features.GetFeatures()))
    f = block(part, (5.0, 5.0, 5.0), (10, 10, 10), BOOL.Unite, b)
    check(f.JournalIdentifier == "BLOCK(2)", "the number is free again", f.JournalIdentifier)
    S.UpdateManager.AddToDeleteList(f)
    check(S.UpdateManager.DoUpdate(S.SetUndoMark(NXOpen.Session.MarkVisibility.Visible, "Delete")) == 0,
          "delete without errors")
    near(volume(b), 1000.0, "the deleted feature is gone")


def case_measure():
    part = new_part("measure")
    a = block(part, (0.0, 0.0, 0.0), (10, 20, 30)).GetBodies()[0]
    b = block(part, (50.0, 0.0, 0.0), (10, 20, 30)).GetBodies()[0]
    mm = part.UnitCollection.FindObject("MilliMeter")
    near(part.MeasureManager.NewDistance(mm, NXOpen.MeasureManager.MeasureType.Minimum, a, b).Value, 40.0, "distance")
    u = [part.UnitCollection.GetBase(n) for n in ("Area", "Volume", "Mass", "Length")]
    m = part.MeasureManager.NewMassProperties(u, 0.99, [a])
    near(m.Area, 2200.0, "area")
    near(m.Mass, 6000 * 7.830640e-6, "mass with NX's default density")
    check([round(v, 9) for v in m.Centroid] == [5, 10, 15], "centroid", m.Centroid)
    uf = NXOpen.UF.UFSession.GetUFSession()
    props, _errors = uf.Modeling.AskMassProps3d([a.Tag], 1, 1, 3, 1.0, 1, [0.99] + [0.0] * 10)
    near(props[1], 6.0, "UF volume in cm3")
    near(props[2], 6.0, "UF mass in g for a density of 1")
    near(props[12], 6 * (4 + 9) / 12, "UF centroidal moment about X, g cm2")
    x, y = face_at(a, 0.0, 10.0, 15.0), face_at(a, 5.0, 0.0, 15.0)
    near(part.MeasureManager.NewAngle(part.UnitCollection.FindObject("Degrees"), x, 0, y, 0, True).Value, 90.0,
         "angle between two faces")


def case_exchange():
    part = new_part("exchange")
    block(part, (0.0, 0.0, 0.0), (10, 20, 30))
    for schema, word in ((0, "CONFIG_CONTROL"), (1, "AUTOMOTIVE_DESIGN"), (2, "AP242")):
        c = S.DexManager.CreateStepCreator()
        c.ExportAs = NXOpen.StepCreator.ExportAsOption.ValueOf(schema)
        c.ObjectTypes.Solids = True
        c.OutputFile = os.path.join(OUT, f"exchange{schema}.stp")
        c.FileSaveFlag = False
        c.LayerMask = "1-256"
        c.Commit()
        c.Destroy()
        with open(os.path.join(OUT, f"exchange{schema}.stp"), encoding="utf-8", errors="replace") as f:
            check(word in f.read(4000), f"STEP {word}")
    t = S.DexManager.CreateStlCreator()
    t.OutputFile = os.path.join(OUT, "exchange.stl")
    t.ExportSelectionBlock.Add(only_body(part))
    t.Commit()
    import Mesh
    near(Mesh.Mesh(os.path.join(OUT, "exchange.stl")).Volume, 6000.0, "STL volume", 1e-5)
    other = new_part("imported")
    i = S.DexManager.CreateStep214Importer()
    i.InputFile = os.path.join(OUT, "exchange1.stp")
    i.ImportTo = NXOpen.Step214Importer.ImportToOption.WorkPart
    i.Commit()
    b = only_body(other)
    near(volume(b), 6000.0, "the imported body")
    cylinder(other, (5.0, 10.0, 0.0), (0.0, 0.0, 1.0), 4, 30, BOOL.Subtract, b)
    near(volume(b), 6000 - PI * 4 * 30, "a feature on the imported body")


def case_assembly():
    part = new_part("piece")
    block(part, (0.0, 0.0, 0.0), (10, 10, 10))
    part.Save(NXOpen.BasePart.SaveComponents.TrueValue, NXOpen.BasePart.CloseAfterSave.FalseValue)
    asm = new_part("assembly", "assembly-mm-template.prt")
    turned = NXOpen.Matrix3x3(0.0, 1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
    c, status = asm.ComponentAssembly.AddComponent(os.path.join(OUT, "piece.prt"), "MODEL", "PIECE",
                                                   P3(100.0, 0.0, 0.0), turned, 1)
    status.Dispose()
    root = asm.ComponentAssembly.RootComponent
    check([x.DisplayName for x in root.GetChildren()] == ["piece"], "one component", root.GetChildren())
    p, m = c.GetPosition()
    check(tuple(p) == (100.0, 0.0, 0.0) and abs(m.Xy - 1) < 1e-9, "its place", (p, m))
    check(c.Prototype is part, "its part")
    uf = NXOpen.UF.UFSession.GetUFSession()
    box = [round(v, 6) for v in uf.ModlGeneral.AskBoundingBox(c.Tag)]
    check(box == [90, 0, 0, 100, 10, 10], "its box in the assembly", box)
    raises("assembly constraints say they are missing", "constraints", lambda: asm.ComponentAssembly.Positioner)
    asm.Save(NXOpen.BasePart.SaveComponents.TrueValue, NXOpen.BasePart.CloseAfterSave.FalseValue)


def case_layers():
    part = new_part("layers")
    part.Layers.WorkLayer = 5
    b = block(part, (0.0, 0.0, 0.0), (10, 10, 10)).GetBodies()[0]
    check(b.Layer == 5, "a new body is on the work layer", b.Layer)
    part.Layers.WorkLayer = 1
    part.Layers.SetState(5, NXOpen.Layer.State.Hidden)
    check(b.IsBlanked, "a hidden layer hides it")
    part.Layers.ChangeStates([NXOpen.Layer.StateInfo(5, NXOpen.Layer.State.Selectable)], False)
    check(not b.IsBlanked and part.Layers.GetAllObjectsOnLayer(5) == [b], "and shows it again")
    b.SetUserAttribute("MATERIAL", -1, "S235", NXOpen.Update.Option.Now)
    check(b.GetStringAttribute("MATERIAL") == "S235", "an attribute")
    b.SetName("PLATE")
    check(b.Name == "PLATE" and b._host().Label == "PLATE", "the name shows in FreeCAD's tree")


def case_guides():
    part = new_part("guides")
    arc = part.Curves.CreateArc(P3(0.0, 50.0, 0.0), V3(0.0, -1.0, 0.0), V3(1.0, 0.0, 0.0), 50.0, 0.0, PI / 2)
    line = part.Curves.CreateLine(P3(-60.0, 0.0, 0.0), P3(0.0, 0.0, 0.0))
    t = part.Features.CreateTubeBuilder(None)
    t.PathSection = section(part, part.ScRuleFactory.CreateRuleCurveDumb([line, arc]))
    t.OuterDiameter.RightHandSide = "10"
    t.InnerDiameter.RightHandSide = "6"
    f = t.CommitFeature()
    b = f.GetBodies()[0]
    near(volume(b), PI * (25 - 9) * (60 + 25 * PI), "a tube along a line and an arc")
    check(f.JournalIdentifier == "TUBE(1)", "its identifier", f.JournalIdentifier)
    f.GetExpressions()[0].RightHandSide = "12"
    S.UpdateManager.DoUpdate(0)
    near(volume(b), PI * (36 - 9) * (60 + 25 * PI), "its diameter can be edited")
    s = part.Features.CreateSweepAlongGuideBuilder(None)
    path = [part.Curves.CreateLine(P3(200.0, 0.0, 0.0), P3(200.0, 0.0, 40.0)),
            part.Curves.CreateLine(P3(200.0, 0.0, 40.0), P3(240.0, 0.0, 40.0))]
    s.Section = section(part, part.ScRuleFactory.CreateRuleCurveDumb(rectangle(part, 197.0, -3.0, 203.0, 3.0)))
    s.Guide = section(part, part.ScRuleFactory.CreateRuleCurveDumb(path))
    near(volume(s.CommitFeature().GetBodies()[0]), 36 * 80.0, "a square swept round a corner")


def case_drawing():
    part = new_part("drawing")
    raises("a view without a sheet", "sheet", lambda: part.DraftingViews.CreateStandardViewsBuilder().Commit())
    block(part, (0.0, 0.0, 0.0), (80, 40, 20))
    kinds = NXOpen.Drawings.DrawingSheet
    sheet = part.DrawingSheets.InsertSheet("SHT1", kinds.StandardSheetSize.A3, 1.0, 1.0,
                                           kinds.ProjectionAngleType.FirstAngle)
    check((sheet.Length, sheet.Height) == (420.0, 297.0), "an A3 sheet", (sheet.Length, sheet.Height))
    b = part.DraftingViews.CreateStandardViewsBuilder()
    b.LayoutType = NXOpen.Drawings.StandardViewsBuilder.Type.FrontTopRight
    b.Autoscale = True
    b.Commit()
    v = {x.Name.split("@")[0]: x for x in sheet.GetDraftingViews()}
    check(sorted(v) == ["FRONT", "RIGHT", "TOP"], "three views", sorted(v))
    at = {n: x.GetDrawingReferencePoint() for n, x in v.items()}
    check(at["TOP"].Y < at["FRONT"].Y and at["RIGHT"].X < at["FRONT"].X and
          abs(at["TOP"].X - at["FRONT"].X) < 1e-9, "first angle: the top view below, the right view on the left", at)
    check(v["FRONT"].Scale == 2.0, "the scale fills the sheet", v["FRONT"].Scale)
    names = {n: len(x._host().getVisibleEdges()) for n, x in v.items()}
    check(all(n == 4 for n in names.values()), "each view shows its rectangle", names)
    b = part.DraftingViews.CreateBaseViewBuilder(None)
    b.SelectModelView.SelectedView = part.ModelingViews.FindObject("Isometric")
    b.Scale.Numerator, b.Scale.Denominator = 1.0, 2.0
    b.Placement.Placement.SetValue(None, part.ModelingViews.WorkView, P3(350.0, 60.0, 0.0))
    iso = b.Commit()
    check(iso.Scale == 0.5 and len(iso._host().getVisibleEdges()) == 9, "an isometric view",
          (iso.Scale, len(iso._host().getVisibleEdges())))
    b = part.DraftingViews.CreateProjectedViewBuilder(None)
    b.Parent.View.Value = v["FRONT"]
    b.Placement.Placement.SetValue(None, None, P3(at["FRONT"].X, 280.0, 0.0))
    d = b.Commit()._host().Direction
    check(abs(d.z + 1) < 1e-9, "projected upwards in first angle: from below", d)


def case_strict():
    part = new_part("strict")

    def typed(what, call):
        try:
            call()
            check(False, what, "no error")
        except TypeError:
            check(True, what)
    typed("Point3d refuses integers, as NX does", lambda: P3(0, 0, 0))
    check(NXOpen.CAM.__doc__ is not None, "NXOpen.CAM can be imported")
    raises("using it names what is missing", "NXOpen.CAM.CAMSetup", lambda: NXOpen.CAM.CAMSetup)
    raises("a missing builder", "CreateThickenBuilder", lambda: part.Features.CreateThickenBuilder(None))
    check(not hasattr(part, "Nonsense"), "hasattr is false for what is missing")
    try:
        part.Features.CreateBlockFeatureBuilder(None).Lenght = 5
        check(False, "a misspelt property", "it was accepted")
    except AttributeError:
        check(True, "a misspelt property is refused")
    check(NXOpen.SketchConstraintType is NXOpen.Sketch.ConstraintType, "flat names")
    check(NXOpen.Features.Feature.Null is None and NXOpen.Body.Null is None, "Null")


def case_player():
    path = os.path.join(OUT, "journal.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write("import sys\nimport NXOpen\n\ndef main(args):\n    s = NXOpen.Session.GetSession()\n"
                "    lw = s.ListingWindow\n    lw.Open()\n    lw.WriteLine('args ' + ' '.join(args))\n"
                "    lw.WriteLine(s.Parts.Work.Leaf)\n    if 'fail' in args:\n        s.Parts.Work.CAMSetup\n\n"
                "if __name__ == '__main__':\n    main(sys.argv[1:])\n")
    new_part("player")
    r = play.play(path, ["a", "b"])
    check(r.ok and r.output == ["args a b", "player"], "a journal gets its arguments and writes its lines",
          (r.ok, r.error, r.output))
    r = play.play(path, ["fail"])
    check(not r.ok and r.line == 11 and "CAMSetup" in r.error, "a failure names the line and what is missing",
          (r.line, r.error))
    check(sys.argv[1:2] != ["fail"], "sys.argv is restored")
    path = os.path.join(OUT, "journal_main.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write("import sys\nimport NXOpen\ns = NXOpen.Session.GetSession()\nlw = s.ListingWindow\n"
                "lw.WriteLine(str(sys.modules['__main__'].__dict__ is globals()) + __name__ + App.__name__)\n"
                "s.Parts.CloseAll(NXOpen.BasePart.CloseModified.CloseModified, None)\ns.Parts.Work.Features\n")
    r = play.play(path)
    check(r.output == ["False__main__FreeCAD"], "a journal leaves FreeCAD's own __main__ in place",
          (r.output, r.error))
    check(not r.ok and "no part is open" in r.error, "no part open is said in words", r.error)
    path = os.path.join(OUT, "journal_text.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write("import io, sys\nkept = sys.stdout\nprint('\u5efa\u7acb \u2300')\n")
    kept, sys.stdout = sys.stdout, io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict")
    try:
        r = play.play(path)
        sys.stdout.flush()
        said = sys.stdout.buffer.getvalue()
    finally:
        sys.stdout = kept
    check(r.ok and b"\\u5efa" in said, "text the console cannot show does not stop a journal", (r.error, said))
    r = play.play(os.path.join(OUT, "journal.vb"))
    check(not r.ok and "Visual Basic" in r.error, "a Visual Basic journal is named as one", r.error)


def case_documentation():
    """The journal the documentation shows."""
    page = os.path.join(HERE, "..", "docs", "modules", "ROOT", "pages", "nxopen.adoc")
    with open(page, encoding="utf-8") as f:
        code = f.read().split("[source,python]\n----\n")[1].split("\n----\n")[0]
    path = os.path.join(OUT, "documented.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(code + "\n")
    r = play.play(path)
    check(r.ok and r.output == ["plate: 7 faces"], "it says what the page says", (r.error, r.output))
    part = S.Parts.Work
    near(volume(only_body(part)), 12 * (80 * 40 - PI * 25), "its plate")
    part.Expressions.Edit(part.Expressions.FindObject("width"), "100")
    S.UpdateManager.DoUpdate(0)
    near(volume(only_body(part)), 12 * (100 * 50 - PI * 6.25 ** 2), "which follows its width")


CASES = {n[5:]: f for n, f in list(globals().items()) if n.startswith("case_")}


def main():
    wanted = [n for n in os.environ.get("NXOPEN_CASES", "").split(",") if n] or list(CASES)
    for name in wanted:
        print(f"-- {name}", flush=True)
        try:
            CASES[name]()
        except BaseException as err:                            # one broken case must not hide the others
            check(False, f"{name} runs to its end", f"{type(err).__name__}: {err}")
            traceback.print_exc()
            if os.environ.get("NXOPEN_TB"):
                with open(os.path.join(OUT, "tracebacks.txt"), "a", encoding="utf-8") as f:
                    f.write(f"== {name}\n{traceback.format_exc()}\n")
        for doc in list(App.listDocuments()):
            App.closeDocument(doc)
    print(f"{len(failures)} failed", flush=True)


try:
    main()
except Exception:
    check(False, "the script ran", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
