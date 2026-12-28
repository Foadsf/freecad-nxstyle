# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD shapes as the bodies that ``xt_write`` puts into Parasolid files.

OpenCASCADE and Parasolid cut up the same solid differently:

- OpenCASCADE gives a cylinder a seam and a sphere poles; Parasolid has neither, so these
  edges go, and the loops of the face are joined or parted as that demands.
- An edge of Parasolid lies on its faces to 1e-8 m.  Where an edge of the shape does not,
  it becomes a tolerant edge: a width, and one curve in the parameters of each face.
- Planes, cylinders, cones, spheres and tori stay what they are, extrusions too.  All other
  surfaces become B-spline surfaces.

What Parasolid does not allow raises ``xt_write.XTWriteError``; nothing is left out in silence.
"""

from __future__ import annotations

import math

import FreeCAD as App
import Part

from . import xt_geom as G, xt_write as X
from .xt_write import XTWriteError

M = 0.001                   # metres in a millimetre
CLOSE = 5e-9                # metres: nearer than this counts as lying on it
SPACE = 500.0               # metres: Parasolid's world reaches this far from the origin
FAR = 10.0                  # metres: NX puts some axes at the edge of that world; they come nearer to their face
BEND = 1e-3                 # radians: a sharper turn than this is a corner


def _m(v) -> tuple:
    return v.x * M, v.y * M, v.z * M


def _way(v) -> tuple:
    return G.unit((v.x, v.y, v.z))


# ------------------------------------------------------------------ surfaces

class _Round:
    """The analytic surfaces: a frame, and for each kind how far a point is and which parameters it has."""

    periods, low = (math.tau, 0.0), (0.0, 0.0)

    def __init__(self, origin, axis, across) -> None:
        self.o, self.a = origin, axis
        self.x = G.unit(G.along(across, axis, -G.dot(across, axis)))
        self.y = G.cross(axis, self.x)

    def _polar(self, p):
        rel = G.sub(p, self.o)
        x, y = G.dot(rel, self.x), G.dot(rel, self.y)
        return math.hypot(x, y), math.atan2(y, x), G.dot(rel, self.a)

    def _around(self, u, r, h):
        return G.along(G.along(G.along(self.o, self.x, r * math.cos(u)), self.y, r * math.sin(u)), self.a, h)

    def _angle(self, r, u, near):
        """The angle, continued from the last one; on the axis it is that of the neighbour."""
        if near is None:
            return u % math.tau
        if r < 1e-9:
            return near[0]
        return near[0] + math.remainder(u - near[0], math.tau)


class _Plane(_Round):
    periods = (0.0, 0.0)

    def __init__(self, origin, normal, across):
        super().__init__(origin, normal, across)
        self.made = X.Surface(X.PLANE, {"pvec": origin, "normal": normal, "x_axis": self.x})

    def gap(self, p):
        return abs(G.dot(G.sub(p, self.o), self.a))

    def normal(self, p):
        return self.a

    def uv(self, p, near=None):
        rel = G.sub(p, self.o)
        return G.dot(rel, self.x), G.dot(rel, self.y)

    def at(self, u, v):
        return G.along(G.along(self.o, self.x, u), self.y, v)


class _Cylinder(_Round):
    def __init__(self, origin, axis, across, radius):
        super().__init__(origin, axis, across)
        self.r = radius
        self.made = X.Surface(X.CYLINDER, {"pvec": origin, "axis": axis, "radius": radius, "x_axis": self.x})

    def gap(self, p):
        return abs(self._polar(p)[0] - self.r)

    def normal(self, p):
        rel = G.sub(p, self.o)
        return G.unit(G.along(rel, self.a, -G.dot(rel, self.a)))

    def uv(self, p, near=None):
        r, u, h = self._polar(p)
        return self._angle(r, u, near), h

    def at(self, u, v):
        return self._around(u, self.r, v)


class _Cone(_Round):
    """The half of a cone that opens along ``axis``."""

    def __init__(self, apex, axis, across, half, height):
        super().__init__(G.along(apex, axis, height), axis, across)
        self.apex, self.r, self.s, self.c = apex, height * math.tan(half), math.sin(half), math.cos(half)
        self.made = X.Surface(X.CONE, {"pvec": self.o, "axis": axis, "radius": self.r, "sin_half_angle": self.s,
                                       "cos_half_angle": self.c, "x_axis": self.x})

    def gap(self, p):
        r, _u, h = self._polar(p)
        return abs((r - self.r) * self.c - h * self.s)

    def normal(self, p):
        _r, u, _h = self._polar(p)
        out = G.add(G.mul(self.x, math.cos(u)), G.mul(self.y, math.sin(u)))
        return G.sub(G.mul(out, self.c), G.mul(self.a, self.s))

    def uv(self, p, near=None):
        r, u, h = self._polar(p)
        return self._angle(r, u, near), h

    def at(self, u, v):
        return self._around(u, self.r + v * self.s / self.c, v)


class _Torus(_Round):
    """Also the sphere, with ``major`` 0."""

    def __init__(self, centre, axis, across, major, minor):
        super().__init__(centre, axis, across)
        self.major, self.minor = major, minor
        if major:
            self.periods = (math.tau, math.tau)
            self.made = X.Surface(X.TORUS, {"centre": centre, "axis": axis, "major_radius": major, "minor_radius": minor,
                                            "x_axis": self.x})
        else:
            self.made = X.Surface(X.SPHERE, {"centre": centre, "radius": minor, "axis": axis, "x_axis": self.x})

    def gap(self, p):
        r, _u, h = self._polar(p)
        return abs(math.hypot(r - self.major, h) - self.minor)

    def normal(self, p):
        r, u, h = self._polar(p)
        out = G.add(G.mul(self.x, math.cos(u)), G.mul(self.y, math.sin(u)))
        return G.unit(G.add(G.mul(out, r - self.major), G.mul(self.a, h)))

    def uv(self, p, near=None):
        r, u, h = self._polar(p)
        v = math.atan2(h, r - self.major)
        if near is not None and self.major:
            v = near[1] + math.remainder(v - near[1], math.tau)
        return self._angle(r, u, near), v

    def at(self, u, v):
        return self._around(u, self.major + self.minor * math.cos(v), self.minor * math.sin(v))


class _Free:
    """B-spline surfaces and extrusions, by a search for the nearest point."""

    guess = None

    def _foot(self, p, near=None):
        start = self._start(near if near is not None else self.guess)
        got = self._search(p, start)
        if start is not None and (got is None or G.dist(got[0], p) > 1e-5):
            again = self._search(p, None)
            if got is None or again is not None and G.dist(again[0], p) < G.dist(got[0], p):
                got = again
        if got is None:
            raise G.GeometryError("a point has no nearest point on a spline surface")
        return got

    def _search(self, p, start):
        try:
            return self.surface.foot(p, start)
        except G.GeometryError:
            return self._pole(p)

    @staticmethod
    def _pole(p):
        return None

    def gap(self, p):
        foot = self._foot(p)
        self.guess = self._parameters(foot, p)
        return G.dist(foot[0], p)

    def normal(self, p):
        return self._foot(p)[1]

    def uv(self, p, near=None):
        got = list(self._parameters(self._foot(p, near), p))
        if near is not None:
            for i, period in enumerate(self.periods):
                if period:
                    got[i] = near[i] + math.remainder(got[i] - near[i], period)
        return tuple(got)


class _Spline(_Free):
    def __init__(self, s, used, name):
        """``s`` is a FreeCAD BSplineSurface, ``used`` the part of it that the face covers."""
        whole, s = s, s.copy()
        for flag, off in ((s.isUPeriodic, s.setUNotPeriodic), (s.isVPeriodic, s.setVNotPeriodic)):
            if flag():
                off()
        shut = _shut(s)
        if None in shut or _corners(s):
            # a corner outside the face does no harm once that piece is gone
            u0, u1, v0, v1 = s.bounds()
            s = whole.copy()            # still periodic, so that a piece may reach over the seam
            u = used[:2] if s.isUPeriodic() else (max(u0, used[0]), min(u1, used[1]))
            v = used[2:] if s.isVPeriodic() else (max(v0, used[2]), min(v1, used[3]))
            s.segment(*u, *v)
            for flag, off in ((s.isUPeriodic, s.setUNotPeriodic), (s.isVPeriodic, s.setVNotPeriodic)):
                if flag():
                    off()
            shut = _shut(s)
            if None in shut or _corners(s):
                raise XTWriteError(f"{name} has a sharp corner inside; Parasolid wants two faces there")
        poles, weights = s.getPoles(), s.getWeights()
        rational = any(abs(w - weights[0][0]) > 1e-14 * abs(weights[0][0]) for row in weights for w in row)
        rows = [[(*_m(p), w) if rational else _m(p) for p, w in zip(*pair)] for pair in zip(poles, weights)]
        grid = X.Grid(s.UDegree, s.VDegree, rows, s.getUKnots(), s.getUMultiplicities(), s.getVKnots(), s.getVMultiplicities(),
                      rational, *shut)
        self.made = X.Surface(X.B_SURFACE, grid=grid)
        self.surface = G.BSurface(
            s.UDegree, s.VDegree, [[_homogeneous(p, rational) for p in row] for row in rows],
            G.full_knots(grid.u_knots, grid.u_mults), G.full_knots(grid.v_knots, grid.v_mults), *shut)
        self.shape = s
        u0, u1, v0, v1 = s.bounds()
        self.periods, self.low = (u1 - u0 if shut[0] else 0.0, v1 - v0 if shut[1] else 0.0), (u0, v0)

    @staticmethod
    def _start(near):
        return near

    @staticmethod
    def _parameters(foot, _p):
        return foot[2]

    def _pole(self, p):
        """Where a side of the patch shrinks to a point there is no normal, and the search fails."""
        us, vs, _places = self.surface._grid()
        ends = [(u, v) for u in (us[0], us[-1]) for v in vs] + [(u, v) for u in us for v in (vs[0], vs[-1])]
        best = min(ends, key=lambda e: G.dist(self.at(*e), p))
        if G.dist(self.at(*best), p) < 1e-6:
            return self.at(*best), None, best
        try:                            # beside a pole, or past the end of the patch
            best = self.shape.parameter(App.Vector(*(v / M for v in p)))
        except Exception:
            return None
        return self.at(*best), None, best

    def uv(self, p, near=None):
        u, v = super().uv(p, near)
        if near is not None:
            _p, du, dv = self.surface.evaluate(u, v)
            u0, u1, v0, v1 = self.surface.box
            # at a pole one parameter means nothing: it is that of the neighbour
            if G.norm(du) * (u1 - u0) < 1e-8:
                u = near[0]
            if G.norm(dv) * (v1 - v0) < 1e-8:
                v = near[1]
        return u, v

    def at(self, u, v):
        return self.surface.evaluate(u, v)[0]


class _Extruded(_Free):
    def __init__(self, section, direction, name):
        """``section`` is a FreeCAD BSplineCurve."""
        flat = _spline(section)
        turns = _turns(section)
        flat.closed = section.StartPoint.distanceToPoint(section.EndPoint) < CLOSE / M
        if turns or flat.closed and _turn(section, section.LastParameter, section.FirstParameter) > BEND:
            raise XTWriteError(f"{name} has a sharp corner inside; Parasolid wants two faces there")
        self.d = direction
        self.made = X.Surface(X.SWEPT, {"sweep": direction}, section=X.Curve(X.B_CURVE, spline=flat))
        self.section = G.Spline(flat.degree, [_homogeneous(p, flat.rational) for p in flat.poles],
                                G.full_knots(flat.knots, flat.mults), flat.rational, flat.closed)
        self.surface = G.Extruded(self.section, direction)
        self.periods, self.low = (flat.knots[-1] - flat.knots[0] if flat.closed else 0.0, 0.0), (flat.knots[0], 0.0)

    @staticmethod
    def _start(near):
        return near[0] if near is not None else None

    def _parameters(self, foot, p):
        return foot[2], G.dot(G.sub(p, self.section.value(foot[2])), self.d)

    def at(self, u, v):
        if self.periods[0]:
            u = self.section.low + (u - self.section.low) % self.periods[0]
        return G.along(self.section.value(u), self.d, v)


def _homogeneous(p, rational) -> tuple:
    return (*(v * p[3] for v in p[:3]), p[3]) if rational else (*p, 1.0)


def _shut(s) -> list:
    """Per direction: open (False), closed and smooth (True), or closed with a corner (None)."""
    u0, u1, v0, v1 = s.bounds()
    out = []
    steps = [i / 16 for i in range(17)]
    for places in ([((u0, w), (u1, w)) for w in (v0 + (v1 - v0) * i for i in steps)],
                   [((w, v0), (w, v1)) for w in (u0 + (u1 - u0) * i for i in steps)]):
        if any(s.value(*a).distanceToPoint(s.value(*b)) > CLOSE / M for a, b in places):
            out.append(False)
            continue
        out.append(True if all(_same_way(s, a, b) for a, b in places) else None)
    return out


def _same_way(s, a, b) -> bool:
    try:
        return s.normal(*a).getAngle(s.normal(*b)) < BEND
    except Exception:
        return True             # a pole has no normal


def _corners(s) -> bool:
    """Whether the surface has a sharp corner along one of its knots."""
    u0, u1, v0, v1 = s.bounds()
    for along, knots, mults, degree, (low, high), (a, b) in (
            (0, s.getUKnots(), s.getUMultiplicities(), s.UDegree, (u0, u1), (v0, v1)),
            (1, s.getVKnots(), s.getVMultiplicities(), s.VDegree, (v0, v1), (u0, u1))):
        for k, m in list(zip(knots, mults))[1:-1]:
            if m < degree:
                continue
            step = 1e-7 * (high - low)
            for i in range(9):
                w = a + (b - a) * (i + 0.5) / 9
                one, two = ((k - step, w), (k + step, w)) if along == 0 else ((w, k - step), (w, k + step))
                try:
                    if s.normal(*one).getAngle(s.normal(*two)) > BEND:
                        return True
                except Exception:
                    continue
    return False


def _surface(face, name):
    """The surface of a face as Parasolid keeps it."""
    s = face.Surface
    kind = type(s).__name__
    if kind == "Plane":
        origin = s.value(0, 0)
        at, axis = _m(origin), _way(s.Axis)
        rel = G.sub(_middle(face), at)
        if G.norm(rel) > FAR:
            at = G.along(G.add(at, rel), axis, -G.dot(rel, axis))
        return _Plane(at, axis, _way(s.value(1, 0) - origin))
    if kind == "Cylinder":
        at, axis = _m(s.Center), _way(s.Axis)
        height = G.dot(G.sub(_middle(face), at), axis)
        if abs(height) > FAR:
            at = G.along(at, axis, height)
        return _Cylinder(at, axis, _way(s.value(0, 0) - s.Center), s.Radius * M)
    if kind == "Sphere":
        axis = _way(s.Axis)
        return _Torus(_within(_m(s.Center), name), axis, _across(axis), 0.0, s.Radius * M)
    if kind == "Toroid" and s.MajorRadius > s.MinorRadius * (1 + 1e-9):
        axis = _way(s.Axis)
        return _Torus(_within(_m(s.Center), name), axis, _across(axis), s.MajorRadius * M, s.MinorRadius * M)
    if kind == "Cone":
        apex, axis, half = _m(s.Apex), _way(s.Axis), abs(s.SemiAngle)
        heights = [G.dot(G.sub(_m(p), apex), axis) for e in face.Edges if not e.Degenerated for p in _along(e, 9)]
        low, high = min(heights), max(heights)
        if low < -1e-7 and high > 1e-7:
            raise XTWriteError(f"{name} crosses the tip of its cone")
        if high <= 1e-7:
            axis, low, high = G.mul(axis, -1.0), -high, -low
        return _Cone(apex, axis, _across(axis), half, high)
    used = face.ParameterRange
    if kind == "SurfaceOfExtrusion":
        basis, way = s.BasisCurve, _way(s.Direction)
        if type(basis).__name__ in ("Line", "LineSegment"):
            origin, on = basis.value(0), _way(basis.value(1) - basis.value(0))
            return _Plane(_m(origin), G.unit(G.cross(on, way)), on)
        section, height = _as_spline(basis, used[0], used[1]), (used[2] + used[3]) / 2
        if abs(height) * M > FAR:
            section = section.copy()
            section.translate(s.Direction.normalize() * height)
        return _Extruded(section, way, name)
    if kind != "BSplineSurface":
        # exact for revolutions and Bezier patches; offsets are fitted, and the edges take up the difference
        made = [f for f in face.toNurbs().Faces if type(f.Surface).__name__ == "BSplineSurface"]
        if len(made) != 1:
            raise XTWriteError(f"{name} is a {kind}, which cannot be written")
        s, used = made[0].Surface, made[0].ParameterRange
    return _Spline(s, used, name)


def _within(centre, name) -> tuple:
    if max(map(abs, centre)) > SPACE:
        raise XTWriteError(f"the centre of {name} is more than 500 m from the origin, which is as far as Parasolid goes")
    return centre


def _middle(face) -> tuple:
    u0, u1, v0, v1 = face.ParameterRange
    return _m(face.valueAt((u0 + u1) / 2, (v0 + v1) / 2))


def _across(axis) -> tuple:
    """Any direction square to an axis."""
    least = min(range(3), key=lambda i: abs(axis[i]))
    e = tuple(1.0 if i == least else 0.0 for i in range(3))
    return G.unit(G.along(e, axis, -G.dot(e, axis)))


def _along(edge, count):
    low, high = edge.ParameterRange
    return [edge.valueAt(low + (high - low) * i / (count - 1)) for i in range(count)]


# ------------------------------------------------------------------ curves

def _as_spline(curve, low, high):
    """A piece of any curve as a B-spline; conics are exact as rational ones."""
    if type(curve).__name__ == "BSplineCurve":
        curve = curve.copy()
        whole = abs(low - curve.FirstParameter) < 1e-12 and abs(high - curve.LastParameter) < 1e-12
        if curve.isPeriodic() and whole:
            curve.setNotPeriodic()
        elif not whole:
            curve.segment(low, high)
        return curve
    try:
        return curve.toNurbs(low, high)
    except Exception:
        return curve.toBSpline(low, high)


def _spline(curve) -> X.Spline:
    weights = curve.getWeights()
    rational = any(abs(w - weights[0]) > 1e-14 * abs(weights[0]) for w in weights)
    poles = [(*_m(p), w) if rational else _m(p) for p, w in zip(curve.getPoles(), weights)]
    return X.Spline(curve.Degree, poles, curve.getKnots(), curve.getMultiplicities(), rational)


def _turn(curve, a, b) -> float:
    """The angle between the directions at two parameters."""
    one, two = curve.getD1(a)[1], curve.getD1(b)[1]
    if one.Length < 1e-12 or two.Length < 1e-12:
        return 0.0
    return one.getAngle(two)


def _turns(curve) -> list:
    """The parameters of the sharp corners inside a B-spline."""
    if curve.Degree == 1:
        inner = curve.getKnots()[1:-1]
    else:
        inner = [k for k, m in list(zip(curve.getKnots(), curve.getMultiplicities()))[1:-1] if m >= curve.Degree]
    step = 1e-7 * (curve.LastParameter - curve.FirstParameter)
    return [k for k in inner if _turn(curve, k - step, k + step) > BEND]


class _Piece:
    """An edge of the file: an edge of the shape, or a part of one."""

    def __init__(self, curve, low, high, start, end) -> None:
        self.curve, self.low, self.high, self.start, self.end = curve, low, high, start, end
        self.tolerance = None
        self.made: X.Edge | None = None

    def at(self, t):
        return _m(self.curve.value(t))

    @property
    def samples(self):
        """Parameters close enough together to see where the curve leaves a surface."""
        count = 9
        if type(self.curve).__name__ == "BSplineCurve":
            count = min(121, max(9, 4 * (len(self.curve.getKnots()) - 1) + 1))
        return [self.low + (self.high - self.low) * i / (count - 1) for i in range(count)]

    def as_curve(self) -> tuple:
        """The curve and the parameters of its ends as Parasolid counts them."""
        c, kind = self.curve, type(self.curve).__name__
        if kind == "Line":
            first = self.at(self.low)
            return X.Curve(X.LINE, {"pvec": first, "direction": G.unit(G.sub(self.at(self.high), first))}), \
                (0.0, G.dist(first, self.at(self.high)))
        if kind in ("Circle", "Ellipse"):
            centre = _within(_m(c.Center), "an arc")
            x, y = G.sub(_m(c.value(0.0)), centre), G.sub(_m(c.value(math.pi / 2)), centre)
            values = {"centre": centre, "normal": G.unit(G.cross(x, y)), "x_axis": G.unit(x)}
            values.update({"radius": c.Radius * M} if kind == "Circle" else
                          {"major_radius": c.MajorRadius * M, "minor_radius": c.MinorRadius * M})
            low = self.low % math.tau
            if math.tau - low < 1e-12:
                low = 0.0
            return X.Curve(X.CIRCLE if kind == "Circle" else X.ELLIPSE, values), (low, low + self.high - self.low)
        return X.Curve(X.B_CURVE, spline=_spline(c)), (self.low, self.high)


def _pieces(edge, name, start, end) -> list:
    """The curve of an edge, parted at sharp corners; anything but conics and lines as a B-spline."""
    low, high = edge.ParameterRange
    try:
        curve = edge.Curve
    except Exception as err:
        raise XTWriteError(f"{name} has no curve ({err})") from err
    if type(curve).__name__ == "LineSegment":
        curve = Part.Line(curve.StartPoint, curve.EndPoint)
        low, high = curve.parameter(edge.valueAt(low)), curve.parameter(edge.valueAt(high))
    if type(curve).__name__ in ("Line", "Circle", "Ellipse"):
        return [_Piece(curve, low, high, start, end)]
    curve = _as_spline(curve, low, high)
    cuts = [curve.FirstParameter, *_turns(curve), curve.LastParameter]
    if len(cuts) == 2:
        return [_Piece(curve, *cuts, start, end)]
    corners = [start, *(_Corner(_m(curve.value(t))) for t in cuts[1:-1]), end]
    return [_Piece(_as_spline(curve, a, b), a, b, p, q) for a, b, p, q in zip(cuts, cuts[1:], corners, corners[1:])]


def _halves(piece) -> list:
    """A closed edge as two open ones."""
    middle = (piece.low + piece.high) / 2
    corner = _Corner(piece.at(middle))
    out = []
    for low, high, start, end in ((piece.low, middle, piece.start, corner), (middle, piece.high, corner, piece.end)):
        curve = piece.curve
        if type(curve).__name__ == "BSplineCurve":
            curve = _as_spline(curve, low, high)
        out.append(_Piece(curve, low, high, start, end))
    return out


# ------------------------------------------------------------------ topology

class _Corner:
    """A vertex; its tolerance is known once all edges that end there are."""

    def __init__(self, point) -> None:
        self.point = point
        self.off = 0.0              # the farthest end of an edge
        self.width = 0.0            # the widest tolerant edge
        self.edges = 0
        self.made: X.Vertex | None = None

    def vertex(self) -> X.Vertex:
        if self.made is None:
            loose = self.off > CLOSE or self.width
            self.made = X.Vertex(self.point, max(self.off * 1.01, self.width) + 1e-9 if loose else None)
        return self.made


class _Same:
    """A dictionary by identity of OpenCASCADE shapes, whichever way round they are."""

    def __init__(self) -> None:
        self.cells: dict = {}

    def get(self, shape, make):
        cell = self.cells.setdefault(shape.hashCode(), [])
        for known, value in cell:
            if known.isSame(shape):
                return value
        value = make()
        cell.append((shape, value))
        return value

    def add(self, shape) -> bool:
        """Whether the shape is new here."""
        new = not any(known.isSame(shape) for known, _v in self.cells.get(shape.hashCode(), ()))
        if new:
            self.cells.setdefault(shape.hashCode(), []).append((shape, None))
        return new

    def __iter__(self):
        return (value for cell in self.cells.values() for _s, value in cell)


class _Edge:
    def __init__(self, shape, name, start, end) -> None:
        self.shape, self.name, self.start, self.end = shape, name, start, end
        self.sides: list = []           # the surfaces of the faces it bounds
        self.pieces: list = []


class _Use:
    """One use of an edge by a face, in a ring with the others of its loop."""

    def __init__(self, edge, forward) -> None:
        self.edge, self.forward = edge, forward
        self.before = self.after = self

    @property
    def start(self):
        return self.edge.start if self.forward else self.edge.end

    @property
    def end(self):
        return self.edge.end if self.forward else self.edge.start


class _Shape:
    """One solid, shell or face on its way into a body."""

    def __init__(self, shells, colors, solid) -> None:
        self.corners, self.edges = _Same(), _Same()
        self.solid, self.count = solid, 0
        faces = [[self._face(f, colors.get(f) if colors else None) for f in shell] for shell in shells]
        self.lone: set = set()
        used = [e for e in self.edges if e.sides]
        for edge in used:
            for corner in {id(c): c for c in (edge.start, edge.end)}.values():
                corner.edges += 1
        for edge in used:
            self._trace(edge)
        self.shells = [[self._finish(*f) for f in shell] for shell in faces]

    # ---- faces and loops
    def _corner(self, vertex):
        return self.corners.get(vertex, lambda: _Corner(_m(vertex.Point)))

    def _edge(self, edge):
        return self.edges.get(edge, lambda: _Edge(edge, f"edge {len(list(self.edges)) + 1}",
                                                  self._corner(edge.firstVertex()), self._corner(edge.lastVertex())))

    def _face(self, face, color):
        self.count += 1
        name = f"face {self.count}"
        side = _surface(face, name)
        loops, poles = [], []
        for wire in face.Wires:
            loops += self._loops(wire, name, poles)
        reached = {id(c) for loop in loops for use in loop for c in (use.start, use.end)}
        # a cone needs a vertex at its tip; a sphere is smooth at its poles
        if not isinstance(side, _Torus):
            loops += [c for c in {id(c): c for c in poles}.values() if id(c) not in reached]
        for loop in loops:
            if not isinstance(loop, _Corner):
                for use in loop:
                    use.edge.sides.append(side)
        return side, self._outside(face, side, name), loops, color

    @staticmethod
    def _outside(face, side, name) -> bool:
        """Whether the outside of the face is where the surface's own normal points."""
        u0, u1, v0, v1 = face.ParameterRange
        for i in range(1, 40):
            u, v = u0 + (u1 - u0) * ((0.5 + i * 0.6180339887) % 1.0), v0 + (v1 - v0) * ((0.5 + i * 0.7548776662) % 1.0)
            try:
                p, n = _m(face.valueAt(u, v)), _way(face.normalAt(u, v))
                turn = G.dot(n, side.normal(p))
            except Exception:
                continue
            if abs(turn) > 0.9:
                return turn > 0
        raise XTWriteError(f"the outside of {name} cannot be told")

    def _loops(self, wire, name, poles) -> list:
        """The loops of a wire once seams and poles are gone."""
        uses = []
        for edge in wire.OrderedEdges:
            if edge.Orientation not in ("Forward", "Reversed"):
                raise XTWriteError(f"{name} has a loose edge inside")
            uses.append((_Use(self._edge(edge), edge.Orientation == "Forward"), edge.Degenerated))
        if len({id(u.edge) for u, _d in uses}) != len(wire.Edges):
            raise XTWriteError(f"the edges around {name} do not form a loop")
        ring = [u for u, _d in uses]
        if len(ring) > 1 and any(a.end is not b.start for a, b in zip(ring, ring[1:] + ring[:1])):
            ring.reverse()
            if any(a.end is not b.start for a, b in zip(ring, ring[1:] + ring[:1])):
                raise XTWriteError(f"the edges around {name} do not meet")
        for a, b in zip(ring, ring[1:] + ring[:1]):
            a.after, b.before = b, a
        left = list(ring)
        for use, flat in uses:
            if flat:
                poles.append(use.start)
                use.before.after, use.after.before = use.after, use.before
                left.remove(use)
        twins: dict = {}
        for use in left:
            twins.setdefault(id(use.edge), []).append(use)
        for pair in twins.values():
            if len(pair) == 1:
                continue
            one, two = pair
            if one.forward == two.forward:
                raise XTWriteError(f"{name} uses an edge twice in the same direction")
            # what came before each side now goes on after the other
            a, b, c, d = one.before, two.after, two.before, one.after
            if a is not two:
                a.after, b.before = b, a
            if c is not one:
                c.after, d.before = d, c
            left.remove(one)
            left.remove(two)
        loops, seen = [], set()
        for use in left:
            loop = []
            while id(use) not in seen:
                seen.add(id(use))
                loop.append(use)
                use = use.after
            if loop:
                loops.append(loop)
        return loops

    # ---- edges
    def _trace(self, edge) -> None:
        """Pieces, tolerance and corners of an edge."""
        if len(edge.sides) > 2:
            raise XTWriteError(f"{len(edge.sides)} faces meet at {edge.name}; Parasolid allows two in one body")
        pieces = _pieces(edge.shape, edge.name, edge.start, edge.end)
        if edge.shape.Length * M < 1e-8:
            raise XTWriteError(f"{edge.name} is shorter than Parasolid can tell apart (0.00001 mm)")
        out = []
        for piece in pieces:
            gap = max(side.gap(piece.at(t)) for side in edge.sides for t in piece.samples)
            shut = piece.start is piece.end
            plain = type(piece.curve).__name__ in ("Circle", "Ellipse")
            if shut and plain and gap <= CLOSE and piece.start.edges == 1:
                piece.start = piece.end = None          # nothing else ends there: a ring
                out.append((piece, gap))
            elif shut and not (plain and gap <= CLOSE):
                out += [(half, gap) for half in _halves(piece)]
            else:
                out.append((piece, gap))
        for piece, gap in out:
            if gap > CLOSE:
                self._widen(piece, edge)
            for corner, t in ((piece.start, piece.low), (piece.end, piece.high)):
                if corner is not None:
                    corner.off = max(corner.off, G.dist(corner.point, piece.at(t)))
                    corner.width = max(corner.width, piece.tolerance or 0.0)
        edge.pieces = [p for p, _gap in out]

    def _widen(self, piece, edge) -> None:
        """A tolerant edge: its curve in the parameters of each face, and how far these are apart."""
        piece.flats = {}
        worst = 0.0
        for side in edge.sides:
            flat, off = _flat(piece, side, edge.name)
            piece.flats[id(side)] = flat
            worst = max(worst, off)
        # each face's curve is within ``worst`` of the edge's own
        piece.tolerance = 2.02 * worst + 1.1e-8
        if piece.tolerance > 1e-3:
            raise XTWriteError(f"the faces at {edge.name} are {piece.tolerance / M:.2g} mm apart")

    # ---- the result
    def _finish(self, side, natural, loops, color) -> X.Face:
        made = []
        for loop in loops:
            if isinstance(loop, _Corner):
                made.append(loop.vertex())
                continue
            fins = []
            for use in loop:
                for piece in use.edge.pieces if use.forward else reversed(use.edge.pieces):
                    fins.append(self._fin(piece, use.forward, side))
            made.append(fins)
        return X.Face(side.made, natural, made, color)

    @staticmethod
    def _fin(piece, forward, side) -> X.Fin:
        if piece.made is None:
            ends = [c.vertex() if c is not None else None for c in (piece.start, piece.end)]
            curve = span = None
            if piece.tolerance is None:
                curve, (low, high) = piece.as_curve()
                span = (low, piece.at(piece.low)), (high, piece.at(piece.high))
            piece.made = X.Edge(curve, *ends, piece.tolerance, span)
        if piece.tolerance is None:
            return X.Fin(piece.made, forward)
        flat, ends = piece.flats[id(side)]
        if not forward:
            flat, ends = _backwards(flat), ends[::-1]
        return X.Fin(piece.made, forward, flat, ends)


