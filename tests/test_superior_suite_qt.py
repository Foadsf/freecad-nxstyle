# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for the NX Superior Suite dialogs & icons (no FreeCAD)."""

from __future__ import annotations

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

        pf = part_family_ui.PartFamilyDialog()
        pf._verify()
        self.assertIn("Valid:", pf.status.text())
        p21_out = pf.read_table().to_iso13584_p21()
        self.assertIn("ISO13584_EXPRESSIONS_SCHEMA", p21_out)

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
        res = tnd.compute()
        self.assertIsNotNone(res)
        self.assertIn("Robust-Design Variance Ranking", tnd.output.toPlainText())

        fj = tolerance_nd_ui.FastenerJointDialog()
        self.assertIn("Hole Virtual Condition", fj.output.toPlainText())

        mgr = layers_core.LayerManager(1)
        applied = []
        ld = layers_ui.LayerSettingsDialog(mgr, on_apply=lambda m: applied.append(m.work_layer))
        ld.work_spin.setValue(21)
        ld._apply()
        self.assertEqual(applied, [21])
        self.assertEqual(mgr.work_layer, 21)


if __name__ == "__main__":
    unittest.main()
