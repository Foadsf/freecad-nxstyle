# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX CNC & Molding DFM + Buy-to-Fly Analyzer: real OCCT solid inspection & thin-wall shading."""

from __future__ import annotations

import math

import FreeCAD as App
import FreeCADGui as Gui

from . import dfm_check_core as core
from . import face_finder_core as ff_core
from . import geomcheck
from . import surface_analysis_ui as saui
from .qt import QtWidgets


def _inward_wall_thickness(shape, face, outward_normal: App.Vector, diag: float) -> float:
    """Estimate local wall thickness behind ``face`` by casting an inward ray against opposing faces."""
    import Part

    u0, u1, v0, v1 = face.ParameterRange
    pt = face.valueAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
    eps = max(min(diag * 1e-3, 0.05), 1e-3)
    inward = outward_normal * -1.0
    p_start = pt + inward * eps
    p_end = pt + inward * (diag * 1.1)
    ray = Part.makeLine(p_start, p_end)
    min_t = float("inf")
    for other in shape.Faces:
        if other.isSame(face):
            continue
        try:
            d, pts, _ = ray.distToShape(other)
            if d < 1e-3 and pts:
                hit = pts[0][0]
                dist = (hit - pt).dot(inward)
                if dist > eps * 1.5 and dist < min_t:
                    min_t = dist
        except Exception:
            continue
    return min_t


def analyze_shape_dfm(shape, min_wall_mm: float = 1.0, max_hole_ld: float = 5.0, max_flute_ld: float = 4.0) -> dict:
    """Run full CNC/Molding DFM audit (Buy-to-Fly, Holes, Pocket Corners, Thin Walls, Sharp Internal Edges)."""
    if shape is None or shape.isNull() or not shape.Solids:
        raise ValueError("DFM Analyzer requires a valid solid")

    bb = geomcheck.exact_box(shape)
    btf = core.buy_to_fly_metrics(float(shape.Volume), bb.XLength, bb.YLength, bb.ZLength)
    descs = ff_core.extract_face_descriptors_occt(shape)
    diag = max(bb.DiagonalLength, 1.0)

    holes = []
    corners = []
    wall_samples = []
    all_flags: list[str] = []

    if btf["severity"] != "ok":
        all_flags.append(
            f"Buy-to-Fly {btf['buy_to_fly_ratio']}:1 ({btf['material_removal_pct']:.1f}% chip removal; consider near-net stock/forging)"
        )

    for idx, (face, desc) in enumerate(zip(shape.Faces, descs), start=1):
        fname = f"Face{idx}"
        out_n = App.Vector(*desc.normal)
        if desc.surface_type == "Cylinder" and desc.is_concave and desc.radius is not None:
            ax = App.Vector(*desc.axis)
            c = App.Vector(*desc.origin)
            t_vals = [(v.Point - c).dot(ax) for v in face.Vertexes]
            depth = (max(t_vals) - min(t_vals)) if len(t_vals) >= 2 else 0.0
            if desc.is_full_cylinder:
                h_res = core.audit_hole_dfm(fname, 2.0 * desc.radius, depth, max_ld_warn=max_hole_ld)
                holes.append(h_res)
                for fl in h_res["flags"]:
                    all_flags.append(f"{fname} (Hole): {fl}")
            else:
                c_res = core.audit_pocket_corner_dfm(fname, desc.radius, depth, max_flute_ld=max_flute_ld)
                corners.append(c_res)
                for fl in c_res["flags"]:
                    all_flags.append(f"{fname} (Corner): {fl}")
        # Measure wall thickness on planar faces
        if desc.surface_type == "Plane":
            t_mm = _inward_wall_thickness(shape, face, out_n, diag)
            if math.isfinite(t_mm):
                wall_samples.append((fname, t_mm))

    wt = core.audit_wall_thickness_dfm(wall_samples, min_wall_mm=min_wall_mm)
    for tf in wt["thin_faces"]:
        all_flags.append(f"{tf['face']} (Thin Wall): {tf['thickness_mm']:.3f} mm < {min_wall_mm:g} mm minimum")

    # Count sharp concave (internal) 90-degree planar edges
    sharp_internal = 0
    edge_map: dict[tuple, list] = {}
    for face, desc in zip(shape.Faces, descs):
        if desc.surface_type != "Plane":
            continue
        for e in face.Edges:
            if e.Length < 1e-4 or e.Curve.__class__.__name__ != "Line":
                continue
            mid = e.CenterOfMass
            k = (round(mid.x, 3), round(mid.y, 3), round(mid.z, 3), round(e.Length, 3))
            edge_map.setdefault(k, []).append((face, desc))
    for _k, pair in edge_map.items():
        if len(pair) == 2:
            (f1, d1), (f2, d2) = pair
            n1 = App.Vector(*d1.normal)
            n2 = App.Vector(*d2.normal)
            # Concave edge: vector from f1 centroid to f2 centroid has positive dot with n1
            v12 = f2.CenterOfMass - f1.CenterOfMass
            if abs(n1.dot(n2)) < 0.25 and v12.dot(n1) > 1e-3:
                sharp_internal += 1
    if sharp_internal > 0:
        all_flags.append(f"{sharp_internal} sharp internal corner edge(s) detected (requires fillet or EDM/broaching)")

    # Face color map: red for thin walls, amber for flagged holes/corners, green otherwise
    thin_set = {tf["face"] for tf in wt["thin_faces"]}
    warn_set = {h["face"] for h in holes if h["flags"]} | {c["face"] for c in corners if c["flags"]}
    colors = []
    for idx in range(1, len(shape.Faces) + 1):
        fn = f"Face{idx}"
        if fn in thin_set:
            colors.append((0.88, 0.18, 0.18))
        elif fn in warn_set:
            colors.append((0.92, 0.68, 0.18))
        else:
            colors.append((0.22, 0.72, 0.44))

    return {
        "buy_to_fly": btf,
        "holes": holes,
        "corners": corners,
        "wall_thickness": wt,
        "sharp_internal_edges": sharp_internal,
        "all_flags": all_flags,
        "colors": colors,
    }


