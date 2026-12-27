# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python math for NX Surface Draft Angle & Curvature Analysis (no FreeCAD)."""

from __future__ import annotations

import math

MODES = (
    ("draft", "Draft Angle Analysis"),
    ("curvature", "Curvature & Minimum Radius Analysis"),
)


def normalize(vec: tuple[float, float, float]) -> tuple[float, float, float]:
    mag = math.sqrt(vec[0] * vec[0] + vec[1] * vec[1] + vec[2] * vec[2])
    if mag < 1e-12:
        raise ValueError("Pull direction vector cannot be zero")
    return (vec[0] / mag, vec[1] / mag, vec[2] / mag)


def draft_angle_deg(normal: tuple[float, float, float], pull_dir: tuple[float, float, float]) -> float:
    """Signed draft angle in degrees relative to ``pull_dir``.

    +90 deg: face points straight along pull_dir (parting/top face)
      0 deg: vertical wall parallel to pull_dir
    < 0 deg: undercut (re-entrant relative to pull_dir)
    """
    n = normalize(normal)
    p = normalize(pull_dir)
    dot = max(-1.0, min(1.0, n[0] * p[0] + n[1] * p[1] + n[2] * p[2]))
    return math.degrees(math.asin(dot))


def classify_draft(angle_deg: float, min_draft_deg: float = 2.0) -> tuple[str, tuple[float, float, float]]:
    """Classify a draft angle and return ``(status, (r, g, b))`` in [0, 1]."""
    if angle_deg < -0.5:
        return "undercut", (0.85, 0.20, 0.20)       # red
    if angle_deg < float(min_draft_deg):
        return "insufficient", (0.92, 0.68, 0.18)   # amber
    return "ok", (0.20, 0.72, 0.42)                 # green


def classify_curvature(max_abs_k: float, min_radius_mm: float = 1.0) -> tuple[str, float, tuple[float, float, float]]:
    """Classify maximum principal curvature ``|k|`` (1/mm) -> ``(status, radius_mm, rgb)``."""
    k = abs(float(max_abs_k))
    if k < 1e-9:
        return "planar", float("inf"), (0.35, 0.68, 0.85)  # steel blue (flat)
    radius = 1.0 / k
    if radius < float(min_radius_mm):
        return "tight", radius, (0.85, 0.20, 0.20)         # red (tight bend)
    if radius < 2.0 * float(min_radius_mm):
        return "moderate", radius, (0.92, 0.68, 0.18)      # amber
    return "smooth", radius, (0.20, 0.72, 0.42)            # green


def gaussian_and_mean(k1: float, k2: float) -> tuple[float, float]:
    """Return ``(Gaussian K = k1*k2, Mean H = 0.5*(k1+k2))``."""
    return float(k1) * float(k2), 0.5 * (float(k1) + float(k2))
