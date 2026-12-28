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
import operator

from . import hole_core, modeless, qt, tolerance_nd
from .calc_table import Calculator, ValueTable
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
_WORK = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow}


_ARRAY_NAMES = {"asin": "arcsin", "acos": "arccos", "atan": "arctan", "atan2": "arctan2"}


def compile_formula(expr: str):
    """A mathematical formula as a function of {name: value}, read once. Only numbers, names, + - * / ^ and the
    functions above are allowed. Values may be numpy arrays: all are worked out together then."""
    tree = ast.parse(expr.replace("^", "**").strip(), mode="eval").body

    def build(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            value = float(node.value)
            return lambda env: value
        if isinstance(node, ast.Name):
            name = node.id

            def read(env):
                if name in env:
                    return env[name]
                if isinstance(_SAFE_MATH.get(name), float):
                    return _SAFE_MATH[name]
                raise ValueError(f"Unknown variable {name!r}")
            return read
        if isinstance(node, ast.BinOp) and isinstance(node.op, _SAFE_BINOPS):
            work, a, b = _WORK[type(node.op)], build(node.left), build(node.right)
            return lambda env: work(a(env), b(env))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, _SAFE_UNARYOPS):
            a = build(node.operand)
            return a if isinstance(node.op, ast.UAdd) else lambda env: -a(env)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name, args = node.func.id, [build(x) for x in node.args]
            if node.keywords or not callable(_SAFE_MATH.get(name)):
                raise ValueError(f"Unsupported function {name!r}")

            def call(env):
                values = [a(env) for a in args]
                if any(hasattr(v, "shape") for v in values):
                    import numpy
                    return getattr(numpy, _ARRAY_NAMES.get(name, name))(*values)
                return _SAFE_MATH[name](*values)
            return call
        raise ValueError(f"Disallowed expression syntax: {type(node).__name__}")
    return build(tree)


def safe_eval_formula(expr: str, env: dict[str, float]) -> float:
    """The value of a formula."""
    return float(compile_formula(expr)(env))

KINDS = (("normal", "normal"), ("uniform", "uniform"), ("triangular", "triangular"), ("skewed", "skewed"))


