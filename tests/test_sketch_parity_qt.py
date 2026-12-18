# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for tranche 5 Sketcher parity widgets; host callbacks faked.

Relations Browser (group/filter/isolate/click/delete/toggle), dimension dialog
(method/driving/tolerance/expression/name/scale-first validation), inference
settings, Pattern Curve layouts and Project Curve reference-by-default.
Falsifies on the tranche04 tree (sketch_parity_ui did not exist)."""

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
PKG = "_nxstyle_sketch_parity_qt"


def row(index, type_, driving=True, geos=(0,), **kw):
    base = {"index": index, "type": type_, "name": "", "value": 10.0,
            "driving": driving, "active": True, "geos": list(geos)}
    base.update(kw)
    return base


@unittest.skipIf(QtCore is None, "PySide6 required for sketch parity Qt checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.host = mock.patch.dict(sys.modules, {PKG: package, "PySide": wrapper})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".sketch_parity_ui")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]


class RelationsBrowser(Harness):
    def setUp(self):
        self.events = []
        self.rows = [row(0, "Coincident", geos=(0, 1)),
                     row(1, "DistanceX", geos=(0,), name="width", value=20.0),
                     row(2, "Radius", driving=False, geos=(2,), value=5.0),
                     row(3, "Horizontal", geos=(0,), redundant=True)]
        self.browser = self.ui.RelationsBrowserWidget(
            self.rows,
            on_select=lambda r: self.events.append(("select", r["index"])),
            on_delete=lambda i: self.events.append(("delete", i)),
            on_toggle=lambda i, d: self.events.append(("toggle", i, d)),
            on_edit=lambda r: self.events.append(("edit", r["index"])))
        self.browser.set_rows(self.rows, "Sketch is under-constrained: 3 degree(s) of freedom remain")

    def test_groups_dof_and_filter(self):
        self.assertIn("under-constrained", self.browser.dof_label.text())
        groups = [self.browser.tree.topLevelItem(i).text(0)
                  for i in range(self.browser.tree.topLevelItemCount())]
        self.assertTrue(groups[0].startswith("Conflicting / Redundant"))
        self.browser.filter.setCurrentIndex(self.browser.filter.findData("reference"))
        self.assertEqual([r["index"] for r in self.browser.visible_rows()], [2])
        self.browser.filter.setCurrentIndex(self.browser.filter.findData("all"))
        self.browser.search.setText("width")
        self.assertEqual([r["index"] for r in self.browser.visible_rows()], [1])

    def test_isolate_by_selected_curve(self):
        self.browser.isolate_curve = 2
        self.browser.isolate.setChecked(True)
        self.assertEqual([r["index"] for r in self.browser.visible_rows()], [2])

    def test_click_delete_toggle_edit(self):
        self.assertTrue(self.browser.select_index(1))
        item = self.browser.tree.currentItem()
        self.browser._clicked(item)
        self.browser._toggle()
        self.browser._delete()
        self.browser._double_clicked(item)
        self.assertEqual(self.events, [("select", 1), ("toggle", 1, False),
                                       ("delete", 1), ("edit", 1)])

    def test_toggle_disabled_for_geometric(self):
        self.browser.select_index(0)
        self.browser._sync_buttons()
        self.assertFalse(self.browser.toggle_button.isEnabled())
        self.assertTrue(self.browser.delete_button.isEnabled())


class DimensionDialog(Harness):
    def test_values_round_trip(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "DistanceX", "method": "horizontal", "value": 20.0,
             "driving": True, "name": "width", "expression": "",
             "tolerance_type": "bilateral", "upper": 0.1, "lower": -0.05},
            expression_names=["width", "height"], first_driving=True)
        values = widget.values()
        self.assertEqual(values["method"], "horizontal")
        self.assertEqual(values["value"], 20.0)
        self.assertTrue(values["scale_first"])
        self.assertEqual(widget.problems(), [])
        self.assertIn("tolerance", widget.dialog.status.text())

    def test_reference_expression_refused_and_ok_disabled(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "Distance", "value": 10.0, "driving": False,
             "expression": "Expressions.width"})
        self.assertTrue(widget.problems())
        dialog = self.ui.FloatingDialog("Dimension", widget, on_ok=lambda: True)
        self.assertFalse(dialog.buttons.button(
            QtWidgets.QDialogButtonBox.Ok).isEnabled())

    def test_scale_first_disabled_when_not_first(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "Radius", "value": 5.0, "driving": True}, first_driving=False)
        self.assertFalse(widget.scale_first.isEnabled())
        self.assertFalse(widget.values()["scale_first"])

    def test_method_conversion_offered(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "Radius", "value": 5.0, "driving": True})
        methods = [widget.method.itemData(i) for i in range(widget.method.count())]
        self.assertEqual(methods, ["radius", "diameter"])


class InferencePatternProject(Harness):
    def test_inference_toggles(self):
        widget = self.ui.InferenceSettingsWidget({"tangent": False})
        self.assertFalse(widget.values()["tangent"])
        self.assertTrue(widget.values()["coincident"])
        widget.boxes["coincident"].setChecked(False)
        self.assertFalse(widget.values()["coincident"])

    def test_pattern_layouts(self):
        widget = self.ui.PatternCurveWidget(selected=[0])
        widget.layout.setCurrentIndex(widget.layout.findData("circular"))
        widget.count.setValue(4)
        transforms, problems = widget.transforms()
        self.assertEqual(problems, [])
        self.assertEqual([t[2] for t in transforms], [90.0, 180.0, 270.0])
        widget.layout.setCurrentIndex(widget.layout.findData("general"))
        widget.points.setText("20,0; 0,15")
        transforms, problems = widget.transforms()
        self.assertEqual(len(transforms), 2)
        widget.points.setText("bogus")
        self.assertTrue(widget.transforms()[1])
        self.assertEqual(widget.dialog.status.kind, "error")

    def test_project_reference_by_default(self):
        widget = self.ui.ProjectCurveWidget(selected=["Edge1 of Pad"])
        self.assertFalse(widget.values()["defining"])
        widget.mode.setCurrentIndex(1)
        self.assertTrue(widget.values()["defining"])


if __name__ == "__main__":
    unittest.main()