def _flat(piece, side, name):
    """((spline in the parameters of a surface, its two ends in space), greatest distance from the edge)."""
    count = max(8, len(piece.samples) - 1)
    low, wide = piece.low, piece.high - piece.low
    for _turn_ in range(5):
        steps = [low + wide * i / count for i in range(count + 1)]
        # start in the middle: at the ends the angle around an axis may be unknown
        middle = count // 2
        flat = {middle: side.uv(piece.at(steps[middle]))}
        for way in (1, -1):
            i = middle + way
            while 0 <= i <= count:
                flat[i] = side.uv(piece.at(steps[i]), flat[i - way])
                i += way
        points = [flat[i] for i in range(count + 1)]
        curve = _through(points, steps)
        off = max(G.dist(side.at(*curve.value(steps[0] + wide * (i + 0.5) / count)[:2]), piece.at(low + wide * (i + 0.5) / count))
                  for i in range(count))
        on = max(G.dist(side.at(*p), piece.at(t)) for p, t in zip(points, steps))
        if off <= max(1.5 * on, 1e-7) or count >= 1000:
            break
        count *= 2
    if math.dist(points[0], points[-1]) < 1e-12:
        raise XTWriteError(f"{name} closes on a face where it should not")
    for i, period in enumerate(side.periods):
        if period:                      # begin in the base range of a direction that closes
            shift = math.floor((min(p[i] for p in points) - side.low[i]) / period + 1e-12) * period
            curve.poles = [tuple(v - shift if k == i else v for k, v in enumerate(p)) for p in curve.poles]
    ends = side.at(*curve.poles[0]), side.at(*curve.poles[-1])
    return (curve, ends), max(on, off)