def loop_equations(text: str) -> list[str]:
    """One equation a line, as "left = right" or as an expression that is zero, turned into expressions that are zero."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        sides = line.split("=")
        if len(sides) > 2:
            raise ValueError(f"More than one = in {line!r}")
        out.append(f"({sides[0]}) - ({sides[1]})" if len(sides) == 2 else line)
    if not out:
        raise ValueError("Write at least one equation")
    return out


def loop_unknowns(text: str) -> tuple[list[str], list[float]]:
    """The unknowns with a first guess: "gap = 2, phi = 0.1"."""
    names, guess = [], []
    for part in text.replace(";", ",").split(","):
        if not part.strip():
            continue
        name, _, value = part.partition("=")
        names.append(name.strip())
        try:
            guess.append(float(value) if value.strip() else 0.0)
        except ValueError:
            raise ValueError(f"The first guess of {name.strip()} is not a number") from None
    if not names:
        raise ValueError("Name the unknowns, each with a first guess: gap = 2, phi = 0.1")
    return names, guess


class ToleranceNDDialog(Calculator):
    """What tolerances do to a size that follows from others by a formula, or that is only fixed by a closed loop of
    dimensions, which is solved for its unknowns."""

    NAME, TITLE = "NXToleranceNDDialog", "2D/3D Tolerance Sensitivity"
    EXAMPLE = {"how": "formula", "formula": "L1 * cos(radians(theta)) + L2 * sin(radians(theta))",
               "equations": "R2 + R1 * cos(phi) = L * cos(psi)\nR1 * sin(phi) + H = L * sin(psi)",
               "unknowns": "phi = 0.5, psi = 0.5",
               "lsl": "", "usl": "", "samples": 20000, "rows": [
                   {"name": "L1", "nominal": 50.0, "plus": 0.10, "minus": "", "kind": "normal"},
                   {"name": "L2", "nominal": 20.0, "plus": 0.08, "minus": "", "kind": "normal"},
                   {"name": "theta", "nominal": 30.0, "plus": 0.50, "minus": "", "kind": "normal"}]}

    def form(self, lay):
        form = QtWidgets.QFormLayout()
        self.how = QtWidgets.QComboBox(self)
        self.how.addItem("A formula", "formula")
        self.how.addItem("A closed loop of equations", "loop")
        self.how.currentIndexChanged.connect(self._shown)
        form.addRow("The result comes from", self.how)
        self.formula = QtWidgets.QLineEdit(self)
        self.formula.setObjectName("nxToleranceNDFormula")
        self.formula.textChanged.connect(self.later)
        self.formula_label = QtWidgets.QLabel("Result =", self)
        form.addRow(self.formula_label, self.formula)
        self.equations = QtWidgets.QPlainTextEdit(self)
        self.equations.setObjectName("nxToleranceNDEquations")
        self.equations.setMaximumHeight(78)
        self.equations.textChanged.connect(self.later)
        self.equations_label = QtWidgets.QLabel("Equations, one a line", self)
        form.addRow(self.equations_label, self.equations)
        self.unknowns = QtWidgets.QLineEdit(self)
        self.unknowns.setObjectName("nxToleranceNDUnknowns")
        self.unknowns.textChanged.connect(self.later)
        self.unknowns_label = QtWidgets.QLabel("Unknowns, with a first guess", self)
        form.addRow(self.unknowns_label, self.unknowns)
        row = QtWidgets.QHBoxLayout()
        self.lsl, self.usl = QtWidgets.QLineEdit(self), QtWidgets.QLineEdit(self)
        self.lsl.setPlaceholderText("least")
        self.usl.setPlaceholderText("most")
        for w in (self.lsl, self.usl):
            w.textChanged.connect(self.later)
            row.addWidget(w)
        self.limits_label = QtWidgets.QLabel("Allowed", self)
        form.addRow(self.limits_label, row)
        self.samples = QtWidgets.QSpinBox(self)
        self.samples.setRange(0, 200000)
        self.samples.setSingleStep(5000)
        self.samples.valueChanged.connect(self.later)
        form.addRow("Simulated parts", self.samples)
        lay.addLayout(form)
        self.table = ValueTable((("name", "Name", "text", ""), ("nominal", "Nominal", "number", 0.0), ("plus", "+", "number", 0.1),
                                 ("minus", "\u2212 (blank: same)", "number", ""), ("kind", "Spread", KINDS, "normal")), self)
        self.table.setObjectName("nxToleranceNDTable")
        lay.addWidget(self.table, 1)

    def _shown(self, *_):
        loop = self.how.currentData() == "loop"
        for w in (self.formula, self.formula_label, self.lsl, self.usl, self.limits_label):
            w.setVisible(not loop)
        for w in (self.equations, self.equations_label, self.unknowns, self.unknowns_label):
            w.setVisible(loop)
        self.later()

    def values(self):
        return {"how": self.how.currentData(), "formula": self.formula.text(), "equations": self.equations.toPlainText(),
                "unknowns": self.unknowns.text(), "lsl": self.lsl.text(), "usl": self.usl.text(),
                "samples": self.samples.value(), "rows": self.table.raw()}

    def use(self, v):
        self.how.setCurrentIndex(self.how.findData(v["how"]))
        self.formula.setText(v["formula"])
        self.equations.setPlainText(v["equations"])
        self.unknowns.setText(v["unknowns"])
        self.lsl.setText(v["lsl"])
        self.usl.setText(v["usl"])
        self.samples.setValue(v["samples"])
        self.table.load(v["rows"])
        self._shown()

    def _limit(self, box, name):
        text = box.text().strip().replace(",", ".")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            raise ValueError(f"Allowed, {name}: {box.text()!r} is not a number") from None

    def solve(self):
        variables = [tolerance_nd.Variable(r["name"], r["nominal"], r["plus"], r["minus"], distribution=r["kind"])
                     for r in self.table.rows() if r["name"]]
        if not variables:
            raise ValueError("Add the dimensions the result depends on")
        names = [v.name for v in variables]
        if self.how.currentData() == "loop":
            return self._loop(variables, names)
        expr = self.formula.text().strip()
        if not expr:
            raise ValueError("Write the formula of the result")
        lsl, usl = self._limit(self.lsl, "least"), self._limit(self.usl, "most")
        f = compile_formula(expr)

        def many(columns):
            import numpy
            return numpy.broadcast_to(f(dict(zip(names, columns))), columns[0].shape)
        res = tolerance_nd.analyse_nonlinear(
            variables, lambda xs: float(f(dict(zip(names, xs)))), response_vec=many,
            lsl=lsl, usl=usl, samples=self.samples.value(), seed=1)
        lines = [f"Nominal {res['nominal']:.6f}   Mean {res['mean']:.6f}",
                 f"Worst case \u00b1{res['t_wc']:.6f}   RSS \u00b1{res['t_rss']:.6f}   Modified RSS \u00b1{res['t_mrss']:.6f}"]
        stat, mc = res["stat"], res["mc"]
        if "ppm" in stat:
            lines.append(f"Outside the limits: {stat['ppm']:.1f} per million"
                         + (f", Cp {stat['cp']:.2f}" if "cp" in stat else "") + (f", Cpk {stat['cpk']:.2f}" if "cpk" in stat else ""))
        if mc:
            lines.append(f"Simulated ({mc['samples']} parts): mean {mc['mean']:.6f}, sigma {mc['sd']:.6f}, "
                         f"from {mc['min']:.6f} to {mc['max']:.6f}"
                         + (f", {mc['ppm']:.0f} per million outside" if "ppm" in stat else ""))
        return res, "\n".join(lines + self._shares(res["ranked_contributors"]))

    def _loop(self, variables, names):
        equations = loop_equations(self.equations.toPlainText())
        unknowns, guess = loop_unknowns(self.unknowns.text())
        if len(equations) != len(unknowns):
            raise ValueError(f"{len(equations)} equations cannot fix {len(unknowns)} unknowns: there must be as many of each")

        zero = [compile_formula(e) for e in equations]

        def residual(xs, us):
            env = {**dict(zip(names, xs)), **dict(zip(unknowns, us))}
            return [float(f(env)) for f in zero]
        res = tolerance_nd.solve_vector_loop(variables, unknowns, guess, residual, samples=self.samples.value())
        lines = []
        for d in res["dependents"]:
            lines += [f"{d['name']} = {d['mean']:.6f}   worst case \u00b1{d['t_wc']:.6f}   RSS \u00b1{d['t_rss']:.6f}   "
                      f"Modified RSS \u00b1{d['t_mrss']:.6f}", *self._shares(d["ranked_contributors"]), ""]
        return res, "\n".join(lines)

    @staticmethod
    def _shares(ranked):
        return ["What it comes from:"] + [
            f"  {x['name']:<12} sensitivity {x['sensitivity']:+10.5f}   \u00b1{x['tolerance']:.4f}   {x['variance_pct']:5.1f} % of the variation"
            for x in ranked]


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
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        for text, act in (("Copy Report", lambda: qt.copy_text(self.output.toPlainText())),
                          ("Close", self.close)):
            btn = QtWidgets.QPushButton(text, self)
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _on=False, a=act: a())
            row.addWidget(btn)
        lay.addLayout(row)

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
        return modeless.show(ToleranceNDDialog.NAME, ToleranceNDDialog)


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
        return modeless.show("NXFastenerJointDialog", FastenerJointDialog)


COMMANDS = {
    "NXStyle_ToleranceND": ToleranceNDCommand(),
    "NXStyle_FastenerJoint": FastenerJointCommand(),
}
