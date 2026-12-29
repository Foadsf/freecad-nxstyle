# SPDX-License-Identifier: LGPL-2.1-or-later
"""Geometry of Parasolid XT records (no FreeCAD): evaluation and refinement.

Parasolid stores an intersection curve as two surfaces and a coarse chain of points,
and a rolling-ball blend as two surfaces and a spine.  Other kernels need them as
splines.  The functions here put as many further points on the exact definition as
the wanted tolerance needs and return a C1 cubic spline through them; the residual
is measured between the points, not assumed.  Lengths are metres, as in the file.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass
import math

import numpy as np

TOLERANCE = 1.0e-8     # metres: how closely a spline follows the exact curve
MAX_POINTS = 4000


class GeometryError(Exception):
    """A curve or surface could not be evaluated from its definition."""


# --------------------------------------------------------------------------- vectors
def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def norm(a):
    return math.sqrt(dot(a, a))


def unit(a):
    size = norm(a)
    if size < 1e-300:
        raise GeometryError("a direction has no length")
    return mul(a, 1.0 / size)


def dist(a, b):
    return norm(sub(a, b))


def along(a, d, s):
    return (a[0] + d[0] * s, a[1] + d[1] * s, a[2] + d[2] * s)


def solve3(rows, rhs):
    a, b, c = rows
    bc = cross(b, c)
    det = dot(a, bc)
    if abs(det) < 1e-12:
        raise GeometryError("the surfaces are tangent to each other here")
    ca, ab = cross(c, a), cross(a, b)
    return tuple((rhs[0] * bc[i] + rhs[1] * ca[i] + rhs[2] * ab[i]) / det for i in range(3))


# --------------------------------------------------------------------------- B-splines
def full_knots(knots, mults) -> list[float]:
    out: list[float] = []
    for value, count in zip(knots, mults):
        out.extend([value] * count)
    return out


def _insert(degree, points, knots, value):
    """One Boehm knot insertion; ``points`` are homogeneous tuples."""
    k = bisect.bisect_right(knots, value) - 1
    k = min(k, len(knots) - degree - 2)
    new = []
    for i in range(len(points) + 1):
        if i <= k - degree:
            new.append(points[i])
        elif i > k:
            new.append(points[i - 1])
        else:
            span = knots[i + degree] - knots[i]
            a = (value - knots[i]) / span if span else 0.0
            new.append(tuple((1 - a) * p + a * q for p, q in zip(points[i - 1], points[i])))
    return new, knots[:k + 1] + [value] + knots[k + 1:]


def _segment(degree, points, knots, low, high):
    """The part of a spline between two parameters, with full end multiplicity."""
    for value in (low, high):
        have = sum(1 for k in knots if k == value)
        for _ in range(degree - have):
            points, knots = _insert(degree, points, knots, value)
    first = bisect.bisect_right(knots, low) - 1
    last = bisect.bisect_left(knots, high)
    points = points[first - degree:last]
    inner = knots[first + 1:last]
    return points, [low] * (degree + 1) + inner + [high] * (degree + 1)


def compress(knots) -> tuple[list[float], list[int]]:
    values: list[float] = []
    counts: list[int] = []
    for k in knots:
        if values and k == values[-1]:
            counts[-1] += 1
        else:
            values.append(k)
            counts.append(1)
    return values, counts


class _Axis:
    """Basis functions of one knot vector as polynomials per span, for value and two derivatives."""

    def __init__(self, degree, knots, count):
        self.p, self.knots, self.count = degree, knots, count
        self.low, self.high = knots[degree], knots[count]
        self._spans: dict = {}
        self._powers = np.arange(degree + 1)

    def _polynomials(self, s):
        p, k = self.p, self.knots
        start, h = k[s], k[s + 1] - k[s]
        rows = {s: np.array([1.0] + [0.0] * p)}
        for d in range(1, p + 1):
            new = {}
            for i in range(s - d, s + 1):
                total = np.zeros(p + 1)
                for j, a, sign in ((i, k[i], 1.0), (i + 1, k[i + d + 1], -1.0)):
                    old = rows.get(j)
                    span = k[j + d] - k[j]
                    if old is None or not span:
                        continue
                    total += old * (sign * (start - a) / span)
                    total[1:] += old[:-1] * (sign * h / span)
                new[i] = total
            rows = new
        return h, np.array([rows[i] for i in range(s - p, s + 1)]).T

    def weights(self, u):
        """First control point in use, and three rows: value, first and second derivative."""
        s = max(self.p, min(bisect.bisect_right(self.knots, u) - 1, self.count - 1))
        while s > self.p and self.knots[s + 1] == self.knots[s]:
            s -= 1
        got = self._spans.get(s)
        if got is None:
            got = self._spans[s] = self._polynomials(s)
        h, matrix = got
        t, p = (u - self.knots[s]) / h, self.p
        a, b, c = [1.0], [0.0], [0.0]
        for i in range(1, p + 1):
            c.append(i * (i - 1) * a[i - 2] / (h * h) if i > 1 else 0.0)
            b.append(i * a[i - 1] / h)
            a.append(a[-1] * t)
        return s - p, np.array((a, b, c)) @ matrix

    def table(self, params):
        out = np.zeros((len(params), self.count))
        for i, u in enumerate(params):
            first, w = self.weights(u)
            out[i, first:first + self.p + 1] = w[0]
        return out


@dataclass
class Spline:
    """A B-spline curve in homogeneous form; ``dim`` is the dimension of a point (3 or 2)."""

    degree: int
    points: list           # (w*x, w*y, w*z, w)
    knots: list            # full knot vector
    rational: bool = False
    closed: bool = False

    @property
    def low(self):
        return self.knots[self.degree]

    @property
    def high(self):
        return self.knots[len(self.points)]

    def clamped(self) -> Spline:
        points, knots = _segment(self.degree, list(self.points), list(self.knots), self.low, self.high)
        return Spline(self.degree, points, knots, self.rational, self.closed)

    def part(self, low, high) -> Spline:
        """From ``low`` to ``high``; on a closed curve ``high`` may lie past the end."""
        base = self.clamped()
        period = base.high - base.low
        if high <= base.high + 1e-14 * period:
            points, knots = _segment(self.degree, base.points, base.knots, low, min(high, base.high))
            return Spline(self.degree, points, knots, self.rational, False)
        one, two = base.part(low, base.high), base.part(base.low, high - period)
        knots = one.knots[:-1] + [k + period for k in two.knots[self.degree + 1:]]
        return Spline(self.degree, one.points + two.points[1:], knots, self.rational, False)

    def _ready(self):
        if not hasattr(self, "_axis"):
            self._axis = _Axis(self.degree, self.knots, len(self.points))
            self._array = np.array(self.points, dtype=float)
        return self._axis

    def derivatives(self, u):
        """Point, first and second derivative; past an open end the curve goes on straight."""
        axis = self._ready()
        at = min(axis.high, max(axis.low, u))
        first, w = axis.weights(at)
        a, b, c = (w @ self._array[first:first + self.degree + 1]).tolist()
        n = a[-1]
        p = [x / n for x in a[:-1]]
        d = [(x - b[-1] * y) / n for x, y in zip(b, p)]
        e = [(x - 2 * b[-1] * y - c[-1] * z) / n for x, y, z in zip(c, d, p)]
        if u != at:
            return tuple(x + (u - at) * y for x, y in zip(p, d)), tuple(d), (0.0,) * len(p)
        return tuple(p), tuple(d), tuple(e)

    def value(self, u):
        return self.derivatives(u)[0]

    def tangent(self, u):
        """First derivative."""
        return self.derivatives(u)[1]

    def _samples(self):
        if not hasattr(self, "_grid"):
            axis = self._ready()
            spans = sorted(set(k for k in self.knots if self.low <= k <= self.high))
            params = [a + (b - a) * t / 4 for a, b in zip(spans, spans[1:]) for t in range(4)] + [spans[-1]]
            got = axis.table(params) @ self._array
            self._grid = params, got[:, :-1] / got[:, -1:]
        return self._grid

    def closest(self, point, guess=None):
        """The parameter of the nearest place, which on an open curve may lie past an end."""
        if guess is None:
            params, places = self._samples()
            guess = params[int(np.argmin(((places - np.array(point)) ** 2).sum(axis=1)))]
        u = guess
        width = self.high - self.low
        for _ in range(60):
            p, d, dd = self.derivatives(u)
            r = sub(p, point)
            slope = dot(d, d) + dot(r, dd)
            if slope <= 0.1 * dot(d, d):
                slope = dot(d, d)
            if slope <= 0:
                break
            step = -dot(r, d) / slope
            step = min(width / 4, max(-width / 4, step))
            new = u + step
            if self.closed and not self.low <= new <= self.high:
                new = self.low + (new - self.low) % width
            new = min(self.high + 2 * width, max(self.low - 2 * width, new))
            if abs(new - u) < 1e-15 * max(1.0, abs(u)) + 1e-14 * width:
                return new
            u = new
        return u


def hermite(points, tangents) -> Spline:
    """The C1 cubic through ``points`` with unit ``tangents``, chord-length parameters."""
    if len(points) < 2:
        raise GeometryError("a curve needs two different points")
    times = [0.0]
    for a, b in zip(points, points[1:]):
        times.append(times[-1] + max(dist(a, b), 1e-15))
    poles = [points[0]]
    for i in range(len(points) - 1):
        h = (times[i + 1] - times[i]) / 3.0
        poles.append(along(points[i], tangents[i], h))
        poles.append(along(points[i + 1], tangents[i + 1], -h))
    poles.append(points[-1])
    knots = [times[0]] * 4
    for t in times[1:-1]:
        knots += [t, t]
    knots += [times[-1]] * 4
    return Spline(3, [(*p, 1.0) for p in poles], knots, False, dist(points[0], points[-1]) < TOLERANCE)


# --------------------------------------------------------------------------- surfaces
class Surface:
    """What refinement needs of a surface: the nearest point and the natural unit normal there.

    ``foot`` returns them with a parameter that starts the next search nearby.  ``shift``
    is the distance along the normal at which ``point`` is known to lie, when it is: on a
    curved surface it tells the wanted foot from others that may be nearer.
    """

    def foot(self, point, guess=None, shift=0.0):
        raise NotImplementedError


class Plane(Surface):
    def __init__(self, origin, normal):
        self.o, self.n = origin, normal

    def foot(self, point, guess=None, shift=0.0):
        return along(point, self.n, -dot(sub(point, self.o), self.n)), self.n, None


class Cylinder(Surface):
    def __init__(self, origin, axis, radius):
        self.o, self.a, self.r = origin, axis, radius

    def foot(self, point, guess=None, shift=0.0):
        rel = sub(point, self.o)
        base = along(self.o, self.a, dot(rel, self.a))
        out = unit(sub(point, base))
        return along(base, out, self.r), out, None


class Cone(Surface):
    """Radius ``radius`` at ``origin``, growing along ``axis``; the normal points outward.

    The formula printed in the format reference subtracts the height along the axis.
    Every cone in the sample files, from Parasolid 5 to 35, grows along it.
    """

    def __init__(self, origin, axis, radius, sine, cosine):
        self.o, self.a, self.r, self.s, self.c = origin, axis, radius, sine, cosine

    def foot(self, point, guess=None, shift=0.0):
        rel = sub(point, self.o)
        height = dot(rel, self.a)
        out = unit(sub(rel, mul(self.a, height)))
        # the ruling through the point: origin + r*out, direction c*a + s*out
        ruling = add(mul(self.a, self.c), mul(out, self.s))
        start = along(self.o, out, self.r)
        return along(start, ruling, dot(sub(point, start), ruling)), sub(mul(out, self.c), mul(self.a, self.s)), None


class Sphere(Surface):
    def __init__(self, centre, radius):
        self.o, self.r = centre, radius

    def foot(self, point, guess=None, shift=0.0):
        out = unit(sub(point, self.o))
        return along(self.o, out, self.r), out, None


class Torus(Surface):
    def __init__(self, centre, axis, major, minor):
        self.o, self.a, self.major, self.minor = centre, axis, major, minor

    def foot(self, point, guess=None, shift=0.0):
        rel = sub(point, self.o)
        flat = unit(sub(rel, mul(self.a, dot(rel, self.a))))
        ring = along(self.o, flat, self.major)
        out = unit(sub(point, ring))
        return along(ring, out, self.minor), out, None


class BSurface(Surface):
    """A B-spline surface.  Outside its patch it goes on straight, as Parasolid extends it."""

    rational = False

    def __init__(self, u_degree, v_degree, rows, u_knots, v_knots, u_closed=False, v_closed=False):
        self.pu, self.pv, self.rows, self.ku, self.kv = u_degree, v_degree, rows, u_knots, v_knots
        self.box = (u_knots[u_degree], u_knots[len(rows)], v_knots[v_degree], v_knots[len(rows[0])])
        self.wrap = (u_closed, v_closed)
        self._u, self._v = _Axis(u_degree, u_knots, len(rows)), _Axis(v_degree, v_knots, len(rows[0]))
        self._array = np.array(rows, dtype=float)
        if self._array.shape[2] == 3:
            self._array = np.concatenate([self._array, np.ones((*self._array.shape[:2], 1))], axis=2)

    def _grid(self):
        if not hasattr(self, "_places"):
            def steps(axis, knots, low, high):
                spans = sorted({k for k in knots if low <= k <= high})
                n = max(3, min(8, 48 // len(spans)))
                return [a + (b - a) * i / n for a, b in zip(spans, spans[1:]) for i in range(n)] + [spans[-1]]
            us, vs = steps(self._u, self.ku, *self.box[:2]), steps(self._v, self.kv, *self.box[2:])
            got = np.einsum("ia,jb,abk->ijk", self._u.table(us), self._v.table(vs), self._array, optimize=True)
            self._places = us, vs, got[:, :, :3] / got[:, :, 3:]
        return self._places

    def derivatives(self, u, v):
        """Point, both first and the three second derivatives."""
        u0, u1, v0, v1 = self.box
        if self.wrap[0] and not u0 <= u <= u1:
            u = u0 + (u - u0) % (u1 - u0)
        if self.wrap[1] and not v0 <= v <= v1:
            v = v0 + (v - v0) % (v1 - v0)
        a, b = min(u1, max(u0, u)), min(v1, max(v0, v))
        i, wu = self._u.weights(a)
        j, wv = self._v.weights(b)
        block = self._array[i:i + self.pu + 1, j:j + self.pv + 1]
        half = (wu @ block.reshape(self.pu + 1, -1)).reshape(3, self.pv + 1, 4)
        h = np.matmul(wv, half)                       # h[i][j] is the derivative i times in u, j times in v
        w = h[0, 0, 3]
        s = h[0, 0, :3] / w
        su = (h[1, 0, :3] - h[1, 0, 3] * s) / w
        sv = (h[0, 1, :3] - h[0, 1, 3] * s) / w
        suu = (h[2, 0, :3] - 2 * h[1, 0, 3] * su - h[2, 0, 3] * s) / w
        suv = (h[1, 1, :3] - h[1, 0, 3] * sv - h[0, 1, 3] * su - h[1, 1, 3] * s) / w
        svv = (h[0, 2, :3] - 2 * h[0, 1, 3] * sv - h[0, 2, 3] * s) / w
        if a != u or b != v:
            x, y = u - a, v - b
            s, su, sv = s + x * su + y * sv + x * y * suv, su + y * suv, sv + x * suv
            suu, svv = suu * 0.0 if x else suu, svv * 0.0 if y else svv
        return tuple(s.tolist()), tuple(su.tolist()), tuple(sv.tolist()), suu.tolist(), suv.tolist(), svv.tolist()

    def evaluate(self, u, v):
        return self.derivatives(u, v)[:3]

    def _descend(self, point, u, v):
        """Newton to a foot of ``point`` from a start: ``(place, normal, (u, v))`` or None."""
        u0, u1, v0, v1 = self.box
        wide, high = u1 - u0, v1 - v0
        for turn in range(60):
            p, du, dv, uu, uv, vv = self.derivatives(u, v)
            r = sub(point, p)
            a, b, c = dot(du, du), dot(du, dv), dot(dv, dv)
            e, f = dot(r, du), dot(r, dv)
            a2, b2, c2 = a - dot(r, uu), b - dot(r, uv), c - dot(r, vv)
            det, plain = a2 * c2 - b2 * b2, a * c - b * b
            if plain <= 1e-22 * max(a * c, 1e-300):
                return None
            if turn > 25 and abs(det) > 1e-9 * plain or a2 > 0 and det > 0.02 * plain:
                a, b, c, plain = a2, b2, c2, det
            x, y = (e * c - f * b) / plain, (f * a - e * b) / plain
            x, y = min(wide / 4, max(-wide / 4, x)), min(high / 4, max(-high / 4, y))
            u, v = u + x, v + y
            if self.wrap[0]:
                u = u0 + (u - u0) % wide
            if self.wrap[1]:
                v = v0 + (v - v0) % high
            if abs(u - u0) > 4 * wide or abs(v - v0) > 4 * high:
                return None
            if abs(x) < 1e-13 * wide and abs(y) < 1e-13 * high:
                break
        else:
            if norm(add(mul(du, x), mul(dv, y))) > 1e-11:
                return None
        p, du, dv = self.evaluate(u, v)
        across = cross(du, dv)
        if norm(across) < 1e-300:
            return None
        return p, unit(across), (u, v)

    def foot(self, point, guess=None, shift=0.0):
        if guess is not None:
            got = self._descend(point, *guess)
            if got is not None and abs(dot(sub(point, got[0]), got[1]) - shift) < 1e-3 * abs(shift) + 1e-4:
                return got
        us, vs, places = self._grid()
        gap = np.abs(np.sqrt(((places - np.array(point)) ** 2).sum(axis=2)) - abs(shift))
        best, worst = None, math.inf
        for _ in range(8):
            i, j = divmod(int(np.argmin(gap)), len(vs))
            if not math.isfinite(gap[i, j]):
                break
            gap[max(0, i - 2):i + 3, max(0, j - 2):j + 3] = math.inf
            got = self._descend(point, us[i], vs[j])
            if got is None:
                continue
            miss = dist(point, along(got[0], got[1], shift))
            if miss < worst:
                best, worst = got, miss
                if miss < 1e-9:
                    break
        if best is None:
            raise GeometryError("a point has no foot on a spline surface")
        return best

    def clamped(self) -> BSurface:
        columns = [list(c) for c in zip(*self.rows)]
        out = []
        for column in columns:
            pts, ku = _segment(self.pu, column, list(self.ku), self.box[0], self.box[1])
            out.append(pts)
        rows = []
        for row in zip(*out):
            pts, kv = _segment(self.pv, list(row), list(self.kv), self.box[2], self.box[3])
            rows.append(pts)
        return BSurface(self.pu, self.pv, rows, ku, kv, *self.wrap)


class Offset(Surface):
    """``base`` moved by ``distance`` along its natural normal."""

    def __init__(self, base, distance):
        self.base, self.d = base, distance

    def foot(self, point, guess=None, shift=0.0):
        foot, normal, at = self.base.foot(point, guess, shift + self.d)
        return along(foot, normal, self.d), normal, at


class Extruded(Surface):
    def __init__(self, section, direction):
        """``section`` is a Spline; the natural normal is its tangent x ``direction``."""
        self.section, self.d = section, direction
        flat = [sub(p[:3], mul(direction, dot(p[:3], direction))) if not section.rational else None
                for p in section.points]
        self.flat = None if None in flat else Spline(
            section.degree, [(*q, 1.0) for q in flat], section.knots, False, section.closed)

    def foot(self, point, guess=None, shift=0.0):
        if self.flat is None:
            h = [(p[0] / p[3], p[1] / p[3], p[2] / p[3], p[3]) for p in self.section.points]
            self.flat = Spline(self.section.degree,
                               [(*mul(sub(q[:3], mul(self.d, dot(q[:3], self.d))), q[3]), q[3]) for q in h],
                               self.section.knots, True, self.section.closed)
        low = sub(point, mul(self.d, dot(point, self.d)))
        u = self.flat.closest(low, guess)
        on = self.section.value(u)
        return (along(on, self.d, dot(sub(point, on), self.d)),
                unit(cross(self.section.tangent(u), self.d)), u)


class Pipe(Surface):
    """Points at ``radius`` from a spine curve; the normal points away from the spine."""

    def __init__(self, spine: Spline, radius):
        self.spine, self.r = spine, radius

    def foot(self, point, guess=None, shift=0.0):
        u = self.spine.closest(point, guess)
        centre = self.spine.value(u)
        out = unit(sub(point, centre))
        return along(centre, out, self.r), out, u


class BlendBoundary(Surface):
    """The locus on ``support`` that the rolling ball touches, as a level set of a distance.

    From a point on the support the ball centre is known; the point is on the
    boundary when that centre is also at the ball's distance from ``other``.
    """

    def __init__(self, support, shift, other, other_shift):
        self.support, self.shift, self.other, self.other_shift = support, shift, other, other_shift

    def _level(self, point, guess):
        foot, normal, one = self.support.foot(point, guess[0])
        centre = along(foot, normal, self.shift)
        near, n2, two = self.other.foot(centre, guess[1], self.other_shift)
        return dot(sub(centre, near), n2) - self.other_shift, (one, two)

    def foot(self, point, guess=None, shift=0.0):
        step = 1e-6
        at, guess = self._level(point, guess or (None, None))
        grad = tuple((self._level(add(point, e), guess)[0] - self._level(sub(point, e), guess)[0]) / (2 * step)
                     for e in ((step, 0, 0), (0, step, 0), (0, 0, step)))
        size = dot(grad, grad)
        if size < 1e-12:
            raise GeometryError("a blend boundary has no direction here")
        return along(point, grad, -at / size), mul(grad, 1.0 / math.sqrt(size)), guess


# --------------------------------------------------------------------------- intersections
def on_both(one: Surface, two: Surface, point, direction, guess=(None, None), reach=1.0):
    """The point of the intersection in the plane through ``point`` across ``direction``.

    Returns it with the direction of the curve and the guess for a neighbour.
    """
    try:
        return _on_both(one, two, point, direction, guess, reach)
    except GeometryError:
        if guess == (None, None):
            raise
        return _on_both(one, two, point, direction, (None, None), reach)


def _on_both(one, two, point, direction, guess, reach):
    start = point
    g1, g2 = guess
    for _ in range(40):
        q1, n1, g1 = one.foot(point, g1)
        q2, n2, g2 = two.foot(point, g2)
        new = solve3((n1, n2, direction), (dot(n1, q1), dot(n2, q2), dot(direction, start)))
        moved = dist(new, point)
        point = new
        if moved < 1e-13:
            break
        if dist(point, start) > reach:
            raise GeometryError("an intersection point ran away from its curve")
    q1, n1, g1 = one.foot(point, g1)
    q2, n2, g2 = two.foot(point, g2)
    if max(dist(q1, point), dist(q2, point)) > 1e-7:
        raise GeometryError("an intersection curve does not lie on both of its surfaces")
    return point, cross(n1, n2), (g1, g2)


def trace(one: Surface, two: Surface, chart, tolerance=TOLERANCE, fixed=()) -> Spline:
    """The branch of the intersection that ``chart`` runs along, as a C1 cubic within ``tolerance``.

    ``fixed`` holds the indices (0, -1) of chart ends that are singular: there the
    stored point is kept and the direction is taken from its neighbour.
    """
    chart = [p for i, p in enumerate(chart) if i == 0 or dist(p, chart[i - 1]) > 1e-10]
    if len(chart) < 2:
        raise GeometryError("an intersection curve has fewer than two points")
    closed = dist(chart[0], chart[-1]) < 1e-9
    count = len(chart)
    singular = {i % count for i in fixed}
    points, tangents, guesses = [], [], []
    guess = (None, None)
    for i, p in enumerate(chart):
        a = chart[i - 1] if i else (chart[-2] if closed else p)
        b = chart[i + 1] if i + 1 < count else (chart[1] if closed else p)
        guide = unit(sub(b, a))
        if i in singular:
            points.append(p)
            tangents.append(None)
            guesses.append(guess)
            continue
        on, t, guess = on_both(one, two, p, guide, guess, dist(a, b))
        guesses.append(guess)
        if norm(t) < 1e-9:
            points.append(p)
            tangents.append(None)
            continue
        t = unit(t)
        points.append(on)
        tangents.append(t if dot(t, guide) > 0 else mul(t, -1.0))
    for i, t in enumerate(tangents):
        if t is None:
            # end of a quadratic through the two next points: direction at a singular end
            step = 1 if i == 0 else -1
            j = i + step
            chord = unit(mul(sub(points[j], points[i]), step))
            other = tangents[j] or chord
            tangents[i] = unit(sub(mul(chord, 2 * dot(chord, other)), other))
    if closed:
        points[-1], tangents[-1] = points[0], tangents[0]
    i = 0
    while i < len(points) - 1:
        if len(points) > MAX_POINTS:
            raise GeometryError("an intersection curve needs too many points")
        a, b, ta, tb = points[i], points[i + 1], tangents[i], tangents[i + 1]
        h = dist(a, b)
        if h < 1e-7:
            i += 1
            continue
        mid = add(mul(add(a, b), 0.5), mul(sub(ta, tb), h / 8.0))
        guide = unit(add(mul(sub(b, a), 1.5 / h), mul(add(ta, tb), -0.25)))
        try:
            on, t, guess = on_both(one, two, mid, guide, guesses[i], h)
        except GeometryError:
            if i in (0, len(points) - 2) and h < 1e-5:
                i += 1
                continue
            raise
        if dist(on, mid) <= tolerance or norm(t) < 1e-9:
            i += 1
            continue
        t = unit(t)
        points.insert(i + 1, on)
        tangents.insert(i + 1, t if dot(t, guide) > 0 else mul(t, -1.0))
        guesses.insert(i + 1, guess)
    return hermite(points, tangents)


# --------------------------------------------------------------------------- blends
def blend_surface(spine: Spline, one: Surface, two: Surface, shifts, tolerance=TOLERANCE):
    """A rolling-ball blend as a rational B-spline: ``u`` along the spine, ``v`` from ``one`` to ``two``.

    ``shifts`` are the distances of the ball centre along the normals of the supports.
    Each section is an exact arc between the two touching points; between sections the
    homogeneous pole rows are C1 cubics.  Sections are added until the surface halfway
    between two of them is within ``tolerance`` of the exact one.
    """
    radius = max(abs(s) for s in shifts)
    guess = [None, None]

    def touch(centre, k):
        surface = (one, two)[k]
        for start in (guess[k], None):
            place, _, at = surface.foot(centre, start, shifts[k])
            if abs(dist(place, centre) - radius) < 1e-6:
                guess[k] = at
                return unit(sub(place, centre))
        raise GeometryError("the ball of a blend does not touch both of its surfaces")

    def turn(u):
        centre = spine.value(u)
        return math.acos(max(-1.0, min(1.0, dot(touch(centre, 0), touch(centre, 1)))))

    # one rational arc covers up to a right angle and a half; wider blends get two
    parts = 2 if max(turn(spine.low + (spine.high - spine.low) * i / 8) for i in range(9)) > 2.2 else 1

    def section(u):
        centre = spine.value(u)
        da, db = touch(centre, 0), touch(centre, 1)
        angle = math.acos(max(-1.0, min(1.0, dot(da, db))))
        if angle < 1e-7:            # the blend runs out to a point here
            return ((*along(centre, da, radius), 1.0),) * (2 * parts + 1)
        if angle > math.radians(179.9):
            raise GeometryError("a blend turns through half a circle or more")
        ways = [da, db] if parts == 1 else [da, unit(add(da, db)), db]
        w = math.cos(angle / 2 / parts)
        out = [(*along(centre, da, radius), 1.0)]
        for a, b in zip(ways, ways[1:]):
            out += [(*mul(along(centre, unit(add(a, b)), radius / w), w), w), (*along(centre, b, radius), 1.0)]
        return tuple(out)

    low, high = spine.low, spine.high
    width = high - low
    params = sorted({low, high, *(k for k in spine.knots if low < k < high)})
    if len(params) < 5:
        params = [low + width * i / 4 for i in range(5)]
    step = width * 1e-5
    rows, slopes = [], []

    def add_section(at, u):
        s0 = section(max(low, u - step))
        s1 = section(min(high, u + step))
        gap = min(high, u + step) - max(low, u - step)
        rows.insert(at, section(u))
        slopes.insert(at, tuple(tuple((y - x) / gap for x, y in zip(p, q)) for p, q in zip(s0, s1)))

    for i, u in enumerate(params):
        add_section(i, u)
    i = 0
    while i < len(params) - 1:
        if len(params) > 1500:
            raise GeometryError("a blend needs too many sections")
        h = params[i + 1] - params[i]
        u = params[i] + h / 2
        want = section(u)
        got = tuple(tuple((x + y) / 2 + h * (dx - dy) / 8 for x, y, dx, dy in zip(p, q, dp, dq))
                    for p, q, dp, dq in zip(rows[i], rows[i + 1], slopes[i], slopes[i + 1]))
        worst = max(dist([c / g[3] for c in g[:3]], [c / w[3] for c in w[:3]]) for g, w in zip(got, want))
        if worst > tolerance and h > width * 1e-4:
            params.insert(i + 1, u)
            add_section(i + 1, u)
            continue
        i += 1
    poles = [rows[0]]
    knots = [params[0]] * 4
    for i in range(len(params) - 1):
        h = (params[i + 1] - params[i]) / 3
        poles.append(tuple(tuple(x + d * h for x, d in zip(p, dp)) for p, dp in zip(rows[i], slopes[i])))
        poles.append(tuple(tuple(x - d * h for x, d in zip(p, dp)) for p, dp in zip(rows[i + 1], slopes[i + 1])))
        knots += [params[i + 1]] * 2
    poles.append(rows[-1])
    knots += [params[-1]] * 2
    return BSurface(3, 2, poles, knots, [0.0] * 3 + [0.5] * (2 * parts - 2) + [1.0] * 3, spine.closed, False)
