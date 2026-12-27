# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python validation and math for NX Divide Face and Emboss features (no FreeCAD)."""

from __future__ import annotations

import math


def validate_emboss(depth: float, draft_angle_deg: float = 0.0, direction: tuple[float, float, float] = (0.0, 0.0, 1.0)) -> list[str]:
    """Validate parameters for an NX Emboss (pad or recess) feature."""
    problems: list[str] = []
    if not math.isfinite(depth) or abs(float(depth)) < 1e-6:
        problems.append("Emboss depth must be finite and non-zero")
    if not math.isfinite(draft_angle_deg) or abs(float(draft_angle_deg)) >= 85.0:
        problems.append("Emboss draft angle must be strictly between -85 and +85 degrees")
    mag = math.sqrt(sum(float(c) ** 2 for c in direction))
    if not math.isfinite(mag) or mag < 1e-12:
        problems.append("Emboss direction vector cannot be zero")
    return problems


def emboss_taper_offset(depth: float, draft_angle_deg: float) -> float:
    """Compute signed 2D tip profile offset for a drafted emboss of height ``abs(depth)``.

    Positive draft narrows a raised boss outward (negative 2D offset on the top profile)
    so the side walls slope inward for mold/die release.
    """
    return -abs(float(depth)) * math.tan(math.radians(float(draft_angle_deg)))


def validate_divide_face(has_target: bool, has_divider: bool) -> list[str]:
    """Validate inputs for an NX Divide Face feature."""
    problems: list[str] = []
    if not has_target:
        problems.append("Divide Face requires a target solid or face")
    if not has_divider:
        problems.append("Divide Face requires a splitting plane, sketch curve, or wire")
    return problems
