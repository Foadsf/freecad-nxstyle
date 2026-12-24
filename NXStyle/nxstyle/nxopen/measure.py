# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen.MeasureManager and the materials: distances, angles, areas, masses, from the exact geometry."""

import math

import FreeCAD as App
import Part as OCC

from . import host
from .core import NXEnum, NXException, NotSupported, TaggedObject, TaggedObjectCollection, notes, xyz
from .objects import (Body, Curve, DatumAxis, DatumPlane, Direction, Edge, Face, NXObject, Plane, Point, ScCollector,
                      Section, direction_of)

GRAVITY = 9.80665


def shape_of(o):
    """The geometry of an NX object as a Part shape."""
    if isinstance(o, (Body, Face, Edge)):
        return o._shape()
    if isinstance(o, Curve):
        return o._edge()
    if isinstance(o, Point):
        return OCC.Vertex(o._v)
    if isinstance(o, (DatumPlane, Plane)):
        origin, normal = o._plane() if isinstance(o, DatumPlane) else o._origin_normal
        return OCC.makePlane(2e5, 2e5, host.frame(origin, host.any_normal_to(normal), normal).multVec(
            host.V(-1e5, -1e5, 0)), normal)
    if isinstance(o, DatumAxis):
        origin, d = o._axis()
        return OCC.makeLine(origin - d * 1e5, origin + d * 1e5)
    component = getattr(o, "_shape", None)
    if callable(component):
        return component()
    raise NotSupported(f"measuring a {type(o).__name__}")


def closest(a, b):
    """(distance, point on a, point on b)."""
    d, pairs, _info = shape_of(a).distToShape(shape_of(b))
    return float(d), pairs[0][0], pairs[0][1]


def solid_list(objects):
    out = []
    for o in objects:
        s = shape_of(o)
        if not s.Solids:
            raise NXException("mass properties need solid bodies")
        out += [(x, o.Density if isinstance(o, Body) else getattr(o, "_density", 0.0)) for x in s.Solids]
    if not out:
        raise NXException("there is no body to measure")
    return out


class MassProperties:
    """Area, volume, mass, centroid and moments of solids, each with its own density (mm, kg)."""

    def __init__(self, solids):
        self.volume = sum(s.Volume for s, _d in solids)
        self.area = sum(s.Area for s, _d in solids)
        self.mass = sum(s.Volume * d for s, d in solids)
        c = host.V()
        for s, d in solids:
            c = c + s.CenterOfMass * (s.Volume * d)
        self.centroid = c * (1.0 / self.mass)
        # inertia about the absolute origin, kg mm2
        m = [[0.0] * 3 for _ in range(3)]
        for s, d in solids:
            i, g, v = s.MatrixOfInertia, s.CenterOfMass, s.Volume
            own = [[i.A11, i.A12, i.A13], [i.A21, i.A22, i.A23], [i.A31, i.A32, i.A33]]
            r2 = g.dot(g)
            for a in range(3):
                for b in range(3):
                    m[a][b] += d * (own[a][b] + v * ((r2 if a == b else 0.0) - g[a] * g[b]))
        self.inertia = m

    @property
    def inertia_centroidal(self):
        g, r2 = self.centroid, self.centroid.dot(self.centroid)
        return [[self.inertia[a][b] - self.mass * ((r2 if a == b else 0.0) - g[a] * g[b]) for b in range(3)]
                for a in range(3)]

    @property
    def radius_of_gyration(self):
        i = self.inertia_centroidal
        return math.sqrt(max((i[0][0] + i[1][1] + i[2][2]) / (2 * self.mass), 0.0))


class Measure(NXObject):
    """A result. It is not a feature: CreateFeature is refused rather than made up."""

    def __init__(self, part, **values):
        self._part, self._values = part, values

    def __getattr__(self, name):
        if not name.startswith("_") and name in self.__dict__.get("_values", {}):
            return self._values[name]
        return super().__getattr__(name)

    def Dispose(self):
        pass

    def CreateFeature(self):
        raise NotSupported("associative measurements", "the values themselves can be read")


class MeasureDistance(Measure):
    _gives = ("Value",)


class MeasureAngle(Measure):
    _gives = ("Value",)


class MeasureLength(Measure):
    _gives = ("Value",)


class MeasureFaces(Measure):
    _gives = ("Area", "Perimeter", "Centroid")


class MeasureBodies(Measure):
    _gives = ("Area", "Volume", "Mass", "Weight", "Centroid", "RadiusOfGyration")

    class AnalysisUnit(NXEnum):
        PoundInch = 0
        PoundFoot = 1
        GramMillimeter = 2
        GramCentimeter = 3
        KilogramMeter = 4
        KilogramMillimeter = 5
        CustomUnit = 6


def _objects(what):
    if isinstance(what, (ScCollector, Section)):
        return what._objects()
    return list(what)


