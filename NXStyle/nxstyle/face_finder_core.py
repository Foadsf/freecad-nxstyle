# SPDX-License-Identifier: LGPL-2.1-or-later
"""Analytical Synchronous Face Finder (no FreeCAD required for core classification).

Mirrors and extends Siemens NX Synchronous Modeling Face Finder:
- Equal Radius Holes (concave cylinders matching seed radius)
- Equal Radius Blends (convex/concave fillet cylinders matching seed radius)
- Coplanar Faces (planar faces on the same geometric plane)
- Parallel Faces (planar faces with parallel or anti-parallel normals)
- Coaxial Cylinders (cylindrical faces sharing an axis within tolerance)
- Tangent Chain (BFS connected component over face adjacency where edge normals align)
"""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class FaceDescriptor:
    """Lightweight analytical description of one B-rep face for Face Finder."""

    name: str
    surface_type: str  # "Plane", "Cylinder", "Cone", "Sphere", "Torus", "BSplineSurface", ...
    normal: tuple[float, float, float] = (0.0, 0.0, 1.0)
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)
    radius: float | None = None
    is_concave: bool = False
    is_full_cylinder: bool = False


def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
    m = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    return (v[0] / m, v[1] / m, v[2] / m) if m > 1e-12 else (0.0, 0.0, 1.0)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(v: tuple[float, float, float]) -> float:
    return math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)


def find_coplanar_faces(
    seed: FaceDescriptor,
    faces: list[FaceDescriptor],
    ang_tol_deg: float = 0.5,
    dist_tol: float = 1e-3,
    same_orientation: bool = True,
) -> list[str]:
    """Return face names coplanar with ``seed`` (including ``seed``)."""
    if seed.surface_type != "Plane":
        return []
    n0 = _unit(seed.normal)
    cos_min = math.cos(math.radians(ang_tol_deg))
    out: list[str] = []
    for f in faces:
        if f.surface_type != "Plane":
            continue
        nf = _unit(f.normal)
        d = _dot(n0, nf)
        if same_orientation:
            if d < cos_min:
                continue
        else:
            if abs(d) < cos_min:
                continue
        if abs(_dot(_sub(f.origin, seed.origin), n0)) <= dist_tol:
            out.append(f.name)
    return out


def find_parallel_faces(
    seed: FaceDescriptor,
    faces: list[FaceDescriptor],
    ang_tol_deg: float = 0.5,
    include_antiparallel: bool = True,
) -> list[str]:
    """Return planar faces parallel (or anti-parallel) to ``seed``."""
    if seed.surface_type != "Plane":
        return []
    n0 = _unit(seed.normal)
    cos_min = math.cos(math.radians(ang_tol_deg))
    out: list[str] = []
    for f in faces:
        if f.surface_type != "Plane":
            continue
        d = _dot(n0, _unit(f.normal))
        if (abs(d) >= cos_min) if include_antiparallel else (d >= cos_min):
            out.append(f.name)
    return out


def find_coaxial_faces(
    seed: FaceDescriptor,
    faces: list[FaceDescriptor],
    ang_tol_deg: float = 0.5,
    axis_dist_tol: float = 1e-3,
) -> list[str]:
    """Return cylindrical/conical faces sharing ``seed``'s axis."""
    if seed.surface_type not in ("Cylinder", "Cone"):
        return []
    a0 = _unit(seed.axis)
    cos_min = math.cos(math.radians(ang_tol_deg))
    out: list[str] = []
    for f in faces:
        if f.surface_type not in ("Cylinder", "Cone"):
            continue
        if abs(_dot(a0, _unit(f.axis))) < cos_min:
            continue
        perp = _norm(_cross(_sub(f.origin, seed.origin), a0))
        if perp <= axis_dist_tol:
            out.append(f.name)
    return out


def find_equal_radius_faces(
    seed: FaceDescriptor,
    faces: list[FaceDescriptor],
    radius_tol: float = 1e-3,
    match_concavity: bool = True,
    holes_only: bool = False,
) -> list[str]:
    """Return cylindrical faces matching ``seed``'s radius (for batch Resize Hole / Resize Blend)."""
    if seed.surface_type != "Cylinder" or seed.radius is None:
        return []
    out: list[str] = []
    for f in faces:
        if f.surface_type != "Cylinder" or f.radius is None:
            continue
        if abs(f.radius - seed.radius) > radius_tol:
            continue
        if match_concavity and f.is_concave != seed.is_concave:
            continue
        if holes_only and not (f.is_concave and f.is_full_cylinder):
            continue
        out.append(f.name)
    return out


def find_tangent_chain(seed_name: str, tangent_adjacency: dict[str, set[str]]) -> list[str]:
    """BFS over a tangent-edge face adjacency graph starting at ``seed_name``."""
    visited: list[str] = []
    seen = {seed_name}
    queue = [seed_name]
    while queue:
        cur = queue.pop(0)
        visited.append(cur)
        for nxt in sorted(tangent_adjacency.get(cur, ())):
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return visited


def extract_face_descriptors_occt(shape) -> list[FaceDescriptor]:
    """Build ``FaceDescriptor`` list from a live OCCT ``Part.Shape``."""
    out: list[FaceDescriptor] = []
    diag = max(shape.BoundBox.DiagonalLength, 1.0)
    eps = max(min(diag * 1e-4, 0.05), 1e-4)
    for idx, face in enumerate(shape.Faces, start=1):
        name = f"Face{idx}"
        surf = face.Surface
        stype = surf.__class__.__name__
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
        n = face.normalAt(um, vm)
        pt = face.valueAt(um, vm)
        if n.Length > 1e-12:
            n.normalize()
            try:
                if shape.isInside(pt + n * eps, 1e-6, False):
                    n = n * -1.0
            except Exception:
                pass
        if stype == "Plane":
            out.append(FaceDescriptor(
                name=name, surface_type="Plane",
                normal=(float(n.x), float(n.y), float(n.z)),
                origin=(float(pt.x), float(pt.y), float(pt.z)),
            ))
        elif stype == "Cylinder":
            ax = surf.Axis
            c = surf.Center
            rad_vec = pt - c
            # Project rad_vec perpendicular to axis
            ax_u = _unit((float(ax.x), float(ax.y), float(ax.z)))
            rv = (float(rad_vec.x), float(rad_vec.y), float(rad_vec.z))
            proj = _dot(rv, ax_u)
            radial_out = (rv[0] - proj * ax_u[0], rv[1] - proj * ax_u[1], rv[2] - proj * ax_u[2])
            # Concave if outward material normal points INWARD toward cylinder axis
            is_concave = _dot((float(n.x), float(n.y), float(n.z)), radial_out) < 0.0
            is_full = abs(u1 - u0) >= (2.0 * math.pi - 0.05)
            out.append(FaceDescriptor(
                name=name, surface_type="Cylinder",
                normal=(float(n.x), float(n.y), float(n.z)),
                origin=(float(c.x), float(c.y), float(c.z)),
                axis=ax_u,
                radius=float(surf.Radius),
                is_concave=is_concave,
                is_full_cylinder=is_full,
            ))
        else:
            out.append(FaceDescriptor(
                name=name, surface_type=stype,
                normal=(float(n.x), float(n.y), float(n.z)),
                origin=(float(pt.x), float(pt.y), float(pt.z)),
            ))
    return out
