# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean-room FreeCAD/OCCT B-rep builder for decoded Siemens NX / Parasolid graphs.

Builds geometry strictly bottom-up from decoded Parasolid records:
    curve + vertices -> Part.Edge -> Part.Wire -> Part.Face -> Part.Shell -> Part.Solid

Never fabricates geometry: no primitive substitution, no bounding-box fallback,
no mesh conversion, no silent sewing over broken topology. Units convert once
from Parasolid metres to FreeCAD millimetres via ``MM_PER_METRE``.
"""

from __future__ import annotations

import io
import math
from pathlib import Path

from . import nx_prt_core as core

MM_PER_METRE = 1000.0
MIN_EDGE_LENGTH_MM = 1e-7


class OcctBuildError(core.NxPrtError):
    """A shape could not be constructed from the decoded B-rep topology."""


def _scaled(point: core.Vector) -> tuple[float, float, float]:
    return (point[0] * MM_PER_METRE, point[1] * MM_PER_METRE, point[2] * MM_PER_METRE)


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def face_outward_normal(face: core.FaceGeometry) -> tuple[float, float, float]:
    """Outward normal of a planar face, combining FACE sense and PLANE sense."""
    n = face.surface.normal
    if face.sense_positive != face.surface.sense_positive:
        return (-n[0], -n[1], -n[2])
    return n


def build_curve(curve: core.Curve, Part):
    """Build an unbounded or NURBS OCCT curve from a decoded Parasolid curve."""
    import FreeCAD

    if curve.kind == core.LINE:
        origin = FreeCAD.Vector(*_scaled(curve.origin))
        direction = FreeCAD.Vector(*curve.direction)
        return Part.Line(origin, origin + direction)
    if curve.kind == core.CIRCLE:
        origin = FreeCAD.Vector(*_scaled(curve.origin))
        normal = FreeCAD.Vector(*curve.normal)
        geom = Part.Circle(origin, normal, curve.radius * MM_PER_METRE)
        if curve.x_axis is not None:
            geom.XAxis = FreeCAD.Vector(*curve.x_axis)
        return geom
    if curve.kind == core.ELLIPSE:
        origin = FreeCAD.Vector(*_scaled(curve.origin))
        normal = FreeCAD.Vector(*curve.normal)
        x_axis = FreeCAD.Vector(*(curve.x_axis or (1.0, 0.0, 0.0)))
        geom = Part.Ellipse(origin, curve.major_radius * MM_PER_METRE, curve.minor_radius * MM_PER_METRE)
        geom.Axis = normal
        geom.XAxis = x_axis
        return geom
    if curve.kind == core.B_CURVE and curve.nurbs is not None:
        nb = curve.nurbs
        poles = [FreeCAD.Vector(*_scaled(p)) for p in nb.poles]
        geom = Part.BSplineCurve()
        if nb.weights is not None:
            geom.buildFromPolesMultsKnots(
                poles, list(nb.mults), list(nb.knots), nb.periodic, nb.degree, list(nb.weights)
            )
        else:
            geom.buildFromPolesMultsKnots(
                poles, list(nb.mults), list(nb.knots), nb.periodic, nb.degree
            )
        return geom
    raise OcctBuildError(f"Unsupported curve kind {curve.kind}")


def build_surface(surface: core.Surface, Part):
    """Build an OCCT surface from a decoded Parasolid surface."""
    import FreeCAD

    if surface.kind == core.PLANE:
        return Part.Plane(FreeCAD.Vector(*_scaled(surface.origin)), FreeCAD.Vector(*surface.axis))
    if surface.kind == core.CYLINDER:
        geom = Part.Cylinder()
        geom.Center = FreeCAD.Vector(*_scaled(surface.origin))
        geom.Axis = FreeCAD.Vector(*surface.axis)
        geom.Radius = surface.radius * MM_PER_METRE
        return geom
    if surface.kind == core.SPHERE:
        geom = Part.Sphere()
        geom.Center = FreeCAD.Vector(*_scaled(surface.origin))
        geom.Axis = FreeCAD.Vector(*surface.axis)
        geom.Radius = surface.radius * MM_PER_METRE
        return geom
    if surface.kind == core.TORUS:
        geom = Part.Toroid()
        geom.Center = FreeCAD.Vector(*_scaled(surface.origin))
        geom.Axis = FreeCAD.Vector(*surface.axis)
        geom.MajorRadius = surface.major_radius * MM_PER_METRE
        geom.MinorRadius = surface.minor_radius * MM_PER_METRE
        return geom
    if surface.kind == core.CONE:
        geom = Part.Cone()
        geom.Center = FreeCAD.Vector(*_scaled(surface.origin))
        geom.Axis = FreeCAD.Vector(*surface.axis)
        geom.Radius = surface.radius * MM_PER_METRE
        sin_half = max(-1.0, min(1.0, surface.sin_half_angle))
        geom.SemiAngle = math.asin(sin_half)
        return geom
    if surface.kind == core.B_SURFACE and surface.nurbs is not None:
        nb = surface.nurbs
        poles = [[FreeCAD.Vector(*_scaled(p)) for p in row] for row in nb.poles]
        geom = Part.BSplineSurface()
        if nb.weights is not None:
            weights = [list(row) for row in nb.weights]
            geom.buildFromPolesMultsKnots(
                poles, list(nb.u_mults), list(nb.v_mults),
                list(nb.u_knots), list(nb.v_knots),
                nb.u_periodic, nb.v_periodic, nb.u_degree, nb.v_degree, weights,
            )
        else:
            geom.buildFromPolesMultsKnots(
                poles, list(nb.u_mults), list(nb.v_mults),
                list(nb.u_knots), list(nb.v_knots),
                nb.u_periodic, nb.v_periodic, nb.u_degree, nb.v_degree,
            )
        return geom
    if surface.kind == core.OFFSET_SURF and surface.base_surface is not None:
        base = build_surface(surface.base_surface, Part)
        return Part.OffsetSurface(base, float(surface.offset_distance or 0.0) * MM_PER_METRE)
    if surface.kind == core.SWEPT_SURF and surface.section_curve is not None:
        sec = build_curve(surface.section_curve, Part)
        return Part.SurfaceOfExtrusion(sec, FreeCAD.Vector(*surface.sweep_vector))
    if surface.kind == core.SPUN_SURF and surface.section_curve is not None:
        prof = build_curve(surface.section_curve, Part)
        return Part.SurfaceOfRevolution(
            prof, FreeCAD.Vector(*_scaled(surface.origin)), FreeCAD.Vector(*surface.axis)
        )
    raise OcctBuildError(f"Unsupported surface kind {surface.kind}")


def wire_vector_area(wire) -> tuple[float, float, float]:
    samples = max(32, 12 * len(wire.Edges))
    points = wire.discretize(Number=samples)
    total = [0.0, 0.0, 0.0]
    for i, cur in enumerate(points):
        nxt = points[(i + 1) % len(points)]
        c = _cross((cur.x, cur.y, cur.z), (nxt.x, nxt.y, nxt.z))
        total[0] += 0.5 * c[0]
        total[1] += 0.5 * c[1]
        total[2] += 0.5 * c[2]
    return (total[0], total[1], total[2])


def _intersection_edge(curve: core.Curve, start, end, forward: bool, Part, context: str):
    """Build an INTERSECTION curve edge by intersecting its two decoded surfaces."""
    import FreeCAD

    if not curve.surfaces:
        raise OcctBuildError(f"{context}: INTERSECTION curve has no surfaces")
    s0 = build_surface(curve.surfaces[0], Part)
    s1 = build_surface(curve.surfaces[1], Part)
    branches = s0.intersectSS(s1)
    if not branches:
        raise OcctBuildError(f"{context}: surface-surface intersection produced no curves")
    p_start = FreeCAD.Vector(*_scaled(start))
    p_end = FreeCAD.Vector(*_scaled(end))
    best = None
    best_err = float("inf")
    for geom in branches:
        try:
            u1 = geom.parameter(p_start)
            u2 = geom.parameter(p_end)
            err = geom.value(u1).distanceToPoint(p_start) + geom.value(u2).distanceToPoint(p_end)
            if err < best_err:
                best_err = err
                best = (geom, u1, u2)
        except Exception:
            continue
    if best is None or best_err > 1e-2:
        raise OcctBuildError(
            f"{context}: no surface-surface intersection branch passes through endpoints (err={best_err})"
        )
    geom, u1, u2 = best
    if getattr(geom, "isPeriodic", lambda: False)():
        period = geom.Period
        if not forward:
            u1, u2 = u2, u1
        if u2 <= u1 + 1e-12:
            u2 += period
        shape = geom.toShape(u1, u2)
        if not forward:
            shape.reverse()
        return shape
    lo, hi = (u1, u2) if u1 <= u2 else (u2, u1)
    shape = geom.toShape(lo, hi)
    if u1 > u2:
        shape.reverse()
    return shape


def _edge_between(curve: core.Curve, start, end, forward: bool, Part, context: str):
    import FreeCAD

    if curve.kind == core.INTERSECTION:
        return _intersection_edge(curve, start, end, forward, Part, context)

    p_start = FreeCAD.Vector(*_scaled(start))
    p_end = FreeCAD.Vector(*_scaled(end))
    if curve.kind == core.LINE:
        if p_start.distanceToPoint(p_end) < MIN_EDGE_LENGTH_MM:
            raise OcctBuildError(f"{context}: degenerate straight edge")
        return Part.LineSegment(p_start, p_end).toShape()

    geom = build_curve(curve, Part)
    u1 = geom.parameter(p_start)
    u2 = geom.parameter(p_end)
    if curve.is_periodic:
        period = getattr(geom, "Period", 2.0 * math.pi)
        if not forward:
            u1, u2 = u2, u1
        if u2 <= u1 + 1e-12:
            u2 += period
        shape = geom.toShape(u1, u2)
        if not forward:
            shape.reverse()
        return shape
    lo, hi = (u1, u2) if u1 <= u2 else (u2, u1)
    shape = geom.toShape(lo, hi)
    if u1 > u2:
        shape.reverse()
    return shape


def _closed_edge(curve: core.Curve, forward: bool, Part, context: str):
    if not curve.is_periodic:
        raise OcctBuildError(f"{context}: closed edge needs a periodic curve")
    shape = build_curve(curve, Part).toShape()
    if not shape.Closed:
        raise OcctBuildError(f"{context}: full-period edge did not close")
    if not forward:
        shape.reverse()
    return shape


def _build_wire(loop: core.LoopGeometry, graph: core.EntityGraph, Part):
    count = len(loop.points)
    shapes = []
    for i in range(count):
        start = loop.points[i]
        end = loop.points[(i + 1) % count]
        e_idx = loop.edges[i]
        edge = graph.edge_geometry(e_idx)
        ctx = f"LOOP {loop.index} edge {e_idx}"
        forward = loop.senses[i] == edge.curve.sense_positive
        if start is None:
            if count != 1:
                raise OcctBuildError(f"{ctx}: vertexless edge in multi-edge ring")
            shapes.append(_closed_edge(edge.curve, forward, Part, ctx))
        else:
            shapes.append(_edge_between(edge.curve, start, end, forward, Part, ctx))
    wire = Part.Wire(shapes)
    if not wire.isClosed():
        raise OcctBuildError(f"LOOP {loop.index}: constructed wire is not closed")
    return wire


def _revolved_band(face: core.FaceGeometry, wires, Part):
    kind = face.surface.kind
    if kind not in (core.CYLINDER, core.CONE):
        raise OcctBuildError(
            f"FACE {face.index}: seamless closed rings ambiguous on surface kind {kind}"
        )
    if len(wires) != 2:
        raise OcctBuildError(f"FACE {face.index}: revolved band needs 2 seamless rings, got {len(wires)}")
    surf = build_surface(face.surface, Part)
    v_vals = []
    for wire, _loop in wires:
        pt = wire.Edges[0].valueAt(wire.Edges[0].FirstParameter)
        _, v = surf.parameter(pt)
        v_vals.append(v)
    v_lo, v_hi = sorted(v_vals)
    if v_hi - v_lo < MIN_EDGE_LENGTH_MM:
        raise OcctBuildError(f"FACE {face.index}: zero-height revolved band")
    return surf.toShape(0.0, 2.0 * math.pi, v_lo, v_hi)


def _finish_face(shape, face: core.FaceGeometry):
    if shape is None or shape.isNull():
        raise OcctBuildError(f"FACE {face.index}: empty shape")
    if not shape.isValid():
        try:
            shape.fix(1e-7, 1e-7, 1e-7)
        except RuntimeError as exc:
            raise OcctBuildError(f"FACE {face.index}: invalid and unfixable ({exc})") from exc
    if not shape.isValid() or shape.Area <= 0.0:
        raise OcctBuildError(f"FACE {face.index}: invalid or zero-area face")
    return shape


def build_face(face: core.FaceGeometry, graph: core.EntityGraph, Part):
    wires = [(_build_wire(loop, graph, Part), loop) for loop in face.loops]
    if face.surface.is_planar:
        normal = face_outward_normal(face)
        outer = None
        holes = []
        for wire, _loop in wires:
            if _dot(wire_vector_area(wire), normal) >= 0.0:
                if outer is not None:
                    raise OcctBuildError(f"FACE {face.index}: multiple outward-wound loops")
                outer = wire
            else:
                holes.append(wire)
        if outer is None:
            raise OcctBuildError(f"FACE {face.index}: no outward-wound outer loop")
        shape = Part.Face([outer, *holes]) if holes else Part.Face(outer)
    else:
        if all(len(loop.edges) == 1 and loop.points[0] is None for _, loop in wires):
            return _finish_face(_revolved_band(face, wires, Part), face)
        surf = build_surface(face.surface, Part)
        ordered = [w for w, _ in wires]
        try:
            shape = Part.Face(surf, ordered[0]) if len(ordered) == 1 else Part.Face(surf, ordered)
        except Exception as exc:
            raise OcctBuildError(f"FACE {face.index}: failed to bound curved surface ({exc})") from exc
    return _finish_face(shape, face)


def _apply_transform(shape, tfm: core.TransformMatrix | None):
    if tfm is None:
        return shape
    import FreeCAD

    r = tfm.rotation
    tx, ty, tz = _scaled(tfm.translation)
    s = tfm.scale
    mat = FreeCAD.Matrix(
        r[0] * s, r[1] * s, r[2] * s, tx,
        r[3] * s, r[4] * s, r[5] * s, ty,
        r[6] * s, r[7] * s, r[8] * s, tz,
        0.0, 0.0, 0.0, 1.0,
    )
    return shape.transformGeometry(mat) if abs(s - 1.0) > 1e-9 else shape.transformed(mat)


def build_solids(graph: core.EntityGraph) -> list[tuple[object, dict]]:
    """Build every BODY in ``graph`` as a validated OCCT Solid."""
    import Part

    built: list[tuple[object, dict]] = []
    for body in graph.bodies():
        faces = [build_face(f, graph, Part) for f in body.faces]
        if not faces:
            raise OcctBuildError(f"BODY {body.index}: no faces built")
        shell = Part.Shell(faces)
        if not shell.isClosed():
            raise OcctBuildError(f"BODY {body.index}: shell from {len(faces)} faces is not closed")
        solid = Part.Solid(shell)
        solid = _apply_transform(solid, body.transform)
        if not solid.isValid():
            raise OcctBuildError(f"BODY {body.index}: solid failed isValid()")
        if solid.Volume <= 0.0:
            raise OcctBuildError(f"BODY {body.index}: non-positive volume {solid.Volume}")
        bb = solid.BoundBox
        built.append((solid, {
            "body_index": body.index,
            "faces": len(faces),
            "edges": len(solid.Edges),
            "vertices": len(solid.Vertexes),
            "shell_closed": True,
            "solid_valid": True,
            "volume_mm3": float(solid.Volume),
            "area_mm2": float(solid.Area),
            "bbox_mm": [float(bb.XLength), float(bb.YLength), float(bb.ZLength)],
        }))
    return built


def decode_file_to_solids(
    file_path: Path | str,
    schema_path: Path | str | None = None,
    profile_dir: Path | str | None = None,
) -> tuple[core.ProbeResult, list[tuple[str, object, dict]]]:
    """Probe and decode a .prt, .x_b, or .x_t file into validated OCCT solids."""
    path = Path(file_path).resolve()
    probe = core.probe_file(path)
    if probe.evidence_level != "geometry_payload_verified":
        raise core.InvalidContainerError(
            f"{path.name}: {probe.evidence_level} ({probe.recommendation})"
        )

    data = path.read_bytes()
    if probe.container_format == "PARASOLID_XB":
        streams = [("transmit", data)]
    elif probe.container_format == "PARASOLID_XT":
        streams = [("xt_text", data)]
    else:
        raw = core.scan_payloads(data)
        streams = [
            (item["class"], item["bytes"])
            for item in raw
            if item["class"] in ("partition", "transmit", "xt_text")
        ]

    schema_cache: dict[Path, core.TextSchema] = {}
    solids_out: list[tuple[str, object, dict]] = []
    stem = path.stem

    for p_idx, (kind, payload_bytes) in enumerate(streams, start=1):
        if kind == "xt_text":
            meta = core.parse_parasolid_header(payload_bytes[:8192])
            sch_text = meta.get("SCH", "SCH_0_0_0")
            parts = sch_text.split("_")
            emb = int(parts[3]) if len(parts) == 4 and parts[3].isdigit() else 0
            resolved_schema = core.resolve_schema(sch_text, emb, path, schema_path, profile_dir)
            if resolved_schema not in schema_cache:
                with open(resolved_schema, encoding="utf-8") as sf:
                    schema_cache[resolved_schema] = core.parse_text_schema(sf)
            decoded = core.decode_xt_records(payload_bytes, schema_cache[resolved_schema])
        else:
            prefix = core.decode_xb_prefix(io.BytesIO(payload_bytes))
            resolved_schema = core.resolve_schema(
                prefix.schema_text, prefix.embedded_schema_base, path, schema_path, profile_dir
            )
            if resolved_schema not in schema_cache:
                with open(resolved_schema, encoding="utf-8") as sf:
                    schema_cache[resolved_schema] = core.parse_text_schema(sf)
            decoded = core.decode_xb_records(io.BytesIO(payload_bytes), schema_cache[resolved_schema])

        graph = core.build_entity_graph(decoded)
        for b_idx, (solid, rep) in enumerate(build_solids(graph), start=1):
            label = stem if len(streams) == 1 and b_idx == 1 else f"{stem}_P{p_idx}_B{b_idx}"
            rep["name"] = label
            rep["schema"] = decoded.prefix.schema_text
            rep["modeller"] = decoded.prefix.modeller_text
            solids_out.append((label, solid, rep))

    return probe, solids_out