class MeasureManager(TaggedObject):
    class MeasureType(NXEnum):
        Minimum = 0
        Maximum = 1

    class EndpointType(NXEnum):
        NotSet = 0
        StartPoint = 1
        EndPoint = 2

    class ProjectionType(NXEnum):
        Minimum = 0
        MinClearance = 1
        MaxClearance = 2
        Maximum = 3

    class RadialMeasureType(NXEnum):
        Radius = 0
        Diameter = 1

    def __init__(self, part):
        self._part = part

    def NewDistance(self, unit, *args):
        if any(isinstance(a, bool) for a in args):                      # createGeometry
            args = [a for a in args if not isinstance(a, bool)]
        kinds = [a for a in args if hasattr(a, "_owner") and not isinstance(a, TaggedObject)]
        objects = [a for a in args if isinstance(a, TaggedObject)]
        if any(int(k) == 1 and k._owner == "MeasureType" for k in kinds):
            raise NotSupported("the maximum distance")
        direction = next((o for o in objects if isinstance(o, Direction)), None)
        objects = [o for o in objects if o is not direction]
        if len(objects) == 1:
            radius = self._radius(objects[0])
            value = radius * (2.0 if any(k._owner == "RadialMeasureType" and int(k) == 1 for k in kinds) else 1.0)
        elif len(objects) != 2:
            raise NXException("a distance is measured between two objects")
        elif direction is None:
            value = closest(*objects)[0]
        else:
            value = self._projected(*objects, direction, kinds)
        return MeasureDistance(self._part, Value=value / unit._factor if unit is not None else value)

    @staticmethod
    def _radius(o):
        s = shape_of(o)
        geometry = s.Surface if isinstance(o, Face) else s.Curve if hasattr(s, "Curve") else None
        if not hasattr(geometry, "Radius"):
            raise NXException("this object has no radius")
        return float(geometry.Radius)

    @staticmethod
    def _projected(a, b, direction, kinds):
        kind = next((int(k) for k in kinds if k._owner == "ProjectionType"), 0)
        d = direction._v
        spans = []
        for o in (a, b):
            shape = shape_of(o).copy()
            shape.transformShape(host.frame(host.V(), host.any_normal_to(d), d).inverse().Matrix)
            box = host.exact_box(shape)
            spans.append((box[2], box[5]))
        (a0, a1), (b0, b1) = spans
        if kind == 3:
            return max(a1, b1) - min(a0, b0)
        if kind == 0:
            return max(b0 - a1, a0 - b1, 0.0)
        raise NotSupported(f"the projected distance {MeasureManager.ProjectionType.ValueOf(kind).name}")

    def NewScDistance(self, unit, *args):
        collectors = [a for a in args if isinstance(a, ScCollector)]
        if len(collectors) != 2 or any(isinstance(a, Direction) for a in args):
            raise NotSupported("MeasureManager.NewScDistance with a direction")
        value = min(closest(a, b)[0] for a in _objects(collectors[0]) for b in _objects(collectors[1]))
        return MeasureDistance(self._part, Value=value / unit._factor)

    def NewLength(self, unit, objects):
        total = sum(shape_of(o).Length for o in _objects(objects))
        return MeasureLength(self._part, Value=total / unit._factor)

    def NewAngle(self, unit, *args):
        args = [a for a in args if not isinstance(a, bool)] + [a for a in args if isinstance(a, bool)]
        points = [a for a in args if isinstance(a, Point)]
        if len(points) == 3:
            base, a, b = (p._v for p in points)
            u, v = a - base, b - base
            minor = args[-1] if isinstance(args[-1], bool) else True
        else:
            objects = [a for a in args if isinstance(a, TaggedObject)]
            ends = [int(a) for a in args if hasattr(a, "_owner") and not isinstance(a, TaggedObject)]
            u, v = (direction_of(o)[1] for o in objects)
            u, v = (d.negative() if e == 1 else d for d, e in zip((u, v), ends + [2, 2]))
            minor = next((a for a in args if isinstance(a, bool)), True)
        angle = math.degrees(u.getAngle(v))
        if not minor:
            angle = 360.0 - angle
        return MeasureAngle(self._part, Value=angle / unit._factor)

    def NewFaceProperties(self, area_unit, length_unit, accuracy, objects):
        faces = [shape_of(o) for o in _objects(objects)]
        if not faces:
            raise NXException("there is no face to measure")
        area = sum(f.Area for f in faces)
        c = host.V()
        for f in faces:
            c = c + f.CenterOfMass * (f.Area / area)
        return MeasureFaces(self._part, Area=area / area_unit._factor, Centroid=host.point(c),
                            Perimeter=sum(w.Length for f in faces for w in f.Wires) / length_unit._factor)

    def NewMassProperties(self, units, accuracy, *args):
        """Values in the units given ([area, volume, mass, length, ...], in any order: each knows its measure)."""
        bodies = _objects(args[-1])
        p = MassProperties(solid_list(bodies))
        factor = {"Area": 1.0, "Volume": 1.0, "Mass": 1.0, "Length": 1.0, "Force": 1.0}
        for u in units or ():
            if u is not None:
                factor[u._measure] = u._factor
        c = p.centroid * (1.0 / factor["Length"])
        return MeasureBodies(self._part, Area=p.area / factor["Area"], Volume=p.volume / factor["Volume"],
                             Mass=p.mass / factor["Mass"], Weight=p.mass * GRAVITY / factor["Force"],
                             Centroid=host.point(c), RadiusOfGyration=p.radius_of_gyration / factor["Length"])


