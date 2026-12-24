# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.UF: the part of the older function library that Python journals use, on the same objects.

The functions take tags (the objects themselves are accepted too) and return their output arguments as a tuple, as
NX's Python binding does. A function that is not here raises NotSupported with its name.
"""

import math

import FreeCAD as App
import Part as OCC

from . import host
from .core import NXEnum, NXException, NotSupported, Point3d, TaggedObject, Vector3d, object_of
from .measure import MassProperties, as_vector, closest, face_data, shape_of, solid_list
from .objects import (Arc, Body, Conic, CoordinateSystem, DatumAxis, DatumPlane, Edge, Face, Line, NXMatrix, Point,
                      Section, SmartObject, Spline, Xform)
from .features import Feature

NULL_TAG = 0


def _tags(objects):
    return [o.Tag for o in objects]


def _list(what):
    return [object_of(t) for t in what]


class _Group:
    """A module of the UF library."""

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        raise NotSupported(f"UF.{type(self).__name__}.{name}")

    @property
    def _part(self):
        part = self._session.Parts.Work
        if part is None:
            raise NXException("there is no work part")
        return part


class UFConstants:
    UF_point_type = 2
    UF_line_type = 3
    UF_circle_type = 5
    UF_conic_type = 6
    UF_spline_type = 9
    UF_layer_category_type = 12
    UF_drafting_entity_type = 25
    UF_dimension_type = 26
    UF_coordinate_system_type = 45
    UF_plane_type = 46
    UF_view_type = 60
    UF_drawing_type = 62
    UF_component_type = 63
    UF_solid_type = 70
    UF_solid_body_subtype = 0
    UF_solid_swept_body_subtype = 1
    UF_solid_face_subtype = 2
    UF_solid_edge_subtype = 3
    UF_sketch_type = 134
    UF_faceted_model_type = 139
    UF_datum_axis_type = 196
    UF_datum_plane_type = 197
    UF_feature_type = 205
    UF_scalar_type = 215
    UF_direction_type = 217
    UF_xform_type = 219
    UF_OBJ_NOT_BLANKED = 0
    UF_OBJ_BLANKED = 1
    UF_OBJ_DELETED = 0
    UF_OBJ_ALIVE = 3
    UF_PART_METRIC = 1
    UF_PART_ENGLISH = 2
    UF_MODL_CYLINDRICAL_FACE = 16
    UF_MODL_CONICAL_FACE = 17
    UF_MODL_SPHERICAL_FACE = 18
    UF_MODL_TOROIDAL_FACE = 19
    UF_MODL_SWEPT_FACE = 20
    UF_MODL_PLANAR_FACE = 22
    UF_MODL_BLENDING_FACE = 23
    UF_MODL_PARAMETRIC_FACE = 43
    UF_MODL_OFFSET_FACE = 65
    UF_MODL_LINEAR_EDGE = 3001
    UF_MODL_CIRCULAR_EDGE = 3002
    UF_MODL_ELLIPTICAL_EDGE = 3003
    UF_MODL_INTERSECTION_EDGE = 3004
    UF_MODL_SPLINE_EDGE = 3005
    UF_MODL_SOLID_BODY = 5601
    UF_MODL_SHEET_BODY = 5602
    UF_LAYER_WORK_LAYER = 1
    UF_LAYER_ACTIVE_LAYER = 2
    UF_LAYER_REFERENCE_LAYER = 3
    UF_LAYER_INACTIVE_LAYER = 4
    UF_CSYS_ROOT_COORDS = 1
    UF_CSYS_WORK_COORDS = 2


class ModlFeatureSigns(NXEnum):
    NULLSIGN = 0
    POSITIVE = 1
    NEGATIVE = 2
    UNSIGNED = 3
    NO_BOOLEAN = 4
    TOP_TARGET = 5
    UNITE = 6
    SUBTRACT = 7
    INTERSECT = 8
    DEFORM_POSITIVE = 9
    DEFORM_NEGATIVE = 10


class ModlDensityUnits(NXEnum):
    POUNDS_INCHES = 1
    POUNDS_FEET = 2
    GRAMS_CENTIMETERS = 3
    KILOGRAMS_METERS = 4


class WeightUnitsType(NXEnum):
    UNITS_KM = 0
    UNITS_LI = 1
    UNITS_LF = 2
    UNITS_GM = 3
    UNITS_GC = 4
    UNITS_CUSTOM = 5
    UNITS_KMM = 6


class Ui(_Group):
    def DisplayMessage(self, message, option):
        """A message box; 0 also writes to the log, 1 shows the box."""
        from .session import UI, NXMessageBox
        UI.GetUI().NXMessageBox.Show("Message", NXMessageBox.DialogType.Information, message)

    def OpenListingWindow(self):
        self._session.ListingWindow.Open()

    def WriteListingWindow(self, text):
        self._session.ListingWindow.WriteLine(text.rstrip("\n"))

    def CloseListingWindow(self):
        self._session.ListingWindow.Close()

    ExitListingWindow = CloseListingWindow

    def SetStatus(self, text):
        if App.GuiUp:
            import FreeCADGui as Gui
            Gui.getMainWindow().statusBar().showMessage(str(text))

    SetPrompt = SetStatus


class Modeling(_Group):
    FeatureSigns = ModlFeatureSigns

    # -- faces
    def AskFaceData(self, face):
        """(type, point, direction, box, radius, radius data, sense of the normal)."""
        return face_data(object_of(face))

    def AskFaceType(self, face):
        return face_data(object_of(face))[0]

    def AskFaceBody(self, face):
        return object_of(face).GetBody().Tag

    def AskFaceEdges(self, face):
        return _tags(object_of(face).GetEdges())

    def AskFaceUvMinmax(self, face):
        return [float(v) for v in object_of(face)._shape().ParameterRange]

    def AskFaceParm(self, face, p):
        """((u, v), the point on the face nearest to p)."""
        shape = object_of(face)._shape()
        u, v = shape.Surface.parameter(as_vector(p))
        return [float(u), float(v)], list(shape.valueAt(u, v))

    def AskFaceProps(self, face, uv):
        """(point, du, dv, second du, second dv, unit normal, the two radii of curvature)."""
        shape = object_of(face)._shape()
        u, v = float(uv[0]), float(uv[1])
        du, dv = shape.derivative1At(u, v)
        duu, dvv = shape.derivative2At(u, v)
        radii = []
        for k in shape.curvatureAt(u, v):
            radii.append(1.0 / k if abs(k) > 1e-12 else 0.0)
        return (list(shape.valueAt(u, v)), list(du), list(dv), list(duu), list(dvv), list(shape.normalAt(u, v)),
                radii)

    # -- edges and bodies
    def AskEdgeType(self, edge):
        c = object_of(edge)._shape().Curve
        for kind, code in ((OCC.Line, 3001), (OCC.Circle, 3002), (OCC.Ellipse, 3003)):
            if isinstance(c, kind):
                return code
        return 3005

    def AskEdgeFaces(self, edge):
        return _tags(object_of(edge).GetFaces())

    def AskEdgeBody(self, edge):
        return object_of(edge).GetBody().Tag

    def AskEdgeVerts(self, edge):
        """(first end, second end, how many vertices)."""
        a, b = object_of(edge).GetVertices()
        closed = a == b
        return [a.X, a.Y, a.Z], [b.X, b.Y, b.Z], 1 if closed else 2

    def AskBodyFaces(self, body):
        return _tags(object_of(body).GetFaces())

    def AskBodyEdges(self, body):
        return _tags(object_of(body).GetEdges())

    def AskBodyFeats(self, body):
        return _tags(object_of(body).GetFeatures())

    def AskBodyType(self, body):
        return 5601 if object_of(body).IsSolidBody else 5602

    def AskBodyDensity(self, body, units):
        """Density in the units asked for."""
        kg_mm3 = object_of(body).Density
        return kg_mm3 * {1: 16387.064 / 0.45359237, 2: 304.8 ** 3 / 0.45359237, 3: 1e6, 4: 1e9}[int(units)]

    def AskBodyConsistency(self, body):
        """(number of faults, the faulty objects, their codes)."""
        shape = object_of(body)._shape()
        return (0, [], []) if shape.isValid() else (1, [object_of(body).Tag], [1])

    def AskPointContainment(self, p, body):
        """1 inside, 2 outside, 3 on the boundary."""
        shape, v = object_of(body)._shape(), as_vector(p)
        if shape.distToShape(OCC.Vertex(v))[0] <= 1e-6 and not shape.isInside(v, 1e-7, False):
            return 3
        return 1 if shape.isInside(v, 1e-7, False) else 2

    def AskMinimumDist(self, a, b, *_guesses):
        """(distance, point on the first, point on the second)."""
        d, p, q = closest(object_of(a), object_of(b))
        return d, list(p), list(q)

    def AskMassProps3d(self, objects, count, kind, units, density, accuracy, accuracies):
        """(47 mass properties, 13 estimates of their errors), as UF_MODL_ask_mass_props_3d lays them out."""
        if int(kind) != 1:
            raise NotSupported("AskMassProps3d for thin shells and sheets")
        length, mass = {1: (25.4, 0.45359237), 2: (304.8, 0.45359237), 3: (10.0, 1e-3), 4: (1000.0, 1.0)}[int(units)]
        own = float(density) * mass / length ** 3               # kg/mm3
        solids = [(s, own) for o in _list(objects) for s, _d in solid_list([o])]
        p = MassProperties(solids)
        area, m = length ** 2, mass * length ** 2
        i, c = p.inertia, p.inertia_centroidal
        out = [0.0] * 47
        out[0:4] = [p.area / area, p.volume / length ** 3, p.mass / mass, *[p.centroid.x / length]]
        out[4:6] = [p.centroid.y / length, p.centroid.z / length]
        for k in range(3):
            out[6 + k] = p.mass * p.centroid[k] / (mass * length)
            out[9 + k] = i[k][k] / m
            out[12 + k] = c[k][k] / m
        out[15] = (i[0][0] + i[1][1] + i[2][2]) / 2 / m
        for k, (a, b) in enumerate(((1, 2), (0, 2), (0, 1))):
            out[16 + k] = -i[a][b] / m
            out[19 + k] = -c[a][b] / m
        axes, moments = _principal(c)
        out[22:31] = [x for axis in axes for x in axis]
        out[31:34] = [v / m for v in moments]
        for k in range(3):
            out[34 + k] = math.sqrt(i[k][k] / p.mass) / length
            out[37 + k] = math.sqrt(c[k][k] / p.mass) / length
        out[40] = p.radius_of_gyration / length
        out[46] = float(density)
        return out, [0.0] * 13

    # -- features
    def AskFeatType(self, feature):
        return object_of(feature).FeatureType

    def AskFeatName(self, feature):
        return object_of(feature).GetFeatureName()

    def AskFeatBody(self, feature):
        bodies = object_of(feature).GetBodies()
        return bodies[0].Tag if bodies else NULL_TAG

    def AskFeatFaces(self, feature):
        return _tags(object_of(feature).GetFaces())

    def AskFeatEdges(self, feature):
        return _tags(object_of(feature).GetEdges())

    def _combine(self, op, target, tool, keep_target=False, keep_tool=False):
        target = object_of(target)
        f = target.OwningPart.Features._combine(op, target, keep_target, [object_of(tool)], keep_tool)
        return f

    def UniteBodies(self, target, tool):
        self._combine(1, target, tool)

    def UniteBodiesWithRetainedOptions(self, target, tool, keep_target, keep_tool):
        return self._combine(1, target, tool, keep_target, keep_tool).Tag

    def SubtractBodies(self, target, tool):
        f = self._combine(2, target, tool)
        bodies = _tags(f.GetBodies())
        return len(bodies), bodies

    def IntersectBodies(self, target, tool):
        f = self._combine(3, target, tool)
        bodies = _tags(f.GetBodies())
        return len(bodies), bodies

    def CreatePlane(self, origin, normal):
        plane = self._part.Planes.CreatePlane(Point3d(*map(float, origin)), Vector3d(*map(float, normal)),
                                              SmartObject.UpdateOption.WithinModeling)
        return plane.Tag

    def Update(self):
        self._session.UpdateManager.DoUpdate(0)


def _principal(c):
    """(three principal axes, three moments) of a symmetric matrix, by Jacobi rotations."""
    a = [list(r) for r in c]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(60):
        p, q = max(((0, 1), (0, 2), (1, 2)), key=lambda t: abs(a[t[0]][t[1]]))
        if abs(a[p][q]) <= 1e-15 * (abs(a[0][0]) + abs(a[1][1]) + abs(a[2][2])):
            break
        t = 0.5 * math.atan2(2 * a[p][q], a[q][q] - a[p][p])
        cos, sin = math.cos(t), math.sin(t)
        for m in (a, v):
            for r in m:
                r[p], r[q] = cos * r[p] - sin * r[q], sin * r[p] + cos * r[q]
        a[p], a[q] = ([cos * x - sin * y for x, y in zip(a[p], a[q])],
                      [sin * x + cos * y for x, y in zip(a[p], a[q])])
    return [[v[r][k] for r in range(3)] for k in range(3)], [a[k][k] for k in range(3)]


class Modl(_Group):
    FeatureSigns = ModlFeatureSigns
    DensityUnits = ModlDensityUnits

    def _swept(self, builder, curves, limits, p, direction, sign):
        part = self._part
        rule = part.ScRuleFactory.CreateRuleCurveDumb(_list(curves))
        section = part.Sections.CreateSection(0.001, 0.001, 0.5)
        section.AddToSection([rule], None, None, None, Point3d(*map(float, p)), Section.Mode.Create, False)
        builder.Section = section
        for extend, text in ((builder.Limits.StartExtend, limits[0]), (builder.Limits.EndExtend, limits[1])):
            extend.Value.RightHandSide = str(text)
        op = {0: 0, 1: 1, 2: 2, 3: 3, 6: 1, 7: 2, 8: 3}.get(int(sign))
        if op is None:
            raise NotSupported(f"the feature sign {ModlFeatureSigns.ValueOf(sign).name}")
        if op:
            bodies = list(part.Bodies)
            if len(bodies) != 1:
                raise NXException("this Boolean needs one body in the part: use NXOpen.Features to name the target")
            builder.BooleanOperation.SetBooleanOperationAndBody(op, bodies[0])
        return [builder.CommitFeature().Tag]

    def CreateExtruded(self, curves, taper, limits, p, direction, sign):
        b = self._part.Features.CreateExtrudeBuilder(None)
        b.Direction = self._part.Directions.CreateDirection(
            Point3d(0.0, 0.0, 0.0), Vector3d(*map(float, direction)), SmartObject.UpdateOption.WithinModeling)
        if float(self._part.Expressions._evaluate(self._part.Expressions._loose(str(taper), "Angle"))) != 0.0:
            raise NotSupported("UF.Modl.CreateExtruded with a taper", "use the Draft of an ExtrudeBuilder")
        return self._swept(b, curves, limits, p, direction, sign)

    def CreateRevolved(self, curves, limits, p, direction, sign):
        part = self._part
        b = part.Features.CreateRevolveBuilder(None)
        way = part.Directions.CreateDirection(Point3d(*map(float, p)), Vector3d(*map(float, direction)),
                                              SmartObject.UpdateOption.WithinModeling)
        b.Axis = part.Axes.CreateAxis(part.Points.CreatePoint(Point3d(*map(float, p))), way,
                                      SmartObject.UpdateOption.WithinModeling)
        return self._swept(b, curves, limits, p, direction, sign)


class ModlGeneral(_Group):
    def AskBoundingBox(self, obj):
        """[xmin, ymin, zmin, xmax, ymax, zmax], exact (NX's own may be a little larger)."""
        return host.exact_box(shape_of(object_of(obj)))

    def AskBoundingBoxExact(self, obj, csys):
        """(least corner, three directions, three lengths) along a coordinate system, or the absolute one."""
        frame = App.Placement() if not csys else object_of(csys)._placement
        shape = shape_of(object_of(obj)).copy()
        shape.transformShape(frame.inverse().Matrix)
        b = host.exact_box(shape)
        corner = frame.multVec(host.V(*b[:3]))
        rows = host.matrix_of(frame).rows
        return list(corner), [list(r) for r in rows], [b[3] - b[0], b[4] - b[1], b[5] - b[2]]

    def AskBoundingBoxAligned(self, obj, csys, expand):
        return self.AskBoundingBoxExact(obj, csys)


class Curve(_Group):
    class Line:
        def __init__(self):
            self.StartPoint, self.EndPoint = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]

    class Arc:
        def __init__(self):
            self.MatrixTag, self.StartAngle, self.EndAngle = NULL_TAG, 0.0, 2 * math.pi
            self.ArcCenter, self.Radius = [0.0, 0.0, 0.0], 1.0

    def CreateLine(self, line):
        return self._part.Curves.CreateLine(Point3d(*map(float, line.StartPoint)),
                                            Point3d(*map(float, line.EndPoint))).Tag

    def CreateArc(self, arc):
        """The center is in the coordinates of the arc's matrix, as in NX."""
        matrix = object_of(arc.MatrixTag).Element if arc.MatrixTag else host.matrix_of(App.Placement())
        x, y, z = (host.V(*r) for r in matrix.rows)
        c = arc.ArcCenter
        center = x * float(c[0]) + y * float(c[1]) + z * float(c[2])
        return self._part.Curves.CreateArc(host.point(center), matrix, float(arc.Radius), float(arc.StartAngle),
                                           float(arc.EndAngle)).Tag

    def CreateArcThru3pts(self, create, a, b, c):
        a, b, c = (Point3d(*map(float, p)) for p in (a, b, c))
        if int(create) == 2:                                    # a full circle
            circle = host.circle_through(host.vec(a), host.vec(b), host.vec(c)).Circle
            m = host.matrix_of(host.frame(circle.Center, host.any_normal_to(circle.Axis), circle.Axis))
            return self._part.Curves.CreateArc(host.point(circle.Center), m, float(circle.Radius), 0.0,
                                               2 * math.pi).Tag
        return self._part.Curves.CreateArc(a, b, c, False)[0].Tag

    def CreatePoint(self, p):
        return self._part.Points.CreatePoint(Point3d(*map(float, p))).Tag

    def AskLineData(self, line):
        out, line = self.Line(), object_of(line)
        out.StartPoint, out.EndPoint = list(line._ends()[0]), list(line._ends()[1])
        return out

    def AskArcData(self, arc):
        out, arc = self.Arc(), object_of(arc)
        m = arc.Matrix.Element
        c = host.vec(arc.CenterPoint)
        out.ArcCenter = [c.dot(host.V(*r)) for r in m.rows]
        out.MatrixTag, out.Radius = arc.Matrix.Tag, arc.Radius
        out.StartAngle, out.EndAngle = arc.StartAngle, arc.EndAngle
        return out

    def AskPointData(self, p):
        return list(object_of(p)._v)


