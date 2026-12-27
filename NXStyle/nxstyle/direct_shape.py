# SPDX-License-Identifier: LGPL-2.1-or-later
"""The geometry of NX's Synchronous Modeling on OpenCASCADE shapes: no document, no window.

Every function takes a solid and faces of it, and returns a new solid or raises ValueError with a sentence the
dialog can show. What sets the commands apart, as in NX:

- Pull Face sweeps the face along a vector and leaves the faces around it alone.
- Offset Region, Move Face, Replace Face and Make Coplanar move the face's plane and *extend or trim the faces
  around it* to meet it: beside drafted walls the result has no step.
- Several faces are taken one after the other on the growing solid, each found again by its geometry, so that
  two offset faces that meet also fill the corner between them.

Adjacent faces are followed when they are planes, or any surface swept square to the moved face (the wall of a hole,
a boss, an extrusion). Others (a cone, a fillet running into the face) are refused by name rather than guessed at.
"""

import math

import FreeCAD as App
import Part

TOL = 1e-6
LINEAR = 1e-4            # how close two surfaces lie to be the same one
ANGULAR = 1e-6


def plane_of(face):
    """The plane a face lies in, or None. Lofts and imported files also store flat faces as spline surfaces."""
    s = face.Surface
    if type(s).__name__ == "Plane":
        return s
    if type(s).__name__ in ("BSplineSurface", "BezierSurface", "SurfaceOfExtrusion"):
        try:
            return face.findPlane()
        except Exception:
            return None
    return None


def with_planes(shape):
    """The solid with its flat spline faces as real planes, so that what is added to them can merge with them."""
    if len(shape.Solids) != 1 or not any(type(f.Surface).__name__ != "Plane" and plane_of(f) is not None for f in shape.Faces):
        return shape
    faces = []
    for f in shape.Faces:
        if type(f.Surface).__name__ != "Plane" and plane_of(f) is not None:
            try:
                flat = Part.Face(plane_of(f), [f.OuterWire, *[w for w in f.Wires if not w.isSame(f.OuterWire)]])
                flat.validate()
                f = flat if flat.isValid() and abs(flat.Area - f.Area) < 1e-6 * f.Area else f
            except Exception:
                pass
        faces.append(f)
    try:
        shell = Part.Shell(faces)
        shell.sewShape()
        solid = Part.Solid(shell)
        if solid.Volume < 0:
            solid.reverse()
    except Exception:
        return shape
    return solid if solid.isValid() and abs(solid.Volume - shape.Volume) < 1e-6 * abs(shape.Volume) else shape


def kind(face):
    return "Plane" if plane_of(face) is not None else type(face.Surface).__name__


def describe(shape, face):
    for i, f in enumerate(shape.Faces, 1):
        if f.isSame(face):
            return f"Face{i} ({kind(face).lower()})"
    return kind(face).lower()


def step(shape):
    """A length that is small on this part, for looking just beside a face."""
    return max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)


def point_on(face):
    """A point inside the face (not in one of its holes) and the parameters there."""
    u0, u1, v0, v1 = face.ParameterRange
    for n in (1, 3, 7, 15, 31):
        for i in range(n):
            for j in range(n):
                u, v = u0 + (u1 - u0) * (i + 0.5) / n, v0 + (v1 - v0) * (j + 0.5) / n
                if face.isPartOfDomain(u, v):
                    return face.valueAt(u, v), u, v
    u, v = (u0 + u1) / 2, (v0 + v1) / 2
    return face.valueAt(u, v), u, v


def outward(shape, face):
    """(point on the face, unit normal out of the material there)."""
    p, u, v = point_on(face)
    n = face.normalAt(u, v)
    if n.Length < 1e-12:
        raise ValueError("the face has no normal")
    n.normalize()
    if shape.isInside(p + n * step(shape), TOL, False):
        n = n * -1.0
    return p, n


def is_hole(shape, face):
    """Whether a cylindrical face is a hole's wall (material outside it) rather than a boss's."""
    p, n = outward(shape, face)
    axis = App.Vector(face.Surface.Axis).normalize()
    radial = p - face.Surface.Center
    radial = radial - axis * radial.dot(axis)
    return n.dot(radial) < 0


