# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen's sketches on FreeCAD's Sketcher.

Curves are made in the part and then given to the sketch (AddGeometry), which takes them over: the Line a journal
holds afterwards is the line in the sketch. NX accepts a constraint that others already imply; FreeCAD's solver
calls the sketch redundant and stops, so such a constraint is left out, and its object says so (IsImplied).
"""

import math

import FreeCAD as App
import Part as OCC
import Sketcher

from . import host
from .core import (ERR_OBJECT_NOT_ALIVE, NotSupported, NXEnum, NXException, Point3d, Prop, SelectList, SelectSingle,
                   TaggedObject, TaggedObjectCollection)
from .features import Builder, Feature
from .objects import (Curve, DatumAxis, DatumPlane, DisplayableObject, Edge, NXMatrix, NXObject, Plane, Point,
                      direction_of, plane_of)
from .host import V, point

START, END, CENTER = 1, 2, 3


class SketchFeature(Feature):
    """The feature of a sketch: SKETCH(1)."""

    @property
    def Sketch(self):
        return self._part.Sketches._of(self._host())

    def GetEntities(self):
        return self.Sketch.GetAllGeometry()

    def _section_curves(self):
        return [c for c in self.Sketch.GetAllGeometry() if isinstance(c, Curve) and not c.IsReference]

    def FindObject(self, name):
        return self.Sketch._find(name) or super().FindObject(name)


class SketchDatumCsys(TaggedObject):
    """SKETCH(1:1B), the datum coordinate system inside a sketch: recorded journals take its origin point."""

    def __init__(self, sketch):
        self._sketch = sketch

    def FindObject(self, name):
        found = self._sketch._find(name)
        if found is None:
            raise NXException(f"No object found with this name: {name}")
        return found


class SketchConstraint(NXObject):
    def __init__(self, sketch, index, kind):
        """index: its place in FreeCAD's list, None when it is implied by the others."""
        self._sketch, self._part, self._kind = sketch, sketch._part, kind
        self._constraint = None if index is None else sketch._host().Constraints[index]
        self._name_ = "" if index is None else self._constraint.Name

    def _host(self):
        return self._sketch._host()

    ConstraintType = property(lambda self: self._kind)
    IsImplied = property(lambda self: self._constraint is None)
    Name = property(lambda self: self._name_)


class SketchGeometricConstraint(SketchConstraint):
    IsInferred = property(lambda self: False)


class SketchTangentConstraint(SketchGeometricConstraint):
    pass


class SketchHelpedGeometricConstraint(SketchGeometricConstraint):
    pass


class SketchDimension(DisplayableObject):
    """The dimension annotation of a dimensional constraint; its place on the screen is FreeCAD's."""

    def __init__(self, constraint, where):
        self._part, self._constraint, self._where = constraint._part, constraint, where

    def _host(self):
        return self._constraint._host()

    @property
    def ComputedSize(self):
        return self._constraint.AssociatedExpression.Value

    @property
    def AnnotationOrigin(self):
        return self._where

    @AnnotationOrigin.setter
    def AnnotationOrigin(self, p):
        self._where = p


class SketchDimensionalConstraint(SketchConstraint):
    class DimensionStateType(NXEnum):
        NotSet = 0
        Driving = 1
        Reference = 2
        Automatic = 3

    def __init__(self, sketch, index, kind, expression, state, where):
        super().__init__(sketch, index, kind)
        self._expression, self._state = expression, state
        self._dimension = SketchDimension(self, where)

    AssociatedExpression = property(lambda self: self._expression)
    AssociatedDimension = property(lambda self: self._dimension)
    DimensionState = property(lambda self: self._state)


class SketchHelpedDimensionalConstraint(SketchDimensionalConstraint):
    pass


class _HelpPoint:
    """NX's structs come with a point whose coordinates are set one by one."""

    def __new__(cls):
        return Point3d(0.0, 0.0, 0.0)


