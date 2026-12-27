# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Face Analysis: real OCCT Draft Angle & Principal Curvature shading + report."""

from __future__ import annotations

import math

import FreeCAD as App

from . import surface_analysis_core as core
from .qt import QtWidgets

_SAVED_COLORS: dict[str, list] = {}


def _outward_normal(shape, face, u: float, v: float):
    n = face.normalAt(u, v)
    if n.Length < 1e-12:
        return None
    n.normalize()
    pt = face.valueAt(u, v)
    diag = max(shape.BoundBox.DiagonalLength, 1.0)
    eps = max(min(diag * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(pt + n * eps, 1e-6, False):
            n = n * -1.0
    except Exception:
        pass
    return n


def analyze_draft(shape, pull_dir: tuple[float, float, float] = (0.0, 0.0, 1.0), min_draft_deg: float = 2.0) -> dict:
    """Compute per-face draft angles and status colors on ``shape``."""
    p = core.normalize(pull_dir)
    rows = []
    colors = []
    counts = {"ok": 0, "insufficient": 0, "undercut": 0}
    for idx, face in enumerate(shape.Faces, start=1):
        u0, u1, v0, v1 = face.ParameterRange
        n = _outward_normal(shape, face, 0.5 * (u0 + u1), 0.5 * (v0 + v1))
        ang = core.draft_angle_deg((n.x, n.y, n.z), p) if n is not None else 0.0
        status, rgb = core.classify_draft(ang, min_draft_deg)
        counts[status] += 1
        rows.append({"face": f"Face{idx}", "angle_deg": ang, "status": status, "area_mm2": float(face.Area)})
        colors.append(rgb)
    min_ang = min((r["angle_deg"] for r in rows), default=0.0)
    max_ang = max((r["angle_deg"] for r in rows), default=0.0)
    return {
        "mode": "draft",
        "pull_dir": p,
        "min_draft_deg": float(min_draft_deg),
        "min_angle_deg": min_ang,
        "max_angle_deg": max_ang,
        "counts": counts,
        "rows": rows,
        "colors": colors,
    }


def analyze_curvature(shape, min_radius_mm: float = 1.0, samples: int = 3) -> dict:
    """Compute per-face principal curvatures, Gaussian/Mean curvature, and minimum radius via OCCT."""
    rows = []
    colors = []
    counts = {"planar": 0, "smooth": 0, "moderate": 0, "tight": 0}
    for idx, face in enumerate(shape.Faces, start=1):
        u0, u1, v0, v1 = face.ParameterRange
        max_k = 0.0
        gauss_max = 0.0
        mean_max = 0.0
        stype = face.Surface.__class__.__name__
        if stype == "Plane":
            max_k = 0.0
        elif stype == "Cylinder":
            r = max(float(face.Surface.Radius), 1e-12)
            max_k = 1.0 / r
            mean_max = 0.5 / r
        else:
            for iu in range(samples):
                u = u0 + (u1 - u0) * (iu + 0.5) / samples
                for iv in range(samples):
                    v = v0 + (v1 - v0) * (iv + 0.5) / samples
                    try:
                        k1, k2 = face.curvatureAt(u, v)
                        if math.isfinite(k1) and math.isfinite(k2):
                            max_k = max(max_k, abs(k1), abs(k2))
                            g, m = core.gaussian_and_mean(k1, k2)
                            gauss_max = max(gauss_max, abs(g))
                            mean_max = max(mean_max, abs(m))
                    except Exception:
                        continue
        status, radius, rgb = core.classify_curvature(max_k, min_radius_mm)
        counts[status] += 1
        rows.append({
            "face": f"Face{idx}",
            "surface": stype,
            "max_curvature": max_k,
            "min_radius_mm": radius,
            "gaussian": gauss_max,
            "mean": mean_max,
            "status": status,
        })
        colors.append(rgb)
    finite_radii = [r["min_radius_mm"] for r in rows if math.isfinite(r["min_radius_mm"])]
    return {
        "mode": "curvature",
        "min_radius_threshold_mm": float(min_radius_mm),
        "global_min_radius_mm": min(finite_radii) if finite_radii else float("inf"),
        "counts": counts,
        "rows": rows,
        "colors": colors,
    }


def apply_face_colors(obj, colors: list[tuple[float, float, float]]) -> bool:
    vo = getattr(obj, "ViewObject", None)
    if vo is None or not hasattr(vo, "DiffuseColor"):
        return False
    key = f"{obj.Document.Name}:{obj.Name}"
    if key not in _SAVED_COLORS:
        _SAVED_COLORS[key] = list(vo.DiffuseColor)
    vo.DiffuseColor = list(colors)
    return True


def restore_face_colors(obj) -> bool:
    vo = getattr(obj, "ViewObject", None)
    if vo is None or not hasattr(vo, "DiffuseColor"):
        return False
    key = f"{obj.Document.Name}:{obj.Name}"
    saved = _SAVED_COLORS.pop(key, None)
    if saved is not None:
        vo.DiffuseColor = saved
        return True
    return False


def format_report(result: dict, label: str = "") -> str:
    if result["mode"] == "draft":
        c = result["counts"]
        lines = [
            f"Draft Angle Analysis: {label}",
            f"Pull direction: ({result['pull_dir'][0]:.2f}, {result['pull_dir'][1]:.2f}, {result['pull_dir'][2]:.2f})  "
            f"Min draft: {result['min_draft_deg']:.2f} deg",
            f"Summary: {c['ok']} OK, {c['insufficient']} insufficient/vertical, {c['undercut']} undercut "
            f"(range {result['min_angle_deg']:.2f} to {result['max_angle_deg']:.2f} deg)",
            "",
        ]
        for r in result["rows"][:40]:
            lines.append(f"  {r['face']:<8} {r['angle_deg']:+7.2f} deg  [{r['status']:<12}]  area={r['area_mm2']:.2f} mm^2")
        return "\n".join(lines)
    c = result["counts"]
    gmin = result["global_min_radius_mm"]
    gmin_s = "planar (inf)" if not math.isfinite(gmin) else f"{gmin:.4f} mm"
    lines = [
        f"Curvature & Minimum Radius Analysis: {label}",
        f"Threshold min radius: {result['min_radius_threshold_mm']:.3f} mm  |  Global min radius: {gmin_s}",
        f"Summary: {c['planar']} planar, {c['smooth']} smooth, {c['moderate']} moderate, {c['tight']} tight",
        "",
    ]
    for r in result["rows"][:40]:
        rs = "inf" if not math.isfinite(r["min_radius_mm"]) else f"{r['min_radius_mm']:.3f} mm"
        lines.append(f"  {r['face']:<8} {r['surface']:<14} R_min={rs:<10} [{r['status']}]")
    return "\n".join(lines)


class FaceAnalysisDialog(QtWidgets.QDialog):
    def __init__(self, target_obj=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXFaceAnalysisDialog")
        self.setWindowTitle("Face Analysis (Draft & Curvature)")
        self.resize(560, 420)
        self.target_obj = target_obj

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()

        self.mode = QtWidgets.QComboBox()
        for key, label in core.MODES:
            self.mode.addItem(label, key)
        form.addRow("Analysis Mode:", self.mode)

        self.pull = QtWidgets.QComboBox()
        self.pull.addItem("+Z (0, 0, 1)", (0.0, 0.0, 1.0))
        self.pull.addItem("+X (1, 0, 0)", (1.0, 0.0, 0.0))
        self.pull.addItem("+Y (0, 1, 0)", (0.0, 1.0, 0.0))
        self.pull.addItem("-Z (0, 0, -1)", (0.0, 0.0, -1.0))
        form.addRow("Pull Direction:", self.pull)

        self.threshold = QtWidgets.QDoubleSpinBox()
        self.threshold.setRange(0.05, 500.0)
        self.threshold.setValue(2.0)
        form.addRow("Min Draft (deg) / Min Radius (mm):", self.threshold)
        lay.addLayout(form)

        bar = QtWidgets.QHBoxLayout()
        run_btn = QtWidgets.QPushButton("Analyze & Color Faces")
        run_btn.clicked.connect(self._run)
        bar.addWidget(run_btn)
        rest_btn = QtWidgets.QPushButton("Restore Original Colors")
        rest_btn.clicked.connect(self._restore)
        bar.addWidget(rest_btn)
        bar.addStretch()
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        lay.addLayout(bar)

        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output)

    def _run(self):
        if self.target_obj is None:
            self.output.setPlainText("Select a solid body to analyze.")
            return
        shape = self.target_obj.Shape
        if self.mode.currentData() == "draft":
            res = analyze_draft(shape, self.pull.currentData(), self.threshold.value())
        else:
            res = analyze_curvature(shape, self.threshold.value())
        apply_face_colors(self.target_obj, res["colors"])
        self.output.setPlainText(format_report(res, self.target_obj.Label))

    def _restore(self):
        if self.target_obj is not None:
            restore_face_colors(self.target_obj)
            self.output.appendPlainText("\nRestored original face colors.")


class FaceAnalysisCommand:
    def GetResources(self):
        return {
            "MenuText": "Face Analysis (Draft / Curvature)",
            "ToolTip": "Color-map per-face draft angles (undercut detection) and principal curvatures / minimum radius on any solid or surface",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCADGui as Gui

        doc = App.ActiveDocument
        target = None
        for o in Gui.Selection.getSelection():
            if hasattr(o, "Shape") and not o.Shape.isNull() and o.Shape.Faces:
                target = o
                break
        if target is None:
            for o in reversed(doc.Objects):
                if (
                    hasattr(o, "Shape")
                    and not o.Shape.isNull()
                    and o.Shape.Solids
                    and (getattr(o, "ViewObject", None) is None or o.ViewObject.Visibility)
                ):
                    target = o
                    break
        dlg = FaceAnalysisDialog(target, parent=Gui.getMainWindow())
        if target is not None:
            dlg._run()
        dlg.exec()


COMMANDS = {
    "NXStyle_FaceAnalysis": FaceAnalysisCommand(),
}