class Obj(_Group):
    class DispProps:
        def __init__(self):
            self.Layer, self.Color, self.BlankStatus, self.LineWidth = 1, 1, 0, 0
            self.Font, self.HighlightStatus = 0, False

    def AskTypeAndSubtype(self, obj):
        return type_of(object_of(obj))

    def AskStatus(self, obj):
        try:
            return 3 if object_of(obj)._alive() else 0
        except NXException:
            return 0

    def AskName(self, obj):
        return object_of(obj).Name

    def SetName(self, obj, name):
        object_of(obj).SetName(name)

    def DeleteName(self, obj):
        object_of(obj).SetName("")

    def SetColor(self, obj, color):
        object_of(obj).Color = color

    def SetLayer(self, obj, layer):
        object_of(obj).Layer = layer

    def SetBlankStatus(self, obj, status):
        o = object_of(obj)
        o.Blank() if int(status) == 1 else o.Unblank()

    def AskDisplayProperties(self, obj):
        o, out = object_of(obj), self.DispProps()
        out.Layer, out.Color, out.BlankStatus = o.Layer, o.Color, int(o.IsBlanked)
        return out

    def SetTranslucency(self, obj, percent):
        view = getattr(object_of(obj)._host(), "ViewObject", None)
        if view is not None and hasattr(view, "Transparency"):
            view.Transparency = int(percent)

    def DeleteObject(self, obj):
        self._session.UpdateManager.AddToDeleteList(object_of(obj))
        self._session.UpdateManager.DoUpdate(0)

    def CycleObjsInPart(self, part, kind, after):
        """The object of this type that follows ``after``; 0 when there is none left."""
        part, kind = object_of(part), int(kind)
        pool = [o for b in part.Bodies for o in (b, *b.GetFaces(), *b.GetEdges())] if kind == 70 else \
            list(part.Features) if kind == 205 else [*part.Curves, *part.Datums]
        tags = [o.Tag for o in pool if type_of(o)[0] == kind]
        if not after:
            return tags[0] if tags else NULL_TAG
        i = tags.index(int(after)) + 1 if int(after) in tags else len(tags)
        return tags[i] if i < len(tags) else NULL_TAG


