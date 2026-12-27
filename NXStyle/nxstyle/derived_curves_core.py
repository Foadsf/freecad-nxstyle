# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python parameter planning for NX Derived 3D Curves (Isoparametric, Section, Project)."""

from __future__ import annotations

import math


def uniform_iso_parameters(p_min: float, p_max: float, count: int, margin: float = 0.05) -> list[float]:
    """Return ``count`` interior parameter values uniformly spaced inside ``[p_min, p_max]``."""
    n = int(count)
    if n < 1:
        raise ValueError("Isoparametric curve count must be >= 1")
    lo, hi = float(p_min), float(p_max)
    if hi <= lo:
        raise ValueError("Invalid surface parameter range")
    span = hi - lo
    if n == 1:
        return [lo + 0.5 * span]
    pad = max(0.0, min(0.45, float(margin))) * span
    a, b = lo + pad, hi - pad
    return [a + (b - a) * i / (n - 1) for i in range(n)]


def parallel_section_heights(v_min: float, v_max: float, count: int) -> list[float]:
    """Return ``count`` evenly spaced section plane offsets strictly inside ``(v_min, v_max)``."""
    n = int(count)
    if n < 1:
        raise ValueError("Section plane count must be >= 1")
    lo, hi = float(v_min), float(v_max)
    if hi <= lo:
        raise ValueError("Invalid solid extent for section planes")
    step = (hi - lo) / (n + 1)
    return [lo + step * (i + 1) for i in range(n)]


def normalize_direction(vec: tuple[float, float, float]) -> tuple[float, float, float]:
    m = math.sqrt(vec[0] ** 2 + vec[1] ** 2 + vec[2] ** 2)
    if not math.isfinite(m) or m < 1e-12:
        raise ValueError("Direction vector cannot be zero")
    return (vec[0] / m, vec[1] / m, vec[2] / m)
