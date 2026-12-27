# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python math for NX Surface Law Extension (linear length law + angle + optional thicken)."""

from __future__ import annotations

import math


def validate_law_extension(
    length_start: float,
    length_end: float,
    angle_deg: float = 0.0,
    thickness: float = 0.0,
) -> list[str]:
    problems: list[str] = []
    if not math.isfinite(length_start) or float(length_start) <= 0.0:
        problems.append("Start length must be positive")
    if not math.isfinite(length_end) or float(length_end) <= 0.0:
        problems.append("End length must be positive")
    if not math.isfinite(angle_deg) or abs(float(angle_deg)) > 179.0:
        problems.append("Extension angle must be within [-179, +179] degrees")
    if not math.isfinite(thickness) or float(thickness) < 0.0:
        problems.append("Optional thicken thickness cannot be negative")
    return problems


def linear_law_length(s: float, length_start: float, length_end: float) -> float:
    """Evaluate linear extension length law at normalized parameter ``s`` in ``[0, 1]``."""
    u = max(0.0, min(1.0, float(s)))
    return float(length_start) + u * (float(length_end) - float(length_start))


def rotated_extension_direction(
    outward_tangent: tuple[float, float, float],
    face_normal: tuple[float, float, float],
    angle_deg: float,
) -> tuple[float, float, float]:
    """Rotate unit ``outward_tangent`` toward unit ``face_normal`` by ``angle_deg``."""
    mt = math.sqrt(sum(c * c for c in outward_tangent))
    mn = math.sqrt(sum(c * c for c in face_normal))
    if mt < 1e-12 or mn < 1e-12:
        raise ValueError("Zero-length tangent or normal vector")
    t = tuple(c / mt for c in outward_tangent)
    n = tuple(c / mn for c in face_normal)
    rad = math.radians(float(angle_deg))
    ca, sa = math.cos(rad), math.sin(rad)
    d = tuple(ca * t[i] + sa * n[i] for i in range(3))
    md = math.sqrt(sum(c * c for c in d))
    return tuple(c / md for c in d)
