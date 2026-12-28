# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parasolid XT bodies written as exact STEP B-rep text (no FreeCAD).

Planes, cylinders, cones, spheres, tori, B-splines, offset, swept and spun surfaces
and their curves have an exact STEP counterpart and are carried over number by
number.  Intersection curves, curves given in the parameters of a surface and
rolling-ball blends do not; ``xt_geom`` turns those into splines within 1e-8 m of
the exact definition.  A record that cannot be carried over raises
``NotCovered`` with its name: a face is never left out quietly.

The text goes to Open CASCADE's STEP reader, which gives closed surfaces the seam
edges that Parasolid does not store.
"""

from __future__ import annotations

import math

from . import xt_geom as G, xt_model as M
from .xt_core import XTDamagedError

MM = 1000.0


class NotCovered(Exception):
    """The body holds geometry that has no exact or bounded translation here."""


def _homogeneous(values, size, rational):
    if size not in ((4,) if rational else (3,)):
        raise NotCovered(f"a {'rational ' if rational else ''}spline with points of {size} numbers")
    rows = [tuple(values[i:i + size]) for i in range(0, len(values), size)]
    return rows if rational else [(*r, 1.0) for r in rows]


class Geometry:
    """Curves and surfaces of one stream, evaluated when they are needed."""

    def __init__(self, model: M.Model) -> None:
        self.model = model
        self._surfaces: dict = {}
        self._splines: dict = {}
        self._blends: dict = {}
        self._busy: set = set()
        self._faces_on: dict = {}
        for face in model.stream.of_type(M.FACE):
            self._faces_on.setdefault(face["surface"], []).append(face)

    # ---- splines
    def _knots(self, one, two, count):
        """The full knot vector; Parasolid 10 leaves unused places after the last knot."""
        return G.full_knots(self.model.node(one, 128)["knots"][:count], self.model.node(two, 127)["mult"][:count])

    def b_curve(self, node) -> G.Spline:
        n = self.model.node(node["nurbs"], 136)
        dim, rational = n["vertex_dim"], n["rational"]
        values = self.model.node(n["bspline_vertices"], 45)["vertices"]
        knots = self._knots(n["knots"], n["knot_mult"], n["n_knots"])
        if len(values) != n["n_vertices"] * dim or len(knots) != n["n_vertices"] + n["degree"] + 1:
            raise XTDamagedError(f"spline curve {node.index} has the wrong number of points or knots")
        if dim == (3 if rational else 2):
            points = [tuple(values[i:i + dim]) for i in range(0, len(values), dim)]
            points = points if rational else [(*p, 1.0) for p in points]
        else:
            points = _homogeneous(values, dim, rational)
        return G.Spline(n["degree"], points, knots, rational, bool(n["closed"] or n["periodic"])).clamped()

    def b_surface(self, node) -> G.BSurface:
        n = self.model.node(node["nurbs"], 126)
        nu, nv = n["n_u_vertices"], n["n_v_vertices"]
        values = self.model.node(n["bspline_vertices"], 45)["vertices"]
        ku = self._knots(n["u_knots"], n["u_knot_mult"], n["n_u_knots"])
        kv = self._knots(n["v_knots"], n["v_knot_mult"], n["n_v_knots"])
        if (len(values) != nu * nv * n["vertex_dim"] or len(ku) != nu + n["u_degree"] + 1
                or len(kv) != nv + n["v_degree"] + 1):
            raise XTDamagedError(f"spline surface {node.index} has the wrong number of points or knots")
        flat = _homogeneous(values, n["vertex_dim"], n["rational"])
        rows = [flat[i * nv:(i + 1) * nv] for i in range(nu)]
        out = G.BSurface(n["u_degree"], n["v_degree"], rows, ku, kv,
                         bool(n["u_closed"] or n["u_periodic"]), bool(n["v_closed"] or n["v_periodic"])).clamped()
        out.rational = n["rational"]
        return out

    # ---- surfaces for refinement; .foot() gives the natural normal
    def surface(self, index) -> G.Surface:
        if index in self._surfaces:
            return self._surfaces[index]
        if index in self._busy:
            raise XTDamagedError(f"surface {index} is defined by itself")
        self._busy.add(index)
        try:
            out = self._surface(self.model.node(index))
        finally:
            self._busy.discard(index)
        self._surfaces[index] = out
        return out

    def _surface(self, s) -> G.Surface:
        if s.kind == M.PLANE:
            return G.Plane(s["pvec"], s["normal"])
        if s.kind == M.CYLINDER:
            return G.Cylinder(s["pvec"], s["axis"], s["radius"])
        if s.kind == M.CONE:
            return G.Cone(s["pvec"], s["axis"], s["radius"], s["sin_half_angle"], s["cos_half_angle"])
        if s.kind == M.SPHERE:
            return G.Sphere(s["centre"], s["radius"])
        if s.kind == M.TORUS:
            return G.Torus(s["centre"], s["axis"], s["major_radius"], s["minor_radius"])
        if s.kind == M.B_SURFACE:
            return self.b_surface(s)
        if s.kind == M.OFFSET:
            return G.Offset(self.surface(s["surface"]), s["offset"] * self.sign(s))
        if s.kind == M.SWEPT:
            return G.Extruded(self.spline(self.model.node(s["section"])), s["sweep"])
        if s.kind == M.BLENDED_EDGE:
            return self._pipe(s)
        if s.kind == M.BLEND_BOUND:
            blend = self.model.node(s["blend"], M.BLENDED_EDGE)
            i = s["boundary"]
            if i not in (0, 1):
                raise XTDamagedError(f"blend boundary {s.index} names side {i}")
            own, other = blend["surface"][1 - i], blend["surface"][i]
            one, two = self.model.node(own), self.model.node(other)
            return G.BlendBoundary(self.surface(own), blend["range"][1 - i] * self.sign(one),
                                   self.surface(other), blend["range"][i] * self.sign(two))
        raise NotCovered(f"surface type {self.model.stream.names[s.kind]}")

    @staticmethod
    def sign(node) -> float:
        return 1.0 if node["sense"] == "+" else -1.0

    def _blend_parts(self, s):
        """Spine and the distances from the supports to it, along their natural normals."""
        if s["blend_type"] not in ("R", "E"):
            raise NotCovered(f"a blend of the unknown type {s['blend_type']}")
        shifts = [None if r is None else r * self.sign(self.model.node(i)) for r, i in zip(s["range"], s["surface"])]
        if None in shifts or abs(abs(shifts[0]) - abs(shifts[1])) > 1e-12:
            raise NotCovered("a blend with two different radii")
        return self.spline(self.model.node(s["spine"])), shifts

    def _pipe(self, s) -> G.Pipe:
        """A blend as a support of another; with radius 0 it stands for the curve of a cliff edge."""
        spine, shifts = self._blend_parts(s)
        return G.Pipe(spine, abs(shifts[0]))

    def blend(self, s) -> G.BSurface:
        if s.index not in self._blends:
            spine, shifts = self._blend_parts(s)
            if not shifts[0]:
                raise NotCovered("a face on a blend without a radius")
            one, two = (self.surface(i) for i in s["surface"])
            out = G.blend_surface(self._in_use(s, spine), one, two, shifts)
            out.rational = True
            self._blends[s.index] = out
        return self._blends[s.index]

    def _in_use(self, s, spine) -> G.Spline:
        """The part of a spine that the faces on its blend reach; the rest may have no ball."""
        if s.index not in self._faces_on:
            return spine
        places = [spine.closest(p) for face in self._faces_on[s.index] for p in self._outline(face)]
        if spine.closed or not places:
            return spine
        a, b = min(places), max(places)
        pad = (b - a) * 1e-3
        a, b = max(spine.low, a - pad), min(spine.high, b + pad)
        return spine if b - a > 0.98 * (spine.high - spine.low) or b <= a else spine.part(a, b)

    def _outline(self, face):
        """Points on the edges of a face."""
        m = self.model
        for loop in m.chain(face["loop"], "next", M.LOOP):
            for fin in m.fins(loop):
                edge = m.nodes.get(fin["edge"] or 0)
                start, end = m.ends(edge) if edge else (None, None)
                yield from (m.at(v) for v in (start, end) if v)
                c = m.nodes.get(edge["curve"] or 0) if edge else None
                if c is not None and c.kind == M.TRIMMED:
                    c = m.node(c["basis_curve"])
                if c is None or c.kind != M.INTERSECTION:
                    continue
                points, _ = self.chart(c)
                if start:
                    p, q = (start, end) if c["sense"] == "+" else (end, start)
                    points, _ = _between(points, m.at(p), m.at(q), G.dist(points[0], points[-1]) < 1e-8)
                yield from points

    def _line(self, c) -> G.Spline:
        """A straight line as long as the model needs it; it may be used past its ends."""
        reach = [G.dot(G.sub(n["pvec"], c["pvec"]), c["direction"]) for n in self.model.stream.of_type(M.POINT) if n["pvec"]]
        low, high = (min(reach), max(reach)) if reach else (0.0, 1.0)
        if high - low < 1e-6:
            low, high = low - 1.0, high + 1.0
        ends = [(*G.along(c["pvec"], c["direction"], x), 1.0) for x in (low, high)]
        return G.Spline(1, ends, [low, low, high, high])

    # ---- curves
    def chart(self, node):
        """Points of an intersection curve with its singular ends, and which ends are singular."""
        points = [p for p in self.model.node(node["chart"], M.CHART)["hvec"] if p is not None]
        fixed = []
        for end, at in (("start", 0), ("end", -1)):
            limit = self.model.nodes.get(node[end] or 0)
            if limit is not None and limit.kind == M.LIMIT and limit["type"] == "T" and limit["hvec"]:
                exact = limit["hvec"][0]
                if exact is not None and G.dist(exact, points[at]) > 1e-9:
                    points = [exact] + points if at == 0 else points + [exact]
                fixed.append(at)
        return points, fixed

    def spline(self, c) -> G.Spline:
        """The whole curve as a spline, in its natural direction (used for spines and sections)."""
        if c.index in self._splines:
            return self._splines[c.index]
        if c.index in self._busy:
            raise XTDamagedError(f"curve {c.index} is defined by itself")
        self._busy.add(c.index)
        try:
            if c.kind == M.B_CURVE:
                out = self.b_curve(c)
            elif c.kind == M.INTERSECTION:
                points, fixed = self.chart(c)
                out = G.trace(self.surface(c["surface"][0]), self.surface(c["surface"][1]), points, fixed=fixed,
                              tolerance=G.TOLERANCE / 10)
                out.closed = G.dist(points[0], points[-1]) < 1e-8
            elif c.kind in (M.CIRCLE, M.ELLIPSE):
                out = arc_spline(c)
            elif c.kind == M.LINE:
                out = self._line(c)
            elif c.kind == M.TRIMMED:
                out = self.spline(self.model.node(c["basis_curve"]))
            else:
                raise NotCovered(f"a {self.model.stream.names[c.kind]} as the base of a surface")
        finally:
            self._busy.discard(c.index)
        self._splines[c.index] = out
        return out

    # ---- evaluation in the file's own parameters
    def along(self, index, t):
        """A point of a curve at its Parasolid parameter."""
        c = self.model.node(index)
        if c.kind == M.TRIMMED:
            return self.along(c["basis_curve"], t)
        if c.kind == M.LINE:
            return G.along(c["pvec"], c["direction"], t)
        if c.kind in (M.CIRCLE, M.ELLIPSE):
            a, b = (c["radius"],) * 2 if c.kind == M.CIRCLE else (c["major_radius"], c["minor_radius"])
            return G.along(G.along(c["centre"], c["x_axis"], a * math.cos(t)),
                           G.cross(c["normal"], c["x_axis"]), b * math.sin(t))
        if c.kind == M.B_CURVE:
            return self.spline(c).value(t)
        if c.kind != M.INTERSECTION:
            raise NotCovered(f"a parameter on a {self.model.stream.names[c.kind]}")
        # the parameter counts chord lengths; the point lies in the plane across the chord there
        chart = self.model.node(c["chart"], M.CHART)
        points = [p for p in chart["hvec"] if p is not None]
        rest = (t - chart["base_parameter"]) / (chart.get("base_scale") or 1.0)
        for i, (a, b) in enumerate(zip(points, points[1:])):
            size = G.dist(a, b)
            if rest <= size or i == len(points) - 2:
                break
            rest -= size
        way = G.unit(G.sub(b, a))
        if abs(rest) < 1e-12 or abs(rest - size) < 1e-12:
            return a if abs(rest) < 1e-12 else b
        one, two = (self.surface(i) for i in c["surface"])
        return G.on_both(one, two, G.along(a, way, rest), way, reach=size)[0]

    def _on_blend(self, s, u, v):
        """The point of a blend at (u, v): v measures the angle from the first support to the second."""
        _, shifts = self._blend_parts(s)
        centre = self.along(s["spine"], u)
        ends = [G.unit(G.sub(self.surface(i).foot(centre, None, d)[0], centre)) for i, d in zip(s["surface"], shifts)]
        if self.sign(self.model.node(s["spine"])) < 0:
            ends.reverse()
        angle = math.acos(max(-1.0, min(1.0, G.dot(*ends))))
        side = G.unit(G.sub(ends[1], G.mul(ends[0], math.cos(angle))))
        return G.along(G.along(centre, ends[0], abs(shifts[0]) * math.cos(v * angle)), side, abs(shifts[0]) * math.sin(v * angle))

    def at(self, index, u, v):
        """Point and derivatives of a surface at its Parasolid parameters."""
        s = self.model.node(index)
        if s.kind == M.B_SURFACE:
            return self.surface(index).evaluate(u, v)
        if s.kind == M.OFFSET:
            base, d = s["surface"], s["offset"] * self.sign(s)

            def moved(a, b):
                p, du, dv = self.at(base, a, b)
                return G.along(p, G.unit(G.cross(du, dv)), d)
            e = 1e-6
            return (moved(u, v), G.mul(G.sub(moved(u + e, v), moved(u - e, v)), 0.5 / e),
                    G.mul(G.sub(moved(u, v + e), moved(u, v - e)), 0.5 / e))
        if s.kind == M.BLENDED_EDGE:
            e, f = 1e-6, 1e-4
            return (self._on_blend(s, u, v),
                    G.mul(G.sub(self._on_blend(s, u + e, v), self._on_blend(s, u - e, v)), 0.5 / e),
                    G.mul(G.sub(self._on_blend(s, u, v + f), self._on_blend(s, u, v - f)), 0.5 / f))
        if s.kind == M.SWEPT:
            c = self.model.node(s["section"])
            if c.kind != M.B_CURVE:
                raise NotCovered("a curve on a swept surface with an analytic section")
            section = self.spline(c)
            return G.along(section.value(u), s["sweep"], v), section.tangent(u), s["sweep"]
        if s.kind not in (M.PLANE, M.CYLINDER, M.CONE, M.SPHERE, M.TORUS):
            raise NotCovered(f"a curve in the parameters of a {self.model.stream.names[s.kind]}")
        x = s["x_axis"]
        if s.kind == M.PLANE:
            y = G.cross(s["normal"], x)
            return G.along(G.along(s["pvec"], x, u), y, v), x, y
        a = s["axis"]
        y = G.cross(a, x)
        cu, su = math.cos(u), math.sin(u)
        out = G.add(G.mul(x, cu), G.mul(y, su))
        side = G.add(G.mul(x, -su), G.mul(y, cu))
        if s.kind == M.CYLINDER:
            return G.along(G.along(s["pvec"], out, s["radius"]), a, v), G.mul(side, s["radius"]), a
        if s.kind == M.CONE:
            slope = s["sin_half_angle"] / s["cos_half_angle"]
            r = s["radius"] + v * slope
            return G.along(G.along(s["pvec"], out, r), a, v), G.mul(side, r), G.add(G.mul(out, slope), a)
        cv, sv = math.cos(v), math.sin(v)
        major = 0.0 if s.kind == M.SPHERE else s["major_radius"]
        r = s["radius"] if s.kind == M.SPHERE else s["minor_radius"]
        return (G.along(G.along(s["centre"], out, major + r * cv), a, r * sv), G.mul(side, major + r * cv),
                G.add(G.mul(out, -r * sv), G.mul(a, r * cv)))

    def on_surface(self, curve, tolerance=1e-7) -> G.Spline:
        """The space curve of a curve given in the parameters of a surface, trimmed or whole."""
        trimmed = curve if curve.kind == M.TRIMMED else None
        sp = self.model.node(curve["basis_curve"], M.SP_CURVE) if trimmed else curve
        flat = self.b_curve(self.model.node(sp["b_curve"], M.B_CURVE))
        a, b = (trimmed["parm_1"], trimmed["parm_2"]) if trimmed else (flat.low, flat.high)

        def point(t):
            if flat.closed and not flat.low <= t <= flat.high:
                t = flat.low + (t - flat.low) % (flat.high - flat.low)
            u, v = flat.value(t)
            p, du, dv = self.at(sp["surface"], u, v)
            d = flat.tangent(t)
            return p, G.add(G.mul(du, d[0]), G.mul(dv, d[1]))

        low, high = min(a, b), max(a, b)
        params = [low] + [k for k in sorted(set(flat.knots)) if low + 1e-12 < k < high - 1e-12] + [high]
        if len(params) < 5:
            params = [low + (high - low) * i / 4 for i in range(5)]
        got = [point(t) for t in params]
        i = 0
        while i < len(params) - 1:
            if len(params) > G.MAX_POINTS:
                raise NotCovered("a curve on a surface that needs too many points")
            (p, d), (q, e), h = got[i], got[i + 1], params[i + 1] - params[i]
            mid = G.add(G.mul(G.add(p, q), 0.5), G.mul(G.sub(d, e), h / 8))
            t = params[i] + h / 2
            exact = point(t)
            if G.dist(mid, exact[0]) > tolerance and h > 1e-9 * (high - low):
                params.insert(i + 1, t)
                got.insert(i + 1, exact)
                continue
            i += 1
        poles, knots = [got[0][0]], [params[0]] * 4
        for i in range(len(params) - 1):
            h = (params[i + 1] - params[i]) / 3
            poles += [G.along(got[i][0], got[i][1], h), G.along(got[i + 1][0], got[i + 1][1], -h)]
            knots += [params[i + 1]] * 2
        poles.append(got[-1][0])
        knots += [params[-1]] * 2
        out = G.Spline(3, [(*p, 1.0) for p in poles], knots)
        return out if a <= b else reverse(out)


def reverse(s: G.Spline) -> G.Spline:
    top = s.knots[0] + s.knots[-1]
    return G.Spline(s.degree, s.points[::-1], [top - k for k in s.knots[::-1]], s.rational, s.closed)


def arc_spline(c) -> G.Spline:
    """A full circle or ellipse as an exact rational quadratic."""
    x, y = c["x_axis"], G.cross(c["normal"], c["x_axis"])
    a, b = (c["radius"], c["radius"]) if c.kind == M.CIRCLE else (c["major_radius"], c["minor_radius"])
    h = math.sqrt(0.5)
    corners = [(1, 0, 1), (1, 1, h), (0, 1, 1), (-1, 1, h), (-1, 0, 1), (-1, -1, h), (0, -1, 1), (1, -1, h), (1, 0, 1)]
    points = [(*G.mul(G.along(G.along(c["centre"], x, a * p), y, b * q), w), w) for p, q, w in corners]
    q = math.pi / 2
    return G.Spline(2, points, [0.0] * 3 + [q, q, 2 * q, 2 * q, 3 * q, 3 * q] + [4 * q] * 3, True, True)


class Writer:
    """One body as a STEP file; ``faces`` lists the XT face records in the order they are written."""

    def __init__(self, geometry: Geometry) -> None:
        self.geometry, self.model = geometry, geometry.model
        self.lines: list[str] = []
        self.faces: list = []
        self.vertices: list = []
        self._cache: dict = {}

    # ---- entities
    def _new(self, text: str) -> str:
        self.lines.append(f"#{len(self.lines) + 1}={text};")
        return f"#{len(self.lines)}"

    @staticmethod
    def _real(value) -> str:
        if value is None or not math.isfinite(value):
            raise XTDamagedError("a length or direction is unset or not a number")
        text = repr(float(value)).upper()
        return text if "." in text else text.replace("E", ".E") if "E" in text else text + "."

    def _point(self, p) -> str:
        if p is None:
            raise XTDamagedError("a position is unset")
        return self._new("CARTESIAN_POINT('',(%s))" % ",".join(self._real(c * MM) for c in p))

    def _dir(self, d) -> str:
        if d is None:
            raise XTDamagedError("a direction is unset")
        return self._new("DIRECTION('',(%s))" % ",".join(self._real(c) for c in G.unit(d)))

    def _axes(self, origin, axis, x_axis) -> str:
        return self._new(f"AXIS2_PLACEMENT_3D('',{self._point(origin)},{self._dir(axis)},{self._dir(x_axis)})")

    def _spline_curve(self, s: G.Spline) -> str:
        values, counts = G.compress(s.knots)
        rational = s.rational
        poles = ",".join(self._point([c / p[-1] for c in p[:-1]]) for p in s.points)
        shape = (f"{s.degree},({poles}),.UNSPECIFIED.,{'.T.' if s.closed else '.F.'},.U.")
        knots = f"({','.join(map(str, counts))}),({','.join(self._real(k) for k in values)}),.UNSPECIFIED."
        if not rational:
            return self._new(f"B_SPLINE_CURVE_WITH_KNOTS('',{shape},{knots})")
        weights = ",".join(self._real(p[-1]) for p in s.points)
        return self._new(f"(BOUNDED_CURVE()B_SPLINE_CURVE({shape})B_SPLINE_CURVE_WITH_KNOTS({knots})CURVE()"
                         f"GEOMETRIC_REPRESENTATION_ITEM()RATIONAL_B_SPLINE_CURVE(({weights}))REPRESENTATION_ITEM(''))")

    def _spline_surface(self, s: G.BSurface) -> str:
        uk, um = G.compress(s.ku)
        vk, vm = G.compress(s.kv)
        rows = ",".join("(%s)" % ",".join(self._point([c / p[3] for c in p[:3]]) for p in row) for row in s.rows)
        flags = ",".join(".T." if w else ".F." for w in s.wrap)
        shape = f"{s.pu},{s.pv},({rows}),.UNSPECIFIED.,{flags},.U."
        knots = (f"({','.join(map(str, um))}),({','.join(map(str, vm))}),({','.join(self._real(k) for k in uk)}),"
                 f"({','.join(self._real(k) for k in vk)}),.UNSPECIFIED.")
        if not s.rational:
            return self._new(f"B_SPLINE_SURFACE_WITH_KNOTS('',{shape},{knots})")
        weights = ",".join("(%s)" % ",".join(self._real(p[3]) for p in row) for row in s.rows)
        return self._new(f"(BOUNDED_SURFACE()B_SPLINE_SURFACE({shape})B_SPLINE_SURFACE_WITH_KNOTS({knots})"
                         f"GEOMETRIC_REPRESENTATION_ITEM()RATIONAL_B_SPLINE_SURFACE(({weights}))REPRESENTATION_ITEM('')"
                         "SURFACE())")

    def _curve(self, c) -> str:
        """An exact curve in its natural direction."""
        if c.kind == M.LINE:
            vector = self._new(f"VECTOR('',{self._dir(c['direction'])},1.)")
            return self._new(f"LINE('',{self._point(c['pvec'])},{vector})")
        if c.kind == M.CIRCLE:
            return self._new(f"CIRCLE('',{self._axes(c['centre'], c['normal'], c['x_axis'])},{self._real(c['radius'] * MM)})")
        if c.kind == M.ELLIPSE:
            return self._new(f"ELLIPSE('',{self._axes(c['centre'], c['normal'], c['x_axis'])},"
                             f"{self._real(c['major_radius'] * MM)},{self._real(c['minor_radius'] * MM)})")
        if c.kind == M.B_CURVE:
            return self._spline_curve(self.geometry.spline(c))
        raise NotCovered(f"a {self.model.stream.names[c.kind]} as the base of a surface")

    def _surface(self, s) -> tuple[str, bool]:
        """The surface and whether its STEP normal is Parasolid's natural normal."""
        key = ("surface", s.index)
        if key not in self._cache:
            self._cache[key] = self._make_surface(s)
        return self._cache[key]

    def _make_surface(self, s) -> tuple[str, bool]:
        real = self._real
        if s.kind == M.PLANE:
            return self._new(f"PLANE('',{self._axes(s['pvec'], s['normal'], s['x_axis'])})"), True
        if s.kind == M.CYLINDER:
            return self._new(f"CYLINDRICAL_SURFACE('',{self._axes(s['pvec'], s['axis'], s['x_axis'])},"
                             f"{real(s['radius'] * MM)})"), True
        if s.kind == M.CONE:
            half = math.atan2(s["sin_half_angle"], s["cos_half_angle"])
            return self._new(f"CONICAL_SURFACE('',{self._axes(s['pvec'], s['axis'], s['x_axis'])},"
                             f"{real(s['radius'] * MM)},{real(half)})"), True
        if s.kind == M.SPHERE:
            return self._new(f"SPHERICAL_SURFACE('',{self._axes(s['centre'], s['axis'], s['x_axis'])},"
                             f"{real(s['radius'] * MM)})"), True
        if s.kind == M.TORUS:
            major, minor = s["major_radius"], s["minor_radius"]
            if major > minor:
                return self._new(f"TOROIDAL_SURFACE('',{self._axes(s['centre'], s['axis'], s['x_axis'])},"
                                 f"{real(major * MM)},{real(minor * MM)})"), True
            return self._crossing_torus(s), True
        if s.kind == M.B_SURFACE:
            return self._spline_surface(self.geometry.surface(s.index)), True
        if s.kind == M.OFFSET:
            base = self.model.node(s["surface"])
            made, natural = self._surface(base)
            distance = s["offset"] * self.geometry.sign(s) * (1 if natural else -1)
            return self._new(f"OFFSET_SURFACE('',{made},{real(distance * MM)},.U.)"), natural
        if s.kind == M.SWEPT:
            vector = self._new(f"VECTOR('',{self._dir(s['sweep'])},1.)")
            section = self._curve(self.model.node(s["section"]))
            return self._new(f"SURFACE_OF_LINEAR_EXTRUSION('',{section},{vector})"), True
        if s.kind == M.SPUN:
            axis = self._new(f"AXIS1_PLACEMENT('',{self._point(s['base'])},{self._dir(s['axis'])})")
            section = self._curve(self.model.node(s["profile"]))
            # Parasolid counts the angle second, STEP first: the normals are opposite
            return self._new(f"SURFACE_OF_REVOLUTION('',{section},{axis})"), False
        if s.kind == M.BLENDED_EDGE:
            surface = self.geometry.blend(s)
            u, v = (surface.box[0] + surface.box[1]) / 2, 0.5
            _, du, dv = surface.evaluate(u, v)
            spine = self.model.node(s["spine"])
            # v runs from the first support to the second, or back when the spine is reversed
            natural = G.cross(du, dv if spine["sense"] == "+" else G.mul(dv, -1.0))
            return self._spline_surface(surface), G.dot(G.cross(du, dv), natural) > 0
        raise NotCovered(f"surface type {self.model.stream.names[s.kind]}")

    def _crossing_torus(self, s) -> str:
        """A torus that meets its own axis, as the revolution of the arc that is in use."""
        major, minor, a, x = s["major_radius"], s["minor_radius"], s["axis"], s["x_axis"]
        reach = math.acos(max(-1.0, min(1.0, -major / minor)))
        centre = G.along(s["centre"], x, major)
        normal = G.cross(x, a)
        circle = self._new(f"CIRCLE('',{self._axes(centre, normal, x)},{self._real(minor * MM)})")
        ends = [self._point(G.along(G.along(centre, x, minor * math.cos(t)), a, minor * math.sin(t))) for t in (-reach, reach)]
        arc = self._new(f"TRIMMED_CURVE('',{circle},({ends[0]},PARAMETER_VALUE({self._real(-reach)})),"
                        f"({ends[1]},PARAMETER_VALUE({self._real(reach)})),.T.,.PARAMETER.)")
        axis = self._new(f"AXIS1_PLACEMENT('',{self._point(s['centre'])},{self._dir(a)})")
        return self._new(f"SURFACE_OF_REVOLUTION('',{arc},{axis})")

    # ---- topology
    def _vertex(self, vertex) -> str:
        key = ("vertex", vertex.index)
        if key not in self._cache:
            self._cache[key] = self._new(f"VERTEX_POINT('',{self._point(self.model.at(vertex))})")
            self.vertices.append(vertex)
        return self._cache[key]

    def _edge(self, edge) -> str:
        key = ("edge", edge.index)
        if key not in self._cache:
            curve, same, start, end = self._edge_curve(edge)
            self._cache[key] = self._new(f"EDGE_CURVE('',{start},{end},{curve},{'.T.' if same else '.F.'})")
        return self._cache[key]

    def _edge_curve(self, edge):
        model, geometry = self.model, self.geometry
        start, end = model.ends(edge)
        v0, v1 = (self._vertex(start), self._vertex(end)) if start else (None, None)
        c = model.nodes.get(edge["curve"] or 0)
        if c is None:
            return self._tolerant(edge, start, end, v0, v1)
        natural = c["sense"] == "+"
        if c.kind == M.TRIMMED:
            basis = model.node(c["basis_curve"])
            if basis.kind == M.SP_CURVE:
                return self._spline_curve(geometry.on_surface(c)), True, v0, v1
            c, natural = basis, basis["sense"] == "+"
        if c.kind == M.SP_CURVE:
            s = geometry.on_surface(c)
            if v0 is None:
                v0 = v1 = self._new(f"VERTEX_POINT('',{self._point(s.value(s.low))})")
            return self._spline_curve(s), natural, v0, v1
        if c.kind == M.INTERSECTION:
            return self._intersection(c, natural, start, end, v0, v1)
        if start is None:
            if c.kind == M.LINE:
                raise XTDamagedError(f"edge {edge.index} is a closed ring on a straight line")
            if c.kind == M.B_CURVE:
                ring = geometry.spline(c).value(geometry.spline(c).low)
            else:
                ring = G.along(c["centre"], c["x_axis"], c["radius"] if c.kind == M.CIRCLE else c["major_radius"])
            v0 = v1 = self._new(f"VERTEX_POINT('',{self._point(ring)})")
            return self._curve(c), natural, v0, v1
        if c.kind == M.B_CURVE:
            spline = geometry.spline(c)
            if spline.closed:
                p, q = (start, end) if natural else (end, start)
                a, b = spline.closest(model.at(p)), spline.closest(model.at(q))
                width = spline.high - spline.low
                if a > spline.high - 1e-9 * width:
                    a = spline.low
                if b <= a + 1e-9 * width:
                    b += width
                if a > spline.low + 1e-9 * width and b > spline.high + 1e-9 * width:
                    return self._spline_curve(spline.part(a, b)), natural, v0, v1
        return self._curve(c), natural, v0, v1

    def _intersection(self, c, natural, start, end, v0, v1):
        geometry = self.geometry
        points, fixed = geometry.chart(c)
        closed = G.dist(points[0], points[-1]) < 1e-8
        if start is None:
            s = geometry.spline(c)
            v0 = v1 = self._new(f"VERTEX_POINT('',{self._point(s.value(s.low))})")
            return self._spline_curve(s), natural, v0, v1
        p, q = self.model.at(start), self.model.at(end)
        if not natural:
            p, q = q, p
        chain, ends = _between(points, p, q, closed)
        singular = [at for at, place in zip((0, -1), (p, q))
                    if any(G.dist(place, points[f]) < 1e-7 for f in fixed)]
        del ends
        s = G.trace(geometry.surface(c["surface"][0]), geometry.surface(c["surface"][1]), chain, fixed=singular)
        s.closed = start.index == end.index
        return self._spline_curve(s), natural, v0, v1

    def _tolerant(self, edge, start, end, v0, v1):
        """An edge with a tolerance has no curve of its own, only one on each face."""
        model = self.model
        one = model.node(edge["halfedge"], M.FIN)
        for fin in (one, model.node(one["other"], M.FIN)):
            c = model.nodes.get(fin["curve"] or 0)
            if c is None:
                continue
            if c.kind == M.TRIMMED and model.node(c["basis_curve"]).kind == M.SP_CURVE:
                s = self.geometry.on_surface(c)
                if v0 is None:
                    v0 = v1 = self._new(f"VERTEX_POINT('',{self._point(s.value(s.low))})")
                return self._spline_curve(s), model.positive(fin, edge), v0, v1
            if c.kind == M.TRIMMED:
                basis = model.node(c["basis_curve"])
                if basis.kind != M.INTERSECTION and v0 is not None:
                    return self._curve(basis), (basis["sense"] == "+") == model.positive(fin, edge), v0, v1
        raise NotCovered(f"edge {edge.index} without a curve")

    def _face(self, face) -> str:
        s = self.model.nodes.get(face["surface"] or 0)
        if s is None:
            raise NotCovered(f"face {face.index} without a surface")
        try:
            surface, natural = self._surface(s)
            bounds = [self._bound(loop) for loop in self.model.chain(face["loop"], "next", M.LOOP)]
        except G.GeometryError as err:
            raise NotCovered(f"face {face.index} ({self.model.stream.names[s.kind].lower()}): {err}") from err
        if not bounds:
            bounds = [self._no_bound(s)]
        same = ((face["sense"] == s["sense"]) == natural)
        self.faces.append(face)
        return self._new(f"ADVANCED_FACE('',({','.join(bounds)}),{surface},{'.T.' if same else '.F.'})")

    def _bound(self, loop) -> str:
        fins = self.model.fins(loop)
        if len(fins) == 1 and not self.model.nodes.get(fins[0]["edge"] or 0):
            vertex = self._vertex(self.model.node(fins[0]["vertex"], M.VERTEX))
            made = self._new(f"VERTEX_LOOP('',{vertex})")
        else:
            uses = []
            for fin in fins:
                edge = self.model.node(fin["edge"], M.EDGE)
                uses.append(self._new(f"ORIENTED_EDGE('',*,*,{self._edge(edge)},"
                                      f"{'.T.' if self.model.positive(fin, edge) else '.F.'})"))
            made = self._new(f"EDGE_LOOP('',({','.join(uses)}))")
        return self._new(f"FACE_BOUND('',{made},.T.)")

    def _no_bound(self, s) -> str:
        """A whole sphere or torus has no boundary in Parasolid; STEP wants a point on it."""
        if s.kind == M.SPHERE:
            place = G.along(s["centre"], s["axis"], s["radius"])
        elif s.kind == M.TORUS:
            place = G.along(s["centre"], s["x_axis"], s["major_radius"] + s["minor_radius"])
        else:
            raise NotCovered(f"a whole {self.model.stream.names[s.kind].lower()} without edges")
        return self._new(f"FACE_BOUND('',{self._new(f'VERTEX_LOOP({chr(39) * 2},{self._vertex_at(place)})')},.T.)")

    def _vertex_at(self, place) -> str:
        return self._new(f"VERTEX_POINT('',{self._point(place)})")

    def body(self, body) -> str:
        """The STEP text of a solid or sheet body."""
        items, regions = [], {}
        for kind, region, faces in self.model.shells(body):
            made = [self._face(f) for f in faces]
            if not made:
                continue
            if kind == "solid":
                regions.setdefault(region, []).append((self._size(faces), self._new(f"CLOSED_SHELL('',({','.join(made)}))")))
            else:
                shell = self._new(f"OPEN_SHELL('',({','.join(made)}))")
                items.append(self._new(f"SHELL_BASED_SURFACE_MODEL('',({shell}))"))
        for shells in regions.values():
            shells.sort(key=lambda s: -s[0])
            outer = shells[0][1]
            if len(shells) == 1:
                items.append(self._new(f"MANIFOLD_SOLID_BREP('',{outer})"))
            else:
                voids = ",".join(self._new(f"ORIENTED_CLOSED_SHELL('',*,{s},.T.)") for _, s in shells[1:])
                items.append(self._new(f"BREP_WITH_VOIDS('',{outer},({voids}))"))
        if not items:
            raise NotCovered("a body without faces")
        solid = any("SOLID_BREP" in line or "BREP_WITH_VOIDS" in line for line in self.lines)
        return self._file(items, "ADVANCED_BREP_SHAPE_REPRESENTATION" if solid else "MANIFOLD_SURFACE_SHAPE_REPRESENTATION")

    def _size(self, faces) -> float:
        """Extent of a shell, to tell the outer one from the cavities inside it."""
        low, high = [math.inf] * 3, [-math.inf] * 3

        def cover(p, margin=0.0):
            for i in range(3):
                low[i], high[i] = min(low[i], p[i] - margin), max(high[i], p[i] + margin)
        for face in faces:
            loops = self.model.chain(face["loop"], "next", M.LOOP)
            for loop in loops:
                for fin in self.model.fins(loop):
                    vertex = self.model.nodes.get(fin["vertex"] or 0)
                    if vertex is not None:
                        cover(self.model.at(vertex))
                    edge = self.model.nodes.get(fin["edge"] or 0)
                    c = self.model.nodes.get(edge["curve"] or 0) if edge else None
                    if c is not None and c.kind in (M.CIRCLE, M.ELLIPSE) and vertex is None:
                        cover(c["centre"], c.get("radius") or c.get("major_radius"))
            if not loops:
                s = self.model.node(face["surface"])
                cover(s["centre"], (s.get("major_radius") or 0.0) + (s.get("radius") or s.get("minor_radius")))
        return sum(max(0.0, h - lo) for lo, h in zip(low, high))

    def _file(self, items, representation) -> str:
        origin = self._axes((0, 0, 0), (0, 0, 1), (1, 0, 0))
        length = self._new("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
        angle = self._new("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
        solid = self._new("(NAMED_UNIT(*)SI_UNIT($,.STERADIAN.)SOLID_ANGLE_UNIT())")
        fuzz = self._new(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-5),{length},'distance_accuracy_value','')")
        context = self._new("(GEOMETRIC_REPRESENTATION_CONTEXT(3)GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT"
                            f"(({fuzz}))GLOBAL_UNIT_ASSIGNED_CONTEXT(({length},{angle},{solid}))"
                            "REPRESENTATION_CONTEXT('',''))")
        shape = self._new(f"{representation}('',({','.join([origin, *items])}),{context})")
        application = self._new("APPLICATION_CONTEXT('automotive design')")
        product_context = self._new(f"PRODUCT_CONTEXT('',{application},'mechanical')")
        product = self._new(f"PRODUCT('body','body','',({product_context}))")
        formation = self._new(f"PRODUCT_DEFINITION_FORMATION('','',{product})")
        definition_context = self._new(f"PRODUCT_DEFINITION_CONTEXT('part definition',{application},'design')")
        definition = self._new(f"PRODUCT_DEFINITION('','',{formation},{definition_context})")
        definition_shape = self._new(f"PRODUCT_DEFINITION_SHAPE('','',{definition})")
        self._new(f"SHAPE_DEFINITION_REPRESENTATION({definition_shape},{shape})")
        data = "\n".join(self.lines)
        return ("ISO-10303-21;\nHEADER;\nFILE_DESCRIPTION((''),'2;1');\nFILE_NAME('','',(''),(''),'','','');\n"
                "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));\nENDSEC;\nDATA;\n"
                f"{data}\nENDSEC;\nEND-ISO-10303-21;\n")


def _between(points, p, q, closed):
    """The chart points between two places on its curve, with the places themselves as ends."""
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + G.dist(a, b))
    total = lengths[-1]

    def locate(x):
        best = (math.inf, 0.0)
        for i in range(len(points) - 1):
            d = G.sub(points[i + 1], points[i])
            size = G.dot(d, d)
            t = max(0.0, min(1.0, G.dot(G.sub(x, points[i]), d) / size)) if size else 0.0
            away = G.dist(x, G.along(points[i], d, t))
            if away < best[0]:
                best = (away, lengths[i] + t * math.sqrt(size))
        return best[1]

    a, b = locate(p), locate(q)
    margin = total * 1e-7 + 1e-8
    inner = [(s, x) for s, x in zip(lengths, points)]
    if closed:
        if b <= a + margin:
            b += total
        inner = inner[:-1] + [(s + total, x) for s, x in inner]
    elif b < a:
        raise XTDamagedError("an edge runs against the direction of its intersection curve")
    chain = [p] + [x for s, x in inner if a + margin < s < b - margin] + [q]
    return chain, (a, b)
