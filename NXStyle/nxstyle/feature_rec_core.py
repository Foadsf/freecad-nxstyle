# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python analytical B-rep feature recognition model (no FreeCAD required).

Classifies geometric descriptors extracted from OCCT B-rep faces (planes, cylinders,
cones, tori) into an ordered parametric CAD feature plan:
- Base stock: rectangular prismatic block or cylindrical turned stock
- Subtractive holes: through holes, blind holes, and coaxial counterbored holes
- Subtractive rectangular pockets / slots
- Catalogued blends (cylindrical fillets and angled planar chamfers)

Never uses mesh slicing or polyline fitting; every recognized dimension comes from
exact analytical surface parameters (origins, normals, radii, axial extents).
"""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
import math


@dataclass(frozen=True)
class FaceSummary:
    """Analytical descriptor of one OCCT B-rep face (units: mm)."""

    index: int
    surface_type: str  # "Plane", "Cylinder", "Cone", "Torus", "BSplineSurface", ...
    area: float
    bbox: tuple[float, float, float, float, float, float]  # xmin, ymin, zmin, xmax, ymax, zmax
    center: tuple[float, float, float] = (0.0, 0.0, 0.0)
    normal: tuple[float, float, float] | None = None      # outward unit normal (Plane)
    axis: tuple[float, float, float] | None = None        # unit axis (Cylinder / Cone)
    axis_point: tuple[float, float, float] | None = None  # point on axis (Cylinder / Cone)
    radius: float | None = None                           # radius (Cylinder / Torus)
    is_internal: bool = False                             # True for concave hole/fillet/pocket walls
    angle_span_deg: float = 360.0                         # angular span of cylindrical face


@dataclass(frozen=True)
class RecognizedStock:
    kind: str  # "box" | "cylinder" | "stepped_shaft" | "freeform"
    bbox: tuple[float, float, float, float, float, float]
    length: float = 0.0
    width: float = 0.0
    height: float = 0.0
    diameter: float = 0.0
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)
    origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    steps: tuple[tuple[float, float], ...] = ()  # for stepped_shaft: ((diameter, length), ...) from z_min to z_max


@dataclass(frozen=True)
class RecognizedHole:
    index: int
    kind: str  # "through" | "blind" | "counterbore"
    axis: tuple[float, float, float]
    center: tuple[float, float, float]  # entry center on start face
    diameter: float
    depth: float
    entry_side: str  # "+Z" | "-Z" | "+X" | "-X" | "+Y" | "-Y"
    cb_diameter: float = 0.0
    cb_depth: float = 0.0
    face_indices: tuple[int, ...] = ()


@dataclass(frozen=True)
class RecognizedPocket:
    index: int
    entry_side: str  # "+Z" | "-Z"
    x_min: float
    y_min: float
    length: float
    width: float
    depth: float
    floor_z: float
    face_indices: tuple[int, ...] = ()


@dataclass(frozen=True)
class RecognizedBlend:
    kind: str  # "fillet" | "chamfer"
    size: float
    face_index: int


@dataclass
class RecognitionPlan:
    stock: RecognizedStock
    holes: list[RecognizedHole] = dataclass_field(default_factory=list)
    pockets: list[RecognizedPocket] = dataclass_field(default_factory=list)
    blends: list[RecognizedBlend] = dataclass_field(default_factory=list)
    unsupported_surfaces: list[str] = dataclass_field(default_factory=list)

    @property
    def can_rebuild_parametric(self) -> bool:
        return self.stock.kind in ("box", "cylinder", "stepped_shaft") and not self.unsupported_surfaces

    def summary_line(self) -> str:
        parts = [f"stock={self.stock.kind}"]
        if self.holes:
            parts.append(f"{len(self.holes)} hole(s)")
        if self.pockets:
            parts.append(f"{len(self.pockets)} pocket(s)")
        if self.blends:
            parts.append(f"{len(self.blends)} blend(s)")
        if self.unsupported_surfaces:
            parts.append(f"{len(self.unsupported_surfaces)} freeform face(s)")
        return ", ".join(parts)

    def to_report(self) -> str:
        lines = [
            f"Stock: {self.stock.kind}",
            f"  Bounding box: {self.stock.bbox[3] - self.stock.bbox[0]:.3f} x "
            f"{self.stock.bbox[4] - self.stock.bbox[1]:.3f} x "
            f"{self.stock.bbox[5] - self.stock.bbox[2]:.3f} mm",
        ]
        if self.stock.kind == "box":
            lines.append(
                f"  Box parameters: Base_Length={self.stock.length:.3f}, "
                f"Base_Width={self.stock.width:.3f}, Base_Height={self.stock.height:.3f} mm"
            )
        elif self.stock.kind == "cylinder":
            lines.append(
                f"  Cylinder parameters: Base_Diameter={self.stock.diameter:.3f}, "
                f"Base_Height={self.stock.height:.3f} mm"
            )
        elif self.stock.kind == "stepped_shaft":
            desc = ", ".join(f"Step{i}: D={d:.3f} x L={h:.3f}" for i, (d, h) in enumerate(self.stock.steps, 1))
            lines.append(f"  Stepped shaft parameters: {desc} mm")
        for h in self.holes:
            extra = f", CB D={h.cb_diameter:.3f} x {h.cb_depth:.3f}" if h.kind == "counterbore" else ""
            lines.append(
                f"Hole {h.index} ({h.kind}, {h.entry_side}): D={h.diameter:.3f} mm, "
                f"depth={h.depth:.3f} mm at ({h.center[0]:.3f}, {h.center[1]:.3f}, {h.center[2]:.3f}){extra}"
            )
        for pk in self.pockets:
            lines.append(
                f"Pocket {pk.index} ({pk.entry_side}): {pk.length:.3f} x {pk.width:.3f} x "
                f"depth {pk.depth:.3f} mm at ({pk.x_min:.3f}, {pk.y_min:.3f})"
            )
        if self.blends:
            radii = sorted({round(b.size, 3) for b in self.blends if b.kind == "fillet"})
            chams = sorted({round(b.size, 3) for b in self.blends if b.kind == "chamfer"})
            if radii:
                lines.append(f"Detected fillets: R = {', '.join(f'{r:g}' for r in radii)} mm")
            if chams:
                lines.append(f"Detected chamfers: C = {', '.join(f'{c:g}' for c in chams)} mm")
        if self.unsupported_surfaces:
            lines.append(
                f"Freeform/non-prismatic surfaces ({len(self.unsupported_surfaces)}): "
                "lossless BaseFeature + live Parametric Synchronous Editing recommended."
            )
        return "\n".join(lines)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _align_axis(ax: tuple[float, float, float]) -> tuple[float, float, float] | None:
    """Return canonical axis (+X/+Y/+Z) if ``ax`` is aligned within 1 degree, else None."""
    mag = math.sqrt(_dot(ax, ax))
    if mag < 1e-12:
        return None
    u = (ax[0] / mag, ax[1] / mag, ax[2] / mag)
    for canon in ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)):
        if abs(_dot(u, canon)) > 0.9998:
            return canon
    return None


def _side_name(axis: tuple[float, float, float], positive: bool) -> str:
    sign = "+" if positive else "-"
    if axis == (0.0, 0.0, 1.0):
        return f"{sign}Z"
    if axis == (1.0, 0.0, 0.0):
        return f"{sign}X"
    return f"{sign}Y"


def _dist_point_to_axis(
    p: tuple[float, float, float],
    origin: tuple[float, float, float],
    axis: tuple[float, float, float],
) -> float:
    rel = (p[0] - origin[0], p[1] - origin[1], p[2] - origin[2])
    proj = _dot(rel, axis)
    perp = (rel[0] - proj * axis[0], rel[1] - proj * axis[1], rel[2] - proj * axis[2])
    return math.sqrt(_dot(perp, perp))


def recognize_faces(
    faces: list[FaceSummary],
    solid_bbox: tuple[float, float, float, float, float, float],
    tol: float = 0.05,
) -> RecognitionPlan:
    """Recognize base stock, holes/counterbores, rectangular pockets, and blends from face summaries."""
    xmin, ymin, zmin, xmax, ymax, zmax = solid_bbox
    dx, dy, dz = xmax - xmin, ymax - ymin, zmax - zmin

    planes = [f for f in faces if f.surface_type == "Plane" and f.normal is not None]
    cyls = [f for f in faces if f.surface_type == "Cylinder" and f.axis is not None and f.radius is not None]
    unsupported = [
        f.surface_type for f in faces
        if f.surface_type not in ("Plane", "Cylinder", "Cone", "Torus")
    ]

    # 1. Detect base stock (single cylinder vs multi-step turned shaft vs rectangular box vs freeform)
    outer_z_cyls = [
        c for c in cyls
        if not c.is_internal and c.angle_span_deg >= 179.0 and _align_axis(c.axis) == (0.0, 0.0, 1.0) and c.axis_point is not None
    ]
    stock: RecognizedStock
    # Group coaxial outer cylinders along Z
    coaxial_outer = []
    if outer_z_cyls:
        ref_pt = max(outer_z_cyls, key=lambda c: c.radius).axis_point
        coaxial_outer = [
            c for c in outer_z_cyls
            if _dist_point_to_axis(c.axis_point, ref_pt, (0.0, 0.0, 1.0)) < tol
        ]
    shaft_steps: list[tuple[float, float, float]] = []  # (z_lo, z_hi, diameter)
    for c in coaxial_outer:
        zlo, zhi = float(c.bbox[2]), float(c.bbox[5])
        diam = 2.0 * float(c.radius)
        merged = False
        for i, (ez0, ez1, ed) in enumerate(shaft_steps):
            if abs(ed - diam) < tol and not (zhi < ez0 - tol or zlo > ez1 + tol):
                shaft_steps[i] = (min(ez0, zlo), max(ez1, zhi), ed)
                merged = True
                break
        if not merged:
            shaft_steps.append((zlo, zhi, diam))
    shaft_steps.sort(key=lambda item: item[0])
    # Check if coaxial steps span [zmin, zmax] contiguously
    steps_contiguous = (
        len(shaft_steps) >= 2
        and abs(shaft_steps[0][0] - zmin) < tol
        and abs(shaft_steps[-1][1] - zmax) < tol
        and all(abs(shaft_steps[i + 1][0] - shaft_steps[i][1]) < tol for i in range(len(shaft_steps) - 1))
    )

    if (
        steps_contiguous
        and abs(dx - dy) < max(tol * 2.0, 1e-3 * max(dx, dy, 1.0))
        and abs(max(s[2] for s in shaft_steps) - dx) < tol * 2.0
    ):
        cx, cy = ref_pt[0], ref_pt[1]
        stock = RecognizedStock(
            kind="stepped_shaft",
            bbox=solid_bbox,
            diameter=max(s[2] for s in shaft_steps),
            height=dz,
            axis=(0.0, 0.0, 1.0),
            origin=(cx, cy, zmin),
            steps=tuple((d, z1 - z0) for z0, z1, d in shaft_steps),
        )
    elif (
        outer_z_cyls
        and abs(dx - dy) < max(tol * 2.0, 1e-3 * max(dx, dy, 1.0))
        and any(abs(2.0 * c.radius - dx) < tol * 2.0 for c in outer_z_cyls)
    ):
        main_cyl = max(outer_z_cyls, key=lambda c: c.radius)
        cx, cy = (main_cyl.axis_point[0], main_cyl.axis_point[1]) if main_cyl.axis_point else (0.5 * (xmin + xmax), 0.5 * (ymin + ymax))
        stock = RecognizedStock(
            kind="cylinder",
            bbox=solid_bbox,
            diameter=2.0 * float(main_cyl.radius),
            height=dz,
            axis=(0.0, 0.0, 1.0),
            origin=(cx, cy, zmin),
        )
    else:
        # Check if all 6 bounding sides have supporting orthogonal planar faces
        has_sides = [False] * 6  # -X, +X, -Y, +Y, -Z, +Z
        for p in planes:
            n = p.normal
            if n[0] < -0.999 and abs(p.center[0] - xmin) < tol:
                has_sides[0] = True
            elif n[0] > 0.999 and abs(p.center[0] - xmax) < tol:
                has_sides[1] = True
            elif n[1] < -0.999 and abs(p.center[1] - ymin) < tol:
                has_sides[2] = True
            elif n[1] > 0.999 and abs(p.center[1] - ymax) < tol:
                has_sides[3] = True
            elif n[2] < -0.999 and abs(p.center[2] - zmin) < tol:
                has_sides[4] = True
            elif n[2] > 0.999 and abs(p.center[2] - zmax) < tol:
                has_sides[5] = True
        if all(has_sides):
            stock = RecognizedStock(
                kind="box",
                bbox=solid_bbox,
                length=dx,
                width=dy,
                height=dz,
                origin=(xmin, ymin, zmin),
            )
        else:
            stock = RecognizedStock(kind="freeform", bbox=solid_bbox, length=dx, width=dy, height=dz, origin=(xmin, ymin, zmin))

    # 2. Detect blends (partial-arc cylindrical fillets < 170 deg and ~45 deg planar chamfers)
    blends: list[RecognizedBlend] = []
    for c in cyls:
        if c.angle_span_deg < 170.0 and c.radius is not None:
            blends.append(RecognizedBlend("fillet", float(c.radius), c.index))
    for p in planes:
        n = p.normal
        # Bevel plane: not axis-aligned, ~45 deg to two coordinate axes
        comps = sorted(abs(v) for v in n)
        if comps[0] < 0.02 and abs(comps[1] - comps[2]) < 0.05 and comps[2] < 0.9:
            b = p.bbox
            size = min(s for s in (b[3] - b[0], b[4] - b[1], b[5] - b[2]) if s > 1e-4)
            blends.append(RecognizedBlend("chamfer", float(size), p.index))

    # 3. Group coaxial internal cylindrical faces (holes & counterbores)
    hole_faces = [
        c for c in cyls
        if c.is_internal and c.angle_span_deg >= 175.0 and _align_axis(c.axis) is not None and c.axis_point is not None
    ]
    groups: list[tuple[tuple[float, float, float], list[FaceSummary]]] = []
    for cf in hole_faces:
        ax = _align_axis(cf.axis)
        placed = False
        for g_ax, members in groups:
            if g_ax == ax and _dist_point_to_axis(cf.axis_point, members[0].axis_point, ax) < tol:
                members.append(cf)
                placed = True
                break
        if not placed:
            groups.append((ax, [cf]))

    holes: list[RecognizedHole] = []
    for g_ax, members in groups:
        # Merge split half-cylinders of identical radius into distinct coaxial steps
        steps: list[dict] = []
        for m in members:
            ax_idx = 2 if g_ax == (0.0, 0.0, 1.0) else (0 if g_ax == (1.0, 0.0, 0.0) else 1)
            lo, hi = m.bbox[ax_idx], m.bbox[ax_idx + 3]
            merged = False
            for st in steps:
                if abs(st["radius"] - m.radius) < tol:
                    st["lo"] = min(st["lo"], lo)
                    st["hi"] = max(st["hi"], hi)
                    st["faces"].append(m.index)
                    merged = True
                    break
            if not merged:
                steps.append({
                    "radius": float(m.radius),
                    "lo": float(lo),
                    "hi": float(hi),
                    "point": m.axis_point,
                    "faces": [m.index],
                })
        ax_idx = 2 if g_ax == (0.0, 0.0, 1.0) else (0 if g_ax == (1.0, 0.0, 0.0) else 1)
        dom_lo, dom_hi = solid_bbox[ax_idx], solid_bbox[ax_idx + 3]
        span = dom_hi - dom_lo
        all_lo = min(st["lo"] for st in steps)
        all_hi = max(st["hi"] for st in steps)
        touches_hi = abs(all_hi - dom_hi) < tol
        touches_lo = abs(all_lo - dom_lo) < tol
        entry_pos = True if touches_hi or not touches_lo else False
        entry_side = _side_name(g_ax, entry_pos)

        pt = list(steps[0]["point"])
        pt[ax_idx] = dom_hi if entry_pos else dom_lo
        center = (pt[0], pt[1], pt[2])
        all_fids = tuple(sorted(fid for st in steps for fid in st["faces"]))

        if len(steps) == 1:
            st = steps[0]
            depth = st["hi"] - st["lo"]
            kind = "through" if (touches_hi and touches_lo) or abs(depth - span) < tol else "blind"
            holes.append(RecognizedHole(
                index=len(holes) + 1,
                kind=kind,
                axis=g_ax,
                center=center,
                diameter=2.0 * st["radius"],
                depth=span if kind == "through" else depth,
                entry_side=entry_side,
                face_indices=all_fids,
            ))
        elif len(steps) == 2:
            # Counterbore: larger step at entry, smaller step deeper
            steps.sort(key=lambda s: s["radius"], reverse=True)
            cb, bore = steps[0], steps[1]
            # Verify larger step starts at entry face
            cb_at_hi = abs(cb["hi"] - dom_hi) < tol
            cb_at_lo = abs(cb["lo"] - dom_lo) < tol
            entry_pos = True if cb_at_hi else (False if cb_at_lo else entry_pos)
            entry_side = _side_name(g_ax, entry_pos)
            pt[ax_idx] = dom_hi if entry_pos else dom_lo
            center = (pt[0], pt[1], pt[2])
            total_depth = all_hi - all_lo
            is_thru = abs(total_depth - span) < tol
            holes.append(RecognizedHole(
                index=len(holes) + 1,
                kind="counterbore",
                axis=g_ax,
                center=center,
                diameter=2.0 * bore["radius"],
                depth=span if is_thru else total_depth,
                entry_side=entry_side,
                cb_diameter=2.0 * cb["radius"],
                cb_depth=cb["hi"] - cb["lo"],
                face_indices=all_fids,
            ))

    # Deterministic ordering for stable parameter names (Hole1, Hole2, ...)
    holes.sort(key=lambda h: (h.entry_side, round(h.center[0], 2), round(h.center[1], 2), round(h.center[2], 2)))
    holes = [
        RecognizedHole(
            index=i + 1, kind=h.kind, axis=h.axis, center=h.center, diameter=h.diameter,
            depth=h.depth, entry_side=h.entry_side, cb_diameter=h.cb_diameter,
            cb_depth=h.cb_depth, face_indices=h.face_indices,
        )
        for i, h in enumerate(holes)
    ]

    # 4. Detect recessed rectangular pockets on +Z / -Z faces
    pockets: list[RecognizedPocket] = []
    if stock.kind == "box":
        for p in planes:
            n = p.normal
            if abs(n[2]) < 0.999:
                continue
            # Floor of a +Z pocket has normal (0, 0, +1) strictly inside (zmin, zmax)
            if n[2] > 0.999 and (zmin + tol) < p.center[2] < (zmax - tol):
                px0, py0, _pz0, px1, py1, _pz1 = p.bbox
                plen, pwid = px1 - px0, py1 - py0
                # Must be strictly inside the outer box XY footprint (not an outer step)
                if px0 > xmin + tol and px1 < xmax - tol and py0 > ymin + tol and py1 < ymax - tol:
                    # Exclude circular hole bottoms (area ~ pi*r^2 vs rectangular area plen*pwid)
                    if plen > tol and pwid > tol and abs(p.area - plen * pwid) < 0.02 * (plen * pwid):
                        pockets.append(RecognizedPocket(
                            index=len(pockets) + 1,
                            entry_side="+Z",
                            x_min=px0,
                            y_min=py0,
                            length=plen,
                            width=pwid,
                            depth=zmax - p.center[2],
                            floor_z=p.center[2],
                            face_indices=(p.index,),
                        ))
        pockets.sort(key=lambda pk: (round(pk.x_min, 2), round(pk.y_min, 2)))
        pockets = [
            RecognizedPocket(
                index=i + 1, entry_side=pk.entry_side, x_min=pk.x_min, y_min=pk.y_min,
                length=pk.length, width=pk.width, depth=pk.depth, floor_z=pk.floor_z,
                face_indices=pk.face_indices,
            )
            for i, pk in enumerate(pockets)
        ]

    return RecognitionPlan(
        stock=stock,
        holes=holes,
        pockets=pockets,
        blends=blends,
        unsupported_surfaces=unsupported,
    )
