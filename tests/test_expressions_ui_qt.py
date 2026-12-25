# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the Expressions dialog; only FreeCAD's host is faked.

Tranche 3 of the NX parity programme. The fake sheet mirrors the host surface
measured on FreeCAD 1.1.4 (aliases, contents, unit-symbol names refused, failed
cells as ERR strings, rename rewriting references, transaction abort restoring).
The real-host behaviour is pinned in tests/fc_expressions.py. Falsifies on the
pre-tranche tree (expressions_ui did not exist).
"""
import copy
import importlib
import os
from pathlib import Path
import re
import sys
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_expressions_qt"
UNIT_NAMES = {"N", "mm", "deg", "in", "e", "pi", "True", "False"}


class _FakeUnit:
    def __init__(self, symbol):
        self.symbol = symbol
        self.Type = "Length" if symbol == "mm" else symbol

    def __str__(self):
        return f"Unit: {self.symbol} (1,0,0,0,0,0,0,0) [{self.Type}]"


class Q:
    """A quantity with a unit, enough of FreeCAD's for the fake evaluator."""

    def __init__(self, value, unit=""):
        self.Value, self.unit = float(value), unit
        self.Unit = _FakeUnit(unit)

    def __str__(self):
        return f"Unit: {self.unit} (1,0,0,0,0,0,0,0) [Length]"

    def _check(self, other):
        if isinstance(other, Q) and self.unit != other.unit:
            raise ArithmeticError("Unit mismatch in plus operation")
        if not isinstance(other, Q) and self.unit:
            raise ArithmeticError("Unit mismatch in plus operation")

    def __add__(self, other):
        self._check(other)
        return Q(self.Value + (other.Value if isinstance(other, Q) else other), self.unit)

    __radd__ = __add__

    def __sub__(self, other):
        self._check(other)
        return Q(self.Value - (other.Value if isinstance(other, Q) else other), self.unit)

    def __mul__(self, other):
        if isinstance(other, Q):
            return Q(self.Value * other.Value, self.unit or other.unit)
        return Q(self.Value * other, self.unit)

    __rmul__ = __mul__

    def __truediv__(self, other):
        return Q(self.Value / (other.Value if isinstance(other, Q) else other), self.unit)


class FakeSheet:
    TypeId = "Spreadsheet::Sheet"

    def __init__(self, name="Expressions"):
        self.Name, self.Label = name, name
        self.cells = {}                  # cell -> contents
        self.aliases = {}                # cell -> alias
        self.values = {}                 # cell -> evaluated value / ERR string
        self.ViewObject = types.SimpleNamespace(doubleClicked=lambda: None)
        self.Document = None
        self.State = ["Up-to-date"]

    def set(self, cell, contents):
        if "<<Unsaved>>" in str(contents):
            raise ValueError("Linked document not saved")
        self.cells[cell] = contents

    def clear(self, cell):
        self.cells.pop(cell, None)
        self.aliases.pop(cell, None)
        self.values.pop(cell, None)

    def setAlias(self, cell, alias):
        if alias is None:
            self.aliases.pop(cell, None)
            return
        if alias in UNIT_NAMES or not re.match(r"^[A-Za-z][A-Za-z0-9_]*$", alias):
            raise ValueError("Invalid alias")
        if alias in self.aliases.values() and self.aliases.get(cell) != alias:
            raise ValueError("Alias already defined")
        old = self.aliases.get(cell)
        self.aliases[cell] = alias
        if old and old != alias:
            # the host rewrites references on rename (sheet formulas + bindings)
            for c, contents in list(self.cells.items()):
                self.cells[c] = re.sub(rf"\b{old}\b", alias, contents)
            for obj in self.Document.Objects:
                obj.ExpressionEngine = [
                    (p, re.sub(rf"\b{old}\b", alias, e))
                    for p, e in getattr(obj, "ExpressionEngine", [])]

    def getAlias(self, cell):
        return self.aliases.get(cell)

    def getCellFromAlias(self, alias):
        return next((c for c, a in self.aliases.items() if a == alias), None)

    def getContents(self, cell):
        return self.cells.get(cell, "")

    def getUsedCells(self):
        return sorted(self.cells)

    def get(self, cell):
        return self.values.get(cell, "")

    def isDerivedFrom(self, kind):
        return kind == self.TypeId

    def evaluate(self):
        env = {}
        for _ in range(10):
            for cell, alias in self.aliases.items():
                contents = self.cells.get(cell, "")
                try:
                    env[alias] = self._eval(contents, env)
                    self.values[cell] = env[alias]
                except Exception as e:
                    self.values[cell] = f"ERR: {e}"
        self.State = ["Invalid"] if any(isinstance(v, str) and v.startswith("ERR")
                                        for v in self.values.values()) else ["Up-to-date"]

    def _eval(self, contents, env):
        text = contents[1:] if contents.startswith("=") else contents
        if text.startswith("'"):
            return text[1:]
        text = re.sub(r"(\d+(?:\.\d+)?)\s*(mm|deg)\b", r"Q(\1, '\2')", text)
        text = re.sub(r"<<([^>]+)>>#(\w+)\.(\w+)", r"\3", text)   # interpart: by name
        return eval(text, {"Q": Q, "True": True, "False": False}, dict(env))  # noqa: S307


