# SPDX-License-Identifier: LGPL-2.1-or-later
"""2D/3D Nonlinear Tolerance Sensitivity & Fastener Joint Calculator UI.

- NXStyle_ToleranceND: 2D/3D nonlinear vector-loop tolerance sensitivity, Ullman
  variance-share ranking, and Monte Carlo (capabilities beyond base NX).
- NXStyle_FastenerJoint: Cogorno floating/fixed fastener joint calculator with
  ISO 273 clearance cross-check, Virtual Condition, and Resultant Condition.
"""

from __future__ import annotations

import ast
import math

from . import hole_core, tolerance_nd
from .qt import QtWidgets

_SAFE_MATH = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "sqrt": math.sqrt,
    "abs": abs,
    "pi": math.pi,
    "radians": math.radians,
    "degrees": math.degrees,
}

_SAFE_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
_SAFE_UNARYOPS = (ast.UAdd, ast.USub)


def safe_eval_formula(expr: str, env: dict[str, float]) -> float:
    """Evaluate a pure mathematical formula over ``env`` without exposing Python builtins."""
    tree = ast.parse(expr, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in env:
                return float(env[node.id])
            if node.id in _SAFE_MATH and isinstance(_SAFE_MATH[node.id], float):
                return _SAFE_MATH[node.id]
            raise ValueError(f"Unknown variable {node.id!r}")
        if isinstance(node, ast.BinOp) and isinstance(node.op, _SAFE_BINOPS):
            a, b = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div):
                return a / b
            return a ** b
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, _SAFE_UNARYOPS):
            val = _eval(node.operand)
            return val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _SAFE_MATH.get(node.func.id)
            if callable(fn):
                return float(fn(*(_eval(arg) for arg in node.args)))
            raise ValueError(f"Unsupported function {node.func.id!r}")
        raise ValueError(f"Disallowed expression syntax: {type(node).__name__}")

    return float(_eval(tree))


