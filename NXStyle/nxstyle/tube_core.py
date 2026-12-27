# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python parameter validation and geometry math for NX Tube (no FreeCAD).

NX Tube (Insert > Sweep > Tube) sweeps a circular solid rod (inner_diameter == 0)
or hollow pipe (0 < inner_diameter < outer_diameter) along a chain of guide curves,
with Boolean None (new body), Unite, or Subtract.
"""

from __future__ import annotations

import math

BOOLEANS = [
    ("none", "None (New Solid)"),
    ("unite", "Unite"),
    ("subtract", "Subtract"),
]
BOOLEAN_KEYS = {k for k, _ in BOOLEANS}

DEFAULTS = {
    "outer_diameter": 10.0,
    "inner_diameter": 0.0,
    "boolean": "none",
    "frenet": False,
}


def merged(params: dict | None = None, remembered: dict | None = None) -> dict:
    out = dict(DEFAULTS)
    for src in (remembered, params):
        if src:
            out.update({k: v for k, v in src.items() if k in DEFAULTS})
    return out


def wall_thickness(outer_diameter: float, inner_diameter: float) -> float:
    return 0.5 * (float(outer_diameter) - float(inner_diameter))


def section_area(outer_diameter: float, inner_diameter: float) -> float:
    ro = 0.5 * float(outer_diameter)
    ri = 0.5 * float(inner_diameter)
    return math.pi * (ro * ro - ri * ri)


def validate(params: dict, edge_count: int = 1) -> list[str]:
    p = merged(params)
    problems: list[str] = []
    if edge_count < 1:
        problems.append("Select at least one path edge or sketch curve")
    od = p.get("outer_diameter")
    id_val = p.get("inner_diameter")
    if not isinstance(od, (int, float)) or isinstance(od, bool) or not math.isfinite(od) or od <= 0:
        problems.append("Outer Diameter must be a positive length")
    if not isinstance(id_val, (int, float)) or isinstance(id_val, bool) or not math.isfinite(id_val) or id_val < 0:
        problems.append("Inner Diameter must be zero or positive")
    if (
        isinstance(od, (int, float)) and isinstance(id_val, (int, float))
        and math.isfinite(od) and math.isfinite(id_val)
        and od > 0 and id_val >= od
    ):
        problems.append("Inner Diameter must be strictly smaller than Outer Diameter")
    if p.get("boolean") not in BOOLEAN_KEYS:
        problems.append(f"Unknown boolean {p.get('boolean')!r}")
    return problems
