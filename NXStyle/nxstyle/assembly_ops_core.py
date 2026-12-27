# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python math for NX Mirror Assembly, Replace Component, and 3D DOF visualization."""

from __future__ import annotations

import math


def _unit(v: tuple[float, float, float]) -> tuple[float, float, float]:
    m = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
    if m < 1e-12:
        raise ValueError("Mirror plane normal cannot be zero")
    return (v[0] / m, v[1] / m, v[2] / m)


def reflect_point(
    pt: tuple[float, float, float],
    plane_origin: tuple[float, float, float],
    plane_normal: tuple[float, float, float],
) -> tuple[float, float, float]:
    """Reflect 3D point ``pt`` across the plane ``(plane_origin, plane_normal)``."""
    n = _unit(plane_normal)
    dx, dy, dz = pt[0] - plane_origin[0], pt[1] - plane_origin[1], pt[2] - plane_origin[2]
    d = dx * n[0] + dy * n[1] + dz * n[2]
    return (pt[0] - 2.0 * d * n[0], pt[1] - 2.0 * d * n[1], pt[2] - 2.0 * d * n[2])


def householder_matrix(plane_normal: tuple[float, float, float]) -> list[list[float]]:
    """Return the 3x3 orthogonal Householder reflection matrix ``H = I - 2 n n^T`` (det = -1)."""
    nx, ny, nz = _unit(plane_normal)
    return [
        [1.0 - 2.0 * nx * nx, -2.0 * nx * ny, -2.0 * nx * nz],
        [-2.0 * ny * nx, 1.0 - 2.0 * ny * ny, -2.0 * ny * nz],
        [-2.0 * nz * nx, -2.0 * nz * ny, 1.0 - 2.0 * nz * nz],
    ]


def _mat3_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [
        [sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
        for i in range(3)
    ]


def mirror_reuse_placement(
    origin: tuple[float, float, float],
    rot_mat: list[list[float]],
    plane_origin: tuple[float, float, float],
    plane_normal: tuple[float, float, float],
    flip_axis: int = 0,
) -> tuple[tuple[float, float, float], list[list[float]]]:
    """Compute a proper right-handed (det = +1) Reuse & Reposition placement mirrored across a plane.

    A pure reflection ``H * R`` has determinant ``-1`` (left-handed). For symmetric components
    (bolts, brackets, bearings) that are reused rather than geometrically mirrored, flipping
    local axis ``flip_axis`` (0=X, 1=Y, 2=Z) restores a proper rigid-body rotation ``det = +1``.
    """
    if flip_axis not in (0, 1, 2):
        raise ValueError("flip_axis must be 0, 1, or 2")
    new_origin = reflect_point(origin, plane_origin, plane_normal)
    h = householder_matrix(plane_normal)
    reflected = _mat3_mul(h, rot_mat)
    # Negate column flip_axis so det(new_rot) == +1
    new_rot = [row[:] for row in reflected]
    for i in range(3):
        new_rot[i][flip_axis] = -new_rot[i][flip_axis]
    return new_origin, new_rot


def mat3_det(m: list[list[float]]) -> float:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


def plan_replace_rebind(
    old_name: str,
    new_name: str,
    joint_refs: list[tuple[str, str, str]],
) -> dict:
    """Plan how assembly joint references rebind when replacing ``old_name`` with ``new_name``.

    ``joint_refs`` is ``[(joint_name, target_obj_name, subelement_name), ...]``.
    Returns ``{"rebound": [...], "unchanged": [...]}``.
    """
    rebound = []
    unchanged = []
    for jname, target, sub in joint_refs:
        if target == old_name:
            rebound.append((jname, new_name, sub))
        else:
            unchanged.append((jname, target, sub))
    return {"rebound": rebound, "unchanged": unchanged}


def dof_arrow_spec(dof: int | None, center: tuple[float, float, float], scale: float = 15.0) -> dict:
    """Build 3D translation and rotation indicator geometry for an under-constrained component.

    - ``dof == 0``: grounded / fully constrained (no arrows).
    - ``1 <= dof <= 3``: show translational arrows along remaining axes (up to 3).
    - ``4 <= dof <= 6``: show 3 translational arrows + (dof - 3) rotational indicator rings.
    """
    if dof is None or dof <= 0:
        return {"dof": dof, "trans_arrows": [], "rot_rings": []}
    s = max(float(scale), 2.0)
    cx, cy, cz = center
    axes = [(1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)]
    n_trans = min(3, int(dof))
    n_rot = max(0, min(3, int(dof) - 3))
    trans_arrows = [
        ((cx, cy, cz), (cx + ax[0] * s, cy + ax[1] * s, cz + ax[2] * s))
        for ax in axes[:n_trans]
    ]
    rot_rings = []
    ring_r = 0.55 * s
    for idx in range(n_rot):
        pts = []
        for k in range(17):
            ang = 1.5 * math.pi * k / 16.0
            ca, sa = ring_r * math.cos(ang), ring_r * math.sin(ang)
            if idx == 0:
                pts.append((cx + 0.7 * s, cy + ca, cz + sa))
            elif idx == 1:
                pts.append((cx + ca, cy + 0.7 * s, cz + sa))
            else:
                pts.append((cx + ca, cy + sa, cz + 0.7 * s))
        rot_rings.append(pts)
    return {"dof": int(dof), "trans_arrows": trans_arrows, "rot_rings": rot_rings}