class _Flat(X.Spline):
    def value(self, t):
        return self.shape.value(t)


def _through(points, steps) -> X.Spline:
    """The cubic through points in a parameter plane; a straight one keeps its two ends."""
    (a, b), (c, d) = points[0], points[-1]
    wide = steps[-1] - steps[0]
    straight = all(math.hypot(u - a - (c - a) * (t - steps[0]) / wide, v - b - (d - b) * (t - steps[0]) / wide) < 1e-12
                   for (u, v), t in zip(points, steps))
    shape = Part.BSplineCurve()
    if straight:
        shape.buildFromPolesMultsKnots([App.Vector(a, b, 0), App.Vector(c, d, 0)], [2, 2], [steps[0], steps[-1]], False, 1)
    else:
        shape.interpolate(Points=[App.Vector(u, v, 0) for u, v in points], Parameters=steps, Tolerance=1e-14)
    out = _Flat(shape.Degree, [(p.x, p.y) for p in shape.getPoles()], shape.getKnots(), shape.getMultiplicities())
    out.shape = shape
    return out


def _backwards(s: X.Spline) -> X.Spline:
    top = s.knots[0] + s.knots[-1]
    return X.Spline(s.degree, s.poles[::-1], [top - k for k in reversed(s.knots)], s.mults[::-1])


