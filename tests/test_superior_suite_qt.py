# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for the NX Superior Suite dialogs & icons (no FreeCAD)."""

from __future__ import annotations

import math
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtSvg, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))


@unittest.skipIf(QtCore is None, "PySide6 required")
class SuperiorSuiteQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        fake_qt = types.SimpleNamespace(
            QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets, QAction=QtGui.QAction, Qt=QtCore.Qt
        )
        self._patch = patch.dict(sys.modules, {"nxstyle.qt": fake_qt})
        self._patch.start()

    def tearDown(self):
        self._patch.stop()

    def test_new_svg_icons_render_non_empty(self):
        from nxstyle import icon_theme

        for cmd in (
            "NXStyle_PullFace",
            "NXStyle_OffsetRegion",
            "NXStyle_ReplaceFace",
            "NXStyle_ResizeHole",
            "NXStyle_PartFamilies",
            "NXStyle_ReuseLibrary",
            "NXStyle_ReferenceSets",
            "NXStyle_Arrangements",
            "NXStyle_ToleranceND",
            "NXStyle_FastenerJoint",
            "NXStyle_LayerSettings",
        ):
            path = icon_theme.asset_path(cmd)
            self.assertIsNotNone(path, cmd)
            self.assertTrue(QtSvg.QSvgRenderer(str(path)).isValid(), str(path))

    def test_reuse_library_and_part_family_dialogs(self):
        from nxstyle import part_family_ui

        inserted = []
        dlg = part_family_ui.ReuseLibraryDialog(on_insert=inserted.append)
        dlg.category.setCurrentIndex(0)  # ISO 4762 SHCS
        dlg.length.setValue(25.0)
        dlg._insert()
        self.assertEqual(len(inserted), 1)
        self.assertEqual(inserted[0]["category"], "iso4762")
        self.assertAlmostEqual(inserted[0]["length"], 25.0)

        # a hole picked while it is open chooses the size
        dlg._where = lambda: {"label": "Plate Edge3", "diameter": 6.6}
        dlg.refresh()
        self.assertEqual(dlg.size.currentData(), "M6")
        self.assertIn("6.6", dlg.place.text())
        self.assertFalse(dlg.isModal())
        self.addCleanup(dlg.deleteLater)

    def test_part_family_table(self):
        from nxstyle import part_family_ui

        class Host:
            kept, made, applied = None, [], []

            def name(self): return "Bracket"
            def rows(self): return [{"name": "Length", "formula": "50 mm", "value": "50 mm", "unit": "Length"},
                                    {"name": "Width", "formula": "30 mm", "value": "30 mm", "unit": "Length"}]
            def features(self): return [("Fillet", "Edge Blend (4)")]
            def load(self): return self.kept
            def save(self, table): self.kept = table
            def apply(self, table, member): self.applied.append(member.part_no)
            def create(self, table, member, path):
                if member.values["Length"] == "bad":
                    raise ValueError(f"{member.part_no}: no")
                self.made.append((member.part_no, path))

        host = Host()
        pf = part_family_ui.PartFamilyDialog(host)
        self.addCleanup(pf.deleteLater)
        self.assertEqual(pf.grid.rowCount(), 0)                    # nothing made up
        pf.columns.topLevelItem(0).child(0).setCheckState(0, QtCore.Qt.Checked)
        pf.columns.topLevelItem(1).child(0).setCheckState(0, QtCore.Qt.Checked)
        pf._add_row()
        pf._add_row()
        self.assertEqual([m.values for m in host.kept.members], [{"Length": "50 mm"}] * 2)
        pf.grid.item(1, 1).setText("80")
        pf.grid.item(1, 2).setCheckState(QtCore.Qt.Unchecked)
        self.assertEqual((host.kept.members[1].values, host.kept.members[1].suppressed), ({"Length": "80"}, ["Fillet"]))
        self.assertEqual(pf._verify(), [])
        self.assertEqual([m[1] for m in host.made], [None, None])
        pf.grid.item(0, 1).setText("bad")
        self.assertEqual(len(pf._verify()), 1)
        pf.grid.selectRow(1)
        pf._apply_row()
        self.assertEqual(host.applied, ["Bracket-002"])
        self.assertIn("ISO13584_EXPRESSIONS_SCHEMA", pf.read_table().to_iso13584_p21())
        again = part_family_ui.PartFamilyDialog(host)              # it is kept with the part
        self.addCleanup(again.deleteLater)
        self.assertEqual(again.grid.item(1, 1).text(), "80")

    def test_arrangements_dialog(self):
        from nxstyle import assembly_config_core
        with patch.dict(sys.modules, {"FreeCAD": types.ModuleType("FreeCAD")}):
            from nxstyle import assembly_config_ui

        store = assembly_config_core.ArrangementStore()
        store.save("Closed", {})
        store.save("Open", {})
        calls = []

        def act(key, name, *more):
            calls.append((key, name, *more))
            if key == "activate":
                store.active = name
            elif key == "delete":
                store.delete(name)
            elif key == "rename":
                store.rename(name, *more)
            elif key == "new":
                store.save(name, {})
        dlg = assembly_config_ui.ArrangementsDialog(lambda: store, act)
        self.addCleanup(dlg.deleteLater)
        self.assertEqual(dlg.chosen(), "Open")
        self.assertFalse(dlg.buttons["delete"].isEnabled())        # the active one
        dlg.list.setCurrentItem(dlg.list.topLevelItem(0))
        dlg.buttons["activate"].click()
        self.assertEqual(calls[-1], ("activate", "Closed"))
        dlg.list.topLevelItem(1).setText(0, "Closed")              # taken: refused, and shown as it was
        self.assertIn("already", dlg.message.text())
        self.assertEqual(dlg.list.topLevelItem(1).text(0), "Open")
        dlg.buttons["new"].click()
        self.assertIn("Arrangement 1", store.names())
        self.assertFalse(dlg.isModal())

    def test_tolerance_nd_fastener_and_layers_dialogs(self):
        from nxstyle import layers_core, layers_ui, tolerance_nd_ui

        tnd = tolerance_nd_ui.ToleranceNDDialog()
        self.addCleanup(tnd.deleteLater)
        self.assertAlmostEqual(tnd.last["nominal"], 50 * math.cos(math.pi / 6) + 20 * 0.5, places=9)
        tnd.table.item(1, 1).setText("")                           # an empty cell is named, not a crash
        self.assertIsNone(tnd.compute())
        self.assertIn("Row 2, Nominal", tnd.output.toPlainText())
        # a gap closed by a loop: a wedge of angle phi between two lengths, x = a / tan(phi)
        tnd.use({"how": "loop", "formula": "", "equations": "x * sin(phi) = a * cos(phi)", "unknowns": "x = 5",
                 "lsl": "", "usl": "", "samples": 0, "rows": [
                     {"name": "a", "nominal": 10.0, "plus": 0.1, "minus": "", "kind": "normal"},
                     {"name": "phi", "nominal": math.pi / 4, "plus": 0.01, "minus": "", "kind": "normal"}]})
        got = tnd.compute()["dependents"][0]
        self.assertAlmostEqual(got["mean"], 10.0, places=6)
        self.assertAlmostEqual(got["t_wc"], 0.1 * 1 + 0.01 * 20, places=5)      # dx/da = 1, dx/dphi = -a / sin^2
        tnd.unknowns.setText("x = 5, y = 1")
        self.assertIsNone(tnd.compute())
        self.assertIn("as many of each", tnd.output.toPlainText())

        fj = tolerance_nd_ui.FastenerJointDialog()
        self.addCleanup(fj.deleteLater)
        self.assertIn("Hole Virtual Condition", fj.output.toPlainText())

        mgr = layers_core.LayerManager(1)
        calls = []

        def act(what, *args):
            calls.append((what, *args))
            if what == "work":
                mgr.set_work_layer(*args)
            elif what == "state":
                for layer in args[0]:
                    mgr.set_state(layer, args[1])
            elif what == "category":
                mgr.add_category(*args)
        chosen = [("Body", 1)]
        ld = layers_ui.LayerSettingsDialog(lambda: (mgr, {1: 2, 21: 3, 61: 1}, chosen), act)
        self.addCleanup(ld.deleteLater)

        def layers():
            return [ld._layer(r) for r in range(ld.table.rowCount())]
        self.assertEqual(layers(), [1, 21, 61])
        self.assertEqual([i.row() for i in ld.table.selectionModel().selectedRows()], [0])     # where Body is
        ld.work_spin.setValue(21)
        self.assertEqual(mgr.work_layer, 21)
        ld.table.item(2, 1).setCheckState(QtCore.Qt.Unchecked)
        QtWidgets.QApplication.processEvents()
        self.assertEqual(calls[-1], ("state", [61], "invisible"))
        self.assertFalse(ld.table.item(1, 1).flags() & QtCore.Qt.ItemIsUserCheckable)          # the work layer
        ld.target.setValue(5)
        ld.move_button.click()
        self.assertEqual(calls[-1], ("move", 5))
        ld.add_category("Fixtures 141-160")
        self.assertEqual(calls[-1], ("category", "Fixtures", 141, 160))
        ld.filter.setCurrentIndex(ld.filter.findData("Fixtures"))
        self.assertEqual(len(layers()), 20)

    def test_tolerance_allocation_dialog(self):
        from nxstyle import tol_alloc_ui
        dlg = tol_alloc_ui.ToleranceAllocationDialog()
        self.addCleanup(dlg.deleteLater)
        self.assertEqual(len(dlg.last["components"]), 3)
        self.assertEqual(dlg.table.item(2, 8).text(), "0.02500")                               # the bearing's own
        dlg.table.item(0, 1).setText("x")
        self.assertIsNone(dlg.compute())
        self.assertIn("Row 1, Sensitivity", dlg.output.toPlainText())
        dlg.table.item(0, 1).setText("1")
        dlg.target.setValue(0.02)                                                              # less than the bearing takes
        self.assertIsNone(dlg.compute())
        self.assertIn("Infeasible", dlg.output.toPlainText())

if __name__ == "__main__":
    unittest.main()
