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
    areas agree within ``max(area_rel_tol * area, 1e-3)`` mm^2.
    """
    matched_old: set[int] = set()
    matched_new: set[int] = set()
    unchanged: list[tuple[str, str]] = []

    for j, nf in enumerate(new_faces):
        best_i = None
        best_d = pos_tol + 1.0
        for i, of in enumerate(old_faces):
            if i in matched_old or of.surface_type != nf.surface_type:
                continue
            d = math.sqrt(
                (of.centroid[0] - nf.centroid[0]) ** 2
                + (of.centroid[1] - nf.centroid[1]) ** 2
                + (of.centroid[2] - nf.centroid[2]) ** 2
            )
            if d > pos_tol:
                continue
            atol = max(area_rel_tol * max(of.area, nf.area), 1e-3)
            if abs(of.area - nf.area) <= atol and d < best_d:
                best_d = d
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
