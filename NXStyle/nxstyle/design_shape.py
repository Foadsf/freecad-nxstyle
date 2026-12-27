# SPDX-License-Identifier: LGPL-2.1-or-later
"""The geometry of Divide Face, Emboss, Variable Radius Blend, Tube, Law Extension, the derived curves and the
clothoid: no document, no window. Like direct_shape, each function returns a shape or raises ValueError with a
sentence for the dialog."""

import math

import FreeCAD as App
import Part

from . import clothoid_core, derived_curves_core, surface_ops_core
from .direct_shape import LINEAR, checked, describe, find_again, kind, outward, plane_of, point_on

V = App.Vector


def _big_face(point, normal, size):
    ref = V(1, 0, 0) if abs(normal.x) < 0.9 else V(0, 1, 0)
    a = normal.cross(ref).normalize()
    b = normal.cross(a).normalize()
    c = [point + a * x * size + b * y * size for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    return Part.Face(Part.makePolygon([*c, c[0]]))


# ------------------------------------------------------------------ Divide Face
def divide(solid, faces, cutters):
    """The solid with the faces divided. cutters: (point, normal) of planes, or shapes; curves cut along the face's
    normal, on that face only."""
    size = 2 * solid.BoundBox.DiagonalLength + 1
    pieces = {}
    for face in faces:
        p, n = outward(solid, face)
        tools = []
        for c in cutters:
            if isinstance(c, tuple):
                foot = p - V(c[1]) * (p - c[0]).dot(V(c[1]))
                tools.append(_big_face(foot, V(c[1]), size))
            elif c.Faces:
                tools.append(c)
            else:
                for e in c.Edges:
                    if kind(face) == "Plane" and e.distToShape(face)[0] < LINEAR and _in_plane(e, p, n):
                        tools.append(e)
                    else:
                        far = n * size
                        swept = e.copy()
                        swept.translate(far * -0.5)
                        tools.append(swept.extrude(far))
        fused, parts = face.generalFuse(tools)
        mine = parts[0]
        mine = mine if isinstance(mine, list) else mine.Faces or [mine]
        found = [f for m in mine for f in m.Faces]
        if len(found) < 2:
            raise ValueError(f"Divide Face: the divider does not cross {describe(solid, face)}")
        pieces[describe(solid, face)] = found
    new = []
    for f in solid.Faces:
        new += pieces.get(describe(solid, f), [f])
    shell = Part.Shell(new)
    shell.sewShape()
    result = Part.Solid(shell)
    if result.Volume < 0:
        result.reverse()
    if not result.isValid() or abs(result.Volume - solid.Volume) > 1e-6 * solid.Volume:
        raise ValueError("Divide Face: the divided faces do not close the solid")
    return result


def crossed(solid, cutter):
    """The FaceN a divider crosses."""
    out = []
    for i, face in enumerate(solid.Faces, 1):
        try:
            divide(solid, [face], [cutter])
            out.append(f"Face{i}")
        except Exception:
            pass
    return out


def face_under(solid, section):
    """The FaceN nearest to a section, along its own normal."""
    flat = Part.makeFace(outline([section], "Emboss"), "Part::FaceMakerBullseye").Faces[0]
    p, u, v = point_on(flat)
    reach = 2 * solid.BoundBox.DiagonalLength + (p - solid.BoundBox.Center).Length + 1
    n = flat.normalAt(u, v) * reach
    line = Part.makeLine(p - n, p + n)
    hits = []
    for i, face in enumerate(solid.Faces, 1):
        for point in (x.Point for x in line.common(face).Vertexes or face.section(line).Vertexes):
            hits.append(((point - p).Length, i))
    if not hits:
        raise ValueError("Emboss: the section does not lie over the part")
    return f"Face{min(hits)[1]}"


def _in_plane(edge, point, normal):
    a, b = edge.FirstParameter, edge.LastParameter
    return all(abs((edge.valueAt(a + (b - a) * k / 4) - point).dot(normal)) < LINEAR for k in range(5))


# ------------------------------------------------------------------ Emboss
def outline(shapes, name):
    """The closed wires of the section's sketches and edges; ValueError when one is open."""
    edges = [e for s in shapes for e in s.Edges]
    if not edges:
        raise ValueError(f"{name}: the section has no curves")
    wires = [Part.Wire(group) for group in Part.sortEdges(edges)]
    if any(not w.isClosed() for w in wires):
        raise ValueError(f"{name}: the section is not closed")
    return wires


def emboss(solid, face, section, height, draft=0.0):
    """Raise (+) or recess (-) the section on the face, at a constant height above it."""
    if abs(height) < 1e-6:
        raise ValueError("Emboss: the height is zero")
    wires = outline(section, "Emboss")
    flat = Part.makeFace(wires, "Part::FaceMakerBullseye")
    _q, su, sv = point_on(flat.Faces[0])
    way = flat.Faces[0].normalAt(su, sv).normalize()
    if kind(face) == "Plane":
        tool = _on_plane(solid, face, wires, flat, way, height, draft)
    else:
        if abs(draft) > 1e-9:
            raise ValueError("Emboss: draft is offered on planar faces only")
        tool = _on_curved(solid, face, flat, way, height)
    result = checked(solid.fuse(tool) if height > 0 else solid.cut(tool), "Emboss", solids=len(solid.Solids))
    if abs(result.Volume - solid.Volume) < 1e-9 * solid.Volume:
        raise ValueError("Emboss: the section does not lie over the face")
    return result


def _on_plane(solid, face, wires, flat, way, height, draft):
    p, n = outward(solid, face)
    if way.cross(n).Length > 1e-6:
        raise ValueError("Emboss: the section must be parallel to the planar face")
    drop = n * (p - wires[0].Vertexes[0].Point).dot(n)
    if abs(draft) < 1e-9:
        base = flat.copy()
        base.translate(drop)
        return base.extrude(n * height)
    if not -80 <= draft <= 80:
        raise ValueError("Emboss: the draft angle must be between -80 and 80 degrees")
    inset = abs(height) * math.tan(math.radians(draft))
    solids = []
    for f in flat.Faces:
        try:
            tip = f.makeOffset2D(-inset, 2)               # 2: corners stay corners
        except Exception:
            raise ValueError("Emboss: the draft closes the section before the full height")
        tips = tip.Faces[0].Wires if tip.Faces else tip.Wires
        if len(tips) != len(f.Wires):
            raise ValueError("Emboss: the draft closes the section before the full height")
        lofts = []
        for low, high in zip(_outer_first(f), _outer_first(tip.Faces[0] if tip.Faces else Part.Face(tips))):
            low, high = low.copy(), high.copy()
            low.translate(drop)
            high.translate(drop + n * height)
            lofts.append(Part.makeLoft([low, high], True, True))
        body = lofts[0]
        for hole in lofts[1:]:
            body = body.cut(hole)
        solids.append(body)
    out = solids[0]
    for s in solids[1:]:
        out = out.fuse(s)
    return out


def _outer_first(face):
    outer = face.OuterWire
    rest = [w for w in face.Wires if not w.isSame(outer)]
    return [outer, *sorted(rest, key=lambda w: (round(w.CenterOfMass.x, 3), round(w.CenterOfMass.y, 3)))]


def _on_curved(solid, face, flat, way, height):
    reach = 2 * solid.BoundBox.DiagonalLength + (flat.CenterOfMass - solid.BoundBox.Center).Length
    _p, n = outward(solid, face)
    q, u, v = point_on(face)
    layer = face.makeOffsetShape(height if face.normalAt(u, v).dot(n) > 0 else -height, 1e-3, fill=True)
    beam = flat.extrude(way * reach).fuse(flat.extrude(way * -reach))
    tool = beam.common(layer)
    if tool.isNull() or not tool.Solids:
        raise ValueError("Emboss: the section does not lie over the face")
    centre = flat.CenterOfMass                            # through a closed shaft the section meets both sides
    near = min(s.CenterOfMass.distanceToPoint(centre) for s in tool.Solids)
    keep = [s for s in tool.Solids
            if s.CenterOfMass.distanceToPoint(centre) < near + solid.BoundBox.DiagonalLength * 0.25]
    out = keep[0]
    for s in keep[1:]:
        out = out.fuse(s)
    return out


# ------------------------------------------------------------------ Variable Radius Blend
def _key(p):
    return round(p.x, 6), round(p.y, 6), round(p.z, 6)


def edge_records(shape):
    """{'EdgeN': (v0, v1, out0, out1)} for selection_core.chain: the end points, and the unit tangents there
    pointing into the edge (from the curve's parameters, so a reversed edge is no trouble)."""
    out = {}
    for i, e in enumerate(shape.Edges, 1):
        try:
            if e.Length < 1e-9:
                continue
            a, b = e.FirstParameter, e.LastParameter
            t0, t1 = e.tangentAt(a).normalize(), e.tangentAt(b).normalize()
            out[f"Edge{i}"] = (_key(e.valueAt(a)), _key(e.valueAt(b)), (t0.x, t0.y, t0.z), (-t1.x, -t1.y, -t1.z))
        except Exception:
            continue                                      # a curve without tangents (degenerate): only picked on its own
    return out


def variable_blend(solid, edges, start, end):
    """A blend whose radius runs evenly from start to end. Edges that run on smoothly are one blend: OpenCASCADE
    follows them from any one of them, so each smooth run is given to it once."""
    from . import selection_core
    if min(start, end) <= 0:
        raise ValueError("Variable Radius Blend: both radii must be positive")
    records, taken, seeds = edge_records(solid), set(), []
    for e in edges:
        name = find_again(e, solid)
        if name is None or name in taken:
            continue
        taken.update(selection_core.chain(records, name, "tangent"))
        seeds.append(solid.getElement(name))
    try:
        result = solid.makeFillet(start, end, seeds)
    except Exception:
        raise ValueError(f"Variable Radius Blend: {start:g} to {end:g} mm does not fit these edges")
    return checked(result, "Variable Radius Blend", solids=len(solid.Solids))


# ------------------------------------------------------------------ Tube
def tube(path, outer, inner=0.0):
    """A round rod or pipe along the path; several separate paths give a compound."""
    if outer <= 0 or inner < 0 or inner >= outer:
        raise ValueError("Tube: the outer diameter must be positive and larger than the inner one")
    edges = [e for s in path for e in s.Edges]
    if not edges:
        raise ValueError("Tube: select the path")
    solids = []
    for group in Part.sortEdges(edges):
        spine = Part.Wire(group)
        ends = spine.OrderedEdges
        for a, b in zip(ends, ends[1:] + (ends[:1] if spine.isClosed() and len(ends) > 1 else [])):
            if not _smooth(a, b):
                raise ValueError("Tube: the path has a sharp corner; round it first")
        start = spine.OrderedVertexes[0].Point
        first = ends[0]
        at = first.Curve.parameter(start)
        along = first.tangentAt(at)

        def swept(d):
            ring = Part.Wire(Part.makeCircle(d / 2, start, along))
            s = spine.makePipeShell([ring], True, False)
            s = s if s.Solids else Part.Solid(s.Shells[0])
            if s.Volume < 0:
                s.reverse()
            return s
        try:
            made = swept(outer) if inner <= 0 else swept(outer).cut(swept(inner))
        except Exception:
            made = None
        if made is None or not made.Solids or not made.isValid():
            raise ValueError("Tube: the path bends more tightly than the tube's radius")
        for e in ends:
            r = _tightest(e)
            if r is not None and r < outer / 2 - 1e-9:
                raise ValueError(f"Tube: the path bends with a radius of {r:.3g} mm, less than the tube's {outer / 2:g} mm")
        solids.append(made.Solids[0] if len(made.Solids) == 1 else made)
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


def _smooth(a, b):
    """Whether two edges that share an end point run on without a corner."""
    for u in (a.FirstParameter, a.LastParameter):
        for w in (b.FirstParameter, b.LastParameter):
            if (a.valueAt(u) - b.valueAt(w)).Length < LINEAR \
                    and a.tangentAt(u).normalize().cross(b.tangentAt(w).normalize()).Length < 1e-3:
                return True
    return False


def _tightest(edge):
    if type(edge.Curve).__name__ == "Line":
        return None
    a, b = edge.FirstParameter, edge.LastParameter
    most = 0.0
    for k in range(33):
        try:
            most = max(most, abs(edge.curvatureAt(a + (b - a) * k / 32)))
        except Exception:
            pass
    return 1 / most if most > 1e-12 else None


# ------------------------------------------------------------------ Law Extension
def law_extension(face, edge, start, end, angle=0.0, thickness=0.0, samples=24):
    """A ruled sheet from the edge: start..end long, at the angle from the face's tangent towards its normal."""
    problems = surface_ops_core.validate_law_extension(start, end, angle, thickness)
    if problems:
        raise ValueError("Law Extension: " + "; ".join(problems))
    if edge.distToShape(face)[0] > LINEAR:
        raise ValueError("Law Extension: the edge is not on the reference face")
    a, b = edge.FirstParameter, edge.LastParameter
    n = 2 if type(edge.Curve).__name__ == "Line" and kind(face) == "Plane" else samples + 1
    probe = max(min(edge.Length, face.BoundBox.DiagonalLength) * 1e-3, 1e-3)
    tips = []
    for i in range(n):
        s = i / (n - 1)
        p = edge.valueAt(a + s * (b - a))
        t = edge.tangentAt(a + s * (b - a)).normalize()
        u, v = face.Surface.parameter(p)
        normal = face.normalAt(u, v).normalize()
        away = t.cross(normal).normalize()
        inside = [Part.Vertex(p + away * k * probe).distToShape(face)[0] for k in (1, -1)]
        if inside[0] < inside[1]:                         # that way lies the face: the extension goes the other
            away = away * -1.0
        d = surface_ops_core.rotated_extension_direction(tuple(away), tuple(normal), angle)
        tips.append(p + V(*d) * surface_ops_core.linear_law_length(s, start, end))
    if n == 2:
        tip = Part.makeLine(*tips)
    else:
        curve = Part.BSplineCurve()
        closed = (tips[0] - tips[-1]).Length < LINEAR
        curve.interpolate(tips[:-1] if closed else tips, PeriodicFlag=closed)
        tip = curve.toShape()
    base = edge.copy()
    sheet = Part.makeRuledSurface(base, tip)
    if sheet.isNull() or not sheet.isValid():
        raise ValueError("Law Extension: these values give no valid sheet")
    if thickness <= 1e-9:
        return sheet
    solid = sheet.makeOffsetShape(thickness, 1e-3, fill=True)
    solid = solid if solid.Solids else Part.Solid(solid.Shells[0])
    if solid.Volume < 0:
        solid.reverse()
    return checked(solid, "Law Extension")


# ------------------------------------------------------------------ derived curves
def iso_curves(faces, way, number):
    """Isoparametric curves on the faces, cut off where the face is."""
    out = []
    for face in faces:
        u0, u1, v0, v1 = face.ParameterRange
        for letter, lo, hi, iso, a, b in (("U", u0, u1, face.Surface.uIso, v0, v1), ("V", v0, v1, face.Surface.vIso, u0, u1)):
            if letter not in way:
                continue
            for x in derived_curves_core.uniform_iso_parameters(lo, hi, number):
                on = iso(x).toShape(a, b).common(face)
                out += on.Edges
    if not out:
        raise ValueError("Isoparametric Curve: no curve lies on the face")
    return Part.makeCompound(out)


def section_curves(targets, planes, normal, number):
    """Where planes cut the targets: the given ones, or a number of parallel ones across the whole."""
    wires = []
    for shape in targets:
        cuts = [(n, [p.dot(n)]) for p, n in ((V(p), V(n).normalize()) for p, n in planes)]
        if not cuts:
            n = V(*derived_curves_core.normalize_direction(tuple(normal)))
            reach = [v.dot(n) for v in _extent(shape)]
            cuts = [(n, derived_curves_core.parallel_section_heights(min(reach), max(reach), number))]
        for n, heights in cuts:
            for part in (shape.Solids or shape.Faces or [shape]):
                wires += [w for h in heights for w in part.slice(n, h)]
    if not wires:
        raise ValueError("Section Curve: the planes do not cut the object")
    return Part.makeCompound(wires)


def _extent(shape):
    """Corners of a box around the shape that is exact in the asked direction for flat and curved shapes alike."""
    from . import geomcheck
    b = geomcheck.exact_box(shape)
    return [V(x, y, z) for x in (b.XMin, b.XMax) for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)]