def checked(result, name, solids=None):
    """The result as a clean solid, or ValueError."""
    if result is None or result.isNull() or not result.Solids:
        raise ValueError(f"{name}: nothing of the part is left with these values")
    try:
        clean = result.removeSplitter()
        if not clean.isNull() and clean.isValid():
            result = clean
    except Exception:
        pass
    if not result.isValid():
        raise ValueError(f"{name}: these values give no valid solid")
    if solids is not None and len(result.Solids) != solids:
        raise ValueError(f"{name}: these values would break the part into {len(result.Solids)} pieces")
    if len(result.Solids) == 1 and result.ShapeType != "Solid":
        result = result.Solids[0]
    return result


# ------------------------------------------------------------------ finding an element again
def _same_surface(a, b):
    name = kind(a)
    if name != kind(b):
        return False
    sa, sb = (plane_of(a), plane_of(b)) if name == "Plane" else (a.Surface, b.Surface)
    if name == "Plane":
        na, nb = App.Vector(sa.Axis).normalize(), App.Vector(sb.Axis).normalize()
        return na.cross(nb).Length < 1e-5 and abs((sb.Position - sa.Position).dot(na)) < LINEAR
    if name == "Cylinder":
        na = App.Vector(sa.Axis).normalize()
        d = sb.Center - sa.Center
        return (abs(sa.Radius - sb.Radius) < LINEAR and na.cross(App.Vector(sb.Axis).normalize()).Length < 1e-5
                and (d - na * d.dot(na)).Length < LINEAR)
    if name == "Sphere":
        return abs(sa.Radius - sb.Radius) < LINEAR and (sa.Center - sb.Center).Length < LINEAR
    p, _u, _v = point_on(a)
    return Part.Vertex(p).distToShape(b)[0] < LINEAR


def _same_curve(a, b):
    ca, cb = a.Curve, b.Curve
    if type(ca) is not type(cb):
        return False
    if type(ca).__name__ == "Line":
        d = App.Vector(ca.Direction).normalize()
        w = b.valueAt(b.FirstParameter) - a.valueAt(a.FirstParameter)
        return d.cross(App.Vector(cb.Direction).normalize()).Length < 1e-5 and (w - d * w.dot(d)).Length < LINEAR
    if type(ca).__name__ == "Circle":
        return (abs(ca.Radius - cb.Radius) < LINEAR and (ca.Center - cb.Center).Length < LINEAR
                and App.Vector(ca.Axis).normalize().cross(App.Vector(cb.Axis).normalize()).Length < 1e-5)
    m = a.valueAt((a.FirstParameter + a.LastParameter) / 2)
    return Part.Vertex(m).distToShape(b)[0] < LINEAR


def find_again(element, shape):
    """'FaceN' / 'EdgeN' of shape that is the same face or edge as element (it may have grown or been trimmed),
    or None. Several pieces of one surface: the one that covers most of the element."""
    face = element.ShapeType == "Face"
    if not face and element.ShapeType != "Edge":
        return None
    best = None
    for i, other in enumerate(shape.Faces if face else shape.Edges, 1):
        try:
            if not (_same_surface if face else _same_curve)(element, other):
                continue
            common = element.common(other)
            shared = common.Area if face else common.Length
        except Exception:
            continue
        if shared > TOL and (best is None or shared > best[0]):
            best = (shared, i)
    return f"{'Face' if face else 'Edge'}{best[1]}" if best else None


def _again(shape, face, name):
    found = find_again(face, shape)
    if found is None:
        raise ValueError(f"{name}: the change of one selected face removed another; select fewer faces")
    return shape.getElement(found)