def type_of(o):
    """UF's (type, subtype) of an object."""
    from .assemblies import Component
    from .sketch import Sketch
    for cls, answer in ((Body, (70, 0)), (Face, (70, 2)), (Edge, (70, 3)), (Line, (3, 0)), (Arc, (5, 0)),
                        (Conic, (6, 2)), (Spline, (9, 0)), (Point, (2, 0)), (Feature, (205, 0)),
                        (DatumPlane, (197, 0)), (DatumAxis, (196, 0)), (Sketch, (134, 0)), (Component, (63, 1)),
                        (CoordinateSystem, (45, 0)), (Xform, (219, 0))):
        if isinstance(o, cls):
            return answer
    raise NotSupported(f"the UF type of a {type(o).__name__}")


class Part(_Group):
    class LoadStatus:
        Failed, UserAbort, NParts, FileNames, Statuses = False, False, 0, [], []

    def New(self, name, units):
        """1 is metric."""
        return self._session.Parts._new(name, 1 if int(units) == 1 else 0, "").Tag

    def Open(self, name):
        part, _status = self._session.Parts.OpenDisplay(name)
        return part.Tag, self.LoadStatus()

    def OpenQuiet(self, name):
        part, _status = self._session.Parts.Open(name)
        return part.Tag, self.LoadStatus()

    def Save(self):
        self._part.Save()

    def SaveAs(self, name):
        self._part.SaveAs(name)

    def CloseAll(self):
        self._session.Parts.CloseAll()

    def Close(self, part, scope=0, mode=1):
        object_of(part)._close()

    def SetDisplayPart(self, part):
        self._session.Parts.SetDisplay(object_of(part))

    def AskDisplayPart(self):
        part = self._session.Parts.Display
        return part.Tag if part is not None else NULL_TAG

    def AskPartName(self, part):
        return object_of(part).FullPath

    def AskPartTag(self, name):
        try:
            return self._session.Parts.FindObject(name).Tag
        except NXException:
            return NULL_TAG

    def IsLoaded(self, name):
        return 1 if self.AskPartTag(name) else 0

    def AskUnits(self, part):
        return 1

    def AskNumParts(self):
        return len(self._session.Parts._items())

    def AskNthPart(self, i):
        return self._session.Parts._items()[int(i)].Tag


