# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the tranche 7 drafting dialogs.

Falsifies on the tranche 6 tree (drafting_dim_ui did not exist). The host
is stubbed; real-host operations are pinned in tests/fc_drafting.py.
"""
import importlib
import os
from pathlib import Path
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
PKG = "_nxstyle_drafting_dim_qt"


@unittest.skipIf(QtCore is None, "PySide6 required for drafting dialog checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.host = mock.patch.dict(sys.modules, {
            PKG: package, "PySide": wrapper,
            "FreeCAD": types.ModuleType("FreeCAD"),
            "FreeCADGui": types.ModuleType("FreeCADGui")})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".drafting_dim_ui")
        cls.core = importlib.import_module(PKG + ".drafting_dim_core")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def dialog(self, cls, *args, **kwargs):
        dlg = cls(*args, **kwargs)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def set_combo(self, combo, value):
        combo.setCurrentIndex(combo.findData(value))

    # ---------------------------------------------------------- dimension dialog
    def test_dimension_dialog_values_round_trip(self):
        dlg = self.dialog(self.ui.DimensionDialog,
                          {"method": "diameter", "tolerance_type": "bilateral",
                           "upper": 0.1, "lower": -0.05, "decimals": 3,
                           "prefix": "4X ", "suffix": " TYP",
                           "presentation": "reference"},
                          picks_text="Edge4")
        values = dlg.values()
        self.assertEqual(values["method"], "diameter")
        self.assertEqual(values["tolerance_type"], "bilateral")
        self.assertEqual(values["decimals"], 3)
        self.assertEqual(values["prefix"], "4X ")
        self.assertEqual(dlg.problems(), [])
        self.assertIn("+0.100 / -0.050", dlg.tolerance_preview.text())

    def test_dimension_dialog_tolerance_fields_enable_by_type(self):
        dlg = self.dialog(self.ui.DimensionDialog, {})
        self.assertFalse(dlg.upper.isEnabled())
        self.set_combo(dlg.tolerance_type, "symmetric")
        self.assertTrue(dlg.upper.isEnabled())
        self.assertFalse(dlg.lower.isEnabled())
        self.set_combo(dlg.tolerance_type, "bilateral")
        self.assertTrue(dlg.lower.isEnabled())

    def test_dimension_dialog_invalid_prefix_disables_ok(self):
        dlg = self.dialog(self.ui.DimensionDialog, {})
        dlg.prefix.setText("100%")
        self.assertTrue(dlg.problems())
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertIn("%", dlg.problem.text())

    def test_dimension_dialog_names_blocked_feature_parameters(self):
        dlg = self.dialog(self.ui.DimensionDialog, {})
        note = dlg.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIsNotNone(note)
        self.assertIn("Feature Parameters", note.text())
        self.assertIn("reference-only", note.text())

    def test_editing_locks_the_method(self):
        dlg = self.dialog(self.ui.DimensionDialog, {"method": "linear"}, editing=True)
        self.assertFalse(dlg.method.isEnabled())

    # ---------------------------------------------------------- set dialog
    def test_set_dialog_values(self):
        dlg = self.dialog(self.ui.DimensionSetDialog, "ordinate",
                          points_text="Vertex1, Vertex6")
        self.set_combo(dlg.axis, "vertical")
        self.assertEqual(dlg.values(), {"kind": "ordinate", "axis": "vertical",
                                        "decimals": 2})

    # ---------------------------------------------------------- parts list
    def test_parts_list_dialog_renumbers_on_move(self):
        rows = self.core.parts_list_rows([
            {"name": "Plate", "label": "Plate", "source": "D/Plate"},
            {"name": "Pin", "label": "Pin", "source": "D/Pin"},
            {"name": "Pin2", "label": "Pin", "source": "D/Pin"},
        ])
        dlg = self.dialog(self.ui.PartsListDialog, rows)
        self.assertEqual(dlg.table.rowCount(), 2)
        self.assertEqual(dlg.table.item(1, 1).text(), "2")     # pin quantity
        dlg.table.setCurrentCell(1, 0)
        dlg.up.click()
        out = dlg.values()["rows"]
        self.assertEqual([(r["item"], r["label"]) for r in out],
                         [(1, "Pin"), (2, "Plate")])
        self.assertEqual(dlg.table.item(0, 2).text(), "Pin")

    def test_parts_list_dialog_empty_refuses(self):
        dlg = self.dialog(self.ui.PartsListDialog, [])
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())

    # ---------------------------------------------------------- preferences
    def test_preferences_standard_drives_projection(self):
        dlg = self.dialog(self.ui.DraftingPreferencesDialog, {"standard": "ISO"})
        self.assertEqual(dlg.values()["projection"], "First angle")
        self.set_combo(dlg.standard, "ASME")
        self.assertEqual(dlg.values()["projection"], "Third angle")
        self.assertEqual(dlg.values()["scope"], "profile")

    def test_preferences_sheet_scope(self):
        dlg = self.dialog(self.ui.DraftingPreferencesDialog, {}, scope="sheet")
        self.assertEqual(dlg.values()["scope"], "sheet")
        dlg.scope_profile.setChecked(True)
        self.assertEqual(dlg.values()["scope"], "profile")

    # ---------------------------------------------------------- views / callout
    def test_view_dialog_needs_an_edge(self):
        dlg = self.dialog(self.ui.ViewDialog, "auxiliary", edge_text="")
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        dlg = self.dialog(self.ui.ViewDialog, "revolved", edge_text="Front Edge3")
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled())
        note = dlg.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIn("planar", note.text())

    def test_hole_callout_dialog_preview_and_count(self):
        dlg = self.dialog(self.ui.HoleCalloutDialog,
                          [("Hole", "Hole", ["Ø6.00 ↧12.00"])])
        self.assertEqual(dlg.preview.text(), "Ø6.00 ↧12.00")
        dlg.count.setValue(4)
        self.assertEqual(dlg.preview.text(), "4X Ø6.00 ↧12.00")
        self.assertEqual(dlg.values(), {"hole": "Hole", "count": 4})

    def test_hole_callout_dialog_no_holes_refuses(self):
        dlg = self.dialog(self.ui.HoleCalloutDialog, [])
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())


if __name__ == "__main__":
    unittest.main()