class ToleranceNDDialog(QtWidgets.QDialog):
    """2D/3D nonlinear vector-loop tolerance & robust-design sensitivity dialog."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXToleranceNDDialog")
        self.setWindowTitle("2D/3D Nonlinear Tolerance & Sensitivity")
        self.resize(680, 480)

        lay = QtWidgets.QVBoxLayout(self)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Response y ="))
        self.formula = QtWidgets.QLineEdit("L1 * cos(radians(theta)) + L2 * sin(radians(theta))")
        self.formula.setObjectName("nxToleranceNDFormula")
        row.addWidget(self.formula)
        lay.addLayout(row)

        self.table = QtWidgets.QTableWidget(3, 4)
        self.table.setObjectName("nxToleranceNDTable")
        self.table.setHorizontalHeaderLabels(["Name", "Nominal", "+/- Tol", "Distribution"])
        defaults = [
            ("L1", "50.0", "0.10", "normal"),
            ("L2", "20.0", "0.08", "normal"),
            ("theta", "30.0", "0.50", "normal"),
        ]
        for r, (nm, nom, tol, dist) in enumerate(defaults):
            for c, txt in enumerate((nm, nom, tol, dist)):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(txt))
        lay.addWidget(self.table)

        ctrl = QtWidgets.QHBoxLayout()
        ctrl.addWidget(QtWidgets.QLabel("Samples:"))
        self.samples = QtWidgets.QSpinBox()
        self.samples.setRange(0, 200000)
        self.samples.setValue(5000)
        ctrl.addWidget(self.samples)
        add_btn = QtWidgets.QPushButton("Add Variable")
        add_btn.clicked.connect(lambda: self.table.insertRow(self.table.rowCount()))
        ctrl.addWidget(add_btn)
        run_btn = QtWidgets.QPushButton("Compute Sensitivity & Monte Carlo")
        run_btn.setObjectName("nxToleranceNDRun")
        run_btn.clicked.connect(self.compute)
        ctrl.addWidget(run_btn)
        lay.addLayout(ctrl)

        self.output = QtWidgets.QPlainTextEdit()
        self.output.setObjectName("nxToleranceNDOutput")
        self.output.setReadOnly(True)
        lay.addWidget(self.output)
        self.compute()

    def compute(self) -> dict | None:
        variables = []
        names = []
        for r in range(self.table.rowCount()):
            nm_item = self.table.item(r, 0)
            if nm_item is None or not nm_item.text().strip():
                continue
            nm = nm_item.text().strip()
            nom = float(self.table.item(r, 1).text())
            tol = float(self.table.item(r, 2).text())
            dist_item = self.table.item(r, 3)
            dist = (dist_item.text().strip() if dist_item else "normal") or "normal"
            variables.append(tolerance_nd.Variable(nm, nom, tol, distribution=dist))
            names.append(nm)
        expr = self.formula.text().strip()
        try:
            res = tolerance_nd.analyse_nonlinear(
                variables,
                lambda xs: safe_eval_formula(expr, dict(zip(names, xs))),
                samples=self.samples.value(),
                seed=1,
            )
        except Exception as exc:
            self.output.setPlainText(f"Error: {exc}")
            return None

        lines = [
            f"Nominal y = {res['nominal']:.6f}   Mean y = {res['mean']:.6f}",
            f"Linearized WC +/- {res['t_wc']:.6f}   RSS +/- {res['t_rss']:.6f}   MRSS +/- {res['t_mrss']:.6f}",
            f"Linearized sigma = {res['stat']['sd']:.6f}",
        ]
        if res["mc"]:
            mc = res["mc"]
            lines.append(
                f"Monte Carlo ({mc['samples']} runs): mean = {mc['mean']:.6f}, sigma = {mc['sd']:.6f}, "
                f"range [{mc['min']:.6f}, {mc['max']:.6f}]"
            )
        lines.append("\nRobust-Design Variance Ranking (Ullman):")
        for item in res["ranked_contributors"]:
            lines.append(
                f"  {item['name']:<12} df/dx = {item['sensitivity']:+10.5f}   "
                f"tol = {item['tolerance']:.4f}   variance share = {item['variance_pct']:5.1f}%"
            )
        self.output.setPlainText("\n".join(lines))
        return res


class FastenerJointDialog(QtWidgets.QDialog):
    """Cogorno floating & fixed fastener joint calculator with ISO 273 cross-check."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXFastenerJointDialog")
        self.setWindowTitle("Fastener Joint GD&T Calculator (Cogorno / ISO 273)")
        self.resize(480, 360)

        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()

        self.joint_type = QtWidgets.QComboBox()
        self.joint_type.addItem("Floating Fastener (H = F + T)", "floating")
        self.joint_type.addItem("Fixed Fastener (H = F + t1 + t2)", "fixed")
        form.addRow("Joint Type:", self.joint_type)

        self.iso_size = QtWidgets.QComboBox()
        for sz in hole_core.CLEARANCE_TABLES["ISO 273 Medium"]:
            self.iso_size.addItem(sz, sz)
        self.iso_size.setCurrentText("M6")
        form.addRow("ISO Metric Size:", self.iso_size)

        self.f_mmc = QtWidgets.QDoubleSpinBox()
        self.f_mmc.setRange(0.5, 200.0)
        self.f_mmc.setDecimals(3)
        self.f_mmc.setValue(6.0)
        form.addRow("Fastener MMC (F):", self.f_mmc)

        self.h_mmc = QtWidgets.QDoubleSpinBox()
        self.h_mmc.setRange(0.5, 200.0)
        self.h_mmc.setDecimals(3)
        self.h_mmc.setValue(6.6)
        form.addRow("Clearance Hole MMC (H):", self.h_mmc)

        self.h_lmc = QtWidgets.QDoubleSpinBox()
        self.h_lmc.setRange(0.5, 200.0)
        self.h_lmc.setDecimals(3)
        self.h_lmc.setValue(6.8)
        form.addRow("Clearance Hole LMC:", self.h_lmc)

        lay.addLayout(form)
        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output)

        for w in (self.joint_type, self.iso_size):
            w.currentIndexChanged.connect(self._recalc)
        for w in (self.f_mmc, self.h_mmc, self.h_lmc):
            w.valueChanged.connect(self._recalc)
        self.iso_size.currentIndexChanged.connect(self._load_iso_preset)
        self._recalc()

    def _load_iso_preset(self):
        sz = self.iso_size.currentData()
        d_med = hole_core.clearance_diameter("ISO 273 Medium", sz)
        try:
            nom = float(sz.lstrip("M"))
        except ValueError:
            return
        self.f_mmc.setValue(nom)
        if d_med is not None:
            self.h_mmc.setValue(d_med)
            self.h_lmc.setValue(d_med + 0.2)

    def _recalc(self):
        try:
            res = tolerance_nd.solve_fastener_joint(
                self.joint_type.currentData(),
                self.f_mmc.value(),
                self.h_mmc.value(),
                self.h_lmc.value(),
                iso_size=self.iso_size.currentData(),
            )
            lines = [
                f"Clearance at MMC: {res['clearance_at_mmc']:.4f} mm",
                f"Allowable clearance-hole position tol (MMC): {res['clearance_hole_position_tol']:.4f} mm",
                f"Allowable fixed/tapped-hole position tol (MMC): {res['fixed_hole_position_tol']:.4f} mm",
                f"Max Bonus Tolerance (LMC - MMC): {res['max_bonus_tolerance']:.4f} mm",
                f"Hole Virtual Condition (VC): {res['hole_virtual_condition']:.4f} mm",
                f"Hole Resultant Condition (RC): {res['hole_resultant_condition']:.4f} mm",
                f"Worst-Case Assembly: {'PASS' if res['assembles_worst_case'] else 'FAIL'}",
            ]
            if res["iso_273_reference"]:
                ref = ", ".join(f"{k}: {v:.2f} mm" for k, v in res["iso_273_reference"].items())
                lines.append(f"ISO 273 Reference ({self.iso_size.currentData()}): {ref}")
            self.output.setPlainText("\n".join(lines))
        except Exception as exc:
            self.output.setPlainText(f"Input error: {exc}")


class ToleranceNDCommand:
    def GetResources(self):
        return {
            "MenuText": "2D/3D Tolerance Sensitivity",
            "ToolTip": "2D/3D nonlinear vector-loop tolerance analysis, Jacobian sensitivity, Ullman variance ranking, and Monte Carlo",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        import FreeCADGui as Gui
        dlg = ToleranceNDDialog(parent=Gui.getMainWindow())
        dlg.exec()


class FastenerJointCommand:
    def GetResources(self):
        return {
            "MenuText": "Fastener Joint GD&T",
            "ToolTip": "Cogorno floating/fixed fastener joint tolerance calculator with ISO 273 clearance, VC, and RC",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        import FreeCADGui as Gui
        dlg = FastenerJointDialog(parent=Gui.getMainWindow())
        dlg.exec()


COMMANDS = {
    "NXStyle_ToleranceND": ToleranceNDCommand(),
    "NXStyle_FastenerJoint": FastenerJointCommand(),
}
