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


class MethodChange(Harness):
    def choose(self, widget, method):
        widget.method.setCurrentIndex(widget.method.findData(method))
        return widget.values()

    def test_radius_and_diameter_keep_the_circle(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "Radius", "value": 5.0, "driving": True,
             "expression": "Expressions.r"})
        values = self.choose(widget, "diameter")
        self.assertEqual((values["value"], values["expression"]),
                         (10.0, "2 * (Expressions.r)"))
        values = self.choose(widget, "radius")
        self.assertEqual((values["value"], values["expression"]), (5.0, "Expressions.r"))

    def test_distance_methods_show_their_measured_value(self):
        widget = self.ui.DimensionDialogWidget(
            {"type": "Distance", "value": 50.0, "driving": True,
             "method_values": {"point_to_point": 50.0, "horizontal": 30.0}})
        methods = [widget.method.itemData(i) for i in range(widget.method.count())]
        self.assertEqual(methods, ["point_to_point", "horizontal"])   # no dead choice
        self.assertEqual(self.choose(widget, "horizontal")["value"], 30.0)


class IsolateFollowsSelection(Harness):
    def test_isolates_the_curve_selected_now(self):
        selected = [0]
        rows = [row(0, "Coincident", geos=(0, 1)), row(1, "Radius", geos=(2,))]

        def highlight(_row):
            selected[0] = 1         # selecting the relation also selects its curves

        browser = self.ui.RelationsBrowserWidget(
            rows, curve_provider=lambda: selected[0], on_select=highlight)
        browser.show()
        browser.isolate.setChecked(True)
        self.assertEqual([r["index"] for r in browser.visible_rows()], [0])
        selected[0] = 2
        browser.follow_selection()
        self.assertEqual([r["index"] for r in browser.visible_rows()], [1])
        browser.select_index(1)
        browser._clicked(browser.tree.currentItem())
        browser.follow_selection()
        self.assertEqual([r["index"] for r in browser.visible_rows()], [1])
        browser.close()