class FakeFeature:
    TypeId = "PartDesign::Pad"

    def __init__(self, name="Pad"):
        self.Name, self.Label = name, name
        self.PropertiesList = ["Length", "Suppressed"]
        self.Length, self.Suppressed = 10.0, False
        self.ExpressionEngine = []
        self.State = ["Up-to-date"]
        self.Document = None

    def isDerivedFrom(self, kind):
        return kind in ("PartDesign::Pad", "PartDesign::Feature")

    def setExpression(self, prop, expr):
        self.ExpressionEngine = [(p, e) for p, e in self.ExpressionEngine if p != prop]
        if expr:
            self.ExpressionEngine.append((prop, expr))

    def getStatusString(self):
        return ""


class FakeDoc:
    def __init__(self):
        self.Name, self.Label = "Doc", "Doc"
        self.FileName = ""
        self.sheet = FakeSheet()
        self.pad = FakeFeature()
        self.Objects = [self.sheet, self.pad]
        for o in self.Objects:
            o.Document = self
        self.sheet.set("A1", "Name")
        self.sheet.set("B1", "Value")
        self.sheet.set("A2", "'width")
        self.sheet.set("B2", "=40 mm")
        self.sheet.setAlias("B2", "width")
        self.sheet.set("A3", "'flag")
        self.sheet.set("B3", "1")
        self.sheet.setAlias("B3", "flag")
        self.pad.setExpression("Length", "Expressions.width")
        self.transactions = []
        self._snapshot = None
        self.recompute()

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def recompute(self):
        self.sheet.evaluate()
        for prop, expr in self.pad.ExpressionEngine:
            m = re.search(r"Expressions\.(\w+)", expr)
            if not m:
                continue
            cell = self.sheet.getCellFromAlias(m.group(1))
            value = self.sheet.get(cell) if cell else None
            if prop == "Length" and isinstance(value, Q):
                self.pad.Length = value.Value
            if prop == "Suppressed":
                self.pad.Suppressed = bool(value.Value if isinstance(value, Q) else value)
        return 1

    def openTransaction(self, name):
        self.transactions.append(("open", name))
        self._snapshot = (copy.deepcopy(self.sheet.cells), dict(self.sheet.aliases),
                          list(self.pad.ExpressionEngine), self.pad.Suppressed,
                          self.pad.Length)

    def commitTransaction(self):
        self.transactions.append(("commit", None))
        self._snapshot = None

    def abortTransaction(self):
        self.transactions.append(("abort", None))
        if self._snapshot:
            (self.sheet.cells, self.sheet.aliases, self.pad.ExpressionEngine,
             self.pad.Suppressed, self.pad.Length) = self._snapshot
            self._snapshot = None


