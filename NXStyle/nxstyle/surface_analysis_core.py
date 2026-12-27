# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python math for NX Surface Draft Angle & Curvature Analysis (no FreeCAD)."""

from __future__ import annotations

import math

MODES = (
    ("draft", "Draft Angle Analysis"),
    ("curvature", "Curvature & Minimum Radius Analysis"),
    ("zebra", "Reflection Analysis (Zebra Stripes)"),
    ("comb", "Edge Curvature Comb"),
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


def zebra_stripe_intensity(
    normal: tuple[float, float, float],
    view_dir: tuple[float, float, float] = (0.0, 0.0, 1.0),
    stripes: int = 16,
    angle_deg: float = 0.0,
) -> float:
    """Compute reflection zebra stripe binary intensity (0.0 black or 1.0 white) for a surface normal.

    Reflects ``view_dir`` across ``normal``: ``R = 2*(N.V)*N - V``, rotates in the reflection plane
    by ``angle_deg``, and evaluates ``sin(stripes * pi * r_proj) >= 0``. G0 seams produce broken stripes,
    G1 seams produce sharp kinks, and G2 seams produce smooth tangent stripe transitions.
    """
    n = normalize(normal)
    v = normalize(view_dir)
    ndv = n[0] * v[0] + n[1] * v[1] + n[2] * v[2]
    rx = 2.0 * ndv * n[0] - v[0]
    ry = 2.0 * ndv * n[1] - v[1]
    rz = 2.0 * ndv * n[2] - v[2]
    rad = math.radians(float(angle_deg))
    proj = rx * math.cos(rad) + ry * math.sin(rad)
    # Use spherical latitude angle for uniform stripe width across curvature ranges
    theta = math.atan2(proj, math.hypot(ry * math.cos(rad) - rx * math.sin(rad), rz))
    phase = math.sin(max(2, int(stripes)) * theta)
    return 1.0 if phase >= 0.0 else 0.0


def generate_zebra_rgba(width: int = 256, height: int = 256, stripes: int = 16, angle_deg: float = 0.0) -> bytes:
    """Generate a procedural RGBA sphere-map texture (bytes) for Coin3D Zebra Reflection shading."""
    w = max(16, int(width))
    h = max(16, int(height))
    n_stripes = max(2, int(stripes))
    ca = math.cos(math.radians(float(angle_deg)))
    sa = math.sin(math.radians(float(angle_deg)))
    buf = bytearray(w * h * 4)
    idx = 0
    for y in range(h):
        ny = (2.0 * (y + 0.5) / h) - 1.0
        for x in range(w):
            nx = (2.0 * (x + 0.5) / w) - 1.0
            u = nx * ca + ny * sa
            bright = 245 if math.sin(n_stripes * math.pi * u) >= 0.0 else 28
            buf[idx] = bright
            buf[idx + 1] = bright
            buf[idx + 2] = bright
            buf[idx + 3] = 255
            idx += 4
    return bytes(buf)


def curvature_comb_points(
    samples: list[tuple[tuple[float, float, float], tuple[float, float, float], float]],
    scale: float = 10.0,
    max_needle: float = 50.0,
) -> dict:
    """Build 3D curvature comb needle segments and envelope from ``[(pt, normal, kappa), ...]``.

    Returns ``{"needles": [(p0, p1), ...], "envelope": [p1, ...], "max_curvature": ...,
    "min_radius_mm": ..., "inflections": int}``.
    """
    needles = []
    envelope = []
    max_k = 0.0
    inflections = 0
    prev_n = None
    for pt, nvec, kappa in samples:
        k = abs(float(kappa))
        max_k = max(max_k, k)
        length = min(float(max_needle), k * float(scale))
        mag = math.sqrt(nvec[0] ** 2 + nvec[1] ** 2 + nvec[2] ** 2)
        if mag > 1e-12:
            un = (nvec[0] / mag, nvec[1] / mag, nvec[2] / mag)
            if prev_n is not None and (prev_n[0] * un[0] + prev_n[1] * un[1] + prev_n[2] * un[2]) < -0.5:
                inflections += 1
            prev_n = un
        else:
            un = (0.0, 0.0, 0.0)
        tip = (pt[0] + un[0] * length, pt[1] + un[1] * length, pt[2] + un[2] * length)
        needles.append((pt, tip))
        envelope.append(tip)
    min_r = (1.0 / max_k) if max_k > 1e-12 else float("inf")
    return {
        "needles": needles,
        "envelope": envelope,
        "max_curvature": max_k,
        "min_radius_mm": min_r,
        "inflections": inflections,
    }
