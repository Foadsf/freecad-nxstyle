# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen PySide6 Qt tests for Tranche 3 icons and Part Navigator Edit with Rollback."""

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
class Tranche3QtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.package_name = "_nxstyle_tranche3_qt"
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
        cls.nav_core = importlib.import_module(cls.package_name + ".navigator_core")

    @classmethod
    def tearDownClass(cls):
        cls._host.stop()
        for name in list(sys.modules):
            if name.startswith(cls.package_name + "."):
                del sys.modules[name]

    def test_tranche3_icons_render(self):
        for cmd in (
            "NXStyle_ModelHealth",
            "NXStyle_MakeCoplanar",
            "NXStyle_MakeCoaxial",
            "NXStyle_EditWithRollback",
        ):
            p = self.icon_theme.asset_path(cmd)
            self.assertIsNotNone(p, cmd)
            self.assertTrue(QtSvg.QSvgRenderer(str(p)).isValid(), str(p))

    def test_edit_with_rollback_state_machine(self):
        pad = types.SimpleNamespace(
            Name="Pad", Label="Pad", TypeId="PartDesign::Pad",
            isDerivedFrom=lambda t: t in ("PartDesign::Feature", "PartDesign::Pad"),
        )
        boss = types.SimpleNamespace(
            Name="Boss", Label="Boss", TypeId="PartDesign::Pad",
            isDerivedFrom=lambda t: t in ("PartDesign::Feature", "PartDesign::Pad"),
        )
        body = types.SimpleNamespace(
            Name="Body", Label="Body", TypeId="PartDesign::Body", Group=[pad, boss], Tip=boss,
            isDerivedFrom=lambda t: t == "PartDesign::Body",
        )
        objs = {"Body": body, "Pad": pad, "Boss": boss}
        doc = types.SimpleNamespace(
            Name="Doc1",
            Objects=list(objs.values()),
            getObject=lambda n: objs.get(n),
            openTransaction=lambda _n: None,
            commitTransaction=lambda: None,
            abortTransaction=lambda: None,
            recompute=lambda: None,
        )
        ok, probs = self.nav_core.begin_edit_with_rollback(doc, body, pad)
        self.assertTrue(ok, probs)
        self.assertIs(body.Tip, pad)
        self.assertEqual(self.nav_core.rollback_pending(doc, body), "Boss")

        ok2, probs2 = self.nav_core.finish_edit_with_rollback(doc, body)
        self.assertTrue(ok2, probs2)
        self.assertIs(body.Tip, boss)
        self.assertIsNone(self.nav_core.rollback_pending(doc, body))


if __name__ == "__main__":
    unittest.main()
