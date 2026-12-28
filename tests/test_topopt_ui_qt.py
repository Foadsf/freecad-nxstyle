# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen Qt for the Topology Optimization dialog; only FreeCAD's host is mocked.

Covers the Block UI anatomy (collectors start unsatisfied, OK/Apply disabled
until a result exists, Run gated on collectors), parameter round-trip, the
live field/trend canvases painting from solver-shaped arrays, and the
not-offered note. The real run/extract/STEP path is tests/fc_topopt.py on a
real FreeCAD host; this suite is unit evidence only.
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
try:
    import numpy  # noqa: F401
    import scipy.sparse  # noqa: F401
    SOLVER = True
except ImportError:                       # FreeCAD brings both; the CI job installs them
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    SOLVER = False

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_topopt_qt"


@unittest.skipIf(QtCore is None or not SOLVER, "PySide6, NumPy and SciPy required for Topology Optimization Qt checks")
class Dialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        app_mod = types.ModuleType("FreeCAD")
        app_mod.ActiveDocument = None
        app_mod.listDocuments = dict
        app_mod.Console = types.SimpleNamespace(
            PrintMessage=lambda s: None, PrintWarning=lambda s: None,
            PrintError=lambda s: None, PrintLog=lambda s: None)
        gui_mod = types.ModuleType("FreeCADGui")
        gui_mod.getMainWindow = lambda: None
        gui_mod.Selection = types.SimpleNamespace(
            getSelection=lambda: [], getSelectionEx=lambda: [])
        part_mod = types.ModuleType("Part")
        cls.host = mock.patch.dict(sys.modules, {
            PKG: package, "PySide": wrapper, "FreeCAD": app_mod,
            "FreeCADGui": gui_mod, "Part": part_mod})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".topopt_ui")
        cls.core = importlib.import_module(PKG + ".topopt_core")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def make_dialog(self):
        dialog = self.ui.TopologyOptimizationDialog("Doc")
        dialog.show()
        self.addCleanup(dialog.close)
        return dialog

    def test_collectors_start_unsatisfied_and_gate_run_and_ok(self):
        dialog = self.make_dialog()
        self.assertFalse(dialog.domain_block.valid)
        self.assertFalse(dialog.fixed_block.valid)
        self.assertFalse(dialog.load_block.valid)
        self.assertFalse(dialog.run_button.isEnabled())
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        self.assertEqual(dialog.block.status.kind, "error")
        dialog.domain = ("Plate", "")
        dialog.fixed_selections = [("Plate", "Face7")]
        dialog.load_selections = [("Plate", "Face9")]
        dialog._refresh()
        self.assertTrue(dialog.domain_block.valid)
        self.assertTrue(dialog.run_button.isEnabled())
        self.assertFalse(ok.isEnabled(), "OK stays disabled until a result exists")

    def test_parameters_round_trip_through_widgets(self):
        dialog = self.make_dialog()
        dialog.volfrac.setValue(0.35)
        dialog.filter_mm.setValue(7.5)
        dialog.penal.setValue(2.5)
        dialog.continuation.setChecked(True)
        dialog.iterations.setValue(80)
        dialog.cells.setValue(96)
        dialog.force_u.setValue(1200.0)
        dialog.force_v.setValue(-2500.0)
        params = dialog.params()
        self.assertEqual(params["volfrac"], 0.35)
        self.assertEqual(params["filter_mm"], 7.5)
        self.assertEqual(params["penal"], 2.5)
        self.assertTrue(params["continuation"])
        self.assertEqual(params["iterations"], 80)
        self.assertEqual(params["cells"], 96)
        self.assertEqual(params["force_u"], 1200.0)
        self.assertEqual(params["fixity"], "XY")
        self.assertIn(params["material"], self.core.MATERIALS)

    def test_restore_from_stored_parameters(self):
        dialog = self.make_dialog()
        dialog._restore({
            "params": {"volfrac": 0.3, "filter_mm": 4.0, "penal": 3.0,
                       "iterations": 50, "cells": 48, "force_u": 0.0,
                       "force_v": -1000.0, "fixity": "Y",
                       "material": "Steel 4140 (nominal)", "collar_wall_mm": 6.0},
            "domain": "Plate", "fixed": [["Plate", "Face1"]],
            "loads": [["Plate", "Face2"]]})
        self.assertEqual(dialog.domain, ("Plate", ""))
        self.assertEqual(dialog.fixed_selections, [("Plate", "Face1")])
        self.assertAlmostEqual(dialog.volfrac.value(), 0.3)
        self.assertEqual(dialog.fixity.currentData(), "Y")
        self.assertEqual(dialog.material.currentData(), "Steel 4140 (nominal)")
        dialog._refresh()
        self.assertTrue(dialog.run_button.isEnabled())

    def test_a_result_ends_with_the_settings_it_came_from(self):
        """OK used to store the new settings beside the old result."""
        dialog = self.make_dialog()
        dialog.domain = ("Plate", "")
        dialog.fixed_selections, dialog.load_selections = [("Plate", "Face7")], [("Plate", "Face9")]
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        for change in (lambda: dialog.volfrac.setValue(0.6), lambda: dialog.force_v.setValue(-1.0),
                       lambda: dialog.fixity.setCurrentIndex(2), lambda: dialog.continuation.setChecked(True),
                       lambda: dialog.remove("loads", {0})):
            dialog.result = dialog.result_shape = object()
            dialog._refresh()
            self.assertTrue(ok.isEnabled() and dialog.export_button.isEnabled())
            change()
            self.assertIsNone(dialog.result_shape)
            self.assertFalse(ok.isEnabled() or dialog.export_button.isEnabled())
        self.assertEqual((dialog.load_selections, dialog.step), ([], "loads"))
        self.assertFalse(dialog.run_button.isEnabled())

    def test_forces_and_locks_are_named_after_the_axes_of_the_plate(self):
        dialog = self.make_dialog()
        dialog._name_axes("Y", "Z")
        self.assertEqual([w.text() for w in dialog.force_labels], ["Force along Y", "Force along Z"])
        self.assertEqual([dialog.fixity.itemText(i) for i in range(3)],
                         ["Lock Y and Z", "Lock Y only (roller)", "Lock Z only (roller)"])

    def test_closing_in_any_way_ends_the_session(self):
        for close in (lambda d: d.close(), lambda d: d.reject(),
                      lambda d: d.buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()):
            dialog = self.make_dialog()
            ended = []
            dialog.overlay = types.SimpleNamespace(close=lambda: ended.append(1), clear=lambda *a: None, root=None)
            close(dialog)
            self.assertTrue(ended and dialog._closed())

    def test_a_run_that_ends_after_closing_touches_nothing(self):
        """Its timer was stopped after Qt had deleted the dialog."""
        dialog = self.make_dialog()
        dialog.close()
        dialog._task, dialog._live = object(), None          # deleted
        dialog._finished({}, None, None)
        self.assertIsNone(dialog._task)

    def test_enter_in_a_field_presses_no_button(self):
        dialog = self.make_dialog()
        self.assertEqual([b.text() for b in dialog.findChildren(QtWidgets.QPushButton) if b.autoDefault()], [])

    def test_canvas_paints_density_and_stress_and_trend(self):
        import numpy as np
        dialog = self.make_dialog()
        physical = np.linspace(0, 1, 40 * 24).reshape(24, 40)
        von_mises = physical * 120.0
        dialog.canvas.set_field(physical, von_mises, "Iteration 3")
        self.assertIsNotNone(dialog.canvas.stress_scale)
        self.assertNotIn("MPa", dialog.canvas.text())
        dialog.canvas.mode = "stress"
        self.assertIn("180 MPa", dialog.canvas.text())
        for mode in ("density", "stress"):
            dialog.canvas.mode = mode
            pixmap = dialog.canvas.grab()
            self.assertFalse(pixmap.isNull())
            image = pixmap.toImage()
            colours = {image.pixelColor(x, y).rgb()
                       for x in range(0, image.width(), 17)
                       for y in range(0, image.height(), 13)}
            self.assertGreater(len(colours), 3, f"{mode} canvas looks blank")
        dialog.trend.set_values([1000.0, 600.0, 420.0, 380.0])
        self.assertFalse(dialog.trend.grab().isNull())

    def test_not_offered_is_stated_in_dialog(self):
        dialog = self.make_dialog()
        note = dialog.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIsNotNone(note)
        self.assertIn("Not offered", note.text())
        self.assertIn("stress", note.text().lower())

    def test_command_registered_once(self):
        self.assertEqual(list(self.ui.COMMANDS), ["NXStyle_TopologyOptimization"])
        resources = self.ui.COMMANDS["NXStyle_TopologyOptimization"].GetResources()
        self.assertEqual(resources["MenuText"], "Topology Optimization")


if __name__ == "__main__":
    unittest.main()
