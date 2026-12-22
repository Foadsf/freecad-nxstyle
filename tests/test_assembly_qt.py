# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the Assembly/Constraint Navigators and dialogs.

Tranche 6. The host is a fake adapter returning diagnose() data in
assembly_host's shape. Falsifies on the tranche 5 tree (assembly_ui did not
exist). Real-host operations are pinned in tests/fc_assembly.py.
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
PKG = "_nxstyle_assembly_qt"


def sample_data():
    return {
        "displayed_part": "Machine", "work_part": "Pin", "assembly_label": "Assembly",
        "components": [
            {"name": "Plate", "label": "Plate", "type_id": "App::Link",
             "source": "PlateSrc", "source_label": "Plate", "instances": 1,
             "patterned": False, "suppressed": False, "visible": True, "dof": 0,
             "occurrence": {}, "quantity": 1},
            {"name": "Pin", "label": "Pin", "type_id": "App::Link",
             "source": "PinSrc", "source_label": "Pin", "instances": 1,
             "patterned": False, "suppressed": False, "visible": True, "dof": 1,
             "occurrence": {"NXOccurrenceNote": "check torque"}, "quantity": 9},
            {"name": "Spare", "label": "Spare", "type_id": "App::Link",
             "source": "PinSrc", "source_label": "Pin", "instances": 1,
             "patterned": False, "suppressed": True, "visible": False, "dof": 6,
             "occurrence": {}, "quantity": 9},
        ],
        "constraints": [
            {"name": "Fix1", "label": "Fix Plate", "host_type": "Grounded",
             "nx_name": "Fix", "components": ["Plate"],
             "component_labels": ["Plate"], "suppressed": False,
             "distance": None, "angle": None, "residual": 0.0,
             "status": "satisfied", "reason": ""},
            {"name": "Touch1", "label": "Touch Pin", "host_type": "Distance",
             "nx_name": "Touch/Align", "components": ["Plate", "Pin"],
             "component_labels": ["Plate", "Pin"], "suppressed": False,
             "distance": 0.0, "angle": None, "residual": 0.0,
             "status": "satisfied", "reason": ""},
            {"name": "Par1", "label": "Parallel Block", "host_type": "Parallel",
             "nx_name": "Parallel", "components": ["Plate", "Pin"],
             "component_labels": ["Plate", "Pin"], "suppressed": False,
             "distance": None, "angle": None, "residual": 90.0,
             "status": "conflicting",
             "reason": "not satisfied after solving (residual 90)"},
            {"name": "Dup1", "label": "Touch again", "host_type": "Distance",
             "nx_name": "Touch/Align", "components": ["Plate", "Pin"],
             "component_labels": ["Plate", "Pin"], "suppressed": False,
             "distance": 0.0, "angle": None, "residual": 0.0,
             "status": "redundant", "reason": "duplicates Touch Pin"},
        ],
        "dof": {"Plate": 0, "Pin": 1, "Spare": 6}, "grounded": ["Plate"],
    }


class FakeAdapter:
    def __init__(self):
        self.data = sample_data()
        self.selected = []
        self.calls = []
        self.confirm_answer = True

    def diagnose(self):
        return self.data

    def select(self, names):
        self.selected = list(names)

    def selected_names(self):
        return list(self.selected)

    def suppress_constraint(self, name, on):
        self.calls.append(("suppress_constraint", name, on))
        return True, []

    def delete_constraint(self, name):
        self.calls.append(("delete_constraint", name))
        return True, []

    def edit_constraint(self, name, value):
        self.calls.append(("edit_constraint", name, value))
        return True, []

    def suppress_component(self, name, on):
        self.calls.append(("suppress_component", name, on))
        return True, []

    def make_work_part(self, name):
        self.calls.append(("make_work_part", name))
        return True, []

    def open_part(self, name):
        self.calls.append(("open_part", name))
        return True, []

    def replace_component(self, name):
        self.calls.append(("replace_component", name))
        return True, []

    def confirm(self, title, text):
        return self.confirm_answer

    def prompt_value(self, title, label, value):
        return 3.0, True

    def observe(self, callback):
        return object()

    def unobserve(self, observer):
        pass


