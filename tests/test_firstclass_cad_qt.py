# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for first-class STEP/.prt UI & icons (no FreeCAD)."""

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
class FirstClassCadQtTests(unittest.TestCase):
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

    def test_exchange_and_recognize_svg_icons_render(self):
        from nxstyle import icon_theme

        for cmd in ("NXStyle_OpenCADFile", "NXStyle_SaveBackSTEP", "NXStyle_RecognizeFeatures"):
            path = icon_theme.asset_path(cmd)
            self.assertIsNotNone(path, cmd)
            self.assertTrue(QtSvg.QSvgRenderer(str(path)).isValid(), str(path))

    def test_feature_recognition_dialog_rebuild_callback(self):
        from nxstyle import cad_exchange_ui, feature_rec_core

        plan = feature_rec_core.RecognitionPlan(
            stock=feature_rec_core.RecognizedStock("box", (0, 0, 0, 60, 40, 15), 60, 40, 15),
            holes=[feature_rec_core.RecognizedHole(1, "through", (0, 0, 1), (15, 20, 15), 8.0, 15.0, "+Z")],
        )
        called = []

        def fake_rebuild():
            called.append(True)
            return {
                "body": types.SimpleNamespace(Label="Plate (Parametric)"),
                "parameters": ["Base_Length", "Base_Width", "Base_Height", "Hole1_Dia"],
                "original_volume_mm3": 35246.018,
                "rebuilt_volume_mm3": 35246.018,
                "diff_mm3": 0.0,
                "rel_err": 0.0,
            }

        dlg = cad_exchange_ui.FeatureRecognitionDialog("Plate", plan, on_rebuild=fake_rebuild)
        self.assertTrue(dlg.rebuild_btn.isEnabled())
        dlg._do_rebuild()
        self.assertEqual(called, [True])
        self.assertFalse(dlg.rebuild_btn.isEnabled())
        self.assertIn("Verified:", dlg.report.toPlainText())


if __name__ == "__main__":
    unittest.main()