# ---------------------------------------------------------------------------- materials
def _plain(text):
    return "".join(c for c in str(text).lower() if c.isalnum())


class PhysicalMaterial(NXObject):
    """A material card of FreeCAD's library."""

    def __init__(self, part, card, asked):
        self._part, self._card, self._name = part, card, asked

    Name = property(lambda self: self._name)
    JournalIdentifier = property(lambda self: f"PhysicalMaterial[{self._name}]")

    def AssignObjects(self, objects):
        self._part._steps.edit("Assign Material")
        for o in objects:
            o._whole().ShapeMaterial = self._card
            if "NXDensity" in o._whole().PropertiesList:
                o._whole().NXDensity = 0.0

    def AssignToAllBodies(self):
        self.AssignObjects(list(self._part.Bodies))

    def GetDescription(self):
        return self._card.Description


class PhysicalMaterialCollection(TaggedObjectCollection):
    def __init__(self, part):
        super().__init__(part)
        self._loaded = {}

    def _items(self):
        return list(self._loaded.values())

    def _load(self, name):
        if name not in self._loaded:
            import Materials
            wanted = _plain(name)
            cards = {}
            for card in Materials.MaterialManager().Materials.values():
                if card.hasPhysicalProperty("Density"):
                    cards.setdefault(_plain(card.Name), card)
            card = cards.get(wanted) or cards.get(wanted + "generic")
            if card is None:
                raise NXException(f"FreeCAD's material library has no {name}")
            notes.add(f"material {name}: FreeCAD's card '{card.Name}', density "
                      f"{card.getPhysicalValue('Density').UserString}; NX's library may differ")
            self._loaded[name] = PhysicalMaterial(self._owner, card, name)
        return self._loaded[name]

    LoadFromNxlibrary = LoadFromLegacynxlibrary = LoadFromNxmatmllibrary = _load

    def LoadFromLibrary(self, library, name):
        return self._load(name)

    LoadFromMatmlLibrary = LoadFromLibrary

    def FindObject(self, name):
        text = str(name)
        if text.startswith("PhysicalMaterial[") and text.endswith("]"):
            text = text[17:-1]
        if text not in self._loaded:
            raise NXException(f"No object found with this name: {name}", 3520016)
        return self._loaded[text]


class MaterialManager(TaggedObject):
    def __init__(self, part):
        self._part, self._materials = part, PhysicalMaterialCollection(part)

    PhysicalMaterials = property(lambda self: self._materials)


# ---------------------------------------------------------------------------- shared with the UF functions
def face_data(face):
    """UF_MODL_ask_face_data: (type, point, direction, box, radius, radius data, sense of the normal)."""
    shape = face._shape()
    s = shape.Surface
    box = host.exact_box(shape)
    kind, where, direction, radius, second = 43, host.V(), host.V(), 0.0, 0.0
    if isinstance(s, OCC.Plane):
        direction = shape.normalAt(0, 0)
        return 22, list(shape.CenterOfMass), list(direction), box, 0.0, 0.0, 1
    if isinstance(s, OCC.Cylinder):
        kind, where, direction, radius = 16, s.Center, s.Axis, s.Radius
    elif isinstance(s, OCC.Cone):
        kind, direction = 17, s.Axis
        where, radius, second = s.Center, s.Radius, abs(s.SemiAngle)
    elif isinstance(s, OCC.Sphere):
        kind, where, radius = 18, s.Center, s.Radius
    elif isinstance(s, OCC.Toroid):
        kind, where, direction, radius, second = 19, s.Center, s.Axis, s.MajorRadius, s.MinorRadius
    elif isinstance(s, OCC.SurfaceOfRevolution):
        kind = 19
    elif isinstance(s, OCC.SurfaceOfExtrusion):
        kind = 20
    # +1: the face looks away from its axis or center, -1: towards it (a hole)
    sense = 1
    if kind in (16, 17, 18, 19):
        u0, u1, v0, v1 = shape.ParameterRange
        u, v = (u0 + u1) / 2, (v0 + v1) / 2
        p, n = shape.valueAt(u, v), shape.normalAt(u, v)
        if kind == 18:
            out = p - where
        elif kind == 19 and second:
            radial = p - where - direction * (p - where).dot(direction)
            out = p - (where + radial.normalize() * radius)
        else:
            out = p - where - direction * (p - where).dot(direction)
        sense = 1 if n.dot(out) >= 0 else -1
    return kind, list(where), list(direction), box, float(radius), float(second), sense


def as_vector(p):
    return App.Vector(*xyz(p))