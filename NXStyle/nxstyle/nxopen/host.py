# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen on FreeCAD: what the objects share. Properties NX-Style keeps on FreeCAD's objects, steps of the undo
list, and faces and edges that keep their identity while the model changes.

What NX knows about a feature and FreeCAD does not is kept on the feature itself, in hidden properties of the
group "NX Open": its identifier (EXTRUDE(2)), the FreeCAD objects that belong to it, and its expressions with the
dimensions they drive. A part therefore opens with its NX names, and a feature made by hand still has one.
"""

import contextlib
import json
import math

import FreeCAD as App
import Part as OCC

from .core import ERR_OBJECT_NOT_ALIVE, Matrix3x3, NXException, Point3d, Vector3d

GROUP = "NX Open"
TOL = 1e-6
V = App.Vector


# ---------------------------------------------------------------------------- numbers and frames
def vec(p):
    from .core import xyz
    return V(*xyz(p))


def point(v):
    return Point3d(float(v.x), float(v.y), float(v.z))


def vector(v):
    return Vector3d(float(v.x), float(v.y), float(v.z))


def unit(v, what="direction"):
    v = V(v)
    if v.Length < 1e-12:
        raise NXException(f"the {what} has no length")
    return v.normalize()


def any_normal_to(z):
    """The X axis FreeCAD and NX both choose when only a normal is given: XC where it can be."""
    x = V(1, 0, 0) if abs(z.x) < 0.9 else V(0, 1, 0)
    return (x - z * x.dot(z)).normalize()


def frame(origin, x, z):
    """The Placement with this origin, Z along z and X along x (made square to z)."""
    z = unit(z, "normal")
    x = V(x) - z * V(x).dot(z)
    x = any_normal_to(z) if x.Length < 1e-9 else x.normalize()
    y = z.cross(x)
    m = App.Matrix(x.x, y.x, z.x, origin.x, x.y, y.y, z.y, origin.y, x.z, y.z, z.z, origin.z, 0, 0, 0, 1)
    return App.Placement(m)


def matrix_of(placement):
    """Matrix3x3 of a Placement: its rows are the axes, as in NX."""
    r = placement.Rotation
    x, y, z = (r.multVec(a) for a in (V(1, 0, 0), V(0, 1, 0), V(0, 0, 1)))
    return Matrix3x3(x.x, x.y, x.z, y.x, y.y, y.z, z.x, z.y, z.z)


def placement_of(origin, matrix):
    rows = matrix.rows
    return frame(vec(origin), V(*rows[0]), V(*rows[2]))


# ---------------------------------------------------------------------------- hidden properties
def keep(obj, name, value, kind="App::PropertyString"):
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, GROUP, "Kept by NX-Style's NXOpen", 0, False, True)
    if getattr(obj, name) != value:
        setattr(obj, name, value)


def kept(obj, name, default=""):
    return getattr(obj, name) if name in obj.PropertiesList else default


def keep_json(obj, name, value):
    keep(obj, name, json.dumps(value, sort_keys=True))


def kept_json(obj, name, default):
    text = kept(obj, name)
    return json.loads(text) if text else default


def meta_json(doc, name, default):
    """What the document itself keeps (its Meta table)."""
    text = doc.Meta.get(name, "")
    return json.loads(text) if text else default


def keep_meta_json(doc, name, value):
    doc.Meta = {**doc.Meta, name: json.dumps(value, sort_keys=True)}


def ensure_property(obj, name, kind):
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, GROUP)


# ---------------------------------------------------------------------------- the undo list
class Steps:
    """One part's undo steps. A feature is one step; small edits (curves, expressions) between two features are
    gathered in one. FreeCAD keeps a limited number of steps (20 without a preference), so a mark can expire."""

    def __init__(self, doc_of):
        self.doc_of = doc_of
        self.count = 0
        self.depth = 0
        self.minor = False
        self.on_change = []

    def flush(self):
        if self.minor:
            self.minor = False
            self.doc_of().commitTransaction()
            self.count += 1

    def edit(self, name="Edit"):
        """A small edit is about to happen."""
        if self.depth or self.minor:
            return
        doc = self.doc_of()
        doc.UndoMode = 1
        doc.openTransaction(name)
        self.minor = True

    @contextlib.contextmanager
    def step(self, name):
        """A whole feature: all of it, or nothing."""
        if self.depth:
            self.depth += 1
            try:
                yield
            finally:
                self.depth -= 1
            return
        self.flush()
        doc = self.doc_of()
        doc.UndoMode = 1
        doc.openTransaction(name)
        self.depth = 1
        try:
            yield
        except BaseException:
            self.depth = 0
            doc.abortTransaction()
            for f in self.on_change:
                f()
            doc.recompute()
            raise
        self.depth = 0
        doc.commitTransaction()
        self.count += 1

    def back_to(self, count):
        self.flush()
        doc = self.doc_of()
        n = self.count - count
        if n <= 0:
            return
        if n > doc.UndoCount:
            raise NXException(f"the undo mark is {n} steps back, and FreeCAD keeps {doc.UndoCount} here "
                              "(Preferences > General > Document: maximum undo steps)")
        for _ in range(n):
            doc.undo()
        self.count = count
        for f in self.on_change:
            f()
        doc.recompute()


def recompute(doc, created=()):
    """Recompute, and raise with FreeCAD's own words when one of the objects failed."""
    doc.recompute()
    for obj in created:
        if not obj.isValid():
            raise NXException(f"{obj.Label}: {obj.getStatusString()}")