class Assem(_Group):
    def AskWorkPart(self):
        return self._part.Tag

    def SetWorkPart(self, part):
        self._session.Parts.SetWork(object_of(part))

    def SetWorkPartQuietly(self, part):
        was = self._session.Parts.Work
        self.SetWorkPart(part)
        return was.Tag if was is not None else NULL_TAG

    def AskRootPartOcc(self, part):
        root = object_of(part).ComponentAssembly.RootComponent
        return root.Tag if root is not None else NULL_TAG

    def AskPartOccChildren(self, occurrence):
        children = _tags(object_of(occurrence).GetChildren())
        return len(children), children

    def AskPrototypeOfOcc(self, occurrence):
        return object_of(occurrence).Prototype.Tag

    def AskComponentData(self, component):
        """(part name, reference set, instance name, origin, matrix, 4x4 transform)."""
        c = object_of(component)
        p, m = c.GetPosition()
        x, y, z = m.rows
        transform = [[x[0], y[0], z[0], p.X], [x[1], y[1], z[1], p.Y], [x[2], y[2], z[2], p.Z], [0.0, 0.0, 0.0, 1.0]]
        return c.Prototype.FullPath, c.ReferenceSet, c.Name, [p.X, p.Y, p.Z], list(m), transform


class Disp(_Group):
    def Refresh(self):
        if App.GuiUp:
            import FreeCADGui as Gui
            Gui.updateGui()

    RegenerateDisplay = Refresh

    def SetDisplay(self, code):
        pass

    def SetHighlight(self, obj, on):
        o = object_of(obj)
        o.Highlight() if int(on) else o.Unhighlight()


