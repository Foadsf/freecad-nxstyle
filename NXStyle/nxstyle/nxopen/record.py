# SPDX-License-Identifier: LGPL-2.1-or-later
"""Write a journal: the features of a part as a Python program for NXOpen.

NX records what its dialogs do. FreeCAD's dialogs say nothing of the kind, so the journal is written from the
model: every feature made since the recording began, whichever way it was made. It uses only NXOpen, so that it
plays in NX-Style, and is meant to play in NX too. What has no counterpart here is left out with a comment that
says so, and counted: a journal never claims a feature it does not make.
"""

import math
import re

import FreeCAD as App
import Part as OCC

from . import formula, host, ident
from .features import DatumCsys, native_type

V = App.Vector
_HEAD = '''# {title}
# Recorded by NX-Style from {part}. It works on the part that is open (the work part).
{lost}import math

import NXOpen
import NXOpen.Features
import NXOpen.GeometricUtilities


'''
_HELPERS = {
    "direction": '''def direction(part, x, y, z, at=(0.0, 0.0, 0.0)):
    return part.Directions.CreateDirection(NXOpen.Point3d(*at), NXOpen.Vector3d(x, y, z),
                                           NXOpen.SmartObject.UpdateOption.WithinModeling)
''',
    "axis": '''def axis(part, at, along):
    return part.Axes.CreateAxis(part.Points.CreatePoint(NXOpen.Point3d(*at)), direction(part, *along, at),
                                NXOpen.SmartObject.UpdateOption.WithinModeling)
''',
    "plane": '''def plane(part, at, normal):
    return part.Planes.CreatePlane(NXOpen.Point3d(*at), NXOpen.Vector3d(*normal),
                                   NXOpen.SmartObject.UpdateOption.WithinModeling)
''',
    "boolean": '''def boolean(option, kind, body):
    option.Type = getattr(NXOpen.GeometricUtilities.BooleanOperation.BooleanType, kind)
    option.SetTargetBodies([body])
''',
    "section": '''def section(part, rule, at):
    result = part.Sections.CreateSection(0.0095, 0.01, 0.5)
    result.AddToSection([rule], NXOpen.NXObject.Null, NXOpen.NXObject.Null, NXOpen.NXObject.Null,
                        NXOpen.Point3d(*at), NXOpen.Section.Mode.Create, False)
    return result
''',
    "collector": '''def collector(part, rule):
    result = part.ScCollectors.CreateCollector()
    result.ReplaceRules([rule], False)
    return result
''',
    "at": '''def at(curve, where):
    result = NXOpen.Sketch.ConstraintGeometry()
    result.Geometry = curve
    result.PointType = getattr(NXOpen.Sketch.ConstraintPointType, where)
    result.SplineDefiningPointIndex = 0
    return result
''',
    "end": '''def end(curve, where):
    result = NXOpen.Sketch.DimensionGeometry()
    result.Geometry = curve
    result.AssocType = getattr(NXOpen.Sketch.AssocType, where)
    result.AssocValue = 0
    result.HelpPoint = NXOpen.Point3d(0.0, 0.0, 0.0)
    result.View = NXOpen.NXObject.Null
    return result
''',
}
_NEEDS = {"axis": ("direction",)}


class _Lost(Exception):
    """This feature cannot be written."""


def f(x):
    """A float as Python text: 12.5, 0.0."""
    x = round(float(x), 9) + 0.0
    return repr(x)


def t3(v):
    return "(" + ", ".join(f(c) for c in v) + ")"


def p3(v):
    return "NXOpen.Point3d" + t3(v)


def clean(v):
    return V(*(0.0 if abs(c) < 1e-12 else c for c in v))


