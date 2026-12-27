# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python CNC & Molding DFM Manufacturability and Buy-to-Fly Cost Analyzer (no FreeCAD).

Standards & engineering references:
- ISO 10303-111: machining depressions, round hole / pocket blend & depth invariants.
- ISO 235 / hole_core.ISO_DRILL_SIZES: standard metric twist drill diameters.
- Buy-to-Fly stock utilization ratio: raw billet volume vs finished part volume.
"""

from __future__ import annotations

import json
import math

from . import hole_core


def buy_to_fly_metrics(part_volume_mm3: float, bbox_x: float, bbox_y: float, bbox_z: float) -> dict:
    """Compute raw rectangular billet volume, Buy-to-Fly ratio, and material removal percentage."""
    pv = max(float(part_volume_mm3), 1e-9)
    sv = max(float(bbox_x) * float(bbox_y) * float(bbox_z), pv)
    btf = sv / pv
    removal_pct = max(0.0, 100.0 * (1.0 - pv / sv))
    if btf > 8.0:
        severity = "critical"
    elif btf > 4.0:
        severity = "warning"
    else:
        severity = "ok"
    return {
        "part_volume_mm3": round(pv, 3),
        "stock_volume_mm3": round(sv, 3),
        "removed_volume_mm3": round(sv - pv, 3),
        "buy_to_fly_ratio": round(btf, 2),
        "material_removal_pct": round(removal_pct, 1),
        "severity": severity,
    }


def nearest_standard_drill(diameter_mm: float) -> tuple[float, float]:
    """Return ``(nearest_iso_drill_mm, abs_error_mm)`` from standard metric drill sizes."""
    d = float(diameter_mm)
    drills = getattr(hole_core, "ISO_DRILL_SIZES", None) or [
        1.0, 1.5, 2.0, 2.5, 3.0, 3.3, 4.0, 4.2, 5.0, 5.5, 6.0, 6.8, 7.0, 8.0, 8.5, 10.0, 10.2, 12.0, 14.0, 16.0, 20.0
    ]
    best = min(drills, key=lambda x: abs(float(x) - d))
    return float(best), abs(float(best) - d)


def audit_hole_dfm(
    face_name: str,
    diameter_mm: float,
    depth_mm: float,
    max_ld_warn: float = 5.0,
    max_ld_crit: float = 10.0,
    drill_tol_mm: float = 0.05,
) -> dict:
    """Audit one cylindrical hole for L/D deep-hole drilling limits and standard ISO drill match."""
    d = max(float(diameter_mm), 1e-6)
    h = max(float(depth_mm), 0.0)
    ld = h / d
    nearest, err = nearest_standard_drill(d)
    is_std_drill = err <= drill_tol_mm
    flags: list[str] = []
    if ld > max_ld_crit:
        flags.append(f"Deep hole L/D={ld:.1f} > {max_ld_crit:g} (gun-drill or special tooling)")
    elif ld > max_ld_warn:
        flags.append(f"Deep hole L/D={ld:.1f} > {max_ld_warn:g} (peck drilling required)")
    if not is_std_drill and d <= 25.0:
        flags.append(f"Non-standard drill D={d:.2f} mm (nearest ISO drill: {nearest:g} mm)")
    return {
        "face": face_name,
        "diameter_mm": round(d, 3),
        "depth_mm": round(h, 3),
        "ld_ratio": round(ld, 2),
        "standard_drill": is_std_drill,
        "nearest_drill_mm": nearest,
        "flags": flags,
    }


def audit_pocket_corner_dfm(
    face_name: str,
    corner_radius_mm: float,
    depth_mm: float,
    max_flute_ld: float = 4.0,
) -> dict:
    """Audit a concave internal pocket corner blend against end-mill diameter and flute reach L/D."""
    r = max(float(corner_radius_mm), 1e-6)
    tool_d = 2.0 * r
    reach_ld = float(depth_mm) / tool_d
    flags: list[str] = []
    if r < 0.5:
        flags.append(f"Very tight internal corner R={r:.2f} mm (<0.5 mm micro-end-mill)")
    if reach_ld > max_flute_ld:
        flags.append(f"End-mill reach L/D={reach_ld:.1f} > {max_flute_ld:g} (chatter/deflection risk; enlarge R)")
    return {
        "face": face_name,
        "radius_mm": round(r, 3),
        "depth_mm": round(float(depth_mm), 3),
        "flute_ld": round(reach_ld, 2),
        "flags": flags,
    }


def audit_wall_thickness_dfm(
    wall_samples: list[tuple[str, float]],
    min_wall_mm: float = 1.0,
) -> dict:
    """Summarize local wall-thickness measurements ``[(face_name, thickness_mm), ...]``."""
    thin = [
        {"face": name, "thickness_mm": round(t, 3)}
        for name, t in wall_samples
        if math.isfinite(t) and 0.0 < t < float(min_wall_mm)
    ]
    finite = [t for _, t in wall_samples if math.isfinite(t) and t > 0.0]
    return {
        "min_wall_threshold_mm": float(min_wall_mm),
        "measured_min_mm": round(min(finite), 3) if finite else None,
        "thin_faces": thin,
    }


def format_dfm_markdown(report: dict) -> str:
    btf = report["buy_to_fly"]
    wt = report["wall_thickness"]
    lines = [
        f"# CNC & Molding DFM Report: {report.get('target', 'Part')}",
        "",
        f"- **Buy-to-Fly Ratio**: `{btf['buy_to_fly_ratio']}:1` [{btf['severity'].upper()}] "
        f"(part `{btf['part_volume_mm3']:.1f}` vs stock `{btf['stock_volume_mm3']:.1f} mm^3`, "
        f"`{btf['material_removal_pct']:.1f}%` material removed)",
        f"- **Minimum Wall Thickness**: `{wt['measured_min_mm']} mm` (limit `{wt['min_wall_threshold_mm']} mm`, "
        f"`{len(wt['thin_faces'])}` thin face(s))",
        f"- **Holes audited**: `{len(report['holes'])}` | **Internal corner blends**: `{len(report['corners'])}` | "
        f"**Internal corners no cutter reaches**: `{report['sharp_internal_edges']}`",
        "",
        "## Actionable DFM Findings",
    ]
    if report["all_flags"]:
        for fl in report["all_flags"]:
            lines.append(f"- {fl}")
    else:
        lines.append("- No DFM manufacturability violations detected.")
    return "\n".join(lines) + "\n"


def format_dfm_json(report: dict) -> str:
    return json.dumps(report, indent=2)
