# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Minimum-Cost Tolerance Allocation interactive dialog (Lagrange multiplier CATS optimizer)."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import tol_alloc_core as core
from .qt import QtWidgets


class ToleranceAllocationDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXToleranceAllocationDialog")
        self.setWindowTitle("Minimum-Cost Tolerance Allocation (Lagrange Multiplier Optimizer)")
        self.resize(680, 480)
        self._last = None

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Assembly Tol Budget (mm):"))
        self.sp_target = QtWidgets.QDoubleSpinBox()
        self.sp_target.setRange(0.001, 100.0)
        self.sp_target.setDecimals(4)
        self.sp_target.setValue(0.150)
        top.addWidget(self.sp_target)
        top.addWidget(QtWidgets.QLabel("Stackup Mode:"))
        self.cb_mode = QtWidgets.QComboBox()
        self.cb_mode.addItem("Statistical RSS", "rss")
        self.cb_mode.addItem("Worst-Case (WC)", "wc")
        top.addWidget(self.cb_mode)
        btn_solve = QtWidgets.QPushButton("Optimize Cost")
        btn_solve.clicked.connect(self._solve)
        top.addWidget(btn_solve)
        lay.addLayout(top)

        self.table = QtWidgets.QTableWidget(3, 6)
        self.table.setHorizontalHeaderLabels(["Component", "Sens |a|", "Model", "Cost Scale B", "Exponent k", "Min/Max Tol"])
        defaults = [
            ("Shaft_OD", "1.0", "reciprocal_power", "2.0", "1.2", "0.01,0.5"),
            ("Housing_Bore", "1.0", "reciprocal_power", "5.0", "1.5", "0.015,0.5"),
            ("Spacer_Len", "1.0", "reciprocal_power", "1.0", "1.0", "0.02,0.5"),
        ]
        for r, row in enumerate(defaults):
            for c, val in enumerate(row):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(val))
        lay.addWidget(self.table, 1)

        self.output = QtWidgets.QPlainTextEdit()
        self.output.setReadOnly(True)
        lay.addWidget(self.output, 1)

        btns = QtWidgets.QHBoxLayout()
        btn_add = QtWidgets.QPushButton("+ Row")
        btn_add.clicked.connect(self._add_row)
        btns.addWidget(btn_add)
        btn_copy = QtWidgets.QPushButton("Copy Markdown")
        btn_copy.clicked.connect(self._copy)
        btns.addWidget(btn_copy)
        btns.addStretch()
        btn_close = QtWidgets.QPushButton("Close")
        btn_close.clicked.connect(self.accept)
        btns.addWidget(btn_close)
        lay.addLayout(btns)
        self._solve()

    def _add_row(self):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, val in enumerate((f"Dim_{r + 1}", "1.0", "reciprocal_power", "2.0", "1.0", "0.01,0.5")):
            self.table.setItem(r, c, QtWidgets.QTableWidgetItem(val))

    def _solve(self):
        try:
            comps = []
            for r in range(self.table.rowCount()):
                name = (self.table.item(r, 0).text() if self.table.item(r, 0) else f"C{r + 1}").strip()
                sens = float(self.table.item(r, 1).text())
                model = self.table.item(r, 2).text().strip()
                b = float(self.table.item(r, 3).text())
                k = float(self.table.item(r, 4).text())
                bnds = [float(x) for x in self.table.item(r, 5).text().split(",")]
                comps.append(core.CostComponent(name, sens, model, 0.0, b, k, bnds[0], bnds[1]))
            res = core.allocate_minimum_cost(comps, self.sp_target.value(), mode=self.cb_mode.currentData())
            self._last = res
            self.output.setPlainText(core.format_allocation_markdown(res))
        except Exception as exc:
            self.output.setPlainText(f"Allocation error: {exc}")

    def _copy(self):
        if self._last:
            QtWidgets.QApplication.clipboard().setText(core.format_allocation_markdown(self._last))


class ToleranceAllocationCommand:
    def GetResources(self):
        return {
            "MenuText": "Cost-Optimal Tolerance Allocation",
            "ToolTip": "Allocate minimum-cost component tolerances via Lagrange multipliers subject to WC/RSS budget and process bounds",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None

    def Activated(self):
        dlg = ToleranceAllocationDialog(parent=Gui.getMainWindow())
        dlg.exec()
        return dlg


COMMANDS = {
    "NXStyle_ToleranceAllocation": ToleranceAllocationCommand(),
}