class Csys(_Group):
    def CreateMatrix(self, values):
        from .core import Matrix3x3
        matrix = Matrix3x3(*map(float, values))
        return self._part.NXMatrices.Create(matrix).Tag

    def CreateCsys(self, origin, matrix):
        placement = host.placement_of(Point3d(*map(float, origin)), object_of(matrix).Element)
        from .objects import CartesianCoordinateSystem
        return CartesianCoordinateSystem(self._part, lambda: placement).Tag

    CreateTempCsys = CreateCsys

    def AskWcs(self):
        return self._part.WCS.CoordinateSystem.Tag

    def SetWcs(self, csys):
        self._part.WCS.SetCoordinateSystem(object_of(csys))

    def AskMatrixValues(self, matrix):
        return list(object_of(matrix).Element)

    def AskCsysInfo(self, csys):
        """(matrix tag, origin)."""
        placement = object_of(csys)._placement
        return NXMatrix(self._part, lambda: host.matrix_of(placement)).Tag, list(placement.Base)


class Layer(_Group):
    def AskWorkLayer(self):
        return self._part.Layers.WorkLayer

    def SetStatus(self, layer, status):
        self._part.Layers.SetState(int(layer), int(status) - 1)

    def AskStatus(self, layer):
        return int(self._part.Layers.GetState(int(layer))) + 1