# ------------------------------------------------------------------ a plane that moves, its neighbours following
def _half_space(point, normal, size):
    """A box of the given size on the normal's side of the plane."""
    ref = App.Vector(1, 0, 0) if abs(normal.x) < 0.9 else App.Vector(0, 1, 0)
    a = normal.cross(ref).normalize()
    b = normal.cross(a).normalize()
    c = [point + a * x * size + b * y * size for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return Part.Face(Part.makePolygon([*c, c[0]])).extrude(normal * size)


def _neighbours(shape, face):
    """[(edge of the face, the other face on it)]"""
    out = []
    for e in face.Edges:
        for f in shape.ancestorsOfType(e, Part.Face):
            if not f.isSame(face):
                out.append((e, f))
    return out


def _square(face, edge, n):
    """Whether the neighbour runs square to the moved plane all along the edge (n is that plane's normal)."""
    if kind(face) == "Plane":
        return abs(App.Vector(plane_of(face).Axis).normalize().dot(n)) < 1e-6
    if kind(face) == "Cylinder":
        return App.Vector(face.Surface.Axis).normalize().cross(n).Length < 1e-6
    a, b = edge.FirstParameter, edge.LastParameter
    for k in range(5):
        try:
            u, v = face.Surface.parameter(edge.valueAt(a + (b - a) * k / 4))
            if abs(face.normalAt(u, v).normalize().dot(n)) > 1e-5:
                return False
        except Exception:
            return False
    return type(face.Surface).__name__ == "SurfaceOfExtrusion"


def _wire_region(shape, face, wire, n, point, normal, size, name):
    """The solid between the wire on the face and the moved plane (point, normal), its sides on the faces that
    meet the wire; and how far it reaches along n (+ out of the part, - into it)."""
    edges = {e.hashCode(): e for e in wire.Edges}
    sides = [(e, f) for e, f in _neighbours(shape, face) if e.hashCode() in edges]
    if all(_square(f, e, n) for e, f in sides):
        # swept square to the face: any outline, cut off at the moved plane
        flat = Part.Face(Part.Wire(Part.__sortEdges__(wire.Edges)))
        pieces = []
        for direction, side in ((n, normal * -1.0), (n * -1.0, normal)):
            swept = flat.extrude(direction * size)
            piece = swept.common(_half_space(point, side, 4 * size))
            pieces.append(piece if not piece.isNull() and piece.Volume > 1e-9 else None)
        return pieces
    odd = next((f for e, f in sides if kind(f) != "Plane"), None)
    if odd is not None or any(type(e.Curve).__name__ != "Line" for e in wire.Edges):
        what = describe(shape, odd) if odd is not None else "a curved edge"
        raise ValueError(f"{name}: {what} next to the selected face cannot be extended to follow it; "
                         "Pull Face leaves the faces around alone")
    corners = [v.Point for v in wire.OrderedVertexes]
    moved = []
    for i, c in enumerate(corners):
        planes = [plane_of(f) for e, f in sides if any((v.Point - c).Length < LINEAR for v in e.Vertexes)]
        d = None
        for a in planes:
            for b in planes:
                cross = App.Vector(a.Axis).cross(App.Vector(b.Axis))
                if cross.Length > 1e-6:
                    d = cross.normalize()
        if d is None:                                     # one plane on both sides of the corner: square to the edge
            along = corners[(i + 1) % len(corners)] - c
            d = App.Vector(planes[0].Axis).cross(along).normalize()
        fall = d.dot(normal)
        if abs(fall) < 1e-9:
            raise ValueError(f"{name}: a face next to the selected one never meets the new position")
        moved.append(c + d * ((point - c).dot(normal) / fall))
    rise = [(m - c).dot(n) for m, c in zip(moved, corners)]
    if min(rise) < -LINEAR and max(rise) > LINEAR:
        return _split_region(corners, moved, rise)
    solid = _prismatoid(corners, moved)
    _check_reach(shape, face, corners, moved, rise, name)
    return [solid, None] if max(rise) > LINEAR else [None, solid]


def _check_reach(shape, face, corners, moved, rise, name):
    """Going into the part, the moved plane must still meet the same neighbours: not past the end of their edges."""
    inner = {e.hashCode() for e in face.Edges}
    for c, m, r in zip(corners, moved, rise):
        if r >= -LINEAR:
            continue
        for e in shape.Edges:
            if e.hashCode() in inner or type(e.Curve).__name__ != "Line":
                continue
            ends = [v.Point for v in e.Vertexes]
            if len(ends) == 2 and min((p - c).Length for p in ends) < LINEAR:
                along = (ends[1] - ends[0]).normalize()
                if along.cross((m - c).normalize()).Length < 1e-4 and (m - c).Length > e.Length - LINEAR:
                    raise ValueError(f"{name}: farther than the faces next to the selected one reach")


def _face_of(points):
    clean = [p for i, p in enumerate(points) if (p - points[i - 1]).Length > LINEAR / 10]
    return Part.Face(Part.makePolygon([*clean, clean[0]])) if len(clean) > 2 else None


def _prismatoid(bottom, top):
    faces = [_face_of(bottom), _face_of(top)]
    n = len(bottom)
    for i in range(n):
        j = (i + 1) % n
        quad = [bottom[i], bottom[j], top[j], top[i]]
        if (top[i] - bottom[i]).Length < LINEAR and (top[j] - bottom[j]).Length < LINEAR:
            continue
        faces.append(_face_of(quad))
    shell = Part.Shell([f for f in faces if f is not None])
    shell.sewShape()
    solid = Part.Solid(shell)
    if solid.Volume < 0:
        solid.reverse()
    return solid


def _split_region(corners, moved, rise):
    """The new plane crosses the face: one part of the region is added, the other removed."""
    out = []
    for sign in (1, -1):
        low, high = [], []
        n = len(corners)
        for i in range(n):
            j = (i + 1) % n
            if sign * rise[i] >= 0:
                low.append(corners[i])
                high.append(moved[i])
            if rise[i] * rise[j] < 0:                      # where the two planes cross along this edge
                t = rise[i] / (rise[i] - rise[j])
                p = corners[i] + (corners[j] - corners[i]) * t
                low.append(p)
                high.append(p)
        out.append(_prismatoid(low, high) if len(low) > 2 else None)
    return out


def move_plane(shape, face, point, normal, name="Move Face"):
    """The solid with a planar face brought to the plane (point, normal), the faces around it following."""
    if kind(face) != "Plane":
        raise ValueError(f"{name}: {describe(shape, face)} is not planar")
    p0, n = outward(shape, face)
    normal = App.Vector(normal).normalize()
    if abs(normal.dot(n)) < 1e-3:
        raise ValueError(f"{name}: the new position stands square to the selected face")
    if normal.dot(n) < 0:
        normal = normal * -1.0
    if normal.cross(n).Length < ANGULAR and abs((App.Vector(point) - p0).dot(n)) < TOL:
        return shape.copy()
    planes = with_planes(shape)
    if planes is not shape:
        shape, face = planes, _again(planes, face, name)
    diag = shape.BoundBox.DiagonalLength
    size = 2 * diag + 2 * max(abs((App.Vector(point) - v.Point).dot(normal) / normal.dot(n)) for v in face.Vertexes)
    outer = face.OuterWire
    add, remove = _wire_region(shape, face, outer, n, point, normal, size, name)
    for wire in face.Wires:                     # a hole stays open as the face moves out, a boss stays as it moves in
        if wire.isSame(outer):
            continue
        more, less = _wire_region(shape, face, wire, n, point, normal, size, name)
        add = add.cut(more) if add is not None and more is not None else add
        remove = remove.cut(less) if remove is not None and less is not None else remove
    result = shape
    if add is not None:
        result = result.fuse(add)
    if remove is not None:
        result = result.cut(remove)
    return checked(result, name, solids=len(shape.Solids))


# ------------------------------------------------------------------ the commands
def pull(shape, faces, distance, vector=None):
    """Pull Face: sweep the faces along their normals, or along one vector; the faces around stay."""
    if not faces:
        raise ValueError("Pull Face: select a planar face")
    if abs(distance) < TOL:
        raise ValueError("Pull Face: the distance is zero")
    result = shape
    for face in faces:
        if kind(face) != "Plane":
            raise ValueError(f"Pull Face: {describe(shape, face)} is not planar; Offset Region takes curved faces")
        current = face if result is shape else _again(result, face, "Pull Face")
        _p, n = outward(result, current)
        way = n if vector is None else App.Vector(vector).normalize()
        across = way.dot(n)
        if abs(across) < 1e-6:
            raise ValueError("Pull Face: the vector lies in the selected face")
        travel = way * distance
        prism = current.extrude(travel)
        result = result.fuse(prism) if across * distance > 0 else result.cut(prism)
        result = checked(result, "Pull Face", solids=len(shape.Solids))
    return result


def offset_region(shape, faces, distance):
    """Offset Region: the faces go out (+) or in (-) by the distance, the faces around them follow."""
    if not faces:
        raise ValueError("Offset Region: select a face")
    if abs(distance) < TOL:
        raise ValueError("Offset Region: the distance is zero")
    result = shape
    for face in faces:
        current = face if result is shape else _again(result, face, "Offset Region")
        if kind(current) == "Plane":
            p, n = outward(result, current)
            result = move_plane(result, current, p + n * distance, n, "Offset Region")
        elif kind(current) == "Cylinder" and _full(current):
            change = -distance if is_hole(result, current) else distance
            result = resize_cylinder(result, current, 2 * (current.Surface.Radius + change), "Offset Region")
        else:
            thick = current.makeOffsetShape(distance, 1e-3, fill=True)
            result = checked(result.fuse(thick) if distance > 0 else result.cut(thick), "Offset Region",
                             solids=len(shape.Solids))
    return result


def replace_face(shape, faces, target, offset=0.0):
    """Replace Face: each selected planar face goes to the target's plane (target: a face, or (point, normal))."""
    if isinstance(target, tuple):
        point, normal = App.Vector(target[0]), App.Vector(target[1]).normalize()
    else:
        if kind(target) != "Plane":
            raise ValueError("Replace Face: the replacement must be a planar face or a datum plane")
        point, u, v = point_on(target)
        normal = target.normalAt(u, v).normalize()
    result = shape
    for face in faces:
        current = face if result is shape else _again(result, face, "Replace Face")
        _p, n = outward(result, current)
        way = normal if normal.dot(n) >= 0 else normal * -1.0
        result = move_plane(result, current, point + way * offset, way, "Replace Face")
    return result


def _full(face):
    u0, u1, _v0, _v1 = face.ParameterRange
    return kind(face) == "Cylinder" and abs(u1 - u0) > 2 * math.pi - 1e-6


def cylinder_walls(shape, face):
    """The faces of the same cylinder that touch: CAD systems split a hole's wall into two halves."""
    walls, grown = [face], True
    while grown:
        grown = False
        for f in shape.Faces:
            if any(f.isSame(w) for w in walls) or kind(f) != "Cylinder" or not _same_surface(face, f):
                continue
            if any(e.isSame(g) for w in walls for e in w.Edges for g in f.Edges):
                walls.append(f)
                grown = True
    return walls


def _ends(shape, walls):
    """[(axial position, slope, open)] of a cylinder's two ends. slope: how far the end runs along the axis per
    unit of radius (0 for a square end). open: no material beyond (a blind hole's floor or a boss's top is closed)."""
    s = walls[0].Surface
    axis = App.Vector(s.Axis).normalize()
    seams = []
    ends = []
    for w in walls:
        for e in w.Edges:
            if type(e.Curve).__name__ == "Line" and e.Curve.Direction.cross(axis).Length < 1e-6:
                seams.append(e)
                continue
            a, b = e.FirstParameter, e.LastParameter
            t = [(e.valueAt(a + (b - a) * k / 24) - s.Center).dot(axis) for k in range(25)]
            ends.append((min(t), max(t)))
    if not ends:
        raise ValueError("the cylinder has no ends")
    middle = (min(a for a, _b in ends) + max(b for _a, b in ends)) / 2
    out = []
    for side in (-1, 1):
        part = [(a, b) for a, b in ends if ((a + b) / 2 - middle) * side > 0] or ends
        lo, hi = min(a for a, _b in part), max(b for _a, b in part)
        out.append(((lo + hi) / 2, (hi - lo) / (2 * s.Radius)))
    return axis, out


def _cap(shape, walls, axis, at, slope):
    """The planar face closing the cylinder at this end (a blind hole's floor, a boss's top), or None."""
    s = walls[0].Surface
    for f in shape.Faces:
        if kind(f) != "Plane" or len(f.Wires) != 1 or slope > 1e-6:
            continue
        if abs((f.CenterOfMass - s.Center).dot(axis) - at) < LINEAR \
                and App.Vector(plane_of(f).Axis).cross(axis).Length < 1e-6 \
                and abs(f.Area - math.pi * s.Radius ** 2) < 1e-3 * f.Area + LINEAR:
            return f
    return None


def _cylinder(shape, walls, radius, shift=None):
    """A cylinder of this radius over the walls' length, reaching past the ends that are open; and the caps."""
    s = walls[0].Surface
    axis, ends = _ends(shape, walls)
    caps, at = [], []
    for side, (t, slope) in zip((-1, 1), ends):
        cap = _cap(shape, walls, axis, t, slope)
        if cap is not None:
            caps.append(cap)
            at.append(t)
        else:
            move = shift.Length if shift is not None else 0.0
            at.append(t + side * (slope * (radius + move) + step(shape)))
    base = App.Vector(s.Center) + axis * at[0]
    if shift is not None:
        base = base + shift
    return Part.makeCylinder(radius, at[1] - at[0], base, axis), caps


def _without(shape, faces, name):
    """The solid with these faces removed, the ones around grown over the gap."""
    try:
        healed = shape.defeaturing(faces)
    except Exception as e:
        raise ValueError(f"{name}: the faces around cannot close the gap ({e})")
    if healed.isNull() or not healed.Solids or not healed.isValid() or len(healed.Faces) >= len(shape.Faces):
        raise ValueError(f"{name}: the faces around cannot close the gap")
    return healed


def resize_cylinder(shape, face, diameter, name="Resize Face"):
    """A hole or a boss to another diameter."""
    if kind(face) != "Cylinder":
        raise ValueError(f"{name}: {describe(shape, face)} is not cylindrical")
    if diameter <= TOL:
        raise ValueError(f"{name}: the diameter must be positive")
    old, new = face.Surface.Radius, diameter / 2
    walls = cylinder_walls(shape, face)
    if sum(w.ParameterRange[1] - w.ParameterRange[0] for w in walls) < 2 * math.pi - 1e-6:
        raise ValueError(f"{name}: this is part of a cylinder; Resize Blend changes a blend's radius")
    if abs(new - old) < TOL / 10:
        return shape.copy()
    hole = is_hole(shape, face)
    tool, caps = _cylinder(shape, walls, new)
    grows = new > old
    if hole and grows:
        result = shape.cut(tool)
    elif not hole and grows:
        axis, ends = _ends(shape, walls)
        if any(slope > 1e-6 for _t, slope in ends):
            raise ValueError(f"{name}: a boss standing on a slanted face cannot be enlarged")
        s = face.Surface
        result = shape.fuse(Part.makeCylinder(new, ends[1][0] - ends[0][0],
                                              App.Vector(s.Center) + axis * ends[0][0], axis))
    elif hole:
        try:                                    # fill the hole, drill the smaller one: right at slanted ends too
            result = _without(shape, walls + caps, name).cut(tool)
        except ValueError:                      # a counterbore's bore: fill it with a sleeve
            result = shape.fuse(_sleeve(shape, walls, new, old, name))
    else:
        result = shape.cut(_sleeve(shape, walls, new, old, name))
    return checked(result, name, solids=len(shape.Solids))


def _sleeve(shape, walls, inner, outer, name):
    s = walls[0].Surface
    axis, ends = _ends(shape, walls)
    if any(slope > 1e-6 for _t, slope in ends):
        raise ValueError(f"{name}: this cylinder ends on a slanted face next to another feature")
    base, height = App.Vector(s.Center) + axis * ends[0][0], ends[1][0] - ends[0][0]
    return Part.makeCylinder(outer, height, base, axis).cut(Part.makeCylinder(inner, height, base, axis))


def blend_chain(shape, face):
    """The blend faces that run on smoothly from this one with the same radius."""
    def radius(f):
        s = f.Surface
        return {"Cylinder": lambda: s.Radius, "Toroid": lambda: s.MinorRadius,
                "Sphere": lambda: s.Radius}.get(type(s).__name__, lambda: None)()
    want, chain, grown = radius(face), [face], True
    while grown:
        grown = False
        for f in shape.Faces:
            r = radius(f)
            if r is None or abs(r - want) > LINEAR or any(f.isSame(c) for c in chain):
                continue
            if any(e.isSame(g) for c in chain for e in c.Edges for g in f.Edges):
                chain.append(f)
                grown = True
    return chain


def resize_blend(shape, face, radius, name="Resize Blend"):
    """An edge blend to another radius: the whole smooth chain the face belongs to."""
    if kind(face) not in ("Cylinder", "Toroid", "Sphere") or _full(face):
        raise ValueError(f"{name}: {describe(shape, face)} is not an edge blend")
    if radius <= TOL:
        raise ValueError(f"{name}: the radius must be positive")
    sharp = None
    for faces in (blend_chain(shape, face), [face]):
        try:
            sharp = _without(shape, faces, name)
            break
        except ValueError:
            continue
    if sharp is None:
        raise ValueError(f"{name}: the blend cannot be removed: the faces around it do not meet")
    new = [e for e in sharp.Edges if not any(_same_curve(e, o) for o in shape.Edges)]
    near = [e for e in new if any(e.distToShape(f)[0] < 3 * max(_blend_reach(f), LINEAR) for f in faces)]
    if not near:
        raise ValueError(f"{name}: the edge under the blend was not found")
    try:
        result = sharp.makeFillet(radius, near)
    except Exception:
        raise ValueError(f"{name}: a radius of {radius:g} mm does not fit here")
    return checked(result, name, solids=len(shape.Solids))


def _blend_reach(face):
    s = face.Surface
    return getattr(s, "MinorRadius", None) or s.Radius


def delete_faces(shape, faces, name="Delete Face"):
    """Remove a hole, a pocket, a boss, a blend: the faces around grow over the gap."""
    if not faces:
        raise ValueError(f"{name}: select the faces to remove")
    return checked(_without(shape, faces, name), name, solids=len(shape.Solids))


def move_faces(shape, faces, placement, name="Move Face"):
    """Move Face: a planar face to its moved plane; a hole, a pocket or a boss (all its faces) to its new place."""
    if not faces:
        raise ValueError(f"{name}: select a face")
    if placement.isIdentity():
        return shape.copy()
    if all(kind(f) == "Plane" for f in faces) and not _is_feature(shape, faces):
        result = shape
        for face in faces:
            current = face if result is shape else _again(result, face, name)
            p, n = outward(result, current)
            result = move_plane(result, current, placement.multVec(p), placement.Rotation.multVec(n), name)
        return result
    faces = list(faces)
    if len(faces) == 1 and kind(faces[0]) == "Cylinder":
        faces = cylinder_walls(shape, faces[0])
        if placement.Rotation.Angle < 1e-9 and _is_round(faces):
            return _move_cylinder(shape, faces, placement.Base, name)
    healed = _without(shape, faces, name)
    added, cut = shape.cut(healed), healed.cut(shape)
    result = healed
    if cut.Solids:
        result = result.cut(cut.transformed(placement.toMatrix(), True))
    if added.Solids:
        result = result.fuse(added.transformed(placement.toMatrix(), True))
    return checked(result, name, solids=len(shape.Solids))


def _is_round(walls):
    return sum(w.ParameterRange[1] - w.ParameterRange[0] for w in walls) > 2 * math.pi - 1e-6


def _is_feature(shape, faces):
    """Whether planar faces make up a closed pocket or boss (more than one, touching), not separate faces."""
    if len(faces) < 3:
        return False
    try:
        _without(shape, faces, "")
        return True
    except ValueError:
        return False


def _move_cylinder(shape, walls, shift, name):
    s = walls[0].Surface
    axis = App.Vector(s.Axis).normalize()
    hole = is_hole(shape, walls[0])
    across = shift - axis * shift.dot(axis)
    tool, caps = _cylinder(shape, walls, s.Radius, across)
    healed = _without(shape, walls + caps, name)
    if hole:
        return checked(healed.cut(tool), name, solids=len(shape.Solids))
    boss = shape.cut(healed)
    boss.translate(across)
    return checked(healed.fuse(boss), name, solids=len(shape.Solids))


def coaxial_shift(face, target):
    """How a cylinder has to move, square to its axis, to share the target's axis."""
    a, b = App.Vector(face.Surface.Axis).normalize(), App.Vector(target.Surface.Axis).normalize()
    if a.cross(b).Length > math.sin(math.radians(0.01)):
        raise ValueError("Make Coaxial: the two axes are not parallel")
    d = App.Vector(target.Surface.Center) - App.Vector(face.Surface.Center)
    return d - a * d.dot(a)


def make_coaxial(shape, face, target):
    if kind(face) != "Cylinder" or kind(target) != "Cylinder":
        raise ValueError("Make Coaxial: select two cylindrical faces")
    shift = coaxial_shift(face, target)
    if shift.Length < TOL:
        return shape.copy()
    return _move_cylinder(shape, cylinder_walls(shape, face), shift, "Make Coaxial")


def make_coplanar(shape, face, target, offset=0.0):
    if kind(face) != "Plane":
        raise ValueError(f"Make Coplanar: {describe(shape, face)} is not planar")
    try:
        return replace_face(shape, [face], target, offset)
    except ValueError as e:
        raise ValueError(str(e).replace("Replace Face", "Make Coplanar"))
