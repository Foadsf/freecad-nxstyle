# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Derived 3D Curves from Bodies: Isoparametric U/V, Multi-Plane Section, and Project Curve."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import derived_curves_core as core
from .qt import QtWidgets


def build_isoparametric_curves(face, direction: str = "U", count: int = 5):
    """Extract ``count`` trimmed U- or V-isoparametric 3D curves lying on ``face``."""
    import Part

    if direction not in ("U", "V"):
        raise ValueError("direction must be 'U' or 'V'")
    u0, u1, v0, v1 = face.ParameterRange
    edges = []
    if direction == "U":
        for u in core.uniform_iso_parameters(u0, u1, count):
            curve = face.Surface.uIso(u)
            e = curve.toShape(v0, v1)
            edges.append(e)
    else:
        for v in core.uniform_iso_parameters(v0, v1, count):
            curve = face.Surface.vIso(v)
            e = curve.toShape(u0, u1)
            edges.append(e)
    comp = Part.makeCompound(edges)
    if comp.isNull() or not comp.Edges:
        raise ValueError("Isoparametric extraction produced no edges")
    return comp


def build_parallel_section_curves(shape, normal: tuple[float, float, float] = (0.0, 0.0, 1.0), count: int = 5):
    """Slice ``shape`` with ``count`` parallel planes along ``normal`` returning a compound of section wires."""
    import Part
    from . import geomcheck

    nx, ny, nz = core.normalize_direction(normal)
    nvec = App.Vector(nx, ny, nz)
    bb = geomcheck.exact_box(shape)
    corners = [
        App.Vector(x, y, z)
        for x in (bb.XMin, bb.XMax) for y in (bb.YMin, bb.YMax) for z in (bb.ZMin, bb.ZMax)
    ]
    projs = [c.dot(nvec) for c in corners]
    heights = core.parallel_section_heights(min(projs), max(projs), count)
    wires = shape.slices(nvec, heights)
    if not wires:
        raise ValueError("Section planes produced no intersection curves")
    return Part.makeCompound(wires)


def build_projected_curves(target_face, curve_shape, direction: tuple[float, float, float] | None = None):
    """Project ``curve_shape`` onto planar or curved ``target_face`` along ``direction`` (or face normal)."""
    if direction is None:
        u0, u1, v0, v1 = target_face.ParameterRange
        n = target_face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
        n.normalize()
        dvec = n
    else:
        dvec = App.Vector(*core.normalize_direction(direction))
    proj = target_face.makeParallelProjection(curve_shape, dvec)
    if proj.isNull() or not proj.Edges:
        # Try opposite direction
        proj = target_face.makeParallelProjection(curve_shape, dvec * -1.0)
    if proj.isNull() or not proj.Edges:
        raise ValueError("Curve projection did not intersect target face")
    return proj


