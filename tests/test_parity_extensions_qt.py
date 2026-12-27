# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offscreen Qt tests for multi-plane/box Clip Section and new NX-Style SVG icons."""

import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))


@unittest.skipIf(QtCore is None, "PySide6 required")
class TestParityExtensionsQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_clip_section_two_planes_and_box_modes(self):
        qt_stub = types.SimpleNamespace(
            QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets, Qt=QtCore.Qt,
            QAction=QtGui.QAction,
            exec_menu=lambda menu, at: menu.exec(at),
            exec_dialog=lambda dlg: dlg.exec(),
        )
        with patch.dict(sys.modules, {"nxstyle.qt": qt_stub}):
            sys.modules.pop("nxstyle.clip_ui", None)
            from nxstyle import clip_ui
            multi = []
            dlg = clip_ui.ClipSectionDialog(
                on_apply=lambda *a: None,
                on_apply_planes=lambda planes, cap, curves: multi.append((planes, cap, curves)),
                on_clear=lambda: None,
            )
            self.addCleanup(dlg.deleteLater)
            dlg.section_type.setCurrentIndex(1)  # Two Parallel Planes
            dlg.thickness.setValue(30.0)
            self.assertTrue(dlg.apply_now())
            self.assertEqual(len(multi[-1][0]), 2)

            dlg.section_type.setCurrentIndex(2)  # Box
            dlg.box_x.setValue(50.0)
            dlg.box_y.setValue(60.0)
            dlg.box_z.setValue(70.0)
            self.assertTrue(dlg.apply_now())
            self.assertEqual(len(multi[-1][0]), 6)
            dlg.close()

    def test_new_nx_prt_and_tube_icons_render_light_and_dark(self):
        from nxstyle import icon_theme, theme

        qt_stub = types.SimpleNamespace(QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets)
        with patch.dict(sys.modules, {"nxstyle.qt": qt_stub}), patch.object(
            icon_theme, "enabled", return_value=True
        ):
            for cmd in ("NXStyle_ImportNXPart", "NXStyle_InspectNXPart", "NXStyle_Tube"):
                theme.set_variant("light")
                light = icon_theme.icon(cmd, None)
                theme.set_variant("dark")
                dark = icon_theme.icon(cmd, None)
                self.assertIsNotNone(light, cmd)
                self.assertIsNotNone(dark, cmd)
                self.assertFalse(light.pixmap(24, 24).isNull(), cmd)
                self.assertFalse(dark.pixmap(24, 24).isNull(), cmd)
            theme.set_variant("light")


if __name__ == "__main__":
    unittest.main()