# ------------------------------------------------------------------ the call

class Colors:
    """The colour of each face of a shape."""

    def __init__(self, shape, colors) -> None:
        self.known = _Same()
        for face, color in zip(shape.Faces, colors):
            self.known.get(face, lambda c=color: c)

    def get(self, face):
        return self.known.get(face, lambda: None)


def bodies(shape, name: str = "", colors=None, density: float | None = None) -> list:
    """Every solid and every sheet of a shape as a body in metres.

    ``colors`` holds (r, g, b) or None for each of ``shape.Faces``.
    """
    if shape.isNull():
        raise XTWriteError("the shape is empty")
    try:
        return _bodies(shape, name, colors, density)
    except (XTWriteError, G.GeometryError, Part.OCCError, ArithmeticError) as err:
        why = str(err)
        if not isinstance(err, XTWriteError):
            why = f"its geometry could not be worked out ({why})"
        if not shape.isValid():
            why += "; OpenCASCADE finds errors in this shape (Part > Check geometry lists them)"
        raise XTWriteError(why) from err


def _bodies(shape, name, colors, density) -> list:
    box = shape.BoundBox
    if max(abs(v) * M for v in (box.XMin, box.XMax, box.YMin, box.YMax, box.ZMin, box.ZMax)) > SPACE:
        raise XTWriteError("the shape reaches more than 500 m from the origin, which is as far as Parasolid goes")
    look = Colors(shape, colors) if colors else None
    out = []
    for solid in shape.Solids:
        if solid.Volume < 0:
            solid = solid.reversed()
        outer = solid.OuterShell
        shells = [outer.Faces] + [s.Faces for s in solid.Shells if not s.isSame(outer)]
        if not all(s.isClosed() for s in solid.Shells):
            raise XTWriteError("the surface of the solid is not closed")
        out.append(X.Body("solid", _Shape(shells, look, True).shells, name, density))
    done = _Same()
    for solid in shape.Solids:
        for face in solid.Faces:
            done.add(face)
    for shell in [*shape.Shells, *shape.Faces]:
        faces = [f for f in shell.Faces if done.add(f)]
        if faces:
            out.append(X.Body("sheet", _Shape([faces], look, False).shells, name))
    if not out:
        raise XTWriteError("it has no faces")
    return out
