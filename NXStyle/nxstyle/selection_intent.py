# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection Intent on the real host: face/edge rule expansion and snap points.

The decisions are selection_core's (pure, fake-topology tested); this module only reads
the host B-rep into the records those decisions take, and reads snap points off host
geometry. No Gui import, so freecadcmd checks (tests/fc_selection_intent.py) drive the
same code the dialogs use.

Face tangency is measured, not assumed from surface types: two faces sharing an edge
are tangent when their outward normals agree at the edge's midpoint. A blend face is
then what selection_core.is_blend_face says (curved, tangent to two neighbours, narrow
span) -- the host supplies the span from the face's parameter range.
"""

import math

import FreeCAD as App

from . import selection_core as core

SURFACES = {"Part::GeomPlane": "plane", "Part::GeomCylinder": "cylinder",
            "Part::GeomCone": "cone", "Part::GeomSphere": "sphere",
            "Part::GeomToroid": "torus", "Part::GeomTorus": "torus"}
TANGENT_COS = math.cos(math.radians(0.5))     # normals this close along an edge are tangent
FACE_SNAP_REACH = 0.25      # Inferred Point on a face: how near, in radii, a click must be to snap
ROUND = ("Circle", "Ellipse", "ArcOfCircle", "ArcOfEllipse")


def _vec(v):
    return (float(v.x), float(v.y), float(v.z))


def _unit(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v) if n > 0 else None


def _normal_at(face, point):
    try:
        u, v = face.Surface.parameter(point)
        return _unit(_vec(face.normalAt(u, v)))
    except Exception:
        return None


def _span_deg(face, surface):
    """The narrow angular span of a curved face, from its parameter range."""
    try:
        umin, umax, vmin, vmax = face.ParameterRange
    except Exception:
        return None
    if surface in ("cylinder", "cone"):
        return math.degrees(abs(umax - umin))
    if surface == "torus":
        return math.degrees(abs(vmax - vmin))          # around the tube, not the ring
    if surface == "sphere":
        return math.degrees(min(abs(umax - umin), abs(vmax - vmin)))
    return None


def face_records(shape):
    """(faces, adjacency) for selection_core.face_rule_faces, keyed by 'FaceN'."""
    faces, adjacency = {}, {}
    if shape is None or shape.isNull():
        return faces, adjacency
    edge_index = {}
    for i, edge in enumerate(shape.Edges, 1):
        edge_index.setdefault(edge.hashCode(), []).append((f"Edge{i}", edge))
    owners = {}                                        # edge name -> [face names]
    face_edges = {}
    for i, face in enumerate(shape.Faces, 1):
        name = f"Face{i}"
        surface = SURFACES.get(face.Surface.TypeId, "other")
        record = {"surface": surface, "point": _vec(face.CenterOfMass),
                  "normal": None, "axis": None, "radius": None,
                  "span_deg": _span_deg(face, surface), "area": float(face.Area)}
        if surface == "plane":
            record["normal"] = _normal_at(face, face.CenterOfMass)
        if surface in ("cylinder", "cone", "torus"):
            axis = getattr(face.Surface, "Axis", None)
            record["axis"] = _unit(_vec(axis)) if axis is not None else None
            record["radius"] = getattr(face.Surface, "Radius", None)
            if record["radius"] is None:
                record["radius"] = getattr(face.Surface, "MinorRadius", None)
        faces[name] = record
        names = []
        for edge in face.Edges:
            for edge_name, candidate in edge_index.get(edge.hashCode(), []):
                if candidate.isSame(edge):
                    names.append((edge_name, edge))
                    owners.setdefault(edge_name, []).append(name)
                    break
        face_edges[name] = names
        adjacency[name] = []
    for i, face in enumerate(shape.Faces, 1):
        name = f"Face{i}"
        for edge_name, edge in face_edges[name]:
            for other_name in owners.get(edge_name, []):
                if other_name == name:
                    continue
                other = shape.Faces[int(other_name[4:]) - 1]
                tangent = False
                try:
                    mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
                    n1, n2 = _normal_at(face, mid), _normal_at(other, mid)
                    tangent = bool(n1 and n2 and core._dot(n1, n2) >= TANGENT_COS)
                except Exception:
                    tangent = False
                adjacency[name].append((other_name, edge_name, tangent))
    return faces, adjacency


def face_elements(shape, seed_element, rule):
    """(['FaceN', ...], note) the face rule takes from seed_element on shape."""
    faces, adjacency = face_records(shape)
    return core.face_rule_faces(faces, adjacency, seed_element, rule)


def expand_face_pick(pick, rule):
    """([sub-names], note) for a face pick under a face rule; the pick alone on any doubt."""
    if rule in (None, "single") or pick.kind != "face":
        return [pick.sub], ""
    shape = getattr(pick.leaf, "Shape", None)
    if shape is None or shape.isNull():
        return [pick.sub], "the picked face's body has no shape to read intent from"
    elements, note = face_elements(shape, pick.element, rule)
    if not elements:
        return [pick.sub], note
    prefix = pick.sub[:len(pick.sub) - len(pick.element)]
    return [prefix + element for element in elements], note


# ------------------------------------------------------------------ snap points
class SnapError(ValueError):
    """A snap point the picked geometry cannot give, with the reason for the cue line."""


def _point(v):
    return App.Vector(float(v[0]), float(v[1]), float(v[2])) if not hasattr(v, "x") else v


def _centre_of(shape, picked):
    """The centre of a circle/arc/ellipse edge, of a sphere face, or of the circular edge
    of a planar face nearest the picked point; None for anything else."""
    import Part
    if shape.ShapeType == "Edge":
        curve = getattr(shape, "Curve", None)
        if type(curve).__name__ in ("Circle", "Ellipse", "ArcOfCircle", "ArcOfEllipse"):
            return curve.Center
        return None
    if shape.ShapeType == "Face":
        surface = shape.Surface
        if type(surface).__name__ == "Sphere":
            return surface.Center
        if type(surface).__name__ == "Plane":
            circles = [e for e in shape.Edges
                       if type(getattr(e, "Curve", None)).__name__ in ("Circle", "Ellipse")]
            if circles:
                vertex = Part.Vertex(picked)
                return min(circles, key=lambda e: e.distToShape(vertex)[0]).Curve.Center
    return None


def _midpoint(shape):
    """The arc-length midpoint of an edge (a closed edge's midpoint is opposite its seam)."""
    try:
        param = shape.getParameterByLength(shape.Length / 2.0)
        return shape.valueAt(param)
    except Exception:
        points = shape.discretize(Number=51)
        return points[len(points) // 2] if points else None


def _quadrants(shape, picked):
    """Quadrant points of a circle/arc/ellipse edge (or a planar face's circular edge):
    centre +/- radius along the curve's own axes, kept to the arc actually present."""
    if shape.ShapeType == "Edge":
        edges = [shape] if type(getattr(shape, "Curve", None)).__name__ in \
            ("Circle", "Ellipse", "ArcOfCircle", "ArcOfEllipse") else []
    else:
        edges = [e for e in getattr(shape, "Edges", [])
                 if type(getattr(e, "Curve", None)).__name__ in
                 ("Circle", "Ellipse", "ArcOfCircle", "ArcOfEllipse")]
    out = []
    for edge in edges:
        curve = edge.Curve
        centre = curve.Center
        rx = getattr(curve, "MajorRadius", getattr(curve, "Radius", None))
        ry = getattr(curve, "MinorRadius", getattr(curve, "Radius", None))
        if rx is None:
            continue
        for axis, radius in ((curve.XAxis, rx), (curve.YAxis, ry)):
            for sign in (1.0, -1.0):
                point = centre + axis * (sign * radius)     # multiply() would change axis
                try:
                    if edge.distToShape(_vertex(point))[0] <= 1e-6:
                        out.append(point)
                except Exception:
                    out.append(point)
    return out


def _vertex(point):
    import Part
    return Part.Vertex(point)


def context_of(top, subname):
    """The shape the picked element belongs to, in the frame top.getSubObject gives the
    element in (global): the leaf's own .Shape is in its container's frame."""
    try:
        return top.getSubObject(subname[:subname.rfind(".") + 1])
    except Exception:
        return None


def _same_edge(a, b):
    """The same edge in space. isSame is False across two getSubObject calls."""
    if a.isSame(b):
        return True
    try:
        if abs(a.Length - b.Length) > 1e-6 or (_midpoint(a) - _midpoint(b)).Length > 1e-6:
            return False
        return all(any((v.Point - w.Point).Length <= 1e-6 for w in b.Vertexes)
                   for v in a.Vertexes)
    except Exception:
        return False


def _inferred_on_face(face, picked):
    """The snap point a click on a flat or curved face is near enough to mean: a quadrant
    or the centre of its nearest circular edge; None keeps the clicked spot."""
    edges = [e for e in getattr(face, "Edges", [])
             if type(getattr(e, "Curve", None)).__name__ in ROUND]
    if not edges:
        return None
    vertex = _vertex(picked)
    edge = min(edges, key=lambda e: e.distToShape(vertex)[0])
    curve = edge.Curve
    radius = getattr(curve, "MajorRadius", getattr(curve, "Radius", None))
    if radius is None:
        return None
    reach = FACE_SNAP_REACH * radius
    quadrants = _quadrants(edge, picked)
    if quadrants:
        nearest = min(quadrants, key=lambda p: (p - picked).Length)
        if (nearest - picked).Length <= reach:
            return nearest
    if edge.distToShape(vertex)[0] <= reach or (curve.Center - picked).Length <= reach:
        return curve.Center
    return None


def _intersections(shape, picked, context):
    """Where the picked edge meets the other edges of its shape (a sketch's crossing
    curves, a solid's meeting edges), nearest the picked point first."""
    if context is None or shape.ShapeType != "Edge":
        return []
    out = []
    for other in getattr(context, "Edges", []):
        if _same_edge(other, shape):
            continue
        try:
            dist, points, _info = shape.distToShape(other)
        except Exception:
            continue
        if dist <= 1e-6 and points:
            a, b = points[0]
            out.append(App.Vector((a.x + b.x) / 2.0, (a.y + b.y) / 2.0, (a.z + b.z) / 2.0))
    out.sort(key=lambda p: (p - picked).Length)
    deduped = []
    for point in out:
        if not any((point - kept).Length <= 1e-6 for kept in deduped):
            deduped.append(point)
    return deduped


def snap_candidates(shape, picked, context=None):
    """(label, point) snap candidates an edge/vertex/face pick offers, endpoints first."""
    picked = _point(picked)
    out = []
    if shape.ShapeType == "Vertex":
        out.append(("Existing Point", shape.Point))
    if shape.ShapeType == "Edge":
        for vertex in shape.Vertexes:
            out.append(("End Point", vertex.Point))
        mid = _midpoint(shape)
        if mid is not None:
            out.append(("Mid Point", mid))
        centre = _centre_of(shape, picked)
        if centre is not None:
            out.append(("Arc/Ellipse/Sphere Center", centre))
        for point in _quadrants(shape, picked):
            out.append(("Quadrant Point", point))
        for point in _intersections(shape, picked, context):
            out.append(("Intersection Point", point))
    if shape.ShapeType == "Face":
        centre = _centre_of(shape, picked)
        if centre is not None:
            out.append(("Arc/Ellipse/Sphere Center", centre))
        for point in _quadrants(shape, picked):
            out.append(("Quadrant Point", point))
    return out


def snap_point(kind, shape, picked, context=None):
    """The point a pick gives for a snap-point kind (selection_core.SNAP_POINTS key, or a
    Point-dialog label), or SnapError with the reason. context is the shape whose other
    edges an Intersection Point may meet (the picked element's own shape)."""
    kind = core.SNAP_KEYS.get(kind, kind)
    picked = _point(picked)
    shape_type = shape.ShapeType
    if kind == "existing":
        if shape_type == "Vertex":
            return shape.Point
        raise SnapError("Existing Point takes a point: pick a vertex")
    if kind == "endpoint":
        if shape_type == "Vertex":
            return shape.Point
        if shape_type == "Edge" and shape.Vertexes:
            return min((v.Point for v in shape.Vertexes), key=lambda p: (p - picked).Length)
        raise SnapError("End Point takes an edge or a vertex")
    if kind == "midpoint":
        if shape_type == "Edge":
            return _midpoint(shape)
        raise SnapError("Mid Point takes an edge")
    if kind == "center":
        centre = _centre_of(shape, picked)
        if centre is None:
            raise SnapError("Arc/Ellipse/Sphere Center takes an arc, a circle, an ellipse, "
                            "a sphere, or a flat face bounded by a circle")
        return centre
    if kind == "quadrant":
        points = _quadrants(shape, picked)
        if not points:
            raise SnapError("Quadrant Point takes a circle, arc or ellipse (or a flat face "
                            "bounded by one)")
        return min(points, key=lambda p: (p - picked).Length)
    if kind == "intersection":
        points = _intersections(shape, picked, context)
        if not points:
            raise SnapError("Intersection Point: the picked edge meets no other edge of its "
                            "shape there; pick a curve that crosses or touches another")
        return points[0]
    if kind == "on_curve":
        if shape_type != "Edge":
            raise SnapError("Point on Curve/Edge takes an edge")
        return shape.distToShape(_vertex(picked))[1][0][0]
    if kind == "on_face":
        if shape_type != "Face":
            raise SnapError("Point on Face takes a face")
        return shape.distToShape(_vertex(picked))[1][0][0]
    # Inferred Point. A click on an arc or circle (or a sphere) means its centre; on
    # another face it snaps only when close, else it is the clicked spot itself.
    if shape_type == "Edge" or (shape_type == "Face"
                                and type(shape.Surface).__name__ == "Sphere"):
        centre = _centre_of(shape, picked)
        if centre is not None:
            return centre
    if shape_type == "Face":
        near = _inferred_on_face(shape, picked)
        return near if near is not None else shape.distToShape(_vertex(picked))[1][0][0]
    candidates = [(label, _vec(point)) for label, point in snap_candidates(shape, picked, context)]
    chosen = core.snap_choice(candidates, _vec(picked))
    if chosen is not None:
        return _point(chosen[1])
    raise SnapError("pick a point, an edge or a face")
