# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen's geometry on FreeCAD: objects with names and layers, points, directions, planes, curves, bodies, faces,
edges, and the sections and collectors builders take them in."""

import math

import FreeCAD as App
import Part as OCC

from . import host, ident
from .core import (ERR_NOT_FOUND, ERR_OBJECT_NOT_ALIVE, NotSupported, NXEnum, NXException, Matrix3x3, Point3d, Prop,
                   TaggedObject, TaggedObjectCollection, Vector3d, notes, real)
from .host import V, point, unit, vec, vector


class Sense(NXEnum):
    Forward = 0
    Reverse = 1


class AxisOrientation(NXEnum):
    Horizontal = 0
    Vertical = 1


class PlaneNormalOrientation(NXEnum):
    Inward = 0
    Outward = 1


# ---------------------------------------------------------------------------- NXObject
class NXObject(TaggedObject):
    class AttributeType(NXEnum):
        Invalid = 0
        Null = 1
        Boolean = 2
        Integer = 3
        Real = 4
        String = 5
        Time = 6
        Reference = 7
        Any = 100

    _part = None

    def _host(self):
        """The FreeCAD object behind this one, None when there is none; raises when it was deleted."""
        return None

    def _alive(self):
        try:
            return self._host() is not None
        except NXException:
            return False

    @property
    def OwningPart(self):
        return self._part

    @property
    def IsOccurrence(self):
        return False

    @property
    def OwningComponent(self):
        return None

    @property
    def Prototype(self):
        return None

    @property
    def JournalIdentifier(self):
        o = self._host()
        return o.Name if o is not None else self.Name

    @property
    def Name(self):
        o = self._host()
        if o is None:
            return self.__dict__.get("_name", "")
        return host.kept(o, "NXName")

    @Name.setter
    def Name(self, text):
        self.SetName(text)

    def SetName(self, text):
        text = str(text)
        o = self._host()
        if o is None:
            self._name = text
            return
        self._part._steps.edit("Name")
        host.keep(o, "NXName", text)
        o.Label = text or o.Name

    def Print(self):
        print(self)

    def FindObject(self, journal_identifier):
        raise NXException(f"No object found with this name: {journal_identifier}", ERR_NOT_FOUND)

    # -- user attributes: {title: value} with one value per title (NX's arrays use the index)
    def _attributes(self):
        o = self._host()
        return host.kept_json(o, "NXAttributes", {}) if o is not None else dict(self.__dict__.get("_attrs", {}))

    def _keep_attributes(self, table):
        o = self._host()
        if o is None:
            self._attrs = table
            return
        self._part._steps.edit("Attribute")
        host.keep_json(o, "NXAttributes", table)

    @staticmethod
    def _attribute_key(title, index):
        return title if index is None or index < 0 else f"{title}[{index}]"

    def SetUserAttribute(self, title, index, *value_and_option):
        value = value_and_option[0] if len(value_and_option) > 1 else None
        table = self._attributes()
        table[self._attribute_key(str(title), int(index))] = value
        self._keep_attributes(table)

    def SetAttribute(self, title, *value_and_option):
        self.SetUserAttribute(title, -1, value_and_option[0] if value_and_option else None, None)

    def SetBooleanUserAttribute(self, title, index, value, option=None):
        self.SetUserAttribute(title, index, bool(value), option)

    def _attribute(self, title, index):
        table = self._attributes()
        key = self._attribute_key(str(title), index)
        if key not in table:
            raise NXException(f"The attribute not found: {title}", 512008)
        return table[key]

    def GetStringUserAttribute(self, title, index=-1):
        return str(self._attribute(title, index))

    def GetIntegerUserAttribute(self, title, index=-1):
        return int(self._attribute(title, index))

    def GetRealUserAttribute(self, title, index=-1):
        return float(self._attribute(title, index))

    def GetBooleanUserAttribute(self, title, index=-1):
        return bool(self._attribute(title, index))

    def GetStringAttribute(self, title):
        return self.GetStringUserAttribute(title)

    def GetIntegerAttribute(self, title):
        return self.GetIntegerUserAttribute(title)

    def GetRealAttribute(self, title):
        return self.GetRealUserAttribute(title)

    def HasUserAttribute(self, title, type=None, index=-1):
        return self._attribute_key(str(title), index) in self._attributes()

    def GetUserAttributeCount(self, *_args):
        return len(self._attributes())

    def DeleteUserAttribute(self, type, title, *_rest):
        table = self._attributes()
        if table.pop(str(title), KeyError) is KeyError:
            raise NXException(f"The attribute not found: {title}", 512008)
        self._keep_attributes(table)

    def DeleteAllAttributesByType(self, *_args):
        self._keep_attributes({})


class DisplayableObject(NXObject):
    class ObjectWidth(NXEnum):
        Normal = 0
        Thick = 1
        Thin = 2
        One = 5
        Two = 6
        Three = 7
        Four = 8
        Five = 9
        Six = 10
        Seven = 11
        Eight = 12
        Nine = 13

    class ObjectFont(NXEnum):
        Solid = 1
        Dashed = 2
        Phantom = 3
        Centerline = 4
        Dotted = 5
        LongDashed = 6
        DottedDashed = 7

    LineFont = Prop(ObjectFont.Solid)
    LineWidth = Prop(ObjectWidth.Normal)

    @property
    def Layer(self):
        o = self._host()
        return int(host.kept(o, "NXLayer", 1)) if o is not None else self.__dict__.get("_layer", 1)

    @Layer.setter
    def Layer(self, number):
        number = int(number)
        if not 1 <= number <= 256:
            raise NXException("Invalid layer number: layers go from 1 to 256")
        o = self._host()
        if o is None:
            self._layer = number
            return
        self._part._steps.edit("Layer")
        host.keep(o, "NXLayer", number, "App::PropertyInteger")
        self._part.Layers._show(o, number)

    @property
    def IsBlanked(self):
        o = self._host()
        return o is not None and not o.Visibility

    def Blank(self):
        o = self._host()
        if o is not None:
            self._part._steps.edit("Hide")
            o.Visibility = False

    def Unblank(self):
        o = self._host()
        if o is not None:
            self._part._steps.edit("Show")
            o.Visibility = True

    @property
    def Color(self):
        o = self._host()
        return int(host.kept(o, "NXColor", 0)) or 87 if o is not None else 87

    @Color.setter
    def Color(self, index):
        o = self._host()
        rgb = color_of(int(index))
        if o is None:
            return
        self._part._steps.edit("Color")
        host.keep(o, "NXColor", int(index), "App::PropertyInteger")
        view = getattr(o, "ViewObject", None)
        if view is not None and hasattr(view, "ShapeColor"):
            view.ShapeColor = rgb

    def RedisplayObject(self):
        pass

    def Highlight(self):
        gui_selection(self, True)

    def Unhighlight(self):
        gui_selection(self, False)


def color_of(index):
    """(r, g, b) of NX's default color table: 216 colors in six steps of each primary, white first."""
    if not 1 <= index <= 216:
        raise NXException(f"Invalid color: {index} (NX has colors 1 to 216)")
    i = 215 - (index - 1)
    return ((i // 36) / 5.0, (i // 6 % 6) / 5.0, (i % 6) / 5.0)


def gui_selection(obj, on):
    if not App.GuiUp:
        return
    import FreeCADGui as Gui
    o = obj._host()
    if o is not None:
        (Gui.Selection.addSelection if on else Gui.Selection.removeSelection)(o)


# ---------------------------------------------------------------------------- smart objects
class SmartObject(DisplayableObject):
    class UpdateOption(NXEnum):
        DontUpdate = 0
        WithinModeling = 1
        AfterModeling = 2
        AfterParentBody = 3
        Mixed = 4

    class VisibilityOption(NXEnum):
        Invisible = 0
        Visible = 1
        VisibleIfParentInvisible = 2

    def SetVisibility(self, option):
        (self.Unblank if int(option) == 1 else self.Blank)()

    def RemoveParameters(self):
        """Freeze: keep the value, forget what it was made from."""

    def ProtectFromDelete(self):
        pass

    def ReleaseDeleteProtection(self):
        pass

    def Evaluate(self):
        pass


class Scalar(SmartObject):
    class DimensionalityType(NXEnum):
        NotSet = 0
        Length = 1
        Area = 2
        Volume = 3
        Angle = 4

    def __init__(self, part, value):
        self._part, self._get = part, value if callable(value) else (lambda: float(value))

    @property
    def Value(self):
        return self._get()


class Point(SmartObject):
    """A smart point: coordinates, or a function that finds them (a point on an edge follows the edge)."""

    def __init__(self, part, where):
        self._part = part
        self._where = where if callable(where) else (lambda p=V(where): V(p))

    @property
    def _v(self):
        return self._where()

    @property
    def Coordinates(self):
        return point(self._v)

    @Coordinates.setter
    def Coordinates(self, p):
        self.SetCoordinates(p)

    def SetCoordinates(self, p):
        v = vec(p)
        self._where = lambda: V(v)

    def RemoveParameters(self):
        self.SetCoordinates(self.Coordinates)


class Direction(SmartObject):
    def __init__(self, part, get):
        """get() gives (origin, unit vector)."""
        self._part, self._get, self._sense = part, get, 1

    @property
    def Origin(self):
        return point(self._get()[0])

    @property
    def _v(self):
        return self._get()[1] * self._sense

    @property
    def Vector(self):
        return vector(self._v)

    @property
    def Sense(self):
        return Sense.Forward if self._sense > 0 else Sense.Reverse

    @Sense.setter
    def Sense(self, value):
        self._sense = 1 if int(value) == 0 else -1

    def ReverseDirection(self):
        self._sense = -self._sense


class Axis(SmartObject):
    def __init__(self, part, get_point, get_direction):
        self._part, self._get_point, self._get_direction = part, get_point, get_direction

    @property
    def _frame(self):
        p, d = self._get_point(), self._get_direction()
        if p is None or d is None:
            raise NXException("the axis needs a point and a direction")
        return p, unit(d)

    Origin = property(lambda self: point(self._get_point()), lambda self, p: self.SetOrigin(p))
    DirectionVector = property(lambda self: vector(self._get_direction()),
                               lambda self, v: self.SetDirectionVector(v))

    @property
    def Point(self):
        return self.__dict__.get("_point_object") or Point(self._part, self._get_point)

    @Point.setter
    def Point(self, p):
        self._point_object = p
        self._get_point = (lambda: V()) if p is None else (lambda: p._v)

    @property
    def Direction(self):
        return self.__dict__.get("_direction_object") or Direction(
            self._part, lambda: (self._get_point(), unit(self._get_direction())))

    @Direction.setter
    def Direction(self, d):
        self._direction_object = d
        self._get_direction = lambda: d._v

    def SetOrigin(self, p):
        v = vec(p)
        self._get_point = lambda: V(v)

    def SetDirectionVector(self, d):
        v = vec(d)
        self._get_direction = lambda: V(v)


class PlaneTypes:
    class MethodType(NXEnum):
        Undefined = 0
        Inferred = 1
        Coincident = 2
        CoincidentFaceAxis = 3
        CoincidentPerpLinear = 4
        Parallel = 5
        ParallelPoint = 6
        Perpendicular = 7
        PerpendicularPoint = 8
        PerpendicularLinear = 9
        Center = 10
        Tangent = 11
        TangentFace = 12
        TangentPoint = 13
        TangentLinear = 14
        TangentParPlane = 15
        TangentPerpPlane = 16
        TangentTwoFaces = 17
        TangentAnglePlane = 18
        Distance = 19
        Angle = 20
        Frenet = 21
        PointDir = 22
        Point = 23
        TwoPoints = 24
        ThreePoints = 25
        Line = 26
        TwoLines = 27
        CurvePoint = 28
        FixedX = 29
        FixedY = 30
        FixedZ = 31
        FixedXyCsys = 32
        Coefficients = 33
        Fixed = 38

    class AlternateType(NXEnum):
        One = 0
        Two = 1
        Three = 2
        Four = 3
        Five = 4
        Six = 5


class Plane(SmartObject):
    """Origin and normal; SetMethod and SetGeometry define it from faces, planes, points and lines."""

    def __init__(self, part, origin=None, normal=None):
        self._part = part
        self._fixed = (V(origin or V()), unit(normal if normal is not None else V(0, 0, 1), "normal"))
        self._method = PlaneTypes.MethodType.Fixed
        self._geometry, self._flip, self._reverse, self._offset, self._alternate = [], False, False, None, 0
        self._gone = False

    @property
    def _face(self):
        """The planar face this plane lies in, when it is defined by one alone."""
        if len(self._geometry) == 1 and isinstance(self._geometry[0], Face) and self._distance() == 0 \
                and self._method in (PlaneTypes.MethodType.Coincident, PlaneTypes.MethodType.Inferred,
                                     PlaneTypes.MethodType.Distance, PlaneTypes.MethodType.Undefined):
            return self._geometry[0]
        return None

    def _distance(self):
        if self._offset is None:
            return 0.0
        return self._part.Expressions._evaluate(self._offset)

    def _solve(self):
        m, g, t = self._method, self._geometry, PlaneTypes.MethodType
        if m == t.FixedX:
            return V(), V(1, 0, 0)
        if m == t.FixedY:
            return V(), V(0, 1, 0)
        if m == t.FixedZ:
            return V(), V(0, 0, 1)
        if m in (t.Fixed, t.Undefined) or not g:
            return self._fixed
        points = [x._v for x in g if isinstance(x, Point)]
        if m in (t.Coincident, t.Inferred, t.Distance, t.Parallel) and len(g) == 1 and not points:
            return plane_of(g[0])
        if m == t.ParallelPoint or (m == t.Parallel and len(points) == 1):
            flat = next(x for x in g if not isinstance(x, Point))
            return points[0], plane_of(flat)[1]
        if m in (t.ThreePoints, t.Inferred, t.Coincident) and len(points) == 3:
            return points[0], unit((points[1] - points[0]).cross(points[2] - points[0]), "normal")
        if m == t.PointDir and len(g) == 2:
            line = next(x for x in g if not isinstance(x, Point))
            return points[0], direction_of(line)[1]
        if m == t.Center and len(g) == 2:
            (o1, n1), (o2, n2) = plane_of(g[0]), plane_of(g[1])
            if n1.cross(n2).Length < 1e-9:
                return (o1 + n1 * ((o2 - o1).dot(n1) / 2)), n1
        raise NotSupported(f"Plane method {self._method.name} with this geometry")

    @property
    def _origin_normal(self):
        origin, normal = self._solve()
        normal = normal.negative() if self._reverse else V(normal)
        d = self._distance() * (-1 if self._flip else 1)
        return origin + normal * d, normal

    Origin = property(lambda self: point(self._origin_normal[0]), lambda self, p: self._set_fixed(p, None))
    Normal = property(lambda self: vector(self._origin_normal[1]), lambda self, n: self._set_fixed(None, n))

    def _set_fixed(self, p, n):
        o, z = self._origin_normal
        self._fixed = (vec(p) if p is not None else o, unit(vec(n), "normal") if n is not None else z)
        self._method, self._offset, self._reverse, self._flip = PlaneTypes.MethodType.Fixed, None, False, False

    @property
    def Matrix(self):
        o, n = self._origin_normal
        return host.matrix_of(host.frame(o, host.any_normal_to(n), n))

    @property
    def Method(self):
        return self._method

    @property
    def Expression(self):
        if self.__dict__.get("_expression") is None:
            self._expression = self._part.Expressions._loose("0", "Length")
            self._offset = self._expression
        return self._expression

    def SetMethod(self, method):
        self._method = method

    def SetGeometry(self, objects):
        self._geometry = [o for o in objects if o is not None]

    def GetGeometry(self):
        return list(self._geometry)

    def SetFlip(self, flip):
        self._flip = bool(flip)

    def SetReverseSide(self, reverse):
        self._reverse = bool(reverse)

    def GetReverseSide(self):
        return self._reverse

    def SetExpression(self, text):
        self._offset = None if text in (None, "") else self._part.Expressions._loose(str(text), "Length")
        self._expression = self._offset

    SetOffsetExpression = SetExpression

    def SetAlternate(self, alternate):
        if int(alternate) != 0:
            notes.add(f"Plane alternate solution {alternate} is not used: the first one is")
        self._alternate = int(alternate)

    def GetAlternate(self):
        return PlaneTypes.AlternateType.ValueOf(self._alternate)

    def SetPercent(self, percent):
        if percent:
            raise NotSupported("Plane.SetPercent(True)")

    def SetUpdateOption(self, option):
        pass

    def Evaluate(self):
        self._solve()

    def SynchronizeToPlane(self, other):
        for name in ("_fixed", "_method", "_geometry", "_flip", "_reverse", "_offset", "_alternate"):
            setattr(self, name, getattr(other, name))

    def EditFixedPlane(self, origin, matrix):
        self._set_fixed(origin, Vector3d(*matrix.rows[2]))

    def DestroyPlane(self):
        self._gone = True


class NXMatrix(NXObject):
    def __init__(self, part, get):
        self._part, self._get = part, get

    @property
    def Element(self):
        return self._get()


class Xform(SmartObject):
    """Where a coordinate system sits; ``face`` is the planar face it was placed on, if one was given."""

    def __init__(self, part, get, face=None):
        self._part, self._get, self._face = part, get, face

    @property
    def _placement(self):
        return self._get()

    Origin = property(lambda self: point(self._get().Base))
    Orientation = property(lambda self: NXMatrix(self._part, lambda: host.matrix_of(self._get())))


class CoordinateSystem(SmartObject):
    pass


class CartesianCoordinateSystem(CoordinateSystem):
    def __init__(self, part, get, face=None):
        self._part, self._get, self._face = part, get, face

    @property
    def _placement(self):
        return self._get()

    Origin = property(lambda self: point(self._get().Base))
    Orientation = property(lambda self: NXMatrix(self._part, lambda: host.matrix_of(self._get())))

    def GetDirections(self):
        m = host.matrix_of(self._get())
        return Vector3d(*m.rows[0]), Vector3d(*m.rows[1])


# ---------------------------------------------------------------------------- what others are made of
def plane_of(obj):
    """(origin, normal) of anything flat: a face, a datum plane, a plane, a sketch."""
    if isinstance(obj, (Plane,)):
        return obj._origin_normal
    if isinstance(obj, Face):
        f = obj._shape()
        if not isinstance(f.Surface, OCC.Plane):
            raise NXException("the face is not planar")
        return f.CenterOfMass, f.normalAt(0, 0)
    if hasattr(obj, "_plane"):
        return obj._plane()
    raise NXException(f"a {type(obj).__name__} does not define a plane")


def direction_of(obj):
    """(origin, unit vector) of anything that points: an edge, a curve, a face, a datum, a sketch, a plane."""
    if isinstance(obj, Direction):
        return vec(obj.Origin), obj._v
    if isinstance(obj, Axis):
        return obj._frame
    if hasattr(obj, "_axis"):
        return obj._axis()
    if isinstance(obj, (Edge, Curve)):
        e = obj._edge()
        c = e.Curve
        if isinstance(c, (OCC.Circle, OCC.Ellipse)):
            return c.Center, unit(c.Axis)
        a, b = obj._ends()
        if a.distanceToPoint(b) < 1e-12:
            raise NXException("a closed curve gives no direction")
        return a, unit(b - a)
    if isinstance(obj, Face):
        f = obj._shape()
        s = f.Surface
        if isinstance(s, OCC.Plane):
            return f.CenterOfMass, f.normalAt(0, 0)
        if hasattr(s, "Axis"):
            return getattr(s, "Center", V()), unit(s.Axis)
        raise NXException("the face gives no direction")
    return plane_of(obj)


# ---------------------------------------------------------------------------- curves
class ICurve(TaggedObject):
    """What Section and the rules take as a curve: a Curve or an Edge."""


class IBody(TaggedObject):
    """A Body, to Selection and the rules."""


class Curve(SmartObject, ICurve):
    """A curve of the part (a FreeCAD object of its own), or, once a sketch took it, the sketch's geometry."""

    def __init__(self, part, edge, name=None):
        self._part, self._raw, self._name_ = part, edge, name
        self._sketch, self._geo, self._flipped = None, None, False

    def _host(self):
        if self._sketch is not None:
            return self._sketch._host()
        o = self._part._doc.getObject(self._name_) if self._name_ else None
        if o is None:
            raise NXException("the curve is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return o

    def _edge(self):
        """The curve as a Part edge in absolute coordinates."""
        if self._sketch is not None:
            return self._sketch._edge(self)
        o = self._host()
        shape = o.Shape
        return shape.Edges[0] if shape.Edges else self._raw

    def _ends(self):
        e = self._edge()
        a, b = e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)
        return (b, a) if self._flipped else (a, b)

    @property
    def IsReference(self):
        return self._sketch is not None and self._sketch._is_reference(self)

    @property
    def JournalIdentifier(self):
        return self.Name or f"{type(self).__name__} {self._geo or self._name_}"

    def _change(self, edge):
        if self._sketch is not None:
            raise NotSupported(f"{type(self).__name__} edits inside a sketch", "drive the sketch by its dimensions")
        o = self._host()
        self._part._steps.edit("Edit Curve")
        self._raw = edge
        o.Shape = edge

    def GetLength(self):
        return float(self._edge().Length)


class Line(Curve):
    StartPoint = property(lambda self: point(self._ends()[0]), lambda self, p: self.SetStartPoint(p))
    EndPoint = property(lambda self: point(self._ends()[1]), lambda self, p: self.SetEndPoint(p))

    def SetStartPoint(self, p):
        self.SetEndpoints(p, self.EndPoint)

    def SetEndPoint(self, p):
        self.SetEndpoints(self.StartPoint, p)

    def SetEndpoints(self, a, b):
        self._change(line_edge(vec(a), vec(b)))


class Conic(Curve):
    CenterPoint = property(lambda self: point(self._edge().Curve.Center))

    @property
    def Matrix(self):
        return NXMatrix(self._part, lambda: host.matrix_of(conic_frame(self._edge().Curve)))


def conic_frame(c):
    return host.frame(c.Center, c.XAxis, c.Axis)


class Arc(Conic):
    @property
    def Radius(self):
        return float(self._edge().Curve.Radius)

    @property
    def StartAngle(self):
        return float(self._edge().FirstParameter)

    @property
    def EndAngle(self):
        return float(self._edge().LastParameter)

    def SetRadius(self, radius):
        e = self._edge()
        c = OCC.Circle(e.Curve)
        c.Radius = real(radius, "radius")
        self._change(c.toShape(e.FirstParameter, e.LastParameter))

    def SetParameters(self, radius, center, start, end):
        c = OCC.Circle(self._edge().Curve)
        c.Radius, c.Center = real(radius, "radius"), vec(center)
        self._change(c.toShape(start, end))


class Ellipse(Conic):
    MajorRadius = property(lambda self: float(self._edge().Curve.MajorRadius))
    MinorRadius = property(lambda self: float(self._edge().Curve.MinorRadius))
    StartAngle = property(lambda self: float(self._edge().FirstParameter))
    EndAngle = property(lambda self: float(self._edge().LastParameter))


class Spline(Curve):
    Order = property(lambda self: int(self._edge().Curve.Degree) + 1)
    PoleCount = property(lambda self: int(self._edge().Curve.NbPoles))
    Periodic = property(lambda self: bool(self._edge().Curve.isPeriodic()))
    Rational = property(lambda self: bool(self._edge().Curve.isRational()))

    def Get3DPoles(self):
        return [point(p) for p in self._edge().Curve.getPoles()]

    def GetKnots(self):
        c = self._edge().Curve
        return [float(k) for k, m in zip(c.getKnots(), c.getMultiplicities()) for _ in range(m)]


def curve_class(edge):
    c = edge.Curve
    return Line if isinstance(c, (OCC.Line, OCC.LineSegment)) else Arc if isinstance(c, OCC.Circle) \
        else Ellipse if isinstance(c, OCC.Ellipse) else Spline


def line_edge(a, b):
    if a.distanceToPoint(b) < 1e-9:
        raise NXException("the line has no length")
    return OCC.LineSegment(a, b).toShape()


# ---------------------------------------------------------------------------- bodies, faces, edges
class Body(DisplayableObject, IBody):
    """One solid. A FreeCAD body with several separate solids gives one Body for each, as NX has it."""

    def __init__(self, part, name, index=0):
        self._part, self._name_, self._index = part, name, index

    def _host(self):
        o = self._part._doc.getObject(self._name_)
        if o is None or self._part._is_consumed(o):
            raise NXException("the body is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return o

    def _shape(self):
        shape = self._part._topology(self._host().Name).shape()
        solids = shape.Solids
        if self._index < len(solids):
            return solids[self._index]
        if not solids and shape.Shells:
            return shape.Shells[self._index]
        raise NXException("the body is no longer alive", ERR_OBJECT_NOT_ALIVE)

    def _whole(self):
        """The FreeCAD body, when this is all of it."""
        o = self._host()
        if len(host.solids_of(o)) > 1:
            raise NotSupported("a Boolean on one of the separate solids of a single feature",
                               "make them with separate features")
        return o

    def _elements(self, kind):
        topo = self._part._topology(self._host().Name)
        everything = topo.faces() if kind == "Face" else topo.edges()
        shape = topo.shape()
        if len(shape.Solids) <= 1:
            return everything
        mine = {}
        for e in getattr(self._shape(), kind + "s"):
            mine.setdefault(e.hashCode(), []).append(e)
        return [w for w in everything if any(e.isSame(w._shape()) for e in mine.get(w._shape().hashCode(), ()))]

    def GetFaces(self):
        return self._elements("Face")

    def GetEdges(self):
        return self._elements("Edge")

    def GetFeatures(self):
        return [f for f in self._part.Features if self._host() in f._bodies_of()]

    @property
    def IsSolidBody(self):
        return bool(self._part._topology(self._name_).shape().Solids)

    @property
    def IsSheetBody(self):
        return not self.IsSolidBody

    @property
    def JournalIdentifier(self):
        first = self.GetFeatures()
        name = first[0].JournalIdentifier if first else self._name_
        return name if self._index == 0 else f"{name}{self._index + 1}"

    @property
    def Density(self):
        """kg/mm3, from the material; NX's default is that of steel."""
        value = host.kept(self._host(), "NXDensity", 0.0)
        return float(value) or material_density(self._host()) or DEFAULT_DENSITY

    @Density.setter
    def Density(self, value):
        self._part._steps.edit("Density")
        host.keep(self._host(), "NXDensity", real(value, "Density"), "App::PropertyFloat")

    def FindObject(self, identifier):
        return self._part._find_topology(identifier, [self])


DEFAULT_DENSITY = 7.830640e-6           # kg/mm3: what NX gives a body without a material (0.2829 lb/in3)


def material_density(obj):
    material = getattr(obj, "ShapeMaterial", None)
    if material is None or not material.hasPhysicalProperty("Density") or material.Name in ("", "Default"):
        return None
    try:
        return App.Units.Quantity(material.PhysicalProperties["Density"]).getValueAs("kg/mm^3").Value
    except (KeyError, ValueError):
        return None


class _Element(DisplayableObject):
    _kind = ""

    def __init__(self, topology):
        self._topo, self._part = topology, topology.part
        self._index = -1

    def _host(self):
        return self._topo.obj()

    def _shape(self):
        shape = self._topo.shape()
        if self._index < 0:
            raise NXException(f"the {self._kind.lower()} is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return getattr(shape, self._kind + "s")[self._index]

    def _alive(self):
        try:
            self._shape()
            return True
        except NXException:
            return False

    def _sub(self):
        """'Face3': its name in FreeCAD."""
        self._shape()
        return f"{self._kind}{self._index + 1}"

    def GetBody(self):
        mine = self._shape()
        bodies = [b for b in self._part.Bodies if b._name_ == self._topo.name]
        if len(bodies) == 1:
            return bodies[0]
        return next(b for b in bodies if any(e.isSame(mine) for e in getattr(b._shape(), self._kind + "s")))

    def _made_by(self):
        """The identifier of the feature this face or edge came from."""
        body = self._part._doc.getObject(self._topo.name)
        key = self._key
        for f in self._part.Features:
            if body in f._bodies_of():
                shape = f._result_shape()
                if shape is not None and any((host.surface_key if self._kind == "Face" else host.curve_key)(e) == key
                                             for e in getattr(shape, self._kind + "s")):
                    return f.JournalIdentifier
        return self._topo.name

    @property
    def Name(self):
        return self.__dict__.get("_name", "")

    def SetName(self, text):
        self._name = str(text)

    # a color, a layer or a name of one face has no place in a FreeCAD body
    Layer = property(lambda self: self.GetBody().Layer)

    @property
    def Color(self):
        return self.GetBody().Color


class Face(_Element):
    _kind = "Face"

    class FaceType(NXEnum):
        Rubber = 0
        Planar = 1
        Cylindrical = 2
        Conical = 3
        Spherical = 4
        SurfaceOfRevolution = 5
        Parametric = 6
        Blending = 7
        Offset = 8
        Swept = 9
        Convergent = 10
        Undefined = 11

    @property
    def SolidFaceType(self):
        s, t = self._shape().Surface, self.FaceType
        for kind, value in ((OCC.Plane, t.Planar), (OCC.Cylinder, t.Cylindrical), (OCC.Cone, t.Conical),
                            (OCC.Sphere, t.Spherical), (OCC.Toroid, t.SurfaceOfRevolution),
                            (OCC.SurfaceOfRevolution, t.SurfaceOfRevolution), (OCC.OffsetSurface, t.Offset),
                            (OCC.SurfaceOfExtrusion, t.Swept)):
            if isinstance(s, kind):
                return value
        return t.Parametric

    def GetEdges(self):
        self._shape()
        out = []
        for e in self._shape().Edges:
            w = self._topo.wrap("Edge", e)
            if w is not None and not self._topo.is_seam_index(w._index) and w not in out:
                out.append(w)
        return out

    @property
    def JournalIdentifier(self):
        f = self._shape()
        inside = f.CenterOfMass
        if f.distToShape(OCC.Vertex(inside))[0] > 1e-7:
            u0, u1, v0, v1 = f.ParameterRange
            inside = next((f.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) for a in (.5, .3, .7, .1, .9)
                           for b in (.5, .3, .7, .1, .9) if f.isPartOfDomain(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)),
                          f.Vertexes[0].Point)
        return ident.write("FACE", [inside], self._made_by())


class Edge(_Element, ICurve):
    _kind = "Edge"

    class EdgeType(NXEnum):
        Rubber = 0
        Linear = 1
        Circular = 2
        Elliptical = 3
        Intersection = 4
        Spline = 5
        SpCurve = 6
        Foreign = 7
        ConstantParameter = 8
        TrimmedCurve = 9
        Convergent = 10
        Undefined = 11

    IsReference = property(lambda self: False)

    def _edge(self):
        return self._shape()

    def _ends(self):
        e = self._shape()
        return e.valueAt(e.FirstParameter), e.valueAt(e.LastParameter)

    @property
    def SolidEdgeType(self):
        c, t = self._shape().Curve, self.EdgeType
        for kind, value in (((OCC.Line, OCC.LineSegment), t.Linear), (OCC.Circle, t.Circular),
                            (OCC.Ellipse, t.Elliptical)):
            if isinstance(c, kind):
                return value
        return t.Spline

    def GetFaces(self):
        mine = self._shape()
        code = mine.hashCode()
        return [f for f in self._topo.faces()
                if any(e.hashCode() == code and e.isSame(mine) for e in f._shape().Edges)]

    def GetVertices(self):
        """(start, end). A full circle has no vertices in NX, which gives its center twice."""
        a, b = self._ends()
        e = self._shape()
        if a.distanceToPoint(b) < 1e-9 and isinstance(e.Curve, OCC.Circle):
            a = b = e.Curve.Center
        return point(a), point(b)

    def GetLength(self):
        return float(self._shape().Length)

    @property
    def JournalIdentifier(self):
        e = self._shape()
        n = e.FirstParameter, (e.FirstParameter + e.LastParameter) / 2, e.LastParameter
        return ident.write("EDGE", [e.valueAt(t) for t in n], self._made_by())


# ---------------------------------------------------------------------------- selection intent
class SelectionIntentRule(TaggedObject):
    """What a journal selected. items() finds it anew each time: a rule outlives changes to the model."""

    def __init__(self, items, whole=None):
        self._items, self._whole = items, whole     # whole: the features or bodies a rule takes entirely

    def Dispose(self):
        pass


def _alive_list(objects, kind, what):
    out = [o for o in objects if o is not None]
    if not out:
        raise NXException(f"the rule has no {what}")
    for o in out:
        if not isinstance(o, kind):
            raise TypeError(f"the rule takes {what}, not a {type(o).__name__}")
    return out


def _tangent_faces(seed, stops, angle):
    found, todo = [seed], [seed]
    while todo:
        f = todo.pop()
        for e in f.GetEdges():
            for g in e.GetFaces():
                if g in found or g in stops or g is f:
                    continue
                if _smooth(e, f, g, angle):
                    found.append(g)
                    todo.append(g)
    return found


def _smooth(edge, f, g, angle):
    e = edge._shape()
    p = e.valueAt((e.FirstParameter + e.LastParameter) / 2)
    n = []
    for face in (f._shape(), g._shape()):
        u, v = face.Surface.parameter(p)
        n.append(face.normalAt(u, v))
    return math.degrees(n[0].getAngle(n[1])) <= angle + 1e-6


def _tangent_edges(seed, angle):
    """The edges that continue the seed without a corner."""
    pool = [e for f in seed.GetFaces() for e in f.GetEdges()]
    body = seed.GetBody()
    pool = body.GetEdges() if body is not None else pool
    found, todo = [seed], [seed]

    def ends(edge):
        s = edge._shape()
        a, b = s.FirstParameter, s.LastParameter
        return [(s.valueAt(a), s.tangentAt(a)), (s.valueAt(b), s.tangentAt(b))]
    while todo:
        mine = ends(todo.pop())
        for other in pool:
            if other in found:
                continue
            for p, t in mine:
                for q, s in ends(other):
                    turn = math.degrees(t.getAngle(s))
                    if p.distanceToPoint(q) < 1e-6 and min(turn, 180 - turn) <= angle + 1e-6 and other not in found:
                        found.append(other)
                        todo.append(other)
    return found


def _chain(seed, pool, tolerance):
    found, todo = [seed], [seed]
    while todo:
        ends = todo.pop()._ends()
        for other in pool:
            if other not in found and any(p.distanceToPoint(q) <= tolerance for p in ends for q in other._ends()):
                found.append(other)
                todo.append(other)
    return found


class ScRuleFactory(TaggedObject):
    def __init__(self, part):
        self._part = part

    # -- curves
    def CreateRuleCurveDumb(self, curves):
        curves = _alive_list(curves, (Curve, Edge), "curves")
        return SelectionIntentRule(lambda: curves)

    CreateRuleBaseCurveDumb = CreateRuleCurveDumb

    def CreateRuleCurveDumbFromPoints(self, points):
        points = _alive_list(points, Point, "points")
        return SelectionIntentRule(lambda: points)

    def CreateRuleCurveFeature(self, features, part_occurrence=None):
        features = [f for f in features if f is not None]
        return SelectionIntentRule(lambda: [c for f in features for c in f._section_curves()], features)

    def CreateRuleCurveFeatureChain(self, features, seed, end, from_start, gap):
        return SelectionIntentRule(lambda: _chain(seed, [c for f in features for c in f._section_curves()],
                                                  max(gap, 1e-6)))

    def CreateRuleCurveChain(self, seed, end, from_start, gap):
        def items():
            pool = seed.GetBody().GetEdges() if isinstance(seed, Edge) else \
                seed._sketch.GetAllGeometry() if seed._sketch is not None else self._part.Curves.ToArray()
            return _chain(seed, pool, max(gap, 1e-6))
        return SelectionIntentRule(items)

    # -- edges
    def CreateRuleEdgeDumb(self, edges):
        edges = _alive_list(edges, Edge, "edges")
        return SelectionIntentRule(lambda: edges)

    def CreateRuleEdgeTangent(self, start, end, from_start, angle, same_convexity, *_laminar):
        return SelectionIntentRule(lambda: _tangent_edges(start, angle))

    def CreateRuleEdgeMultipleSeedTangent(self, seeds, angle, same_convexity):
        return SelectionIntentRule(lambda: list(dict.fromkeys(e for s in seeds for e in _tangent_edges(s, angle))))

    def CreateRuleEdgeVertexTangent(self, start, from_start, angle, same_convexity):
        return SelectionIntentRule(lambda: _tangent_edges(start, angle))

    def CreateRuleEdgeFace(self, faces):
        faces = _alive_list(faces, Face, "faces")
        return SelectionIntentRule(lambda: list(dict.fromkeys(e for f in faces for e in f.GetEdges())))

    def CreateRuleEdgeBoundary(self, faces):
        faces = _alive_list(faces, Face, "faces")
        return SelectionIntentRule(lambda: list(dict.fromkeys(
            e for f in faces for e in f.GetEdges() if sum(g in faces for g in e.GetFaces()) == 1)))

    CreateRuleOuterEdgesOfFaces = CreateRuleEdgeBoundary

    def CreateRuleEdgeBody(self, body):
        return SelectionIntentRule(body.GetEdges)

    def CreateRuleEdgeFeature(self, features, part_occurrence=None):
        return SelectionIntentRule(lambda: [e for f in features for e in f.GetEdges()], features)

    # -- faces
    def CreateRuleFaceDumb(self, faces):
        faces = _alive_list(faces, Face, "faces")
        return SelectionIntentRule(lambda: faces)

    def CreateRuleFaceTangent(self, seed, boundary, angle=0.5):
        return SelectionIntentRule(lambda: _tangent_faces(seed, list(boundary or ()), angle))

    def CreateRuleFaceBody(self, body):
        return SelectionIntentRule(body.GetFaces, [body])

    def CreateRuleFaceFeature(self, features, part_occurrence=None):
        return SelectionIntentRule(lambda: [x for f in features for x in f.GetFaces()], features)

    def CreateRuleFaceAdjacent(self, seed):
        return SelectionIntentRule(lambda: list(dict.fromkeys(
            g for e in seed.GetEdges() for g in e.GetFaces() if g is not seed)))

    def CreateRuleFaceAndAdjacentFaces(self, seed):
        return SelectionIntentRule(lambda: list(dict.fromkeys(
            [seed] + [g for e in seed.GetEdges() for g in e.GetFaces()])))

    # -- bodies
    def CreateRuleBodyDumb(self, bodies, include_sheets=True):
        bodies = _alive_list(bodies, Body, "bodies")
        return SelectionIntentRule(lambda: bodies, bodies)

    def CreateRuleBodyFeature(self, features, *_options):
        return SelectionIntentRule(lambda: list(dict.fromkeys(b for f in features for b in f.GetBodies())), features)


class _RuleHolder(DisplayableObject):
    def __init__(self, part):
        self._part, self._rules = part, []

    def _objects(self):
        out = []
        for r in self._rules:
            out.extend(o for o in r._items() if o not in out)
        return out

    def GetRules(self):
        return list(self._rules)

    def RemoveRules(self, rules):
        self._rules = [r for r in self._rules if r not in rules]

    def Destroy(self):
        pass


class ScCollector(_RuleHolder):
    def ReplaceRules(self, rules, *negated_and_update):
        self._rules = [r for r in rules if r is not None]

    def RemoveRule(self, rule):
        self.RemoveRules([rule])

    def GetObjects(self):
        return self._objects()

    def SetInterpart(self, interpart):
        pass

    def SetAllowRefCurves(self, allow):
        pass

    def CopyCollector(self):
        other = ScCollector(self._part)
        other._rules = list(self._rules)
        return other


class ScCollectorCollection(TaggedObjectCollection):
    def CreateCollector(self):
        return ScCollector(self._owner)


class Section(_RuleHolder):
    class Mode(NXEnum):
        Create = 0
        Edit = 1

    class AllowTypes(NXEnum):
        Uninitialized = 0
        OnlyCurves = 1
        OnlyPoints = 2
        CurvesAndPoints = 3

    ChainingTolerance = Prop(0.0095)
    DistanceTolerance = Prop(0.01)
    AngleTolerance = Prop(0.5)

    def AddToSection(self, rules, seed, start_connector, end_connector, help_point, mode, chain_within_feature=False):
        self._rules.extend(r for r in rules if r is not None)

    def AddSmartPoint(self, p, tolerance=0.0):
        self._rules.append(SelectionIntentRule(lambda: [p]))

    def Clear(self):
        self._rules = []

    def AllowSelfIntersection(self, allow):
        pass

    def SetAllowedEntityTypes(self, types):
        pass

    def SetAllowRefCrvs(self, allow):
        pass

    def SetInterpart(self, interpart):
        pass

    def PrepareMappingData(self):
        pass

    def CleanMappingData(self):
        pass

    def SetStartAndDirection(self, *_args):
        pass

    def ReverseDirection(self):
        pass

    def GetOutputCurves(self):
        return [c for c in self._objects() if not isinstance(c, Point)]


class SectionCollection(TaggedObjectCollection):
    def CreateSection(self, *args):
        s = Section(self._owner)
        if len(args) == 3:
            s.ChainingTolerance, s.DistanceTolerance, s.AngleTolerance = args
        elif len(args) == 1:
            curve = args[0]
            s._rules.append(SelectionIntentRule(lambda: [curve]))
        return s


# ---------------------------------------------------------------------------- the collections that make them
def _strip(args):
    """Overloads differ by a trailing UpdateOption that only matters to NX's update order."""
    return [a for a in args if type(a).__name__ != "EnumMember" or a._owner != "UpdateOption"]


def _signature(where, args):
    return NotSupported(f"{where}({', '.join(type(a).__name__ for a in args)})")


class PointCollection(TaggedObjectCollection):
    class AlongCurveOption(NXEnum):
        Distance = 0
        Percent = 1

    class PointOnCurveLocationOption(NXEnum):
        Parameter = 0
        PercentParameter = 1
        ArcLength = 2
        PercentArcLength = 3

    def CreatePoint(self, *args):
        part, a = self._owner, _strip(args)
        if len(a) == 1:
            if isinstance(a[0], Point3d):
                return Point(part, vec(a[0]))
            if isinstance(a[0], (Edge, Curve)):
                return Point(part, lambda: a[0]._edge().Curve.Center)
            if isinstance(a[0], Face):
                return Point(part, lambda: a[0]._shape().Surface.Center)
        if len(a) == 3 and all(isinstance(x, Scalar) for x in a):
            return Point(part, lambda: V(*(x.Value for x in a)))
        if len(a) == 3 and isinstance(a[0], Point) and isinstance(a[1], Point) and isinstance(a[2], Scalar):
            return Point(part, lambda: a[0]._v + (a[1]._v - a[0]._v) * (a[2].Value / 100.0))
        if len(a) == 2 and isinstance(a[0], Point):         # an extracted point; the transform is None in recordings
            if a[1] is None:
                return Point(part, lambda: a[0]._v)
            return Point(part, lambda: a[1]._placement.multVec(a[0]._v))
        if len(a) >= 2 and isinstance(a[0], (Edge, Curve)) and isinstance(a[1], Scalar):
            option = next((x for x in a[2:] if type(x).__name__ == "EnumMember"), 0)
            return Point(part, lambda: _along(a[0], a[1].Value, int(option)))
        raise _signature("Points.CreatePoint", args)

    def DeletePoint(self, p):
        pass


def _along(curve, t, option):
    e = curve._edge()
    if option == 0:                             # NX's parameter of an edge goes from 0 to 1
        f = t
    elif option == 1:
        f = t / 100.0
    else:
        length = t if option == 2 else e.Length * t / 100.0
        return e.valueAt(e.getParameterByLength(min(max(length, 0.0), e.Length)))
    return e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * f)


class ScalarCollection(TaggedObjectCollection):
    def CreateScalar(self, value, *_options):
        return Scalar(self._owner, value)

    def CreateScalarExpression(self, expression, *_options):
        return Scalar(self._owner, lambda: expression.Value)


class DirectionCollection(TaggedObjectCollection):
    def CreateDirection(self, *args):
        part, a = self._owner, _strip(args)
        sense = next((x for x in a if type(x).__name__ == "EnumMember" and x._owner == "Sense"), None)
        a = [x for x in a if x is not sense]
        if len(a) == 2 and isinstance(a[1], Vector3d):
            o, d = a[0], unit(vec(a[1]))
            if isinstance(o, Point3d):
                o = vec(o)
                made = Direction(part, lambda: (o, V(d)))
            else:
                made = Direction(part, lambda: (o._v, V(d)))
        elif len(a) == 2 and all(isinstance(x, Point) for x in a):
            made = Direction(part, lambda: (a[0]._v, unit(a[1]._v - a[0]._v)))
        elif len(a) == 2 and all(isinstance(x, Direction) for x in a):
            made = Direction(part, lambda: (vec(a[0].Origin), unit(a[0]._v.cross(a[1]._v))))
        elif len(a) == 2 and isinstance(a[0], Direction):
            made = Direction(part, lambda: (vec(a[0].Origin), a[0]._v if a[1] is None
                                            else a[1]._placement.Rotation.multVec(a[0]._v)))
        elif len(a) == 2 and isinstance(a[0], Face) and isinstance(a[1], Point):
            made = Direction(part, lambda: _normal_at(a[0], a[1]._v))
        elif len(a) == 1 and a[0] is not None:
            made = Direction(part, lambda: direction_of(a[0]))
        else:
            raise _signature("Directions.CreateDirection", args)
        if sense is not None:
            made.Sense = sense
        return made


def _normal_at(face, p):
    f = face._shape()
    return p, f.normalAt(*f.Surface.parameter(p))


class AxisCollection(TaggedObjectCollection):
    def CreateAxis(self, *args):
        a = _strip(args)
        if len(a) == 2 and isinstance(a[0], Point3d) and isinstance(a[1], Vector3d):
            p, d = vec(a[0]), vec(a[1])
            return Axis(self._owner, lambda: V(p), lambda: V(d))
        if len(a) == 2 and isinstance(a[1], Direction):
            axis = Axis(self._owner, None, None)
            if a[0] is None:
                axis._get_point = lambda: vec(a[1].Origin)
            else:
                axis.Point = a[0]
            axis.Direction = a[1]
            return axis
        raise _signature("Axes.CreateAxis", args)


class PlaneCollection(TaggedObjectCollection):
    def CreatePlane(self, *args):
        a = _strip(args)
        if len(a) == 2 and isinstance(a[0], Point3d):
            return Plane(self._owner, vec(a[0]), vec(a[1]))
        if len(a) == 1 and hasattr(a[0], "_plane"):
            return Plane(self._owner, *a[0]._plane())
        if len(args) == 8:
            method, alternate, origin, normal, expression, flip, percent, geometry = args
            p = Plane(self._owner, vec(origin), vec(normal))
            p.SetMethod(method)
            p.SetGeometry(geometry)
            p.SetFlip(flip)
            p.SetPercent(percent)
            p.SetExpression(expression)
            p.SetAlternate(alternate)
            return p
        raise _signature("Planes.CreatePlane", args)

    def CreateFixedTypePlane(self, origin, matrix, *_options):
        return Plane(self._owner, vec(origin), V(*(matrix.Element if isinstance(matrix, NXMatrix) else matrix).rows[2]))


class XformCollection(TaggedObjectCollection):
    def CreateXform(self, *args):
        part, a = self._owner, [x for x in _strip(args) if not isinstance(x, float)]
        if len(a) == 3 and isinstance(a[0], Point3d):
            o, x, y = (vec(p) for p in a)
            return Xform(part, lambda: host.frame(o, x, x.cross(y)))
        if len(a) == 2 and isinstance(a[0], Point3d) and isinstance(a[1], Matrix3x3):
            return Xform(part, lambda p=host.placement_of(*a): p)
        if len(a) == 3 and all(isinstance(x, Point) for x in a):
            return Xform(part, lambda: host.frame(a[0]._v, a[1]._v - a[0]._v,
                                                  (a[1]._v - a[0]._v).cross(a[2]._v - a[0]._v)))
        if len(a) == 3 and isinstance(a[0], Point) and isinstance(a[1], Direction):
            return Xform(part, lambda: host.frame(a[0]._v, a[1]._v, a[1]._v.cross(a[2]._v)))
        if not a:
            return Xform(part, App.Placement)
        raise _signature("Xforms.CreateXform", args)

    def _on_plane(self, plane, direction, p, flip_x, flip_z, along):
        def get():
            n = plane_of(plane)[1] * (-1 if flip_z else 1)
            d = direction._v * (-1 if flip_x else 1)
            return host.frame(p._v, d if along == "x" else d.cross(n), n)
        return Xform(self._owner, get, plane if isinstance(plane, Face) and not flip_z else None)

    def CreateXformByPlaneXDirPoint(self, plane, x, p, option, scale, flip_x, flip_z):
        return self._on_plane(plane, x, p, flip_x, flip_z, "x")

    def CreateXformByPlaneYDirPoint(self, plane, y, p, option, scale, flip_y, flip_z):
        return self._on_plane(plane, y, p, flip_y, flip_z, "y")

    def CreateXformByPointXDirZDir(self, p, x, z, option, scale):
        return Xform(self._owner, lambda: host.frame(p._v, x._v, z._v))


class CoordinateSystemCollection(TaggedObjectCollection):
    def CreateCoordinateSystem(self, *args):
        part, a = self._owner, _strip(args)
        if len(a) == 1 and isinstance(a[0], Xform):
            return CartesianCoordinateSystem(part, a[0]._get, a[0]._face)
        if isinstance(a[0], Point3d) and isinstance(a[1], (Matrix3x3, NXMatrix)):
            m = a[1].Element if isinstance(a[1], NXMatrix) else a[1]
            return CartesianCoordinateSystem(part, lambda p=host.placement_of(a[0], m): p)
        if len(a) == 3 and isinstance(a[0], Point3d) and isinstance(a[1], Vector3d):
            o, x, y = (vec(p) for p in a)
            return CartesianCoordinateSystem(part, lambda: host.frame(o, x, x.cross(y)))
        raise _signature("CoordinateSystems.CreateCoordinateSystem", args)


class NXMatrixCollection(TaggedObjectCollection):
    def Create(self, element):
        return NXMatrix(self._owner, lambda: element)


class CurveCollection(TaggedObjectCollection):
    """The curves that stand on their own (a sketch's curves belong to the sketch)."""

    def _items(self):
        return self._owner._loose_curves()

    def _add(self, edge, label):
        part = self._owner
        part._steps.edit("Curve")
        o = part._doc.addObject("Part::Feature", "Curve")
        o.Label = label
        o.Shape = edge
        host.keep(o, "NXCurve", label)
        part.Layers._stamp(o)
        return part._curve(o, edge)

    def CreateLine(self, a, b):
        if isinstance(a, Point):
            a, b = a.Coordinates, b.Coordinates
        return self._add(line_edge(vec(a), vec(b)), "Line")

    def CreateArc(self, *args):
        if len(args) == 4:                                  # (start, point on it, end, alternate solution)
            start, on, end = (vec(p) for p in args[:3])
            if args[3]:
                raise NotSupported("Curves.CreateArc with the alternate solution")
            return self._add(host.circle_through(start, on, end).toShape(), "Arc"), False
        if len(args) == 5:
            center, m, radius, start, end = args
            m = m.Element if isinstance(m, NXMatrix) else m
            x, y = V(*m.rows[0]), V(*m.rows[1])
        elif len(args) == 6:
            center, x, y, radius, start, end = args
            x, y = vec(x), vec(y)
        else:
            raise _signature("Curves.CreateArc", args)
        return self._add(self._conic(OCC.Circle(V(), V(0, 0, 1), real(radius, "radius")), center, x, y, start, end),
                         "Arc")

    def CreateEllipse(self, *args):
        if len(args) != 7:
            raise _signature("Curves.CreateEllipse", args)
        if isinstance(args[1], Vector3d):
            center, x, y, major, minor, start, end = args
            x, y = vec(x), vec(y)
        else:
            center, major, minor, start, end, turn, m = args
            m = m.Element if isinstance(m, NXMatrix) else m
            x, y = V(*m.rows[0]), V(*m.rows[1])
            r = App.Rotation(x.cross(y), math.degrees(turn))
            x, y = r.multVec(x), r.multVec(y)
        if major < minor:
            raise NXException("the major radius of the ellipse is smaller than the minor one")
        return self._add(self._conic(OCC.Ellipse(V(), major, minor), center, x, y, start, end), "Ellipse")

    @staticmethod
    def _conic(curve, center, x, y, start, end):
        edge = curve.toShape() if host.full_turn(start, end) else curve.toShape(start, end)
        edge.Placement = host.frame(vec(center), x, x.cross(y))
        return edge


class DatumPlane(DisplayableObject):
    """A datum plane, or a plane of a datum coordinate system."""

    def __init__(self, part, feature, get, name):
        self._part, self._feature, self._get, self._label = part, feature, get, name

    def _host(self):
        return self._feature._host()

    def _plane(self):
        return self._get()

    Origin = property(lambda self: point(self._get()[0]))
    Normal = property(lambda self: vector(self._get()[1]))
    Feature = property(lambda self: self._feature)
    JournalIdentifier = property(lambda self: self._label)

    def SetReverseSection(self, reverse):
        pass

    def SetCornerPoints(self, *corners):
        pass


class DatumAxis(DisplayableObject):
    def __init__(self, part, feature, get, name):
        self._part, self._feature, self._get, self._label = part, feature, get, name

    def _host(self):
        return self._feature._host()

    def _axis(self):
        return self._get()

    Origin = property(lambda self: point(self._get()[0]))
    Direction = property(lambda self: vector(self._get()[1]))
    Feature = property(lambda self: self._feature)
    JournalIdentifier = property(lambda self: self._label)
