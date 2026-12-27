# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python math and validation for NX Synchronous Modeling (no FreeCAD).

Covers direct B-rep editing operations that work on both history-based PartDesign
bodies and history-free imported solids (.prt / STEP):
- Pull Face: extend (+distance) or recede (-distance) planar face(s) along normal
- Offset Region: offset selected face(s) along their outward normals
- Replace Face: trim or extend a solid cleanly to a target replacement plane (+ offset)
- Resize Hole / Cylinder: directly change the diameter of a cylindrical bore or boss
"""

from __future__ import annotations

import math

OPERATIONS = [
    ("pull_face", "Pull Face"),
    ("offset_region", "Offset Region"),
    ("replace_face", "Replace Face"),
    ("resize_hole", "Resize Face / Hole"),
    ("resize_blend", "Resize Blend"),
]


def _finite(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def validate_pull_face(distance: float, face_count: int) -> list[str]:
    problems: list[str] = []
    if face_count < 1:
        problems.append("Select at least one planar face to pull")
    if not _finite(distance) or abs(float(distance)) < 1e-6:
        problems.append("Pull distance must be a non-zero finite length")
    return problems


def validate_offset_region(distance: float, face_count: int) -> list[str]:
    problems: list[str] = []
    if face_count < 1:
        problems.append("Select at least one face for Offset Region")
    if not _finite(distance) or abs(float(distance)) < 1e-6:
        problems.append("Offset distance must be a non-zero finite length")
    return problems


def validate_replace_face(offset: float, has_source: bool, has_target: bool) -> list[str]:
    problems: list[str] = []
    if not has_source:
        problems.append("Select the source face on the solid to replace")
    if not has_target:
        problems.append("Select the planar replacement face or datum plane")
    if not _finite(offset):
        problems.append("Offset must be a finite length")
    return problems


def validate_resize_cylinder(current_diameter: float, target_diameter: float) -> list[str]:
    problems: list[str] = []
    if not _finite(current_diameter) or current_diameter <= 0:
        problems.append("Selected face is not a valid cylindrical face")
    if not _finite(target_diameter) or target_diameter <= 0:
        problems.append("Target diameter must be positive")
    if (
        _finite(current_diameter) and _finite(target_diameter)
        and abs(float(target_diameter) - float(current_diameter)) < 1e-6
    ):
        problems.append("Target diameter equals current diameter")
    return problems


def cylinder_resize_action(
    current_diameter: float, target_diameter: float, is_hole: bool
) -> tuple[str, float, float]:
    """Decide whether resizing a cylindrical face adds (fuse) or removes (cut) material.

    Returns ``(op, inner_radius, outer_radius)`` where ``op`` is ``'cut'`` or ``'fuse'``.
    - Enlarging a hole (target > current): cuts an annular/cylindrical cylinder of target radius.
    - Shrinking a hole (target < current): fuses an annular sleeve between target and current radius.
    - Enlarging a boss (target > current): fuses a cylinder of target radius.
    - Shrinking a boss (target < current): cuts an annular ring between target and current radius.
    """
    r_cur = 0.5 * float(current_diameter)
    r_tgt = 0.5 * float(target_diameter)
    if is_hole:
        if r_tgt > r_cur:
            return "cut", 0.0, r_tgt
        return "fuse", r_tgt, r_cur
    if r_tgt > r_cur:
        return "fuse", 0.0, r_tgt
    return "cut", r_tgt, r_cur


def validate_resize_blend(current_radius: float, target_radius: float) -> list[str]:
    problems: list[str] = []
    if not _finite(current_radius) or current_radius <= 0:
        problems.append("Selected face is not a valid cylindrical blend")
    if not _finite(target_radius) or target_radius <= 0:
        problems.append("Target blend radius must be positive")
    if (
        _finite(current_radius) and _finite(target_radius)
        and abs(float(target_radius) - float(current_radius)) < 1e-6
    ):
        problems.append("Target radius equals current blend radius")
    return problems


def signed_plane_distance(
    point: tuple[float, float, float],
    plane_origin: tuple[float, float, float],
    plane_normal: tuple[float, float, float],
) -> float:
    mag = math.sqrt(sum(c * c for c in plane_normal))
    if mag < 1e-12:
        raise ValueError("Zero-length plane normal")
    n = tuple(c / mag for c in plane_normal)
    return sum((p - o) * ni for p, o, ni in zip(point, plane_origin, n))
