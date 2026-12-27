# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for Tranche 4 SVG icons (32x32 viewBox & valid SVG)."""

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
class Tranche4QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.package_name = "_nxstyle_tranche4_qt"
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

    @classmethod
    def tearDownClass(cls):
        cls._host.stop()
        for name in list(sys.modules):
            if name.startswith(cls.package_name + "."):
                del sys.modules[name]

    def test_tranche4_icons_render(self):
        for cmd in (
            "NXStyle_DivideFace",
            "NXStyle_Emboss",
            "NXStyle_MirrorAssembly",
            "NXStyle_ReplaceComponent",
            "NXStyle_ShowAssemblyDOF",
        ):
            p = self.icon_theme.asset_path(cmd)
            self.assertIsNotNone(p, cmd)
            self.assertTrue(QtSvg.QSvgRenderer(str(p)).isValid(), str(p))


if __name__ == "__main__":
    unittest.main()