class DFMCheckDialog(QtWidgets.QDialog):
    def __init__(self, target_obj, parent=None):
        super().__init__(parent)
        self.setObjectName("NXDFMCheckDialog")
        self.setWindowTitle("CNC & Molding DFM + Buy-to-Fly Analyzer")
        self.resize(620, 460)
        self._target = target_obj
        self._last = None

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.sp_wall = QtWidgets.QDoubleSpinBox()
        self.sp_wall.setRange(0.1, 50.0)
        self.sp_wall.setValue(1.0)
        self.sp_wall.setSuffix(" mm")
        form.addRow("Minimum Wall Thickness:", self.sp_wall)
        self.sp_ld = QtWidgets.QDoubleSpinBox()
        self.sp_ld.setRange(1.0, 20.0)
        self.sp_ld.setValue(5.0)
        form.addRow("Max Hole L/D (Warning):", self.sp_ld)
        lay.addLayout(form)

        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output, 1)

        row = QtWidgets.QHBoxLayout()
        btn_run = QtWidgets.QPushButton("Analyze & Shade Faces")
        btn_run.clicked.connect(self._run)
        row.addWidget(btn_run)
        btn_res = QtWidgets.QPushButton("Restore Colors")
        btn_res.clicked.connect(lambda: saui.restore_face_colors(self._target))
        row.addWidget(btn_res)
        btn_copy = QtWidgets.QPushButton("Copy Markdown")
        btn_copy.clicked.connect(self._copy)
        row.addWidget(btn_copy)
        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        row.addWidget(btn_close)
        lay.addLayout(row)
        self._run()

    def _run(self):
        try:
            res = analyze_shape_dfm(self._target.Shape, min_wall_mm=self.sp_wall.value(), max_hole_ld=self.sp_ld.value())
            res["target"] = self._target.Label
            self._last = res
            saui.apply_face_colors(self._target, res["colors"])
            self.output.setPlainText(core.format_dfm_markdown(res))
        except Exception as exc:
            self.output.setPlainText(f"DFM analysis error: {exc}")

    def _copy(self):
        if self._last:
            QtWidgets.QApplication.clipboard().setText(core.format_dfm_markdown(self._last))


class DFMCheckCommand:
    def GetResources(self):
        return {
            "MenuText": "CNC / Molding DFM Check",
            "ToolTip": "Audit Buy-to-Fly stock ratio, thin walls, deep hole L/D, ISO drill sizes, pocket corner reach, and sharp internal corners",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        doc = App.ActiveDocument
        target = next((o for o in Gui.Selection.getSelection() if getattr(o, "Shape", None) and o.Shape.Solids), None)
        if target is None:
            target = next((o for o in reversed(doc.Objects) if getattr(o, "Shape", None) and o.Shape.Solids), None)
        if target is None:
            Gui.getMainWindow().statusBar().showMessage("DFM Check: select a solid body first", 4000)
            return None
        dlg = DFMCheckDialog(target, parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


COMMANDS = {
    "NXStyle_DFMCheck": DFMCheckCommand(),
}
