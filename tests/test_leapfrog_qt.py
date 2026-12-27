# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for Finder fuzzy/MRU/calculator & Face Analysis icons/dialog."""

from __future__ import annotations

import importlib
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
PACKAGE = ROOT / "NXStyle" / "nxstyle"


@unittest.skipIf(QtCore is None, "PySide6 required")
class LeapfrogQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.package_name = "_nxstyle_leapfrog_qt"
        package = types.ModuleType(cls.package_name)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls._host = patch.dict(
            sys.modules,
            {
                cls.package_name: package,
                "PySide": wrapper,
                "FreeCAD": types.ModuleType("FreeCAD"),
                "FreeCADGui": types.ModuleType("FreeCADGui"),
            },
        )
        cls._host.start()
        cls.config = importlib.import_module(cls.package_name + ".config")
        cls.config._cfg = dict(cls.config.DEFAULTS)
        cls.icon_theme = importlib.import_module(cls.package_name + ".icon_theme")
        cls.finder = importlib.import_module(cls.package_name + ".finder")

    @classmethod
    def tearDownClass(cls):
        cls._host.stop()
        for name in list(sys.modules):
            if name.startswith(cls.package_name + "."):
                del sys.modules[name]

    def test_new_icons_render(self):
        for cmd in ("NXStyle_ResizeBlend", "NXStyle_FaceAnalysis"):
            p = self.icon_theme.asset_path(cmd)
            self.assertIsNotNone(p, cmd)
            self.assertTrue(QtSvg.QSvgRenderer(str(p)).isValid(), str(p))

    def test_finder_fuzzy_multitoken_mru_and_calculator(self):
        finder = self.finder
        entries = [
            {"name": "NXStyle_Extrude", "title": "Extrude", "native": "Pad", "location": "Home / Feature", "shortcut": "X"},
            {"name": "NXStyle_PullFace", "title": "Pull Face", "native": "Pull Face", "location": "Home / Sync", "shortcut": ""},
            {"name": "NXStyle_PartFamilies", "title": "Part Families", "native": "Part Families", "location": "Tools", "shortcut": ""},
            {"name": "NXStyle_Chamfer", "title": "Chamfer", "native": "Chamfer", "location": "Home / Feature", "shortcut": ""},
        ]
        # Typo-tolerant fuzzy match
        self.assertEqual(finder.rank_hits("exturde", entries)[0], "NXStyle_Extrude")
        self.assertEqual(finder.rank_hits("chmafer", entries)[0], "NXStyle_Chamfer")
        # Multi-token match
        self.assertEqual(finder.rank_hits("pull sync", entries)[0], "NXStyle_PullFace")
        self.assertEqual(finder.rank_hits("part tools", entries)[0], "NXStyle_PartFamilies")
        # Garbage returns nothing
        self.assertEqual(finder.rank_hits("not-a-real-command", entries), [])
        # MRU tie-breaker
        ties = [
            {"name": "Cmd_A", "title": "Custom A", "native": "A", "location": "Tools", "shortcut": ""},
            {"name": "Cmd_B", "title": "Custom B", "native": "B", "location": "Tools", "shortcut": ""},
        ]
        self.assertEqual(finder.rank_hits("custom", ties, recent=["Cmd_B"])[0], "Cmd_B")
        # Inline quick calculator
        self.assertEqual(finder.evaluate_quick_calc("= 25.4 * 3 / 8"), "9.525")
        self.assertEqual(finder.evaluate_quick_calc("= sqrt(3^2 + 4^2)"), "5")
        self.assertIsNone(finder.evaluate_quick_calc("extrude"))


if __name__ == "__main__":
    unittest.main()