class Undo(_Group):
    class UserVisibility(NXEnum):
        VISIBLE = 0
        INVISIBLE = 1
        ANY_VIS = 2

    def SetMark(self, visibility, name):
        return self._session.SetUndoMark(int(visibility), name)

    def UndoToMark(self, mark, name):
        self._session.UndoToMark(mark, name)

    def DeleteMark(self, mark, name):
        self._session.DeleteUndoMark(mark, name)


class Weight(_Group):
    UnitsType = WeightUnitsType

    class Properties:
        pass

    def AskProps(self, obj, units):
        length, mass = {0: (1000.0, 1.0), 1: (25.4, 0.45359237), 2: (304.8, 0.45359237), 3: (1.0, 1e-3),
                        4: (10.0, 1e-3), 6: (1.0, 1.0)}[int(units)]
        p, out = MassProperties(solid_list([object_of(obj)])), self.Properties()
        out.Units = WeightUnitsType.ValueOf(units)
        out.Volume, out.Area, out.Mass = p.volume / length ** 3, p.area / length ** 2, p.mass / mass
        out.Density = out.Mass / out.Volume
        out.CenterOfMass = [c / length for c in p.centroid]
        i, scale = p.inertia, mass * length ** 2
        out.MomentsOfInertia = [i[k][k] / scale for k in range(3)]
        out.ProductsOfInertia = [-i[1][2] / scale, -i[0][2] / scale, -i[0][1] / scale]
        return out


