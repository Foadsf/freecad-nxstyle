# SPDX-License-Identifier: LGPL-2.1-or-later
"""FreeCAD's toolbars stay hidden even when they are made after the shell's last enforce_ui."""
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
PKG = "_nxstyle_shell_toolbars_qt"


@unittest.skipIf(QtCore is None, "PySide6 required for toolbar checks")
class NativeToolbars(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.host = mock.patch.dict(sys.modules, {PKG: package, "PySide": wrapper,
                                                 "FreeCAD": mock.MagicMock(), "FreeCADGui": mock.MagicMock()})
        cls.host.start()
        cls.shell = importlib.import_module(PKG + ".shell")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def test_a_toolbar_made_later_is_hidden_and_stays_hidden(self):
        mw = QtWidgets.QMainWindow()
        cls = self.shell.Shell
        fake = types.SimpleNamespace(native_ui=False, cfg={}, _toolbar_shown=lambda visible: None,
                                     native_toolbars=lambda: mw.findChildren(QtWidgets.QToolBar))
        mw.show()
        late = QtWidgets.QToolBar("Edit Mode", mw)
        mw.addToolBar(late)
        late.show()
        self.assertTrue(late.isVisible())
        cls.hide_native_toolbars(fake)
        self.assertFalse(late.isVisible())
        self.assertTrue(late.property("nxHooked"))
        fake.native_ui = True
        late.show()
        cls.hide_native_toolbars(fake)
        self.assertTrue(late.isVisible())       # the user asked for FreeCAD's own UI
        mw.close()


if __name__ == "__main__":
    unittest.main()