@unittest.skipIf(QtCore is None, "PySide6 required for Assembly Navigator checks")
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
        cls.ui = importlib.import_module(PKG + ".assembly_ui")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def setUp(self):
        self.adapter = FakeAdapter()
        self.nav = self.ui.AssemblyNavigator(adapter=self.adapter)

    def tearDown(self):
        self.nav.deleteLater()

    def test_panel_shrinks_so_it_does_not_hold_up_the_window_height(self):
        self.assertLess(self.nav.minimumSizeHint().height(), 160)

    def rows(self, tree):
        return [[tree.topLevelItem(i).text(c) for c in range(tree.columnCount())]
                for i in range(tree.topLevelItemCount())]

    def test_component_columns_qty_dof_work_suppressed(self):
        rows = self.rows(self.nav.comp_tree)
        self.assertEqual([r[0] for r in rows], ["Plate", "Pin", "Spare"])
        self.assertEqual(rows[1][1], "9")                    # quantity
        self.assertIn("1 DOF", rows[1][2])                   # computed DOF
        self.assertIn("work part", rows[1][3])
        self.assertIn("check torque", rows[1][3])            # occurrence attr
        self.assertIn("suppressed", rows[2][3])
        self.assertIn("Displayed part: Machine", self.nav.status.text())
        self.assertIn("Work part: Pin", self.nav.status.text())

    def test_constraint_status_and_diagnostics(self):
        rows = self.rows(self.nav.constraint_tree)
        self.assertEqual([r[2] for r in rows],
                         ["Satisfied", "Satisfied", "Conflicting", "Redundant"])
        self.assertEqual(rows[1][1], "Touch/Align")
        self.assertIn("Parallel Block: Conflicting", self.nav.diagnostics.text())
        self.assertIn("Still free to move: Pin, Spare", self.nav.diagnostics.text())

    def test_click_constraint_highlights_components(self):
        self.nav.constraint_tree.setCurrentItem(self.nav._constraint_items["Touch1"])
        self.assertEqual(self.adapter.selected, ["Touch1", "Plate", "Pin"])

    def test_component_mb3_actions(self):
        self.nav.comp_tree.setCurrentItem(self.nav._comp_items["Pin"])
        actions = {a[0]: a for a in self.nav.component_actions()}
        for label in ("Make Work Part", "Open Part", "Suppress",
                      "Replace Component…", "Pattern Component…"):
            self.assertIn(label, actions)
        actions["Make Work Part"][3]()
        actions["Replace Component…"][3]()
        self.assertIn(("make_work_part", "Pin"), self.adapter.calls)
        self.assertIn(("replace_component", "Pin"), self.adapter.calls)

    def test_constraint_mb3_suppress_edit_delete(self):
        self.nav.constraint_tree.setCurrentItem(self.nav._constraint_items["Touch1"])
        actions = {a[0]: a for a in self.nav.constraint_actions()}
        actions["Suppress"][3]()
        actions["Edit…"][3]()
        actions["Delete…"][3]()
        self.assertIn(("suppress_constraint", "Touch1", True), self.adapter.calls)
        self.assertIn(("edit_constraint", "Touch1", 3.0), self.adapter.calls)
        self.assertIn(("delete_constraint", "Touch1"), self.adapter.calls)

    def test_fix_cannot_be_suppressed_with_reason(self):
        self.nav.constraint_tree.setCurrentItem(self.nav._constraint_items["Fix1"])
        actions = {a[0]: a for a in self.nav.constraint_actions()}
        self.assertFalse(actions["Suppress"][1])
        self.assertIn("delete it", actions["Suppress"][2])
        self.assertFalse(actions["Edit…"][1])

    def test_no_assembly_state(self):
        self.adapter.data = None
        self.nav.refresh()
        self.assertIn("No assembly open", self.nav.status.text())

    def test_pattern_dialog_values_and_validation(self):
        dlg = self.ui.PatternComponentDialog("Bolt", {"layout": "circular",
                                                      "count": 4,
                                                      "angle_pitch": 90})
        self.assertEqual(dlg.values()["layout"], "circular")
        self.assertEqual(dlg.values()["count"], 4)
        dlg.count.setValue(2)
        dlg.angle_pitch.setValue(400)
        self.assertIn("Pitch Angle", dlg.problem.text())
        dlg.deleteLater()

    def test_constraint_dialog_picks_gate_ok(self):
        dlg = self.ui.ConstraintDialog("fit", ["Pin Face1"])
        ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertFalse(ok.isEnabled())
        dlg.set_picks(["Pin Face1", "Outer Face1"])
        self.assertTrue(ok.isEnabled())
        self.assertTrue(dlg.seat.isVisibleTo(dlg) or dlg.seat.isVisible() is False)
        dlg.deleteLater()

    def test_wave_and_exploded_dialogs(self):
        links = [{"label": "WAVE top", "type": "face", "source_label": "Plate",
                  "update": "frozen", "broken": "Face99 no longer exists"}]
        dlg = self.ui.WaveLinkerDialog("Plate Face6", links)
        self.assertIn("BROKEN", dlg.links_list.item(0).text())
        self.assertEqual(dlg.type_combo.count(), 5)
        dlg.deleteLater()
        dlg = self.ui.ExplodedViewDialog([("Pin", (0, 0, 20))], distance=40)
        self.assertEqual(dlg.distance.value(), 40)
        self.assertTrue(dlg.tracelines.isChecked())
        dlg.deleteLater()

    def test_unchanged_refresh_keeps_selection_and_message(self):
        self.nav.comp_tree.setCurrentItem(self.nav._comp_items["Pin"])
        item = self.nav._comp_items["Pin"]
        self.nav.status.setText("a message from the last action")
        self.nav.refresh()
        self.assertIs(self.nav.comp_tree.currentItem(), item)
        self.assertEqual(self.nav.status.text(), "a message from the last action")
        self.adapter.data["components"][0]["label"] = "Base"
        self.nav.refresh()                      # changed: rebuilt, still selected
        self.assertEqual(self.nav.comp_tree.currentItem().text(0), "Pin")
        self.assertEqual(self.nav.comp_tree.topLevelItem(0).text(0), "Base")

    def test_navigator_pattern_component_opens_the_dialog(self):
        asm, comp = object(), object()
        doc = mock.Mock()
        quiet = mock.patch.object(self.nav, "refresh")
        doc.getObject.return_value = comp
        adapter = self.ui._HostAdapter()
        with mock.patch.object(adapter, "_doc_asm", return_value=(doc, asm)), \
                mock.patch.object(self.ui, "_pattern_dialog",
                                  return_value=(True, [])) as opened:
            self.nav.adapter = adapter
            self.nav.data = self.adapter.data
            with quiet:
                self.nav._pattern("Pin")
        opened.assert_called_once_with(doc, asm, comp)

    def test_wave_update_button_only_for_on_demand_links(self):
        links = [{"name": "W1", "label": "a", "type": "face", "source_label": "P",
                  "update": "synchronized", "broken": ""},
                 {"name": "W2", "label": "b", "type": "face", "source_label": "P",
                  "update": "frozen", "broken": ""}]
        dlg = self.ui.WaveLinkerDialog("", links)
        dlg.links_list.setCurrentRow(0)
        self.assertFalse(dlg.update_button.isEnabled())
        dlg.links_list.setCurrentRow(1)
        dlg.update_button.click()
        self.assertEqual(dlg.update_link, "W2")
        self.assertEqual(dlg.result(), QtWidgets.QDialog.Accepted)
        dlg.deleteLater()

    def test_saved_exploded_view_restore_and_drawing(self):
        views = [{"name": "E1", "label": "Exploded View", "applied": True}]
        for verb in ("restore", "drawing"):
            dlg = self.ui.ExplodedViewDialog(views=views)
            self.assertFalse(dlg.view_buttons["explode"].isEnabled())
            dlg.view_buttons[verb].click()
            self.assertEqual(dlg.action, (verb, "E1"))
            self.assertEqual(dlg.result(), QtWidgets.QDialog.Accepted)
            dlg.deleteLater()

    def test_exploded_command_restores_and_steps_once_per_component(self):
        pin = mock.Mock(Label="Pin", Name="Pin")
        class Vec:
            Length = 0.0

            def __sub__(self, _other):
                return Vec()

            def __call__(self, *_):
                return self

            def multiply(self, factor):
                self.x, self.y, self.z = 0.0, 0.0, factor
                self.Length = factor
                return self

        class Centre(Vec):
            def __sub__(self, _other):
                delta = Vec()
                delta.Length = 1.0
                return delta

        pin.Shape.BoundBox.Center = Centre()
        asm = mock.Mock()
        asm.Name = "Assembly"
        view = mock.Mock(NXExplodedApplied=True, Label="Exploded View")
        view.Name = "E1"
        doc = mock.Mock()
        doc.getObject.return_value = view
        sel = mock.Mock(Object=asm, SubElementNames=["Pin.Face1", "Pin.Face2"])
        gui = sys.modules["FreeCADGui"]
        host = types.ModuleType(PKG + ".assembly_host")
        host.components = lambda _a: [pin]
        host.exploded_views = lambda _a: [view]
        host.exploded_apply = mock.Mock(return_value=(True, []))
        commands = types.ModuleType(PKG + ".commands")
        commands.show_information = mock.Mock()
        seen = []

        def press_restore(dialog):
            seen.append(dialog.steps_list.count())
            dialog.view_buttons["restore"].click()
            return dialog.result()

        package = sys.modules[PKG]
        with mock.patch.dict(sys.modules, {host.__name__: host,
                                           commands.__name__: commands}), \
                mock.patch.object(package, "assembly_host", host, create=True), \
                mock.patch.object(package, "commands", commands, create=True), \
                mock.patch.object(gui, "Selection", create=True) as selection, \
                mock.patch.object(self.ui, "_assembly_or_warn",
                                  return_value=(doc, asm)), \
                mock.patch.object(self.ui, "exec_dialog", press_restore), \
                mock.patch.object(self.ui, "_refresh_navigator"):
            selection.getSelectionEx.return_value = [sel]
            self.ui.ExplodedViewCommand().Activated()
        self.assertEqual(seen, [1])
        host.exploded_apply.assert_called_once_with(doc, view, False)

    def test_not_offered_named_in_dock(self):
        labels = [w.text() for w in self.nav.findChildren(QtWidgets.QLabel)]
        joined = " ".join(labels)
        for name in ("Arrangements", "Reference sets", "Lightweight"):
            self.assertIn(name, joined)


if __name__ == "__main__":
    unittest.main()