class ParametricDerivedCurvesProxy:
    """Live parametric Derived 3D Curves feature (Isoparametric / Section / Project)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Mode" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "Mode", "DerivedCurves", "iso_u | iso_v | section | project")
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "DerivedCurves", "Target solid or surface")
        if "FaceName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "FaceName", "DerivedCurves", "Target face name (iso / project)")
        if "CurveSource" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "CurveSource", "DerivedCurves", "Source curve object (project mode)")
        if "Count" not in obj.PropertiesList:
            obj.addProperty("App::PropertyInteger", "Count", "DerivedCurves", "Number of iso/section curves")
        if "Direction" not in obj.PropertiesList:
            obj.addProperty("App::PropertyVector", "Direction", "DerivedCurves", "Section normal or projection direction")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or getattr(obj.Base, "Shape", None) is None or obj.Base.Shape.isNull():
            return
        mode = obj.Mode
        if mode in ("iso_u", "iso_v"):
            face = obj.Base.Shape.getElement(obj.FaceName)
            obj.Shape = build_isoparametric_curves(face, "U" if mode == "iso_u" else "V", int(obj.Count))
        elif mode == "section":
            dv = obj.Direction
            nt = (float(dv.x), float(dv.y), float(dv.z)) if dv.Length > 1e-9 else (0.0, 0.0, 1.0)
            obj.Shape = build_parallel_section_curves(obj.Base.Shape, nt, int(obj.Count))
        elif mode == "project" and obj.CurveSource is not None:
            face = obj.Base.Shape.getElement(obj.FaceName)
            dv = obj.Direction
            dt = (float(dv.x), float(dv.y), float(dv.z)) if dv.Length > 1e-9 else None
            obj.Shape = build_projected_curves(face, obj.CurveSource.Shape, direction=dt)


def create_parametric_derived_curves(
    doc,
    mode: str,
    base_obj,
    face_name: str = "",
    curve_source=None,
    count: int = 5,
    direction: tuple[float, float, float] = (0.0, 0.0, 1.0),
):
    doc.openTransaction(f"Derived Curves ({mode})")
    try:
        obj = doc.addObject("Part::FeaturePython", "DerivedCurves")
        ParametricDerivedCurvesProxy(obj)
        obj.Label = f"Derived Curves ({mode})"
        obj.Mode = mode
        obj.Base = base_obj
        obj.FaceName = str(face_name or "")
        if curve_source is not None:
            obj.CurveSource = curve_source
        obj.Count = int(count)
        obj.Direction = App.Vector(*direction)
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Edges:
            raise ValueError(f"Derived Curves ({mode}) produced no curves")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class DerivedCurvesDialog(QtWidgets.QDialog):
    def __init__(self, doc, base_obj, face_name: str = "", curve_obj=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXDerivedCurvesDialog")
        self.setWindowTitle("Derived 3D Curves (Isoparametric / Section / Project)")
        self.resize(440, 240)
        self._doc = doc
        self._base = base_obj
        self._face = face_name
        self._curve = curve_obj

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.mode = QtWidgets.QComboBox()
        self.mode.addItem("Multi-Plane Parallel Section Curves", "section")
        self.mode.addItem("Isoparametric U Curves (on Face)", "iso_u")
        self.mode.addItem("Isoparametric V Curves (on Face)", "iso_v")
        self.mode.addItem("Project Curve onto Face", "project")
        if face_name and curve_obj is not None:
            self.mode.setCurrentIndex(3)
        elif face_name:
            self.mode.setCurrentIndex(1)
        form.addRow("Curve Type:", self.mode)

        self.count = QtWidgets.QSpinBox()
        self.count.setRange(1, 100)
        self.count.setValue(5)
        form.addRow("Number of Curves / Planes:", self.count)

        self.dir_cb = QtWidgets.QComboBox()
        self.dir_cb.addItem("+Z (0, 0, 1)", (0.0, 0.0, 1.0))
        self.dir_cb.addItem("+X (1, 0, 0)", (1.0, 0.0, 0.0))
        self.dir_cb.addItem("+Y (0, 1, 0)", (0.0, 1.0, 0.0))
        form.addRow("Section / Projection Axis:", self.dir_cb)
        lay.addLayout(form)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        btns.accepted.connect(self._apply)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _apply(self):
        try:
            create_parametric_derived_curves(
                self._doc, self.mode.currentData(), self._base,
                face_name=self._face, curve_source=self._curve,
                count=self.count.value(), direction=self.dir_cb.currentData(),
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Derived 3D Curves", str(exc))
            return
        self.accept()


class DerivedCurvesCommand:
    def GetResources(self):
        return {
            "MenuText": "Derived 3D Curves (Iso / Section / Project)",
            "ToolTip": "Extract associative Isoparametric U/V curves, multi-plane Section curves, or directional Projected curves from bodies and faces",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        sel = Gui.Selection.getSelectionEx()
        if not sel:
            Gui.getMainWindow().statusBar().showMessage(
                "Derived 3D Curves: select a solid body or face (plus optional curve for projection)", 4000
            )
            return None
        base_obj = sel[0].Object
        face_name = next((s for s in (sel[0].SubElementNames or []) if s.startswith("Face")), "")
        curve_obj = sel[1].Object if len(sel) >= 2 else None
        dlg = DerivedCurvesDialog(App.ActiveDocument, base_obj, face_name=face_name, curve_obj=curve_obj, parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


COMMANDS = {
    "NXStyle_DerivedCurves": DerivedCurvesCommand(),
}
