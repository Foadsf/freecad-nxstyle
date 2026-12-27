# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python 3D Model Compare & Revision Diff analysis and report formatting (no FreeCAD)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math


@dataclass(frozen=True)
class FaceSignature:
    """Compact geometric signature of one face for revision-to-revision face matching."""

    name: str
    surface_type: str
    area: float
    centroid: tuple[float, float, float]


def match_faces(
    old_faces: list[FaceSignature],
    new_faces: list[FaceSignature],
    pos_tol: float = 0.05,
    area_rel_tol: float = 0.01,
) -> dict:
    """Classify faces between two revisions as unchanged, added, or removed.

    Matches faces sharing ``surface_type`` whose centroids lie within ``pos_tol`` mm and
    areas agree within ``max(area_rel_tol * area, 1e-3)`` mm^2. Uses a 3D spatial grid
    hash over ``old_faces`` so large B-rep models (thousands of faces) match in O(F)
    expected time instead of O(F^2).
    """
    matched_old: set[int] = set()
    matched_new: set[int] = set()
    unchanged: list[tuple[str, str]] = []

    cell = max(float(pos_tol), 1e-6)
    inv_cell = 1.0 / cell
    pos_tol_sq = float(pos_tol) * float(pos_tol)

    grid: dict[tuple[str, int, int, int], list[int]] = {}
    for i, of in enumerate(old_faces):
        ox, oy, oz = of.centroid
        key = (
            of.surface_type,
            math.floor(ox * inv_cell),
            math.floor(oy * inv_cell),
            math.floor(oz * inv_cell),
        )
        grid.setdefault(key, []).append(i)

    for j, nf in enumerate(new_faces):
        nx, ny, nz = nf.centroid
        cx = math.floor(nx * inv_cell)
        cy = math.floor(ny * inv_cell)
        cz = math.floor(nz * inv_cell)
        stype = nf.surface_type
        nf_area = nf.area

        best_i = None
        best_d_sq = pos_tol_sq + 1.0
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = grid.get((stype, cx + dx, cy + dy, cz + dz))
                    if not bucket:
                        continue
                    for i in bucket:
                        if i in matched_old:
                            continue
                        of = old_faces[i]
                        ox, oy, oz = of.centroid
                        d_sq = (ox - nx) ** 2 + (oy - ny) ** 2 + (oz - nz) ** 2
                        if d_sq > pos_tol_sq:
                            continue
                        atol = max(area_rel_tol * max(of.area, nf_area), 1e-3)
                        if abs(of.area - nf_area) <= atol and (
                            d_sq < best_d_sq or (d_sq == best_d_sq and (best_i is None or i < best_i))
                        ):
                            best_d_sq = d_sq
                            best_i = i
        if best_i is not None:
            matched_old.add(best_i)
            matched_new.add(j)
            unchanged.append((old_faces[best_i].name, nf.name))

    added = [nf.name for j, nf in enumerate(new_faces) if j not in matched_new]
    removed = [of.name for i, of in enumerate(old_faces) if i not in matched_old]
    return {"unchanged": unchanged, "added": added, "removed": removed}


def summarize_volume_diff(
    old_vol: float,
    new_vol: float,
    added_vol: float,
    removed_vol: float,
    common_vol: float,
    old_com: tuple[float, float, float],
    new_com: tuple[float, float, float],
    bbox_delta_mm: float,
    vol_tol: float = 1e-3,
) -> dict:
    """Build quantitative revision diff summary (symmetric difference, IoU, CoM shift)."""
    sym_diff = max(0.0, float(added_vol)) + max(0.0, float(removed_vol))
    union_vol = max(float(common_vol) + sym_diff, 1e-12)
    iou = max(0.0, min(1.0, float(common_vol) / union_vol))
    com_shift = math.sqrt(
        (new_com[0] - old_com[0]) ** 2
        + (new_com[1] - old_com[1]) ** 2
        + (new_com[2] - old_com[2]) ** 2
    )
    identical = sym_diff <= max(vol_tol, 1e-6 * max(old_vol, new_vol, 1.0)) and bbox_delta_mm <= 1e-3
    return {
        "identical": identical,
        "old_volume_mm3": float(old_vol),
        "new_volume_mm3": float(new_vol),
        "net_delta_mm3": float(new_vol) - float(old_vol),
        "added_volume_mm3": float(added_vol),
        "removed_volume_mm3": float(removed_vol),
        "common_volume_mm3": float(common_vol),
        "symmetric_diff_mm3": sym_diff,
        "iou_overlap_pct": round(100.0 * iou, 3),
        "com_shift_mm": round(com_shift, 4),
        "bbox_delta_mm": round(float(bbox_delta_mm), 4),
    }


def format_compare_markdown(report: dict) -> str:
    """Render a 3D Model Compare report as concise Markdown."""
    v = report["volume"]
    fm = report["faces"]
    status = "IDENTICAL" if v["identical"] else "CHANGED"
    lines = [
        f"# 3D Model Compare: {report['old_label']} vs {report['new_label']}",
        "",
        f"- **Status**: `{status}` (3D IoU overlap: `{v['iou_overlap_pct']:.3f}%`)",
        f"- **Old volume**: `{v['old_volume_mm3']:.3f} mm^3` -> **New volume**: `{v['new_volume_mm3']:.3f} mm^3` (net `{v['net_delta_mm3']:+.3f} mm^3`)",
        f"- **Added material**: `+{v['added_volume_mm3']:.3f} mm^3` | **Removed material**: `-{v['removed_volume_mm3']:.3f} mm^3`",
        f"- **Center-of-Mass shift**: `{v['com_shift_mm']:.4f} mm` | **Bounding-box delta**: `{v['bbox_delta_mm']:.4f} mm`",
        f"- **Faces**: `{len(fm['unchanged'])}` unchanged, `{len(fm['added'])}` added/changed, `{len(fm['removed'])}` removed/changed",
    ]
    return "\n".join(lines) + "\n"


def format_compare_json(report: dict) -> str:
    return json.dumps(report, indent=2)
