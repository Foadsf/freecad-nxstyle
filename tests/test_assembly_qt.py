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

    def test_not_offered_named_in_dock(self):
        labels = [w.text() for w in self.nav.findChildren(QtWidgets.QLabel)]
        joined = " ".join(labels)
        for name in ("Lightweight", "Interpart expressions"):
            self.assertIn(name, joined)
        for name in ("Arrangements", "Reference sets"):          # there are such commands
            self.assertNotIn(name, joined)


if __name__ == "__main__":
    unittest.main()