@unittest.skipIf(QtCore is None, "PySide6 required for Expressions dialog checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.App = types.ModuleType("FreeCAD")
        cls.Gui = types.ModuleType("FreeCADGui")
        cls.host = mock.patch.dict(sys.modules, {
            PKG: package, "PySide": wrapper, "FreeCAD": cls.App, "FreeCADGui": cls.Gui})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".expressions_ui")
        cls.core = importlib.import_module(PKG + ".expressions_core")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def setUp(self):
        self.doc = FakeDoc()
        self.App.ActiveDocument = self.doc
        self.App.listDocuments = lambda: {"Doc": self.doc}
        self.App.getDocument = lambda name: self.doc
        self.App.getActiveTransaction = lambda: None
        self.App.Console = types.SimpleNamespace(
            PrintWarning=lambda s: None, PrintMessage=lambda s: None,
            PrintError=lambda s: None, PrintLog=lambda s: None)
        self.dialog_open = False
        self.Gui.Control = types.SimpleNamespace(
            activeDialog=lambda: self.dialog_open,
            showDialog=lambda panel: setattr(self, "dialog_open", True),
            closeDialog=lambda: setattr(self, "dialog_open", False))
        self.Gui.Selection = types.SimpleNamespace(
            clearSelection=lambda: None, addSelection=lambda *a: None,
            getSelectionEx=lambda *a: [])
        self.Gui.updateCommands = lambda: None
        self.panel = self.ui.start(self.doc, self.doc.sheet)
        self.assertIsNotNone(self.panel)

    def tearDown(self):
        if self.panel.open:
            self.panel.cancel()

    def table_rows(self):
        t = self.panel.table
        return [(t.item(r, 0).text(), t.item(r, 1).text(), t.item(r, 2).text(),
                 t.item(r, 3).text()) for r in range(t.rowCount())]

    def set_cell(self, row, col, text):
        self.panel.table.item(row, col).setText(text)
        self.panel._validate()

    def test_lists_name_formula_value_unit(self):
        rows = self.table_rows()
        self.assertIn(("width", "40 mm", "40 mm", "Length"), rows)
        self.assertIn(("flag", "1", "1", "Number"), rows)
        self.assertIn("Not offered", self.panel.dialog.findChild(
            QtWidgets.QLabel, "nxNotOffered").text())

    def test_driven_dimensions_show_p_names(self):
        texts = [self.panel.driven.item(i).text()
                 for i in range(self.panel.driven.count())]
        self.assertTrue(any(t.startswith("p0") and "Pad.Length" in t for t in texts), texts)

    def test_create_and_apply_drives_pad(self):
        self.panel.new_expression("depth", "width / 2")
        self.panel._validate()
        self.assertIsNone(self.panel.error)
        self.assertTrue(self.panel.apply())
        self.assertEqual(self.doc.sheet.getContents("B4"), "=width / 2")
        self.assertEqual(self.doc.sheet.aliases["B4"], "depth")
        rows = {r[0]: r for r in self.table_rows()}
        self.assertEqual(rows["depth"][2], "20 mm")

    def test_edit_formula_and_cancel_leaves_part_unchanged(self):
        self.set_cell(0, 1, "99 mm")
        self.assertIsNone(self.panel.error)
        self.panel.cancel()
        self.assertEqual(self.doc.sheet.getContents("B2"), "=40 mm")
        self.assertEqual(self.doc.pad.Length, 40.0)

    def test_ok_commits_one_transaction(self):
        self.set_cell(0, 1, "25 mm")
        self.assertTrue(self.panel.accept())
        self.assertEqual(self.doc.pad.Length, 25.0)
        opens = [t for t in self.doc.transactions if t == ("open", "Expressions")]
        self.assertEqual(len(opens), 1)

    def test_rename_rewrites_references(self):
        self.set_cell(0, 0, "breadth")
        self.assertTrue(self.panel.apply())
        self.assertEqual(self.doc.pad.ExpressionEngine,
                         [("Length", "Expressions.breadth")])
        self.assertEqual(self.doc.sheet.getContents("A2"), "'breadth")

    def test_delete_expression(self):
        self.panel.table.setCurrentCell(1, 0)
        self.assertTrue(self.panel.delete_selected())
        self.panel._validate()
        self.assertTrue(self.panel.apply())
        self.assertNotIn("flag", self.doc.sheet.aliases.values())

    def break_pad_like_the_host(self):
        """FreeCAD marks a feature Invalid when its binding names nothing or gives 0."""
        plain = self.doc.recompute

        def recompute():
            plain()
            cell = self.doc.sheet.getCellFromAlias("width")
            value = self.doc.sheet.get(cell) if cell else None
            ok = isinstance(value, Q) and value.Value != 0
            self.doc.pad.State = ["Up-to-date"] if ok else ["Invalid"]
            return 1

        self.doc.recompute = recompute
        self.doc.pad.getStatusString = lambda: "the pad failed"

    def test_deleting_a_driving_expression_is_refused_with_the_feature_named(self):
        self.break_pad_like_the_host()
        self.panel.table.setCurrentCell(0, 0)
        self.assertTrue(self.panel.delete_selected())
        self.panel._validate()
        self.assertIn("Pad: the pad failed", self.panel.error or "")
        self.assertFalse(self.panel.apply())
        self.assertIn("width", self.doc.sheet.aliases.values())
        self.assertEqual(self.doc.transactions[-1][0], "abort")

    def test_value_that_breaks_the_model_is_not_committed(self):
        self.break_pad_like_the_host()
        self.set_cell(0, 1, "0 mm")
        self.assertIn("Pad: the pad failed", self.panel.error or "")
        self.assertFalse(self.panel.apply())
        self.assertEqual(self.doc.sheet.getContents("B2"), "=40 mm")

    def test_feature_already_failed_does_not_block_other_edits(self):
        self.doc.pad.State = ["Invalid"]
        self.set_cell(1, 1, "0")
        self.assertIsNone(self.panel.error)
        self.assertTrue(self.panel.apply())

    def test_circular_definition_refused_before_apply(self):
        self.panel.new_expression("loop", "loop + 1 mm")
        self.panel._validate()
        self.assertIn("circular definition", self.panel.error)
        self.assertFalse(self.panel.apply())
        self.assertNotIn("loop", self.doc.sheet.aliases.values())

    def test_unit_mismatch_refused_with_host_reason(self):
        self.set_cell(0, 1, "40 mm + 5")
        self.assertIn("Unit mismatch", self.panel.error)
        self.assertFalse(self.panel.apply())
        self.assertEqual(self.doc.sheet.getContents("B2"), "=40 mm")

    def test_unit_symbol_name_refused(self):
        self.panel.new_expression("N", "5")
        self.panel._validate()
        self.assertIn("unit symbol", self.panel.error)

    def test_search_filters_rows(self):
        self.panel.search.setText("wid")
        self.assertFalse(self.panel.table.isRowHidden(0))
        self.assertTrue(self.panel.table.isRowHidden(1))
        self.panel.search.setText("")

    def test_suppression_binding_round_trip(self):
        panel = self.panel
        panel.suppress_feature.setCurrentIndex(
            panel.suppress_feature.findData("Pad"))
        panel.suppress_expr.setCurrentIndex(panel.suppress_expr.findData("flag"))
        self.assertTrue(panel.bind_suppression())
        self.assertTrue(self.doc.pad.Suppressed)          # flag = 1
        self.assertIn("suppressed by expression", panel.suppress_state.text())
        self.assertTrue(panel.unbind_suppression())
        self.assertEqual(self.doc.pad.ExpressionEngine, [("Length", "Expressions.width")])


if __name__ == "__main__":
    unittest.main()
