# SPDX-License-Identifier: LGPL-2.1-or-later
"""The cheapest tolerances that still meet an assembly's: a table of dimensions with what tightening each one costs."""

from __future__ import annotations

from . import modeless
from . import tol_alloc_core as core
from .calc_table import Calculator, ValueTable
from .qt import QtWidgets

MODELS = (("reciprocal_power", "A + B / t^k"), ("exponential", "A + B e^(-k t)"), ("fixed", "given"))


class ToleranceAllocationDialog(Calculator):
    NAME, TITLE = "NXToleranceAllocationDialog", "Cost-Optimal Tolerance Allocation"
    EXAMPLE = {"target": 0.15, "mode": "rss", "rows": [
        {"name": "Shaft", "sens": 1.0, "model": "reciprocal_power", "a": 1.0, "b": 0.16, "k": 0.44, "low": 0.01, "high": 0.5},
        {"name": "Housing bore", "sens": 1.0, "model": "reciprocal_power", "a": 1.0, "b": 0.126, "k": 0.465, "low": 0.015, "high": 0.5},
        {"name": "Bearing (bought)", "sens": 1.0, "model": "fixed", "a": 0.0, "b": "", "k": "", "low": 0.025, "high": ""}]}

    def form(self, lay):
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Assembly tolerance \u00b1"))
        self.target = QtWidgets.QDoubleSpinBox(self)
        self.target.setRange(0.00001, 1000.0)
        self.target.setDecimals(5)
        self.target.valueChanged.connect(self.later)
        top.addWidget(self.target)
        top.addWidget(QtWidgets.QLabel("Stack-up"))
        self.mode = QtWidgets.QComboBox(self)
        self.mode.addItem("Statistical (RSS)", "rss")
        self.mode.addItem("Worst case", "wc")
        self.mode.currentIndexChanged.connect(self.later)
        top.addWidget(self.mode)
        top.addStretch(1)
        lay.addLayout(top)
        self.table = ValueTable((
            ("name", "Dimension", "text", ""), ("sens", "Sensitivity", "number", 1.0), ("model", "Cost for tolerance t", MODELS, "reciprocal_power"),
            ("a", "A", "number", 0.0), ("b", "B", "number", ""), ("k", "k", "number", ""), ("low", "Least t", "number", 0.01),
            ("high", "Most t", "number", ""), ("t", "Best \u00b1", "result", ""), ("cost", "Costs", "result", "")), self)
        self.table.setObjectName("nxToleranceAllocationTable")
        self.table.setColumnWidth(2, 150)
        for c in (1, 3, 4, 5, 6, 7, 8, 9):
            self.table.setColumnWidth(c, 74)
        lay.addWidget(self.table, 2)

    def values(self):
        return {"target": self.target.value(), "mode": self.mode.currentData(), "rows": self.table.raw()}

    def use(self, v):
        self.target.setValue(v["target"])
        self.mode.setCurrentIndex(self.mode.findData(v["mode"]))
        self.table.load(v["rows"])

    def components(self):
        out = []
        for i, r in enumerate(self.table.rows(), 1):
            name = r["name"] or f"Row {i}"
            if r["model"] == "fixed":
                out.append(core.fixed(name, r["low"], r["sens"], r["a"]))
                continue
            for key, title in (("b", "B"), ("k", "k")):
                if r[key] is None:
                    raise ValueError(f"Row {i}, {title}: a number is missing")
            out.append(core.CostComponent(name, r["sens"], r["model"], r["a"], r["b"], r["k"], r["low"],
                                          r["high"] if r["high"] is not None else max(self.target.value() * 10, r["low"])))
        return out

    def solve(self):
        for key in ("t", "cost"):
            self.table.show_results(key, [])
        r = core.allocate_minimum_cost(self.components(), self.target.value(), mode=self.mode.currentData())
        self.table.show_results("t", [f"{c['allocated_tol_mm']:.5f}" for c in r["components"]])
        self.table.show_results("cost", [f"{c['cost']:.3f}" for c in r["components"]])
        return r, core.format_allocation_markdown(r)


class ToleranceAllocationCommand:
    def GetResources(self):
        return {
            "MenuText": "Cost-Optimal Tolerance Allocation",
            "ToolTip": "Find the cheapest tolerance for every dimension that still meets the assembly tolerance, from what tightening each one costs",
            "Pixmap": "",
        }

    def IsActive(self):
        return True

    def Activated(self):
        return modeless.show(ToleranceAllocationDialog.NAME, ToleranceAllocationDialog)


COMMANDS = {
    "NXStyle_ToleranceAllocation": ToleranceAllocationCommand(),
}
