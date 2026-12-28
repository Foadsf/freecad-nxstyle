# SPDX-License-Identifier: LGPL-2.1-or-later
"""ISO 10303-42 Clause 4.4.30 Clothoid (Euler Spiral) & Curvature-Bounded Offset Guard (no FreeCAD).

Parametrization (ISO 10303-42 Clause 4.4.30):
    C_cl(u) = A * sqrt(pi) * ( integral_0^u cos(pi*t^2/2) dt, integral_0^u sin(pi*t^2/2) dt )
with arc length s = A * sqrt(pi) * u, linear curvature kappa(s) = s / A^2,
and radius of curvature rho(s) = A^2 / s.

ISO 10303-42 Clause 4.4.51 curvature-bounded 2D offset guard:
    |offset_d| must remain strictly less than minimum radius of curvature rho_min = A^2 / s_max
    to prevent cusps and self-intersection.
"""

from __future__ import annotations

import math

# 8-point Gauss-Legendre nodes and weights on [-1, 1] (exact for degree <= 15 polynomials)
_GL_X = (
    -0.9602898564975363, -0.7966664774136267, -0.5255324099163290, -0.1834346424956498,
     0.1834346424956498,  0.5255324099163290,  0.7966664774136267,  0.9602898564975363,
)
_GL_W = (
    0.1012285362903763, 0.2223810344533745, 0.3137066458778873, 0.3626837833783620,
    0.3626837833783620, 0.3137066458778873, 0.2223810344533745, 0.1012285362903763,
)


def fresnel_cs(u: float, subintervals: int = 8) -> tuple[float, float]:
    """Compute Fresnel integrals ``(C(u), S(u))`` to ~1e-12 accuracy via composite Gauss-Legendre."""
    uf = float(u)
    if uf == 0.0:
        return 0.0, 0.0
    sign = 1.0 if uf > 0.0 else -1.0
    a_u = abs(uf)
    n_sub = max(int(subintervals), int(math.ceil(a_u * 4.0)))
    h = a_u / n_sub
    half_pi = 0.5 * math.pi
    c_sum = 0.0
    s_sum = 0.0
    for k in range(n_sub):
        lo = k * h
        mid = lo + 0.5 * h
        half_h = 0.5 * h
        for xi, wi in zip(_GL_X, _GL_W):
            t = mid + half_h * xi
            arg = half_pi * t * t
            c_sum += wi * math.cos(arg)
            s_sum += wi * math.sin(arg)
    return sign * 0.5 * h * c_sum, sign * 0.5 * h * s_sum


def validate_clothoid(clothoid_constant: float, arc_length: float, offset_d: float = 0.0) -> list[str]:
    """Validate ISO 10303-42 clothoid parameters and curvature-bounded 2D offset limit."""
    problems: list[str] = []
    if not math.isfinite(clothoid_constant) or float(clothoid_constant) <= 0.0:
        problems.append("Clothoid constant A must be finite and positive")
    if not math.isfinite(arc_length) or abs(float(arc_length)) <= 1e-6:
        problems.append("Arc length must be finite and non-zero")
    if not problems and abs(float(offset_d)) > 0.0:
        a = float(clothoid_constant)
        s_max = abs(float(arc_length))
        rho_min = (a * a) / s_max
        if abs(float(offset_d)) >= rho_min:
            problems.append(
                f"ISO 10303-42 offset |d|={abs(offset_d):.3f} mm >= minimum curvature radius rho_min={rho_min:.3f} mm (cusp risk)"
            )
    return problems


def sample_clothoid_points(
    clothoid_constant: float,
    arc_length: float,
    samples: int = 33,
    offset_d: float = 0.0,
) -> dict:
    """Sample 3D XY-plane points along an ISO 10303-42 clothoid (and optional normal offset).

    Returns ``{"points": [...], "offset_points": [...], "end_curvature": float, "min_radius_mm": float}``.
    """
    problems = validate_clothoid(clothoid_constant, arc_length, offset_d=offset_d)
    if problems:
        raise ValueError("; ".join(problems))
    a = float(clothoid_constant)
    s_tot = float(arc_length)
    scale = a * math.sqrt(math.pi)
    n = max(4, int(samples))
    pts = []
    off_pts = []
    d = float(offset_d)
    for i in range(n):
        s = s_tot * i / (n - 1)
        u = s / scale
        c_u, s_u = fresnel_cs(u)
        x = scale * c_u
        y = scale * s_u
        pts.append((x, y, 0.0))
        if abs(d) > 1e-9:
            # Tangent angle theta(s) = s^2 / (2 A^2) on both branches (x' = cos, y' = sin of it, both even in s);
            # orthogonal_complement(tx, ty) = (-ty, tx)
            theta = (s * s) / (2.0 * a * a)
            tx, ty = math.cos(theta), math.sin(theta)
            nx, ny = -ty, tx
            off_pts.append((x + d * nx, y + d * ny, 0.0))
    end_k = abs(s_tot) / (a * a)
    min_r = (a * a) / abs(s_tot)
    return {
        "points": pts,
        "offset_points": off_pts,
        "end_curvature": end_k,
        "min_radius_mm": min_r,
    }
