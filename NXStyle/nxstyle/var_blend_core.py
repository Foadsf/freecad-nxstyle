# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python validation for NX Variable-Radius Edge Blend (no FreeCAD)."""

from __future__ import annotations

import math


def validate_variable_blend(start_radius: float, end_radius: float, edge_count: int) -> list[str]:
    """Validate linear variable-radius edge blend parameters."""
    problems: list[str] = []
    if edge_count < 1:
        problems.append("Select at least one edge for Variable-Radius Blend")
    if not math.isfinite(start_radius) or float(start_radius) <= 0.0:
        problems.append("Start radius must be finite and positive")
    if not math.isfinite(end_radius) or float(end_radius) <= 0.0:
        problems.append("End radius must be finite and positive")
    return problems