def project_curves(curves, faces, vector=None):
    """The curves on the faces: along the vector, or square onto the faces."""
    out = []
    for face in faces:
        for c in curves:
            if vector is None:
                if kind(face) == "Plane":
                    got = face.makeParallelProjection(c, V(plane_of(face).Axis))
                else:
                    got = face.project([c])
            else:
                got = face.makeParallelProjection(c, V(vector))
            out += [e for e in got.Edges if e.Length > LINEAR]
    if vector is not None:                                # through a closed face the curve lands twice: keep the near one
        out = _near(out, curves, vector)
    if not out:
        raise ValueError("Project Curve: the curves do not land on the faces")
    return Part.makeCompound(out)


def _near(edges, curves, vector):
    n = V(vector).normalize()
    centre = Part.makeCompound(curves).BoundBox.Center
    ahead = [e for e in edges if (e.CenterOfMass - centre).dot(n) >= -LINEAR]
    pool = ahead or edges
    groups = Part.sortEdges(pool)
    if len(groups) < 2:
        return pool
    def far(g):
        return abs(sum((e.CenterOfMass - centre).dot(n) * e.Length for e in g) / sum(e.Length for e in g))
    keep = []
    for g in sorted(groups, key=far):
        box = Part.makeCompound(g)
        shadow = [k for k in keep if _covers(k, box, n)]
        if not shadow:
            keep.append(box)
    return [e for k in keep for e in k.Edges]


def _covers(near, other, n):
    """Whether other lies behind near, seen along n."""
    def flat(s):
        b = s.BoundBox.Center
        return b - n * b.dot(n)
    return (flat(near) - flat(other)).Length < 0.25 * max(near.BoundBox.DiagonalLength, LINEAR)


# ------------------------------------------------------------------ Clothoid
def clothoid(constant, length, offset=0.0):
    """The clothoid of ISO 10303-42 4.4.30 in the XY plane from its straight end, as a spline through exact points;
    with an offset, the parallel curve as well."""
    turns = length * length / (2 * constant * constant) if constant else 0.0
    data = clothoid_core.sample_clothoid_points(constant, length, samples=max(41, int(24 * turns) + 1), offset_d=offset)
    edges = []
    for points in (data["points"], data["offset_points"]):
        if points:
            curve = Part.BSplineCurve()
            curve.interpolate([V(*p) for p in points])
            edges.append(curve.toShape())
    return edges[0] if len(edges) == 1 else Part.makeCompound(edges)