class Writer:
    def __init__(self, part):
        self.part, self.doc = part, part._doc
        self.lines, self.used, self.lost = [], set(), []
        self.names, self.bodies, self.curves, self.counts = {}, {}, {}, {}
        self.expressions = []

    # -- text
    def put(self, *lines):
        self.lines.extend(lines)

    def use(self, *names):
        for n in names:
            self.used.add(n)
            self.used.update(_NEEDS.get(n, ()))

    def new(self, stem):
        self.counts[stem] = self.counts.get(stem, 0) + 1
        return f"{stem}{self.counts[stem]}"

    def value(self, obj, prop, factor=1.0):
        """A dimension as the text of an NX expression: the formula that drives it when NX can read it."""
        text = next((e for path, e in obj.ExpressionEngine if path.lstrip(".") == prop), None)
        if text is not None:
            known = self._formula(text)
            if known is not None:
                return repr(known if factor == 1.0 else f"({known})*{formula.number(factor)}")
        v = getattr(obj, prop)
        return repr(formula.number(round(float(getattr(v, "Value", v)) * factor, 9)))

    def _formula(self, text):
        """'Expressions.W * 2' -> 'W * 2', or None when it is more than names, numbers and + - * / ( )."""
        sheet = self.part.Expressions._sheet()
        if sheet is None:
            return None
        aliases = {r["alias"]: n for n, r in self.part.Expressions._rows().items()}
        found = []

        def name(m):
            found.append(aliases.get(m.group(1)))
            return found[-1] or "?"
        out = re.sub(rf"(?:<<{re.escape(sheet.Label)}>>|{re.escape(sheet.Name)})\.(\w+)", name, text)
        out = re.sub(r"(?<=[\d)])\s*(mm|deg|°)", "", out).strip()
        if not found or None in found:
            return None
        try:
            if set(formula.names(formula.parse(out))) - set(found):
                return None
        except formula.FormulaError:
            return None
        self.expressions += [n for n in found if n not in self.expressions]
        return out

    # -- geometry
    def line_of(self, link):
        """(point, direction) of an axis link: a sketch axis, an origin axis, a datum line, an edge."""
        o, subs = link
        sub = (subs[0] if subs else "") if isinstance(subs, (list, tuple)) else subs
        g = o.getGlobalPlacement()
        if o.TypeId == "Sketcher::SketchObject" and sub in ("H_Axis", "V_Axis", "N_Axis", ""):
            return g.Base, g.Rotation.multVec({"H_Axis": V(1, 0, 0), "V_Axis": V(0, 1, 0)}.get(sub, V(0, 0, 1)))
        if o.isDerivedFrom("App::Line") or o.isDerivedFrom("App::DatumElement") and "Axis" in o.Name:
            return g.Base, g.Rotation.multVec(V(1, 0, 0) if o.TypeId == "App::Line" else V(0, 0, 1))
        if "Line" in o.TypeId:
            return g.Base, g.Rotation.multVec(V(0, 0, 1))
        if sub.startswith("Edge"):
            e = o.Shape.getElement(sub)
            if isinstance(e.Curve, OCC.Circle):
                return e.Curve.Center, e.Curve.Axis
            a, b = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
            return a, (b - a).normalize()
        raise _Lost(f"its axis is {o.Label} {sub}")

    def plane_of(self, link):
        o, subs = link
        sub = (subs[0] if subs else "") if isinstance(subs, (list, tuple)) else subs
        g = o.getGlobalPlacement()
        if o.TypeId == "Sketcher::SketchObject":
            return g.Base, g.Rotation.multVec({"H_Axis": V(0, 1, 0), "V_Axis": V(1, 0, 0)}.get(sub, V(0, 0, 1)))
        if o.TypeId == "App::Plane" or "Plane" in o.TypeId:
            return g.Base, g.Rotation.multVec(V(0, 0, 1))
        if sub.startswith("Face"):
            face = o.Shape.getElement(sub)
            if isinstance(face.Surface, OCC.Plane):
                return face.CenterOfMass, face.normalAt(0, 0)
        raise _Lost(f"its plane is {o.Label} {sub}")

    def find(self, kind, shape, sub, body):
        """The journal text that finds a face or an edge of a body again."""
        e = shape.getElement(sub)
        if kind == "EDGE":
            a, b = e.FirstParameter, e.LastParameter
            points = [e.valueAt(a), e.valueAt((a + b) / 2), e.valueAt(b)]
        else:
            u0, u1, v0, v1 = e.ParameterRange
            points = [next((e.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) for a in (.5, .3, .7, .1, .9)
                            for b in (.5, .3, .7, .1, .9)
                            if e.isPartOfDomain(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)), e.CenterOfMass)]
        return f"{body}.FindObject({ident.write(kind, points, 'BODY(0)')!r})"

    # -- bodies
    def body_of(self, o):
        b = o.getParentGeoFeatureGroup()
        if b is None or b.TypeId != "PartDesign::Body":
            raise _Lost("it is not in a body")
        return b

    def target(self, o):
        """(the variable of the body before this feature, or None when the feature starts it)."""
        b = self.body_of(o)
        if b.Name in self.bodies:
            return self.bodies[b.Name]
        base = getattr(o, "BaseFeature", None)
        if base is None:
            return None
        feature = self.part.Features._of_object(base.Name)          # it was there before the recording
        if feature is None:
            raise _Lost("the body it is on is not a feature of this part")
        name = self.bodies[b.Name] = self.new("body")
        self.put(f"    {name} = part.Bodies.FindObject({feature.JournalIdentifier!r})")
        return name

    def solid(self, o, subtract, option):
        """The Boolean lines, and what to do after the commit."""
        target = self.target(o)
        if target is None:
            return [], lambda feature: self.started(o, feature)
        self.use("boolean")
        kind = "Subtract" if subtract else "Unite"
        return [f"    boolean(builder.{option}, {kind!r}, {target})"], lambda feature: None

    def started(self, o, feature):
        name = self.bodies[self.body_of(o).Name] = self.new("body")
        self.put(f"    {name} = {feature}.GetBodies()[0]")

    def commit(self, o, then=None):
        feature = self.names[o.Name] = self.new("feature")
        self.put(f"    {feature} = builder.CommitFeature()", "    builder.Destroy()")
        if then is not None:
            then(feature)
        self.put("")

    # -- features
    def write(self, feature):
        o = feature._host()
        kind = o.TypeId.split("::")[-1]
        mark, before = len(self.lines), (dict(self.bodies), dict(self.names), dict(self.counts))
        try:
            handler = getattr(self, "_" + kind, None)
            if handler is None:
                raise _Lost(f"NX-Style does not record {o.TypeId}")
            self.put(f"    # {o.Label}")
            handler(o)
        except _Lost as why:
            del self.lines[mark:]
            self.bodies, self.names, self.counts = before
            self.lost.append(f"{o.Label}: {why}")
            self.put(f"    # NOT RECORDED: {o.Label}: {why}", "")

    def _primitive(self, o, maker, fill, turned=False):
        g = o.getGlobalPlacement()
        then_lines, then = self.solid(o, "Subtractive" in o.TypeId, "BooleanOption")
        self.put(f"    builder = part.Features.Create{maker}(NXOpen.Features.Feature.Null)")
        fill(g)
        self.put(*then_lines)
        self.commit(o, then)

    def _place_axis(self, g):
        self.use("axis")
        self.put(f"    builder.Axis = axis(part, {t3(clean(g.Base))}, "
                 f"{t3(clean(g.Rotation.multVec(V(0, 0, 1))))})")

    def _AdditiveBox(self, o):
        def fill(g):
            r = g.Rotation
            if r.multVec(V(1, 0, 0)).distanceToPoint(V(1, 0, 0)) + r.multVec(V(0, 1, 0)).distanceToPoint(
                    V(0, 1, 0)) > 1e-9:
                x, y = (clean(r.multVec(a)) for a in (V(1, 0, 0), V(0, 1, 0)))
                self.put(f"    builder.SetOrientation(NXOpen.Vector3d{t3(x)}, NXOpen.Vector3d{t3(y)})")
            self.put(f"    builder.SetOriginAndLengths({p3(clean(g.Base))}, {self.value(o, 'Length')}, "
                     f"{self.value(o, 'Width')}, {self.value(o, 'Height')})")
        self._primitive(o, "BlockFeatureBuilder", fill)

    _SubtractiveBox = _AdditiveBox

    def _AdditiveCylinder(self, o):
        if abs(o.Angle.Value - 360) > 1e-9:
            raise _Lost("a cylinder of less than a turn")

        def fill(g):
            self.put(f"    builder.Diameter.RightHandSide = {self.value(o, 'Radius', 2.0)}",
                     f"    builder.Height.RightHandSide = {self.value(o, 'Height')}")
            self._place_axis(g)
        self._primitive(o, "CylinderBuilder", fill)

    _SubtractiveCylinder = _AdditiveCylinder

    def _AdditiveCone(self, o):
        if abs(o.Angle.Value - 360) > 1e-9:
            raise _Lost("a cone of less than a turn")

        def fill(g):
            self.put("    builder.Type = NXOpen.Features.ConeBuilder.Types.DiametersAndHeight",
                     f"    builder.BaseDiameter.RightHandSide = {self.value(o, 'Radius1', 2.0)}",
                     f"    builder.TopDiameter.RightHandSide = {self.value(o, 'Radius2', 2.0)}",
                     f"    builder.Height.RightHandSide = {self.value(o, 'Height')}")
            self._place_axis(g)
        self._primitive(o, "ConeBuilder", fill)

    _SubtractiveCone = _AdditiveCone

    def _AdditiveSphere(self, o):
        if abs(o.Angle1.Value + 90) + abs(o.Angle2.Value - 90) + abs(o.Angle3.Value - 360) > 1e-9:
            raise _Lost("a part of a sphere")

        def fill(g):
            self.put(f"    builder.CenterPoint = part.Points.CreatePoint({p3(clean(g.Base))})",
                     f"    builder.Diameter.RightHandSide = {self.value(o, 'Radius', 2.0)}")
        self._primitive(o, "SphereBuilder", fill)

    _SubtractiveSphere = _AdditiveSphere

    # -- sketches
    def _SketchObject(self, o):
        g = o.getGlobalPlacement()
        x, z = (clean(g.Rotation.multVec(a)) for a in (V(1, 0, 0), V(0, 0, 1)))
        self.use("plane", "direction")
        name = self.new("sketch")
        out = ["    builder = part.Sketches.CreateSketchInPlaceBuilder2(NXOpen.Sketch.Null)",
               f"    builder.PlaneReference = plane(part, {t3(clean(g.Base))}, {t3(z)})",
               f"    builder.AxisReference = direction(part, {t3(x)[1:-1]})",
               f"    builder.SketchOrigin = part.Points.CreatePoint({p3(clean(g.Base))})",
               f"    {name} = builder.Commit()", "    builder.Destroy()",
               f"    {name}.Activate(NXOpen.Sketch.ViewReorient.FalseValue)"]
        curves, reference = {}, []
        for i, geo in enumerate(o.Geometry):
            made = self._sketch_curve(geo, g)
            if made is None:
                if isinstance(geo, OCC.Point):
                    continue
                raise _Lost(f"a sketch with a {type(geo).__name__}")
            c = curves[i] = self.new("curve")
            out += [f"    {c} = {made}",
                    f"    {name}.AddGeometry({c}, NXOpen.Sketch.InferConstraintsOption.InferNoConstraints)"]
            if o.getConstruction(i):
                reference.append(c)
        if not curves:
            raise _Lost("an empty sketch")
        self.put(*out)
        self.curves[o.Name] = curves
        self._constraints(o, name, curves, g)
        if reference:
            self.put("    convert = part.Sketches.CreateConvertToFromReferenceBuilder()",
                     f"    convert.InputObjects.SetArray([{', '.join(reference)}])",
                     "    convert.OutputState = NXOpen.ConvertToFromReferenceBuilder.OutputType.Reference",
                     "    convert.Commit()", "    convert.Destroy()")
        self.put(f"    {name}.Update()",
                 f"    {name}.Deactivate(NXOpen.Sketch.ViewReorient.FalseValue, NXOpen.Sketch.UpdateLevel.Model)", "")
        self.names[o.Name] = name + ".Feature"

    @staticmethod
    def _sketch_curve(geo, g):
        if isinstance(geo, OCC.LineSegment):
            a, b = (clean(g.multVec(p)) for p in (geo.StartPoint, geo.EndPoint))
            return f"part.Curves.CreateLine({p3(a)}, {p3(b)})"
        if isinstance(geo, (OCC.Circle, OCC.ArcOfCircle)):
            c = geo if isinstance(geo, OCC.Circle) else geo.Circle
            x, y = (clean(g.Rotation.multVec(a)) for a in (V(1, 0, 0), V(0, 1, 0)))
            s, e = (0.0, 2 * math.pi) if isinstance(geo, OCC.Circle) else (geo.FirstParameter, geo.LastParameter)
            # the angles are counted from the circle's own X axis
            if not isinstance(geo, OCC.Circle):
                start = geo.StartPoint - c.Center
                s, e = math.atan2(start.y, start.x), math.atan2(start.y, start.x) + (e - s)
            end = "2 * math.pi" if isinstance(geo, OCC.Circle) else repr(e)
            return (f"part.Curves.CreateArc({p3(clean(g.multVec(c.Center)))}, NXOpen.Vector3d{t3(x)}, "
                    f"NXOpen.Vector3d{t3(y)}, {f(c.Radius)}, {0.0 if isinstance(geo, OCC.Circle) else repr(s)}, {end})")
        return None

    _POINT = {1: "StartVertex", 2: "EndVertex", 3: "ArcCenter"}
    _END = {1: "StartPoint", 2: "EndPoint", 3: "ArcCenter"}

    def _constraints(self, o, name, curves, g):
        left = 0
        for index, c in enumerate(o.Constraints):
            line = self._constraint(o, index, c, name, curves, g)
            if line is None:
                left += 1
            else:
                self.put(line)
        if left:
            self.put(f"    # {left} constraints of this sketch have no NX counterpart here and are left out")

    def _constraint(self, o, index, c, name, curves, g):
        def point(i, p, kind="at"):
            if i == -1 and p == 1:
                self.use(kind)
                return f"{kind}(part.Points.CreatePoint({p3(clean(g.Base))}), {'NotSet' if kind == 'at' else 'Midpoint'!r})"
            if i not in curves or p not in self._POINT:
                return None
            self.use(kind)
            return f"{kind}({curves[i]}, {(self._POINT if kind == 'at' else self._END)[p]!r})"

        def whole(i):
            self.use("at")
            return f"at({curves[i]}, 'NotSet')" if i in curves else None

        def call(method, *args):
            return None if None in args else f"    {name}.{method}({', '.join(args)})"
        t = c.Type
        if t == "Coincident":
            return call("CreateCoincidentConstraint", point(c.First, c.FirstPos), point(c.Second, c.SecondPos))
        if t in ("Horizontal", "Vertical") and c.Second < -100:
            return call(f"Create{t}Constraint", whole(c.First))
        if t in ("Parallel", "Perpendicular") and not c.FirstPos:
            return call(f"Create{t}Constraint", whole(c.First), whole(c.Second))
        if t == "Equal" and c.First in curves:
            kind = "Length" if isinstance(o.Geometry[c.First], OCC.LineSegment) else "Radius"
            return call(f"CreateEqual{kind}Constraint", whole(c.First), whole(c.Second))
        if t == "PointOnObject" and c.Second in curves:
            return call("CreatePointOnCurveConstraint", point(c.First, c.FirstPos), whole(c.Second))
        if t == "Tangent" and not c.FirstPos and c.First in curves and c.Second in curves:
            self.use("at")
            helped = "NXOpen.Sketch.ConstraintGeometryHelp()"
            return call("CreateTangentConstraint", whole(c.First), helped, whole(c.Second), helped)
        if t not in ("DistanceX", "DistanceY", "Distance", "Radius", "Diameter", "Angle") or not o.getDriving(index):
            return None
        value = o.getDatum(index)
        text = next((self._formula(e) for path, e in o.ExpressionEngine
                     if path.lstrip(".") in (f"Constraints[{index}]", f"Constraints.{c.Name}")), None)
        text = repr(text or formula.number(round(abs(value.Value), 9)))
        size = f"part.Expressions.CreateSystemExpression({text})"
        where = p3(clean(g.Base))
        driving = "NXOpen.Sketch.DimensionOption.CreateAsDriving"
        self.use("end")
        kinds = "NXOpen.Sketch.ConstraintType"
        if t in ("Radius", "Diameter"):
            method = "CreateRadialDimension" if t == "Radius" else "CreateDiameterDimension"
            return call(method, f"end({curves[c.First]}, 'NotSet')" if c.First in curves else None, where, size, driving)
        if t == "Angle":
            if c.First not in curves or c.Second not in curves or value.Value > 180:
                return None
            a, b = (f"end({curves[i]}, 'NotSet')" for i in (c.First, c.Second))
            return call("CreateDimension", f"{kinds}.AngularDim", a, b, where, size, driving)
        if t == "Distance" and c.FirstPos and c.Second in curves and not c.SecondPos:
            return call("CreateDimension", f"{kinds}.PerpendicularDim", point(c.First, c.FirstPos, "end"),
                        f"end({curves[c.Second]}, 'NotSet')", where, size, driving)
        if not c.FirstPos:                                              # the length of a line
            ends = (point(c.First, 1, "end"), point(c.First, 2, "end"))
        elif not c.SecondPos:                                           # from the origin
            ends = (point(-1, 1, "end"), point(c.First, c.FirstPos, "end"))
        else:
            ends = (point(c.First, c.FirstPos, "end"), point(c.Second, c.SecondPos, "end"))
        kind = {"DistanceX": "HorizontalDim", "DistanceY": "VerticalDim", "Distance": "ParallelDim"}[t]
        return call("CreateDimension", f"{kinds}.{kind}", *ends, where, size, driving)

    def _section(self, o):
        """The lines that give a builder its section."""
        profile = o.Profile[0] if isinstance(o.Profile, tuple) else o.Profile
        subs = [s for s in (o.Profile[1] if isinstance(o.Profile, tuple) else ()) if s]
        self.use("section")
        at = t3(clean(profile.getGlobalPlacement().Base))
        if subs and host.regions(profile) != (profile, subs):   # the regions of a binder with holes are all of it
            raise _Lost("it uses a part of its sketch")
        if profile.Name in self.names:
            rule = f"part.ScRuleFactory.CreateRuleCurveFeature([{self.names[profile.Name]}])"
        elif profile.TypeId == "Sketcher::SketchObject":
            feature = self.part.Features._of_object(profile.Name)
            if feature is None:
                raise _Lost("its sketch is not a feature")
            rule = "part.ScRuleFactory.CreateRuleCurveFeature([part.Features.FindObject(" \
                f"{feature.JournalIdentifier!r})])"
        elif profile.TypeId == "PartDesign::SubShapeBinder":
            curves = self._binder_curves(profile)
            rule = f"part.ScRuleFactory.CreateRuleCurveDumb([{', '.join(curves)}])"
        else:
            raise _Lost(f"its profile is a {profile.TypeId}")
        return f"    builder.Section = section(part, {rule}, {at})"

    def _binder_curves(self, binder):
        """New curves in the place of what the binder holds."""
        out = []
        for e in binder.Shape.Edges:
            c = e.Curve
            name = self.new("curve")
            if isinstance(c, (OCC.Line, OCC.LineSegment)):
                a, b = (clean(e.valueAt(p)) for p in (e.FirstParameter, e.LastParameter))
                made = f"part.Curves.CreateLine({p3(a)}, {p3(b)})"
            elif isinstance(c, OCC.Circle):
                x = clean((e.valueAt(e.FirstParameter) - c.Center).normalize())
                span = e.LastParameter - e.FirstParameter
                y = clean(c.Axis.cross(x))
                made = (f"part.Curves.CreateArc({p3(clean(c.Center))}, NXOpen.Vector3d{t3(x)}, NXOpen.Vector3d{t3(y)}, "
                        f"{f(c.Radius)}, 0.0, {'2 * math.pi' if host.full_turn(0, span) else repr(span)})")
            else:
                raise _Lost(f"its section has a {type(c).__name__}")
            self.put(f"    {name} = {made}")
            out.append(name)
        return out

    # -- swept
    def _Pad(self, o, subtract=False):
        get = o.getPropertyByName
        has = set(o.PropertiesList)
        kind = get("Type")
        side = get("SideType") if "SideType" in has else "Symmetric" if get("Midplane") else \
            "Two sides" if kind == "TwoLengths" else "One side"
        kind2 = get("Type2") if "Type2" in has and side == "Two sides" else kind
        lines = ["    builder = part.Features.CreateExtrudeBuilder(NXOpen.Features.Feature.Null)"]
        self.use("direction")
        d = o.getGlobalPlacement().Rotation.multVec(V(o.Direction))
        profile = o.Profile[0] if isinstance(o.Profile, tuple) else o.Profile
        if not o.UseCustomVector:
            face = profile.Shape.Faces[0] if profile.Shape.Faces else None
            d = profile.getGlobalPlacement().Rotation.multVec(V(0, 0, 1)) if face is None or \
                profile.TypeId == "Sketcher::SketchObject" else host.face_normal(face)
            d = d.negative() if subtract else d
        d = clean(d.negative() if o.Reversed else d)
        limits = "builder.Limits"
        extend = "NXOpen.GeometricUtilities.Extend.ExtendType"
        if any(float(getattr(o, p).Value) for p in ("Offset",) if p in has and kind.startswith("Up")):
            raise _Lost("an offset from the face it goes up to")
        if side == "Symmetric" and kind == "Length":
            half = self.value(o, "Length", 0.5)
            lines += [f"    {limits}.SymmetricOption = True", f"    {limits}.StartExtend.Value.RightHandSide = {half}",
                      f"    {limits}.EndExtend.Value.RightHandSide = {half}"]
        elif kind in ("Length", "TwoLengths") and kind2 in ("Length", "TwoLengths"):
            start = "'0'"
            if side == "Two sides":
                start = repr(formula.number(-round(o.Length2.Value, 9) + 0.0))
            lines += [f"    {limits}.StartExtend.Value.RightHandSide = {start}",
                      f"    {limits}.EndExtend.Value.RightHandSide = {self.value(o, 'Length')}"]
        elif kind == "ThroughAll" and subtract:
            lines += [f"    {limits}.EndExtend.TrimType = {extend}.ThroughAll"]
            if side != "One side":
                lines += [f"    {limits}.StartExtend.TrimType = {extend}.ThroughAll"]
        elif kind == "UpToFirst" and side == "One side":
            lines += [f"    {limits}.EndExtend.TrimType = {extend}.UntilNext"]
        else:
            raise _Lost(f"the limit {kind}")
        if abs(o.TaperAngle.Value) > 1e-9:
            if side != "One side":
                raise _Lost("a draft on both sides")
            simple = "NXOpen.GeometricUtilities.SimpleDraft.SimpleDraftType.SimpleFromProfile"
            lines += [f"    builder.Draft.DraftOption = {simple}",
                      f"    builder.Draft.FrontDraftAngle.RightHandSide = {formula.number(-o.TaperAngle.Value)!r}"]
        boolean, then = self.solid(o, subtract, "BooleanOperation")
        chosen = self._section(o)
        self.put(lines[0], chosen, f"    builder.Direction = direction(part, {t3(d)[1:-1]})", *lines[1:], *boolean)
        self.commit(o, then)

    def _Pocket(self, o):
        self._Pad(o, True)

    def _Revolution(self, o, subtract=False):
        if o.Type not in ("Angle", "TwoAngles"):
            raise _Lost(f"the limit {o.Type}")
        base, direction = self.line_of(o.ReferenceAxis)
        base, direction = clean(base), clean(direction.negative() if o.Reversed else direction)
        self.use("axis")
        a = o.Angle.Value
        start, end = "'0'", self.value(o, "Angle")
        if getattr(o, "Midplane", False):
            start, end = repr(formula.number(-a / 2)), repr(formula.number(a / 2))
        elif o.Type == "TwoAngles":
            start = repr(formula.number(-o.Angle2.Value + 0.0))
        boolean, then = self.solid(o, subtract, "BooleanOperation")
        chosen = self._section(o)
        self.put("    builder = part.Features.CreateRevolveBuilder(NXOpen.Features.Feature.Null)", chosen,
                 f"    builder.Axis = axis(part, {t3(base)}, {t3(direction)})",
                 f"    builder.Limits.StartExtend.Value.RightHandSide = {start}",
                 f"    builder.Limits.EndExtend.Value.RightHandSide = {end}", *boolean)
        self.commit(o, then)

    def _Groove(self, o):
        self._Revolution(o, True)

    # -- on edges and faces
    def _picked(self, o, kind):
        """The edges of a dress-up feature on its base, faces resolved to their edges."""
        base, subs = o.Base
        shape, out = base.Shape, []
        if getattr(o, "UseAllEdges", False):
            subs = [f"Edge{i + 1}" for i in range(len(shape.Edges))]
        for sub in subs:
            if sub.startswith("Face") and kind == "EDGE":
                for e in shape.getElement(sub).Edges:
                    n = next(i for i, x in enumerate(shape.Edges, 1) if x.isSame(e))
                    out.append(f"Edge{n}")
            else:
                out.append(sub)
        return shape, list(dict.fromkeys(out))

    def _edges(self, o):
        body = self.target(o)
        if body is None:
            raise _Lost("there is no body before it")
        shape, subs = self._picked(o, "EDGE")
        found = ",\n        ".join(self.find("EDGE", shape, s, body) for s in subs)
        self.use("collector")
        self.put(f"    edges = [\n        {found}]")
        return "collector(part, part.ScRuleFactory.CreateRuleEdgeDumb(edges))"

    def _Fillet(self, o):
        edges = self._edges(o)
        self.put("    builder = part.Features.CreateEdgeBlendBuilder(NXOpen.Features.Feature.Null)",
                 "    builder.Tolerance = 0.01",
                 f"    builder.AddChainset({edges}, {self.value(o, 'Radius')})")
        self.commit(o)

    def _Chamfer(self, o):
        options = "NXOpen.Features.ChamferBuilder.ChamferOption"
        edges = self._edges(o)
        self.put("    builder = part.Features.CreateChamferBuilder(NXOpen.Features.Feature.Null)",
                 f"    builder.SmartCollector = {edges}",
                 f"    builder.FirstOffsetExp.RightHandSide = {self.value(o, 'Size')}")
        if o.ChamferType == "Equal distance":
            self.put(f"    builder.Option = {options}.SymmetricOffsets")
        elif o.ChamferType == "Two distances":
            self.put(f"    builder.Option = {options}.TwoOffsets",
                     f"    builder.SecondOffsetExp.RightHandSide = {self.value(o, 'Size2')}",
                     f"    builder.ReverseOffsets = {bool(o.FlipDirection)}")
        else:
            self.put(f"    builder.Option = {options}.OffsetAndAngle",
                     f"    builder.AngleExp.RightHandSide = {self.value(o, 'Angle')}",
                     f"    builder.ReverseOffsets = {bool(o.FlipDirection)}")
        self.commit(o)

    def _Thickness(self, o):
        if not o.Reversed:
            raise _Lost("a shell with its thickness on the outside")
        body = self.target(o)
        shape, subs = self._picked(o, "FACE")
        found = ",\n        ".join(self.find("FACE", shape, s, body) for s in subs)
        self.use("collector")
        self.put(f"    faces = [\n        {found}]",
                 "    builder = part.Features.CreateShellBuilder(NXOpen.Features.Feature.Null)",
                 "    builder.Tolerance = 0.01", f"    builder.Body = {body}",
                 "    builder.RemovedFacesCollector = collector(part, part.ScRuleFactory.CreateRuleFaceDumb(faces))",
                 f"    builder.SetDefaultThickness({self.value(o, 'Value')})")
        self.commit(o)

    def _Boolean(self, o):
        target = self.target(o)
        tools = []
        for b in o.Group:
            if b.Name not in self.bodies:
                raise _Lost("one of its tools was not recorded")
            tools.append(self.bodies.pop(b.Name))
        kind = {"Fuse": "Unite", "Cut": "Subtract", "Common": "Intersect"}[o.Type]
        if target is None:
            raise _Lost("it has no target")
        self.put("    builder = part.Features.CreateBooleanBuilder(NXOpen.Features.BooleanFeature.Null)",
                 f"    builder.Operation = NXOpen.Features.Feature.BooleanType.{kind}", f"    builder.Target = {target}",
                 f"    builder.Tools.SetArray([{', '.join(tools)}])")
        self.commit(o)

    def _Hole(self, o):
        types = "NXOpen.Features.HolePackageBuilder"
        if o.Threaded:
            raise _Lost("a threaded hole")
        cut = o.HoleCutType
        if cut not in ("None", "Counterbore", "Countersink"):
            raise _Lost(f"the hole form {cut}")
        body = self.target(o)
        sk = o.Profile[0] if isinstance(o.Profile, tuple) else o.Profile
        g = sk.getGlobalPlacement()
        points = [g.multVec(x.Center) for i, x in enumerate(sk.Geometry)
                  if isinstance(x, (OCC.Circle, OCC.ArcOfCircle)) and not sk.getConstruction(i)]
        if not points or body is None:
            raise _Lost("it has no centres")
        d = clean(g.Rotation.multVec(V(0, 0, 1 if o.Reversed else -1)))
        stem = {"None": "Simple", "Counterbore": "Counterbore", "Countersink": "Countersink"}[cut]
        form = {"None": "Simple", "Counterbore": "Counterbored", "Countersink": "Countersink"}[cut]
        self.use("section", "direction", "boolean")
        made = ", ".join(f"part.Points.CreatePoint({p3(clean(p))})" for p in points)
        self.put(f"    points = [{made}]",
                 "    builder = part.Features.CreateHolePackageBuilder(NXOpen.Features.HolePackage.Null)",
                 "    builder.Tolerance = 0.01", f"    builder.Type = {types}.Types.GeneralHole",
                 f"    builder.GeneralHoleForm = {types}.HoleForms.{form}",
                 f"    builder.General{stem}HoleDiameter.RightHandSide = {self.value(o, 'Diameter')}")
        if cut != "None":
            self.put(f"    builder.General{stem}Diameter.RightHandSide = {self.value(o, 'HoleCutDiameter')}")
            self.put(f"    builder.GeneralCounterboreDepth.RightHandSide = {self.value(o, 'HoleCutDepth')}"
                     if cut == "Counterbore" else
                     f"    builder.GeneralCountersinkAngle.RightHandSide = {self.value(o, 'HoleCutCountersinkAngle')}")
        if o.DepthType == "ThroughAll":
            self.put(f"    builder.HoleDepthLimitOption = {types}.HoleDepthLimitOptions.ThroughBody")
        else:
            tip = "'0'" if o.DrillPoint == "Flat" else self.value(o, "DrillPointAngle")
            self.put(f"    builder.HoleDepthLimitOption = {types}.HoleDepthLimitOptions.Value",
                     f"    builder.General{stem}HoleDepth.RightHandSide = {self.value(o, 'Depth')}",
                     f"    builder.GeneralTipAngle.RightHandSide = {tip}")
            if o.DrillForDepth:
                self.put(f"    builder.DepthOption = {types}.HoleDepthTos.ToConeTip")
        projection = "NXOpen.GeometricUtilities.ProjectionOptions.DirectionType"
        self.put(f"    builder.HolePosition = section(part, part.ScRuleFactory.CreateRuleCurveDumbFromPoints(points), "
                 f"{t3(clean(points[0]))})",
                 f"    builder.ProjectionDirection.ProjectDirectionMethod = {projection}.Vector",
                 f"    builder.ProjectionDirection.ProjectVector = direction(part, {t3(d)[1:-1]})",
                 f"    boolean(builder.BooleanOperation, 'Subtract', {body})")
        self.commit(o)

    # -- copies
    def _originals(self, o):
        out = []
        for x in o.Originals:
            if x.Name in self.names:
                out.append(self.names[x.Name])
            else:
                feature = self.part.Features._of_object(x.Name)
                if feature is None:
                    raise _Lost("a feature it repeats was not recorded")
                out.append(f"part.Features.FindObject({feature.JournalIdentifier!r})")
        if not out:
            raise _Lost("it repeats the whole body")
        return ", ".join(out)

    def _spacing(self, o, length, count, mode, step, kind):
        """The lines of an NX spacing: count and pitch."""
        n = int(getattr(o, count))
        pitch = getattr(o, step).Value if getattr(o, mode, "Extent") == "Spacing" and step in o.PropertiesList else \
            getattr(o, length).Value / (n if kind == "Angle" and abs(getattr(o, length).Value - 360) < 1e-9
                                        else max(n - 1, 1))
        return n, pitch

    def _LinearPattern(self, o):
        originals = self._originals(o)
        self.use("direction")
        d = "builder.PatternService.RectangularDefinition"
        rows = []
        for axis, link, length, count, mode, step, reverse in (
                ("X", "Direction", "Length", "Occurrences", "Mode", "Offset", "Reversed"),
                ("Y", "Direction2", "Length2", "Occurrences2", "Mode2", "Offset2", "Reversed2")):
            if link not in o.PropertiesList or not getattr(o, link) or getattr(o, link)[0] is None or \
                    axis == "Y" and int(getattr(o, count)) < 2:
                continue
            _base, along = self.line_of(getattr(o, link))
            along = clean(along.negative() if getattr(o, reverse) else along)
            n, pitch = self._spacing(o, length, count, mode, step, "Length")
            rows += [f"    {d}.UseYDirectionToggle = True"] if axis == "Y" else []
            rows += [f"    {d}.{axis}Direction = direction(part, {t3(along)[1:-1]})",
                     f"    {d}.{axis}Spacing.NCopies.RightHandSide = '{n}'",
                     f"    {d}.{axis}Spacing.PitchDistance.RightHandSide = {formula.number(round(pitch, 9))!r}"]
        kinds = "NXOpen.GeometricUtilities.PatternDefinition.PatternEnum"
        self.put("    builder = part.Features.CreatePatternFeatureBuilder(NXOpen.Features.Feature.Null)",
                 f"    builder.FeatureList.Add([{originals}])",
                 f"    builder.PatternService.PatternType = {kinds}.Linear", *rows)
        self.commit(o)

    def _PolarPattern(self, o):
        originals = self._originals(o)
        base, along = self.line_of(o.Axis)
        along = clean(along.negative() if o.Reversed else along)
        n, pitch = self._spacing(o, "Angle", "Occurrences", "Mode", "Offset", "Angle")
        self.use("axis")
        d = "builder.PatternService.CircularDefinition"
        kinds = "NXOpen.GeometricUtilities.PatternDefinition.PatternEnum"
        self.put("    builder = part.Features.CreatePatternFeatureBuilder(NXOpen.Features.Feature.Null)",
                 f"    builder.FeatureList.Add([{originals}])",
                 f"    builder.PatternService.PatternType = {kinds}.Circular",
                 f"    {d}.RotationAxis = axis(part, {t3(clean(base))}, {t3(along)})",
                 f"    {d}.AngularSpacing.NCopies.RightHandSide = '{n}'",
                 f"    {d}.AngularSpacing.PitchAngle.RightHandSide = {formula.number(round(pitch, 9))!r}")
        self.commit(o)

    def _Mirrored(self, o):
        originals = self._originals(o)
        base, normal = self.plane_of(o.MirrorPlane)
        self.use("plane")
        self.put("    builder = part.Features.CreateMirrorFeatureBuilder(NXOpen.Features.Feature.Null)",
                 f"    builder.FeatureSet.Add([{originals}])",
                 "    builder.PlaneOption = NXOpen.Features.MirrorFeatureBuilder.PlaneOptions.New",
                 f"    builder.PlaneConstructor = plane(part, {t3(clean(base))}, {t3(clean(normal))})")
        self.commit(o)

    def _DatumPlane(self, o):
        g = o.getGlobalPlacement()
        self.use("plane")
        self.put("    builder = part.Features.CreateDatumPlaneBuilder(NXOpen.Features.Feature.Null)",
                 f"    builder.SetPlane(plane(part, {t3(clean(g.Base))}, "
                 f"{t3(clean(g.Rotation.multVec(V(0, 0, 1))))}))")
        self.commit(o)

    _Plane = _DatumPlane

    # -- the file
    def text(self, title):
        body = self.lines or ["    pass"]
        head = []
        for n in self._expression_order():
            e = self.part.Expressions._find(n)
            unit = {"Length": "MilliMeter", "Angle": "Degrees"}.get(e._kind)
            rhs = f"{n}={e.RightHandSide}"
            head.append(f"    part.Expressions.CreateWithUnits({rhs!r}, part.UnitCollection.FindObject({unit!r}))"
                        if unit else f"    part.Expressions.CreateExpression('Number', {rhs!r})")
        lost = f"# {len(self.lost)} of its features could not be written: look for NOT RECORDED.\n" if self.lost else ""
        out = _HEAD.format(title=title, part=self.part.Leaf, lost=lost)
        if not any("math." in line for line in body):
            out = out.replace("import math\n\n", "")
        out += "\n\n".join(_HELPERS[n] for n in _HELPERS if n in self.used) + ("\n\n" if self.used else "")
        out += "def main():\n    session = NXOpen.Session.GetSession()\n    part = session.Parts.Work\n" \
            f"    session.SetUndoMark(NXOpen.Session.MarkVisibility.Visible, {title!r})\n"
        out += "".join(line + "\n" for line in head + body)
        while out.endswith("\n\n"):
            out = out[:-1]
        return out + "\n\nif __name__ == '__main__':\n    main()\n"

    def _expression_order(self):
        """The named expressions the journal uses, each after those it refers to."""
        out = []

        def add(name, path=()):
            e = self.part.Expressions._find(name)
            if e is None or name in path or name in out:
                return
            for n in formula.names(formula.parse(e.RightHandSide)):
                add(n, (*path, name))
            out.append(name)
        for n in self.expressions:
            add(n)
        return out


def names_of(part):
    """The FreeCAD objects of the features there are now: what a recording starts from."""
    return {o.Name for f_ in part.Features if not isinstance(f_, DatumCsys) or f_._name_
            for o in (f_._members() if f_._name_ else ())}


def journal(part, before=(), title="Journal"):
    """(text, [features that could not be written]) for the features not in ``before``."""
    part._steps.flush()
    part._doc.recompute()
    w = Writer(part)
    before = set(before)
    helpers = {n for f_ in part.Features if f_._name_ for n in host.kept_json(f_._host(), "NXMembers", [])}
    for feature in part.Features:
        if not feature._name_ or feature._name_ in before or feature._name_ in helpers:
            continue
        o = feature._host()
        if not o.isValid():
            w.lost.append(f"{o.Label}: it has an error")
            w.put(f"    # NOT RECORDED: {o.Label}: it has an error", "")
            continue
        w.write(feature)
    return w.text(title), w.lost


__all__ = ["journal", "names_of", "native_type"]