# ---------------------------------------------------------------------------- faces and edges
def _r(*values):
    return tuple(round(v, 5) + 0.0 for v in values)


def _line_key(p, d):
    """A line in space, whatever point and sense describe it."""
    d = V(*(0.0 if abs(c) < 1e-9 else c for c in d))

    first = next((c for c in d if abs(c) > 1e-9), 1.0)
    if first < 0:
        d = d.negative()
    foot = p - d * p.dot(d)
    return _r(*foot, *d)


def regions(binder):
    """A section binder as a profile. FreeCAD 26.3 makes a face of a hole's inside too, and padding the whole binder
    would fill the hole; then the profile is the faces an even number of outlines lie around."""
    faces = binder.Shape.Faces
    if len(faces) < 2:
        return binder
    def key(outline):
        return (*_r(outline.Area), *_r(*outline.CenterOfMass))

    outlines = {}                                               # the same outline bounds a face and the hole round it
    for w in (w for f in faces for w in f.Wires):
        o = OCC.Face(w)
        outlines[key(o)] = o
    names = []
    for i, f in enumerate(faces):
        edge, own = f.OuterWire.Edges[0], key(OCC.Face(f.OuterWire))
        p = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
        if sum(o.isInside(p, 1e-6, False) for k, o in outlines.items() if k != own) % 2 == 0:
            names.append(f"Face{i + 1}")
    return binder if len(names) == len(faces) else (binder, names)


def regions_shape(profile):
    return profile[0].Shape if isinstance(profile, tuple) else profile.Shape


def face_normal(face):
    u0, u1, v0, v1 = face.ParameterRange
    return face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)


def surface_key(face):
    """Equal for two faces that lie on the same surface with the same outside."""
    s = face.Surface
    if isinstance(s, OCC.Plane):
        n = face.normalAt(0, 0)
        return ("plane", *_r(*n, n.dot(s.Position)))
    if isinstance(s, OCC.Cylinder):
        return ("cylinder", *_line_key(s.Center, s.Axis), *_r(s.Radius))
    if isinstance(s, OCC.Cone):
        return ("cone", *_r(*s.Apex), *_line_key(s.Apex, s.Axis)[3:], *_r(abs(s.SemiAngle)))
    if isinstance(s, OCC.Sphere):
        return ("sphere", *_r(*s.Center, s.Radius))
    if isinstance(s, OCC.Toroid):
        return ("torus", *_r(*s.Center, s.MajorRadius, s.MinorRadius))
    c = face.CenterOfMass
    return (type(s).__name__, *_r(*c, face.Area))


def curve_key(edge):
    try:
        c = edge.Curve
    except TypeError:
        return ("none", *_r(*edge.CenterOfMass))
    if isinstance(c, (OCC.Line, OCC.LineSegment)):
        a = edge.valueAt(edge.FirstParameter)
        return ("line", *_line_key(a, edge.tangentAt(edge.FirstParameter)))
    if isinstance(c, OCC.Circle):
        return ("circle", *_r(*c.Center), *_line_key(V(), c.Axis)[3:], *_r(c.Radius))
    return (type(c).__name__, *_r(*edge.CenterOfMass, edge.Length))