class View(_Group):
    def FitView(self, view, fraction):
        self._part.ModelingViews.WorkView.Fit()

    def AskWorkView(self):
        return self._part.ModelingViews.WorkView.Tag


class Vec3(_Group):
    def Add(self, a, b):
        return [x + y for x, y in zip(a, b)]

    def Sub(self, a, b):
        return [x - y for x, y in zip(a, b)]

    def Scale(self, k, a):
        return [k * x for x in a]

    def Negate(self, a):
        return [-x for x in a]

    def Dot(self, a, b):
        return float(sum(x * y for x, y in zip(a, b)))

    def Cross(self, a, b):
        return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]

    def Mag(self, a):
        return math.sqrt(self.Dot(a, a))

    def Distance(self, a, b):
        return self.Mag(self.Sub(a, b))

    def Unitize(self, a, tolerance):
        """(length, unit vector); (0, zero vector) when it is shorter than the tolerance."""
        m = self.Mag(a)
        return (m, self.Scale(1.0 / m, a)) if m > float(tolerance) else (0.0, [0.0, 0.0, 0.0])


class Tag(_Group):
    def AskHandleFromTag(self, tag):
        raise NotSupported("handles (UF.Tag)", "they exist only inside an NX file")

    AskTagOfHandle = AskHandleFromTag


class UF(_Group):
    def Initialize(self):
        pass

    Terminate = Initialize

    def IsInitialized(self):
        return True

    def GetFailMessage(self, code):
        return f"NX error {int(code)}"


_GROUPS = {c.__name__: c for c in (Ui, Modeling, Modl, ModlGeneral, Curve, Obj, Part, Assem, Disp, Csys, Layer, Undo,
                                   Weight, View, Vec3, Tag, UF)}


class UFSession(TaggedObject):
    _one = None

    def __init__(self):
        from .session import Session
        self._groups = {n: c(Session.GetSession()) for n, c in _GROUPS.items()}

    @staticmethod
    def GetUFSession():
        if UFSession._one is None:
            UFSession._one = UFSession()
        return UFSession._one

    def __getattr__(self, name):
        groups = self.__dict__.get("_groups", {})
        if name in groups:
            return groups[name]
        return super().__getattr__(name)