class Sketch(DisplayableObject):
    class Status(NXEnum):
        Unknown = 0
        NotEvaluated = 1
        UnderConstrained = 2
        WellConstrained = 3
        OverConstrained = 4
        InconsistentlyConstrained = 5

    class ViewReorient(NXEnum):
        FalseValue = 0
        TrueValue = 1

    class UpdateLevel(NXEnum):
        SketchOnly = 0
        Model = 1

    class CreateInferConstraintSetting(NXEnum):
        On = 0
        Off = 1

    class ConstraintPointType(NXEnum):
        NotSet = 0
        StartVertex = 1
        EndVertex = 2
        ArcCenter = 3
        SplineDefiningPoint = 4
        Anchor = 5
        SplinePole = 6
        MidVertex = 7

    class AssocType(NXEnum):
        NotSet = 0
        StartPoint = 1
        EndPoint = 2
        ArcCenter = 3
        Tangency = 4
        CurvePoint = 5
        AnchorPoint = 6
        Midpoint = 7

    class ConstraintGeometryHelpType(NXEnum):
        Point = 0
        Parameter = 1

    class ConstraintClass(NXEnum):
        NotConstraint = 0
        Any = 1
        Geometric = 2
        Dimension = 3

    class ConstraintType(NXEnum):
        NoCon = 0
        Fixed = 1
        Horizontal = 2
        Vertical = 3
        Parallel = 4
        Perpendicular = 5
        Collinear = 6
        EqualLength = 7
        EqualRadius = 8
        ConstantLength = 9
        ConstantAngle = 10
        Coincident = 11
        Concentric = 12
        Mirror = 13
        PointOnCurve = 14
        Midpoint = 15
        Tangent = 16
        RadiusDim = 17
        DiameterDim = 18
        HorizontalDim = 19
        VerticalDim = 20
        ParallelDim = 21
        PerpendicularDim = 22
        AngularDim = 23
        PerimeterDim = 36
        MinorAngularDim = 42
        MajorAngularDim = 43

    class DimensionOption(NXEnum):
        CreateAsDriving = 0
        CreateAsReference = 1
        CreateAsAutomatic = 2

    class AutoDimensioningRule(NXEnum):
        Symmetric = 1
        AdjacentAngle = 2
        Length = 3
        HorizontalVertical = 4
        ReferenceAxes = 5

    class AddEllipseOption(NXEnum):
        TreatAsEllipse = 0
        TreatAsConic = 1

    class PlaneOption(NXEnum):
        Inferred = 0
        ExistingPlane = 1
        NewPlane = 2
        NewCsys = 3

    class InferConstraintsOption(NXEnum):
        InferNoConstraints = 0
        InferCoincidentConstraints = 1

    class ConstraintGeometry:
        def __init__(self, geometry=None, point_type=0, index=0):
            self.Geometry, self.PointType, self.SplineDefiningPointIndex = geometry, point_type, index

    class DimensionGeometry:
        def __init__(self, geometry=None, assoc_type=0, assoc_value=0, help_point=None, view=None):
            self.Geometry, self.AssocType, self.AssocValue = geometry, assoc_type, assoc_value
            self.HelpPoint, self.View = help_point or _HelpPoint(), view

    class ConstraintGeometryHelp:
        def __init__(self, help_type=0, help_point=None, parameter=0.0):
            self.Type, self.Point, self.Parameter = help_type, help_point or _HelpPoint(), parameter

    CreateInferConstraintsSetting = Prop(CreateInferConstraintSetting.On)
    DOFDisplay = Prop(True)
    UpdateScope = Prop(UpdateLevel.Model)

    def __init__(self, part, name):
        self._part, self._name_ = part, name
        self._curves = {}                       # geometry tag -> Curve
        part._steps.on_change.append(self._forget)

    def _forget(self):
        self._curves.clear()

    def _host(self):
        o = self._part._doc.getObject(self._name_)
        if o is None:
            raise NXException("the sketch is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return o

    # -- where it is
    def _placement(self):
        return self._host().getGlobalPlacement()

    def _plane(self):
        p = self._placement()
        return p.Base, p.Rotation.multVec(V(0, 0, 1))

    Origin = property(lambda self: point(self._placement().Base))
    Orientation = property(lambda self: NXMatrix(self._part, lambda: host.matrix_of(self._placement())))
    IsActive = property(lambda self: self._part._session.ActiveSketch is self)
    IsInternal = property(lambda self: False)
    IsDraftingSketch = property(lambda self: False)
    View = property(lambda self: None)
    AttachPlane = property(lambda self: Plane(self._part, *self._plane()))
    Preferences = property(lambda self: self._part._session.Preferences.Sketch)

    @property
    def Feature(self):
        return self._part.Features._of_object(self._name_)

    @property
    def JournalIdentifier(self):
        return self.Name or self._host().Label

    def _find(self, name):
        if name == "POINT 1":
            return Point(self._part, lambda: self._placement().Base)
        return next((c for c in self.GetAllGeometry() if c.JournalIdentifier == name), None)

    # -- editing
    def Activate(self, reorient=None):
        self._host()
        self._part._session._active_sketch = self

    def Deactivate(self, reorient=None, level=None):
        self._part._session._active_sketch = None
        self.Update()

    def Update(self):
        sk = self._host()
        self._part._steps.edit("Sketch")
        code = sk.solve()
        if code != 0:
            raise NXException(f"the sketch cannot be solved (FreeCAD's solver answers {code})")
        sk.recompute()

    LocalUpdate = Update

    def UpdateConstraintDisplay(self, *_geometry):
        pass

    UpdateDimensionDisplay = UpdateGeometryDisplay = ShowDimensions = HideDimensions = UpdateConstraintDisplay

    def GetStatus(self):
        """(status, degrees of freedom left)."""
        sk = self._host()
        code = sk.solve()
        dof = int(sk.DoF)
        s = self.Status
        if code != 0:
            return (s.OverConstrained if code in (-2, -4) else s.InconsistentlyConstrained), dof
        return (s.WellConstrained if dof == 0 else s.UnderConstrained), dof

    # -- geometry
    def _index(self, curve):
        for i, g in enumerate(self._host().Geometry):
            if g.Tag == curve._geo:
                return i
        raise NXException("the curve is no longer in the sketch", ERR_OBJECT_NOT_ALIVE)

    def _edge(self, curve):
        e = self._host().Geometry[self._index(curve)].toShape()
        e.Placement = self._placement().multiply(e.Placement)
        return e

    def _is_reference(self, curve):
        return bool(self._host().getConstruction(self._index(curve)))

    def _wrap(self, geometry):
        from .objects import curve_class
        c = self._curves.get(geometry.Tag)
        if c is None:
            if isinstance(geometry, OCC.Point):
                at = V(geometry.X, geometry.Y, geometry.Z)
                c = Point(self._part, lambda: self._placement().multVec(at))
            else:
                c = curve_class(geometry.toShape())(self._part, None)
                c._sketch, c._geo = self, geometry.Tag
            self._curves[geometry.Tag] = c
        return c

    def GetAllGeometry(self):
        return [self._wrap(g) for g in self._host().Geometry]

    def _local(self, curve):
        """(geometry in the sketch's plane, whether its ends are the other way round)."""
        e = curve._edge()
        inverse = self._placement().inverse()
        e = e.copy()
        e.Placement = inverse.multiply(e.Placement)
        c, a, b = e.Curve, e.FirstParameter, e.LastParameter
        for t in (a, (a + b) / 2, b):
            if abs(e.valueAt(t).z) > 1e-4:
                raise NXException("the curve does not lie in the plane of the sketch")
        flat = lambda p: V(p.x, p.y, 0)  # noqa: E731
        if isinstance(c, (OCC.Line, OCC.LineSegment)):
            return OCC.LineSegment(flat(e.valueAt(a)), flat(e.valueAt(b))), False
        if isinstance(c, (OCC.Circle, OCC.Ellipse)):
            flipped = c.Axis.z < 0
            up = V(0, 0, 1)
            full = host.full_turn(a, b)
            if isinstance(c, OCC.Circle):
                base = OCC.Circle(flat(c.Center), up, c.Radius)
                if full:
                    return base, False
                ends = [base.parameter(flat(e.valueAt(t))) for t in ((b, a) if flipped else (a, b))]
                return OCC.ArcOfCircle(base, *ends), flipped
            major = flat(c.Center) + flat(c.XAxis) * c.MajorRadius
            minor = flat(c.Center) + up.cross(flat(c.XAxis)) * c.MinorRadius
            base = OCC.Ellipse(major, minor, flat(c.Center))
            if full:
                return base, False
            ends = [base.parameter(flat(e.valueAt(t))) for t in ((b, a) if flipped else (a, b))]
            return OCC.ArcOfEllipse(base, *ends), flipped
        spline = c.copy() if isinstance(c, OCC.BSplineCurve) else e.toNurbs().Edges[0].Curve
        return spline, False

    def AddGeometry(self, *args):
        """(curve[, infer[, ellipse]]) or (infer, ellipse, curves)."""
        if args and isinstance(args[-1], (list, tuple)):
            curves, infer = args[-1], args[0]
        else:
            curves, infer = [args[0]], args[1] if len(args) > 1 else 1
        sk = self._host()
        self._part._steps.edit("Sketch")
        for curve in curves:
            if isinstance(curve, Edge):
                raise NotSupported("Sketch.AddGeometry with an edge", "project it, or make a curve")
            if isinstance(curve, Point):
                p = self._placement().inverse().multVec(curve._v)
                sk.addGeometry(OCC.Point(V(p.x, p.y, 0)), False)
                continue
            if curve._sketch is self:
                continue
            geometry, flipped = self._local(curve)
            i = sk.addGeometry(geometry, False)
            old = curve._host()
            curve._sketch, curve._geo, curve._flipped = self, sk.Geometry[i].Tag, flipped
            self._curves[curve._geo] = curve
            self._part._doc.removeObject(old.Name)
            if int(infer) == 1:
                self._join(i)
        sk.recompute()

    def _join(self, i):
        """Coincident constraints where the ends of curve i meet other ends."""
        sk = self._host()
        ends = lambda g: [p for p in (START, END) if not isinstance(g, (OCC.Circle, OCC.Ellipse, OCC.Point))]  # noqa
        for p in ends(sk.Geometry[i]):
            at = sk.getPoint(i, p)
            for j in range(i):
                for q in ends(sk.Geometry[j]):
                    if sk.getPoint(j, q).distanceToPoint(at) < 1e-6:
                        self._try(Sketcher.Constraint("Coincident", i, p, j, q))

    def DeleteObjects(self, objects):
        sk = self._host()
        self._part._steps.edit("Sketch")
        for o in objects:
            if isinstance(o, Curve):
                sk.delGeometry(self._index(o))
            elif isinstance(o, SketchConstraint) and o._constraint is not None:
                sk.delConstraint(self._constraint_index(o))

    # -- constraints
    def _try(self, constraint):
        """Add a constraint; its index, or None when the others already imply it."""
        sk = self._host()
        self._part._steps.edit("Sketch")
        n = sk.addConstraint(constraint)
        code = sk.solve()
        if code == 0:
            return n
        redundant, conflicting = list(sk.RedundantConstraints), list(sk.ConflictingConstraints)
        sk.delConstraint(n)
        again = sk.solve()
        if again == 0 and redundant and not conflicting:
            return None
        raise NXException(f"the {constraint.Type} constraint conflicts with the others" if again == 0
                          else f"the sketch cannot be solved (FreeCAD's solver answers {again})")

    def _constraint_index(self, c):
        for i, other in enumerate(self._host().Constraints):
            if (c._name_ and other.Name == c._name_) or (not c._name_ and other.Content == c._constraint.Content):
                return i
        raise NXException("the constraint is no longer alive", ERR_OBJECT_NOT_ALIVE)

    def _at(self, g):
        """(geometry index, point position) of a ConstraintGeometry or a DimensionGeometry; the sketch's origin
        is (-1, 1) and its axes are -1 and -2, as in FreeCAD."""
        obj = g.Geometry
        kind = g.PointType if hasattr(g, "PointType") else g.AssocType
        name = getattr(kind, "name", None) or type(self).ConstraintPointType.ValueOf(kind).name
        if isinstance(obj, Point):
            local = self._placement().inverse().multVec(obj._v)
            if local.Length < 1e-6:
                return -1, START
            for i, geo in enumerate(self._host().Geometry):
                if isinstance(geo, OCC.Point) and V(geo.X, geo.Y, 0).distanceToPoint(local) < 1e-6:
                    return i, START
            raise NotSupported("a constraint to a point outside the sketch")
        if isinstance(obj, (DatumAxis, DatumPlane, Edge)) or obj is None:
            if isinstance(obj, DatumAxis):
                p = self._placement()
                d = p.Rotation.inverted().multVec(obj._axis()[1])
                o = p.inverse().multVec(obj._axis()[0])
                if abs(abs(d.x) - 1) < 1e-9 and abs(o.y) < 1e-6:
                    return -1, 0
                if abs(abs(d.y) - 1) < 1e-9 and abs(o.x) < 1e-6:
                    return -2, 0
            raise NotSupported(f"a sketch constraint to a {type(obj).__name__}")
        i = self._index(obj)
        if name in ("NotSet", "Tangency", "CurvePoint"):
            return i, 0
        if name in ("MidVertex", "Midpoint"):
            raise NotSupported("a sketch constraint to the middle of a curve", "use CreateMidpointConstraint")
        pos = {"StartVertex": START, "StartPoint": START, "EndVertex": END, "EndPoint": END, "ArcCenter": CENTER,
               "Anchor": CENTER, "AnchorPoint": CENTER}.get(name)
        if pos is None:
            raise NotSupported(f"the constraint point {name}")
        if obj._flipped and pos != CENTER:
            pos = START + END - pos
        return i, pos

    def _geometric(self, kind, *constraint, cls=SketchGeometricConstraint):
        return cls(self, self._try(Sketcher.Constraint(*constraint)), type(self).ConstraintType.ValueOf(int(kind)))

    def _two_points(self, kind, a, b):
        (i, p), (j, q) = self._at(a), self._at(b)
        if p and q:
            return self._geometric(kind, "Coincident", i, p, j, q)
        if not p and not q:
            raise NXException("the constraint needs a point")
        return self._geometric(kind, "PointOnObject", *((i, p, j) if p else (j, q, i)))

    def CreateCoincidentConstraint(self, a, b):
        return self._two_points(self.ConstraintType.Coincident, a, b)

    def CreatePointOnCurveConstraint(self, a, b, help=None):
        return self._two_points(self.ConstraintType.PointOnCurve, a, b)

    def CreateConcentricConstraint(self, a, b):
        i, j = self._at(a)[0], self._at(b)[0]
        return self._geometric(self.ConstraintType.Concentric, "Coincident", i, CENTER, j, CENTER)

    def CreateHorizontalConstraint(self, a):
        return self._geometric(self.ConstraintType.Horizontal, "Horizontal", self._at(a)[0])

    def CreateVerticalConstraint(self, a):
        return self._geometric(self.ConstraintType.Vertical, "Vertical", self._at(a)[0])

    def CreateParallelConstraint(self, a, b):
        return self._geometric(self.ConstraintType.Parallel, "Parallel", self._at(a)[0], self._at(b)[0])

    def CreatePerpendicularConstraint(self, a, b):
        return self._geometric(self.ConstraintType.Perpendicular, "Perpendicular", self._at(a)[0], self._at(b)[0])

    def CreateCollinearConstraint(self, a, b):
        return self._geometric(self.ConstraintType.Collinear, "Tangent", self._at(a)[0], self._at(b)[0])

    def CreateEqualLengthConstraint(self, a, b):
        return self._geometric(self.ConstraintType.EqualLength, "Equal", self._at(a)[0], self._at(b)[0])

    def CreateEqualRadiusConstraint(self, a, b):
        return self._geometric(self.ConstraintType.EqualRadius, "Equal", self._at(a)[0], self._at(b)[0])

    def CreateTangentConstraint(self, a, a_help, b, b_help):
        sk = self._host()
        i, j = self._at(a)[0], self._at(b)[0]
        ends = lambda k: [p for p in (START, END) if not isinstance(sk.Geometry[k], (OCC.Circle, OCC.Ellipse))]  # noqa
        for p in ends(i):                           # where they meet end to end, FreeCAD wants the ends named
            for q in ends(j):
                if sk.getPoint(i, p).distanceToPoint(sk.getPoint(j, q)) < 1e-6:
                    return self._geometric(self.ConstraintType.Tangent, "Tangent", i, p, j, q,
                                           cls=SketchTangentConstraint)
        return self._geometric(self.ConstraintType.Tangent, "Tangent", i, j, cls=SketchTangentConstraint)

    def CreateMidpointConstraint(self, a, b):
        first, second = self._at(a), self._at(b)
        (i, p), (line, _none) = (first, second) if first[1] else (second, first)
        return self._geometric(self.ConstraintType.Midpoint, "Symmetric", line, START, line, END, i, p)

    def CreateFixedConstraint(self, a):
        i, p = self._at(a)
        if not p:
            return self._geometric(self.ConstraintType.Fixed, "Block", i)
        at = self._host().getPoint(i, p)
        made = self._geometric(self.ConstraintType.Fixed, "DistanceX", -1, START, i, p, at.x)
        self._geometric(self.ConstraintType.Fixed, "DistanceY", -1, START, i, p, at.y)
        return made

    def CreateFullyFixedConstraints(self, a):
        return [self._geometric(self.ConstraintType.Fixed, "Block", self._at(a)[0])]

    def CreateConstantLengthConstraint(self, a):
        i = self._at(a)[0]
        return self._geometric(self.ConstraintType.ConstantLength, "Distance", i, self._host().Geometry[i].length())

    # -- dimensions
    def _dimension(self, kind, definition, kind_of_value, where, expression, option):
        """definition: the constraint without its value; the value it has now is measured."""
        sk = self._host()
        exprs = self._part.Expressions
        option = int(option)
        self._part._steps.edit("Sketch")
        now = self._measure(definition)
        if now < 0:                                 # FreeCAD signs X and Y distances; NX's are positive
            type_, i, p, j, q = definition
            definition, now = (type_, j, q, i, p), -now
        index = sk.addConstraint(Sketcher.Constraint(*definition, now))
        code = sk.solve()
        state = SketchDimensionalConstraint.DimensionStateType
        if code != 0 or option == 1:
            if code != 0 and option == 0 and not sk.RedundantConstraints:
                sk.delConstraint(index)
                sk.solve()
                raise NXException("the dimension over-constrains the sketch")
            sk.setDriving(index, False)             # implied by the others: it can only measure
            sk.solve()
            text = formula_number(math.degrees(now) if kind_of_value == "Angle" else now)
            return SketchHelpedDimensionalConstraint(self, index, kind, exprs._loose(text, kind_of_value),
                                                     state.Reference, where)
        if expression is None:
            shown = math.degrees(now) if kind_of_value == "Angle" else now
            expression = exprs._loose(formula_number(shown), kind_of_value)
        name = expression.Name
        rhs = expression._text if expression._home is None else name
        if expression._home is not None:
            name = exprs._next_name()
        sk.renameConstraint(index, name)
        exprs._memory.pop(name, None)
        table = host.kept_json(sk, "NXParameters", {"expressions": {}, "bindings": []})
        prop = f"Constraints.{name}"
        table["expressions"][name] = {"rhs": rhs, "kind": kind_of_value, "label": kind.name}
        table["bindings"].append([sk.Name, prop, kind_of_value, "d", {"d": name}])
        exprs._drive(sk, prop, kind_of_value, "d", {"d": rhs})
        if sk.solve() != 0:
            raise NXException(f"the sketch has no solution with {name} = {rhs}")
        host.keep_json(sk, "NXParameters", table)
        if expression._home is None:
            expression._home, expression._key, expression._label = sk.Name, name, kind.name
            exprs._wrappers[name] = expression
        else:
            expression = exprs._find(name)
        return SketchHelpedDimensionalConstraint(self, index, kind, expression,
                                                 state.Automatic if option == 2 else state.Driving, where)

    def _measure(self, definition):
        sk = self._host()
        type_, *a = definition
        if type_ == "Radius":
            return sk.Geometry[a[0]].Radius
        if type_ == "Diameter":
            return 2 * sk.Geometry[a[0]].Radius
        if type_ == "Distance" and len(a) == 1:
            return sk.Geometry[a[0]].length()
        if type_ == "Distance" and len(a) == 3:
            line = sk.Geometry[a[2]] if a[2] >= 0 else None
            p = sk.getPoint(a[0], a[1])
            if line is None:
                return abs(p.y if a[2] == -1 else p.x)
            return p.distanceToLine(line.StartPoint, line.EndPoint - line.StartPoint)
        if type_ == "Angle":
            d1, d2 = (self._pointing(i, p) for i, p in (a[0:2], a[2:4]))
            return (math.atan2(d2.y, d2.x) - math.atan2(d1.y, d1.x)) % (2 * math.pi)
        d = sk.getPoint(a[2], a[3]) - sk.getPoint(a[0], a[1])
        return {"DistanceX": d.x, "DistanceY": d.y, "Distance": d.Length}[type_]

    def _pointing(self, i, p):
        g = self._host().Geometry[i]
        return (g.EndPoint - g.StartPoint) if p == START else (g.StartPoint - g.EndPoint)

    def CreateDimension(self, kind, a, b, where, expression=None, option=0):
        t = self.ConstraintType
        kind = t.ValueOf(int(kind))
        if kind == t.RadiusDim:
            return self.CreateRadialDimension(a, where, expression, option)
        if kind == t.DiameterDim:
            return self.CreateDiameterDimension(a, where, expression, option)
        (i, p), (j, q) = self._at(a), self._at(b)
        if kind in (t.AngularDim, t.MinorAngularDim, t.MajorAngularDim):
            definition = self._angle(i, j)
            return self._dimension(kind, definition, "Angle", where, expression, option)
        names = {t.HorizontalDim: "DistanceX", t.VerticalDim: "DistanceY", t.ParallelDim: "Distance",
                 t.PerpendicularDim: "Distance"}
        if kind not in names:
            raise NotSupported(f"the sketch dimension {kind.name}")
        if p and q:
            definition = (names[kind], i, p, j, q)
        elif names[kind] == "Distance" and (p or q):        # a point and a line
            definition = ("Distance", *((i, p, j) if p else (j, q, i)))
        elif names[kind] == "Distance" and i != j:          # two parallel lines: from an end of the first
            definition = ("Distance", i, START, j)
        else:
            definition = (names[kind], i, START, i, END)
        return self._dimension(kind, definition, "Length", where, expression, option)

    def _angle(self, i, j):
        """The two lines with the ends that make the smaller angle between them, counter-clockwise."""
        best = min(((self._measure(("Angle", a, p, b, q)), a, p, b, q)
                    for a, b in ((i, j), (j, i)) for p in (START, END) for q in (START, END)), key=lambda x: x[0])
        return ("Angle", *best[1:])

    def CreateRadialDimension(self, a, where, expression=None, option=0):
        return self._dimension(self.ConstraintType.RadiusDim, ("Radius", self._at(a)[0]), "Length", where, expression,
                               option)

    def CreateDiameterDimension(self, a, where, expression=None, option=0):
        return self._dimension(self.ConstraintType.DiameterDim, ("Diameter", self._at(a)[0]), "Length", where,
                               expression, option)

    def GetAllExpressions(self):
        names = host.kept_json(self._host(), "NXParameters", {}).get("expressions", {})
        return [self._part.Expressions._find(n) for n in names]

    def GetAllConstraintsOfType(self, cls, type_):
        t, out = self.ConstraintType, []
        for i, c in enumerate(self._host().Constraints):
            kind = {"Coincident": t.Coincident, "Horizontal": t.Horizontal, "Vertical": t.Vertical, "Equal":
                    t.EqualLength, "Parallel": t.Parallel, "Perpendicular": t.Perpendicular, "Tangent": t.Tangent,
                    "Block": t.Fixed, "PointOnObject": t.PointOnCurve, "Symmetric": t.Midpoint, "Radius":
                    t.RadiusDim, "Diameter": t.DiameterDim, "DistanceX": t.HorizontalDim, "DistanceY":
                    t.VerticalDim, "Distance": t.ParallelDim, "Angle": t.AngularDim}.get(c.Type, t.NoCon)
            dimension = c.Type in ("Radius", "Diameter", "DistanceX", "DistanceY", "Distance", "Angle")
            if int(cls) == 2 and dimension or int(cls) == 3 and not dimension:
                continue
            if int(type_) in (0, int(kind)):
                out.append(SketchGeometricConstraint(self, i, kind))
        return out

    # -- automatic constraints and dimensions
    def _auto_constrain(self):
        """Ends that meet, and lines that lie along the sketch's axes."""
        sk = self._host()
        for i, g in enumerate(sk.Geometry):
            self._join(i)
            if isinstance(g, OCC.LineSegment) and not sk.getConstruction(i):
                d = g.EndPoint - g.StartPoint
                if abs(d.y) < 1e-7 * max(1.0, abs(d.x)):
                    self._try(Sketcher.Constraint("Horizontal", i))
                elif abs(d.x) < 1e-7 * max(1.0, abs(d.y)):
                    self._try(Sketcher.Constraint("Vertical", i))

    def _auto_dimension(self, curves, option):
        """Lengths and radii of the curves, as far as the others leave them free, then where the sketch lies."""
        sk = self._host()
        made = []
        geometry = type(self).DimensionGeometry
        origin = Point3d(0.0, 0.0, 0.0)
        self._auto_constrain()
        for c in curves:
            if not isinstance(c, Curve) or int(sk.DoF) == 0:
                continue
            g = sk.Geometry[self._index(c)]
            if isinstance(g, OCC.LineSegment):
                before = sk.ConstraintCount
                d = self.CreateDimension(self.ConstraintType.ParallelDim, geometry(c, 1), geometry(c, 2), origin,
                                         None, option)
            elif hasattr(g, "Radius"):
                before = sk.ConstraintCount
                d = self.CreateDiameterDimension(geometry(c), origin, None, option)
            else:
                continue
            if d.DimensionState == SketchDimensionalConstraint.DimensionStateType.Reference:
                sk.delConstraint(before)            # a measurement nobody asked for
                sk.solve()
            else:
                made.append(d)
        return made

    def RunAutoDimension(self):
        self._auto_dimension(self.GetAllGeometry(), 2)

    def Scale(self, *_args):
        raise NotSupported("Sketch.Scale")


def formula_number(x):
    from .formula import number
    return number(round(x, 12))


# ---------------------------------------------------------------------------- builders
class OriginMethod(NXEnum):
    SpecifyPoint = 0
    WorkPartOrigin = 1


class SketchInPlaceBuilder(Builder):
    """Makes the sketch from the first of these that is set: Csystem, PlaneReference (or Plane), PlaneOrFace, and
    SketchOrigin for its origin. Without any, the sketch lies in the XC-YC plane."""
    PlaneOption = Prop(Sketch.PlaneOption.Inferred)
    Csystem = Prop(None)
    PlaneReference = Prop(None)
    Plane = Prop(None)
    SketchOrigin = Prop(None)
    AxisReference = Prop(None)
    AxisOrientation = Prop(None)
    ReverseAxis = Prop(False)
    ReversePlaneNormal = Prop(False)
    MakeOriginAssociative = Prop(True)
    ProjectWorkPartOrigin = Prop(True)
    CreateIntermediateDatumCsys = Prop(False)
    OriginOption = Prop(None)
    OriginOptionInfer = Prop(None)
    AxisOrientationInfer = Prop(None)

    def __init__(self, part, sketch):
        super().__init__(part)
        self._edited = sketch
        self.PlaneOrFace = SelectSingle()
        self.Axis = SelectSingle()

    PlaneOrFace = Prop(None)
    Axis = Prop(None)

    def _place(self):
        """(Placement, planar face it lies on or None)."""
        flat = self.PlaneReference or self.Plane or self.PlaneOrFace.Value
        face = None
        if self.Csystem is not None:
            p, face = self.Csystem._placement, self.Csystem._face
        elif flat is not None:
            from .objects import Face
            o, n = plane_of(flat)
            face = flat if isinstance(flat, Face) else getattr(flat, "_face", None)
            if not isinstance(flat, Plane) or face is not None:
                o = n * o.dot(n)                    # NX puts the origin where the part's origin projects to
            p = host.frame(o, host.any_normal_to(n), n)
        else:
            p = App.Placement()
        z = p.Rotation.multVec(V(0, 0, 1))
        x = p.Rotation.multVec(V(1, 0, 0))
        base = p.Base
        reference = self.AxisReference or self.Axis.Value
        if reference is not None and self.Csystem is None:
            x = direction_of(reference)[1]
            if getattr(self.AxisOrientation, "name", "") == "Vertical":
                x = x.cross(z)
        if self.ReversePlaneNormal:
            z, face = z.negative(), None
        if self.ReverseAxis:
            x = x.negative()
        if self.SketchOrigin is not None and self.Csystem is None:
            q = self.SketchOrigin._v
            base = q - z * (q - base).dot(z)
        return host.frame(base, x, z), face

    def _commit(self):
        part = self._part
        placement, face = self._place()
        if self._edited is not None:
            sk = self._edited._host()
            if face is None:
                with part._steps.step("Edit Sketch"):
                    sk.Placement = placement
                    host.recompute(part._doc, [sk])
                return self._edited
            raise NotSupported("moving a sketch to another face")
        with part._steps.step("Sketch"):
            sk = part._doc.addObject("Sketcher::SketchObject", "Sketch")
            if face is not None:
                body = face._topo.obj()
                if body.TypeId == "PartDesign::Body":
                    body.addObject(sk)
                    sk.AttachmentSupport = (body.Tip, [face._sub()])
                    sk.MapMode = "FlatFace"
                    part._doc.recompute()
                    sk.AttachmentOffset = sk.Placement.inverse().multiply(placement)
                    part._doc.recompute()
                else:
                    sk.Placement = placement
            else:
                sk.Placement = placement
            feature = part.Features._register(sk, "SKETCH", [])
            sk.Label = f"SKETCH_{feature.Timestamp:03d}"
            host.recompute(part._doc, [sk])
        return part.Sketches._of(sk)


class SimpleSketchInPlaceBuilder(SketchInPlaceBuilder):
    """Create Sketch of NX 1926 and later: a coordinate system or a plane, a horizontal reference and an origin."""
    CoordinateSystem = Prop(None)
    UseWorkPartOrigin = Prop(True)

    def __init__(self, part, sketch=None):
        super().__init__(part, sketch)
        self.HorizontalReference = SelectSingle()

    HorizontalReference = Prop(None)

    def _place(self):
        self.Csystem = self.CoordinateSystem
        self.Axis = self.HorizontalReference
        return super()._place()


class FindMovableObjectsBuilder(Builder):
    """Recorded journals commit one after activating a sketch. FreeCAD's solver frees the curves by itself."""

    def _commit(self):
        return None


class SketchAlongPathBuilder(Builder):
    """Recorded journals make one beside every sketch and destroy it unused."""

    class _Location(TaggedObject):
        def __init__(self, part):
            self.__dict__["_e"] = part.Expressions._loose("0", "Length")

        Expression = property(lambda self: self._e)

    def __init__(self, part, sketch):
        super().__init__(part)
        self._location = self._Location(part)

    PlaneLocation = property(lambda self: self._location)

    def _commit(self):
        raise NotSupported("SketchAlongPathBuilder.Commit", "place the sketch with CreateSketchInPlaceBuilder2")


class _SketchToolBuilder(Builder):
    def _sketch(self):
        sketch = self._part._session.ActiveSketch
        if sketch is None:
            raise NXException("Incorrect object for this operation: no sketch is active")
        return sketch


class SketchAutoConstrainBuilder(_SketchToolBuilder):
    def _commit(self):
        self._sketch()._auto_constrain()


class SketchAutoDimensionBuilder(_SketchToolBuilder):
    class DimType(NXEnum):
        Driving = 0
        Automatic = 1

    DimensionType = Prop(DimType.Driving)
    SelectionObject = Prop(None)

    def __init__(self, part):
        super().__init__(part)
        self.SelectionObject = SelectList()

    def SetRules(self, rules):
        pass

    def _commit(self):
        sketch = self._sketch()
        curves = self.SelectionObject.GetArray() or sketch.GetAllGeometry()
        sketch._auto_dimension(curves, 0 if self.DimensionType == self.DimType.Driving else 2)


class ConvertToFromReferenceBuilder(_SketchToolBuilder):
    class OutputType(NXEnum):
        Reference = 0
        Active = 1

    OutputState = Prop(OutputType.Reference)
    SelectAllProjectFeatureCurves = Prop(False)
    InputObjects = Prop(None)

    def __init__(self, part):
        super().__init__(part)
        self.InputObjects = SelectList()

    def _commit(self):
        for c in self.InputObjects.GetArray():
            if not isinstance(c, Curve) or c._sketch is None:
                raise NotSupported(f"converting a {type(c).__name__} to reference")
            sk = c._sketch._host()
            self._part._steps.edit("Sketch")
            sk.setConstruction(c._sketch._index(c), self.OutputState == self.OutputType.Reference)


class SketchCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._known = {}

    def _of(self, obj):
        if obj.Name not in self._known:
            self._known[obj.Name] = Sketch(self._owner, obj.Name)
        return self._known[obj.Name]

    def _items(self):
        return [self._of(o) for o in self._owner._doc.Objects
                if o.TypeId == "Sketcher::SketchObject" and not host.kept(o, "NXPart")]

    def FindObject(self, name):
        for s in self:
            if name in (s.Name, s._host().Label, s._name_):
                return s
        raise NXException(f"No object found with this name: {name}")

    def CreateSketchInPlaceBuilder2(self, sketch=None):
        return SketchInPlaceBuilder(self._owner, sketch)

    CreateNewSketchInPlaceBuilder = CreateSketchInPlaceBuilder = CreateSketchInPlaceBuilder2

    def CreateSimpleSketchInPlaceBuilder(self):
        return SimpleSketchInPlaceBuilder(self._owner)

    def CreateFindMovableObjectsBuilder(self):
        return FindMovableObjectsBuilder(self._owner)

    def CreateSketchAlongPathBuilder(self, sketch=None):
        return SketchAlongPathBuilder(self._owner, sketch)

    def CreateAutoConstrainBuilder(self):
        return SketchAutoConstrainBuilder(self._owner)

    def CreateAutoDimensionBuilder(self):
        return SketchAutoDimensionBuilder(self._owner)

    def CreateConvertToFromReferenceBuilder(self):
        return ConvertToFromReferenceBuilder(self._owner)
