# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Principal Inertia Tensor, FEA Element Advisor & DFA Poka-Yoke Symmetry Auditor (OCCT + Qt)."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import geomcheck
from . import inertia_dfa_core as core
from .qt import QtWidgets


def _unit_inertia_tensor(shape, cog) -> list[list[float]]:
    """Return unit-density 3x3 inertia tensor (mm^5) about ``cog``, handling both Solid and Compound."""
    if hasattr(shape, "MatrixOfInertia"):
        m = shape.MatrixOfInertia
        return [
            [float(m.A11), float(m.A12), float(m.A13)],
            [float(m.A21), float(m.A22), float(m.A23)],
            [float(m.A31), float(m.A32), float(m.A33)],
        ]
    # FreeCAD 1.1.4 Part.Compound has no MatrixOfInertia: compose via parallel-axis theorem
    solids = list(shape.Solids)
    if len(solids) == 1 and hasattr(solids[0], "MatrixOfInertia"):
        m = solids[0].MatrixOfInertia
        return [
            [float(m.A11), float(m.A12), float(m.A13)],
            [float(m.A21), float(m.A22), float(m.A23)],
            [float(m.A31), float(m.A32), float(m.A33)],
        ]
    tot = [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]]
    for s in solids:
        sv = float(s.Volume)
        sm = s.MatrixOfInertia
        smat = [
            [float(sm.A11), float(sm.A12), float(sm.A13)],
            [float(sm.A21), float(sm.A22), float(sm.A23)],
            [float(sm.A31), float(sm.A32), float(sm.A33)],
        ]
        sc = s.CenterOfMass
        dx, dy, dz = float(sc.x - cog.x), float(sc.y - cog.y), float(sc.z - cog.z)
        d2 = dx * dx + dy * dy + dz * dz
        dvec = (dx, dy, dz)
        for i in range(3):
            for j in range(3):
                shift = sv * ((d2 if i == j else 0.0) - dvec[i] * dvec[j])
                tot[i][j] += smat[i][j] + shift
    return tot


def analyze_inertia_fea_dfa(shape, density_kg_m3: float = 7850.0, run_dfa_symmetry: bool = True) -> dict:
    """Compute exact OCCT mass/principal inertia, FEA element recommendation, and 3-axis 180-deg DFA symmetry."""
    if shape is None or shape.isNull() or not shape.Solids:
        raise ValueError("Inertia & DFA Analyzer requires a valid solid")

    vol = float(shape.Volume)
    cog = shape.Solids[0].CenterOfMass if len(shape.Solids) == 1 else shape.CenterOfGravity
    mat3 = _unit_inertia_tensor(shape, cog)
    inert = core.inertia_summary(vol, mat3, (float(cog.x), float(cog.y), float(cog.z)), density_kg_m3=density_kg_m3)

    bb = geomcheck.exact_box(shape)
    min_r = None
    for f in shape.Faces:
        if f.Surface.__class__.__name__ == "Cylinder":
            r = float(f.Surface.Radius)
            if r > 1e-4 and (min_r is None or r < min_r):
                min_r = r
    fea = core.recommend_fea_element((bb.XLength, bb.YLength, bb.ZLength), vol, min_feature_mm=min_r)

    asym: dict[str, float] = {}
    if run_dfa_symmetry and vol > 1e-6:
        for idx, ax_tup in enumerate(inert["principal_axes"], start=1):
            rot_shape = shape.copy()
            rot_shape.rotate(cog, App.Vector(*ax_tup), 180.0)
            try:
                diff = shape.cut(rot_shape)
                d_vol = float(diff.Volume) if not diff.isNull() and diff.Solids else 0.0
                asym[f"P{idx}"] = max(0.0, min(1.0, d_vol / vol))
            except Exception:
                asym[f"P{idx}"] = 1.0
    dfa = core.classify_dfa_symmetry(asym)

    return {
        "inertia": inert,
        "fea_advisor": fea,
        "dfa_symmetry": dfa,
    }


class InertiaDFADialog(QtWidgets.QDialog):
    def __init__(self, target_obj, parent=None):
        super().__init__(parent)
        self.setObjectName("NXInertiaDFADialog")
        self.setWindowTitle("Principal Inertia, FEA Element Advisor & DFA Symmetry Audit")
        self.resize(620, 460)
        self._target = target_obj
        self._last = None

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Material Density:"))
        self.cb_mat = QtWidgets.QComboBox()
        for name, rho in core.MATERIAL_DENSITIES_KG_M3.items():
            self.cb_mat.addItem(f"{name} ({rho:g} kg/m^3)", rho)
        top.addWidget(self.cb_mat, 1)
        btn_run = QtWidgets.QPushButton("Analyze")
        btn_run.clicked.connect(self._run)
        top.addWidget(btn_run)
        lay.addLayout(top)

        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output, 1)

        btns = QtWidgets.QHBoxLayout()
        btn_copy = QtWidgets.QPushButton("Copy Markdown")
        btn_copy.clicked.connect(self._copy)
        btns.addWidget(btn_copy)
        btns.addStretch()
        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        self._run()

    def _run(self):
        try:
            res = analyze_inertia_fea_dfa(self._target.Shape, density_kg_m3=float(self.cb_mat.currentData()))
            res["target"] = self._target.Label
            self._last = res
            self.output.setPlainText(core.format_inertia_dfa_markdown(res))
        except Exception as exc:
            self.output.setPlainText(f"Inertia/DFA analysis error: {exc}")

    def _copy(self):
        if self._last:
            QtWidgets.QApplication.clipboard().setText(core.format_inertia_dfa_markdown(self._last))


class InertiaDFACommand:
    def GetResources(self):
        return {
            "MenuText": "Principal Inertia, FEA & DFA",
            "ToolTip": "Compute exact 3x3 principal inertia tensor, FEA element dimensionality recommendation (1D/2D/3D), and Boothroyd-Dewhurst DFA Poka-Yoke symmetry audit",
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
            Gui.getMainWindow().statusBar().showMessage("Principal Inertia & DFA: select a solid body first", 4000)
            return None
        dlg = InertiaDFADialog(target, parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


COMMANDS = {
    "NXStyle_InertiaDFA": InertiaDFACommand(),
}