def is_seam(edge, face):
    try:
        return edge.isSeam(face)
    except Exception:
        return False


class Topology:
    """The faces and edges of one FreeCAD body as NX objects. When the body changes, each face and edge that is
    still there keeps its object (and so its Tag): first by the surface it lies on, then by FreeCAD's own
    persistent element name. The others are no longer alive."""

    def __init__(self, part, name, make_face, make_edge):
        self.part, self.name = part, name
        self._make = {"Face": make_face, "Edge": make_edge}
        self._hash = None
        self._shape = None
        self._now = {"Face": [], "Edge": []}
        self._seams = set()

    def obj(self):
        o = self.part._doc.getObject(self.name)
        if o is None:
            raise NXException("the body is no longer alive", ERR_OBJECT_NOT_ALIVE)
        return o

    def shape(self):
        shape = self.obj().Shape
        code = shape.hashCode()
        if code != self._hash:
            self._hash, self._shape = code, shape
            self._match(shape)
        return self._shape

    def _match(self, shape):
        names = shape.ElementReverseMap if shape.ElementMapSize else {}
        for kind, elements, key in (("Face", shape.Faces, surface_key), ("Edge", shape.Edges, curve_key)):
            old = [w for w in self._now[kind] if w is not None]
            new = [None] * len(elements)
            keys = [None if kind == "Edge" and e.Degenerated else key(e) for e in elements]
            centers = [e.CenterOfMass for e in elements]
            by_key = {}
            for i, k in enumerate(keys):
                by_key.setdefault(k, []).append(i)
            left = []
            for w in old:
                free = [i for i in by_key.get(w._key, []) if new[i] is None]
                if not free:
                    left.append(w)
                    continue
                i = min(free, key=lambda j: centers[j].distanceToPoint(w._center))
                new[i] = w
            if left:
                by_name = {names.get(f"{kind}{i + 1}"): i for i in range(len(elements)) if new[i] is None}
                by_name.pop(None, None)
                for w in left:
                    i = by_name.pop(w._element, None)
                    if i is None:
                        w._index = -1
                    else:
                        new[i] = w
            for i, w in enumerate(new):
                if w is None:
                    if keys[i] is None:
                        continue
                    w = new[i] = self._make[kind](self)
                w._index, w._key, w._center = i, keys[i], centers[i]
                w._element = names.get(f"{kind}{i + 1}")
            self._now[kind] = new
        edges = shape.Edges
        self._seams = {i for i, e in enumerate(edges) if e.Degenerated}
        by_code = {}
        for i, e in enumerate(edges):
            by_code.setdefault(e.hashCode(), []).append(i)
        for f in shape.Faces:
            if isinstance(f.Surface, OCC.Plane):
                continue
            for e in f.Edges:
                if is_seam(e, f):
                    self._seams.update(i for i in by_code.get(e.hashCode(), ()) if edges[i].isSame(e))

    def index_of(self, kind, element, shape=None):
        elements = getattr(shape or self.shape(), kind + "s")
        code = element.hashCode()
        for i, e in enumerate(elements):
            if e.hashCode() == code and e.isSame(element):
                return i
        raise NXException(f"the {kind.lower()} is not part of the body")

    def wrap(self, kind, element):
        i = self.index_of(kind, element)
        return self._now[kind][i]

    def faces(self):
        self.shape()
        return [w for w in self._now["Face"] if w is not None]

    def edges(self):
        self.shape()
        return [w for i, w in enumerate(self._now["Edge"]) if w is not None and i not in self._seams]

    def is_seam_index(self, i):
        return i in self._seams


def solids_of(obj):
    try:
        shape = obj.Shape
    except AttributeError:
        return []
    return [] if shape is None or shape.isNull() else shape.Solids


def exact_box(shape):
    """The bounding box of the geometry. Shape.BoundBox reads the display mesh once there is one."""
    b = shape.optimalBoundingBox(False)
    return [b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax]


def circle_through(a, b, c):
    try:
        return OCC.Arc(a, b, c)
    except OCC.OCCError:
        raise NXException("the three points of the arc lie on one line") from None


def full_turn(a0, a1):
    return abs(abs(a1 - a0) - 2 * math.pi) < 1e-9