class Guard(Harness):
    """The application-wide guard, with FreeCADGui and the sketch faked."""

    def setUp(self):
        self.actions = {}
        gui = types.ModuleType("FreeCADGui")
        gui.listCommands = lambda: ["Sketcher_CreateLine", "Sketcher_CreatePolyline"]
        gui.Command = types.SimpleNamespace(get=lambda name: types.SimpleNamespace(
            getAction=lambda: self.actions.get(name, [])))
        self.sketch = types.SimpleNamespace()
        for patch in (mock.patch.dict(sys.modules, {"FreeCADGui": gui}),
                      mock.patch.object(self.ui, "_edited_sketch", lambda: self.sketch)):
            patch.start()
            self.addCleanup(patch.stop)
        self.ui.guard = None
        self.guard = self.ui.install()
        self.guard.timer.stop()
        self.addCleanup(self.app.removeEventFilter, self.guard)
        self.addCleanup(self.ui._open.__setitem__, "dialog", None)

    def fields(self, count=2):
        out = [QtWidgets.QDoubleSpinBox() for _ in range(count)]
        self.guard._dynamic_fields = lambda: (self.sketch, out)
        return out

    def test_actions_made_after_install_are_hooked(self):
        action = QtGui.QAction()
        action.setObjectName("Sketcher_CreateLine")
        self.actions["Sketcher_CreateLine"] = [action]     # the workbench has now loaded
        self.guard.scanned = 0.0
        self.guard._poll()
        action.trigger()
        self.assertEqual(self.guard.tool, "Sketcher_CreateLine")
        fields = self.fields()
        self.guard._label_dynamic_fields()
        self.assertEqual([f.accessibleName() for f in fields], ["Length", "Angle"])

    def test_first_point_fields_are_not_called_length(self):
        self.guard._positional_fields = lambda: True
        self.guard.note_tool("Sketcher_CreateLine")
        for expected in (["XC", "YC"], ["Length", "Angle"], ["XC", "YC"]):
            fields = self.fields()
            self.guard._label_dynamic_fields()
            self.assertEqual([f.accessibleName() for f in fields], expected)

    def test_stands_aside_for_the_profile_fields(self):
        profile = types.SimpleNamespace(guard=types.SimpleNamespace(stage="next"))
        self.guard.note_tool("Sketcher_CreatePolyline")
        fields = self.fields()
        key = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Tab, QtCore.Qt.NoModifier)
        with mock.patch.dict(sys.modules, {PKG + ".sketch_profile": profile}):
            self.assertFalse(self.guard._tab(None, key))
            self.guard._label_dynamic_fields()
        self.assertEqual([f.accessibleName() for f in fields], ["", ""])

    def mouse(self, widget, kind, button, x, held=None):
        event = QtGui.QMouseEvent(
            kind, QtCore.QPointF(x, 5), QtCore.QPointF(x, 5), button,
            button if held is None else held, QtCore.Qt.NoModifier)
        return self.guard.eventFilter(widget, event)

    def dialog(self):
        self.accepted = []
        dialog = self.ui.FloatingDialog("Test", QtWidgets.QWidget(),
                                        on_ok=lambda: self.accepted.append(True))
        dialog.show()
        self.ui._open["dialog"] = dialog
        self.area = QtWidgets.QMdiArea()
        self.view = QtWidgets.QWidget(self.area)
        return dialog

    def test_double_click_opens_the_dimension_only_from_the_graphics_window(self):
        self.dialog()
        field = QtWidgets.QDoubleSpinBox()             # as the open dialog's Value field
        self.guard._preselected_dimension = lambda _sk: 0
        double, left = QtCore.QEvent.MouseButtonDblClick, QtCore.Qt.LeftButton
        with mock.patch.object(self.ui, "open_dimension_dialog") as opened:
            self.assertFalse(self.mouse(field, double, left, 10))
            opened.assert_not_called()
            self.assertTrue(self.mouse(self.view, double, left, 10))
            opened.assert_called_once_with(self.sketch, 0)

    def test_mb2_click_is_ok_but_a_rotate_or_chord_is_not(self):
        dialog = self.dialog()
        press, release = QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
        mid, left = QtCore.Qt.MiddleButton, QtCore.Qt.LeftButton
        self.assertFalse(self.mouse(self.view, press, mid, 10))      # not consumed
        self.mouse(self.view, QtCore.QEvent.MouseMove, QtCore.Qt.NoButton, 200, mid)
        self.mouse(self.view, release, mid, 200)
        self.mouse(self.view, press, mid, 10)
        self.mouse(self.view, press, left, 10)
        self.mouse(self.view, release, left, 10)
        self.mouse(self.view, release, mid, 10)
        outside = QtWidgets.QWidget()
        self.mouse(outside, press, mid, 10)
        self.mouse(outside, release, mid, 10)
        self.app.processEvents()
        self.assertEqual(self.accepted, [])
        self.assertTrue(dialog.isVisible())
        self.mouse(self.view, press, mid, 10)
        self.mouse(self.view, release, mid, 11)
        self.app.processEvents()
        self.assertEqual(self.accepted, [True])

    def test_mb2_ends_a_rapid_dimension_that_waits_for_its_pick(self):
        self.dialog().close()
        press, release = QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
        for button, waits in ((QtCore.Qt.RightButton, True), (QtCore.Qt.MiddleButton, False)):
            self.guard.arm_rapid(self.sketch)
            self.mouse(self.view, press, button, 10)
            self.mouse(self.view, release, button, 10)
            self.assertEqual(self.guard.rapid_sketch is not None, waits, button)
    def test_project_watch_converts_every_pick_until_the_tool_ends(self):
        flags = []
        host = types.ModuleType(PKG + ".sketch_parity_host")
        host.external_count = lambda sk: len(flags)
        host.external_defining_map = lambda sk: dict(enumerate(flags))
        host.set_defining = lambda sk, i, on: flags.__setitem__(i, on)
        package = sys.modules[PKG]
        with mock.patch.dict(sys.modules, {host.__name__: host}), \
                mock.patch.object(package, "sketch_parity_host", host, create=True):
            self.guard.arm_project(self.sketch, True)
            flags.append(False)
            self.guard._poll_project()
            flags.extend([False, False])
            self.guard._poll_project()
            self.assertEqual(flags, [True, True, True])
            flags.append(False)                    # picked, then MB3 before the next poll
            self.dialog().close()
            self.mouse(self.view, QtCore.QEvent.MouseButtonPress, QtCore.Qt.RightButton, 10)
            self.mouse(self.view, QtCore.QEvent.MouseButtonRelease, QtCore.Qt.RightButton, 10)
            self.assertEqual(flags, [True] * 4)
            self.assertIsNone(self.guard.project)
            self.guard.arm_project(self.sketch, True)
            self.guard.note_tool("Sketcher_CreateCircle")
            self.assertIsNone(self.guard.project)


if __name__ == "__main__":
    unittest.main()
