# SPDX-License-Identifier: LGPL-2.1-or-later
"""F5 redraws the view (NX Refresh); FreeCAD's recompute, Std_Refresh, has to move to another key."""
import importlib
import types
import unittest
from unittest.mock import patch

import test_finder_qt as fixture

QtCore = fixture.QtCore
QtGui, QtWidgets = getattr(fixture, "QtGui", None), getattr(fixture, "QtWidgets", None)


@unittest.skipIf(QtCore is None, "PySide6 required for shell and shortcut checks")
class RefreshShortcutQt(unittest.TestCase):
    setUpClass = classmethod(fixture.FinderQt.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FinderQt.tearDownClass.__func__)

    def setUp(self):
        fixture.FinderQt.setUp(self)
        self.shortcuts = importlib.import_module(self.package_name + ".shortcuts")
        self.widgets = []

    def tearDown(self):
        for w in self.widgets:
            w.close()
            w.deleteLater()
        fixture.FinderQt.tearDown(self)

    def check(self, native_keys):
        window = QtWidgets.QMainWindow()
        self.widgets.append(window)
        std_refresh = QtGui.QAction("Recompute")
        std_refresh.setObjectName("Std_Refresh")
        std_refresh.setShortcuts([QtGui.QKeySequence(k) for k in native_keys])
        nx_refresh = QtGui.QAction("Refresh")
        nx_refresh.setObjectName("NXStyle_Refresh")
        stray = QtGui.QAction("Stray", window)
        stray.setShortcut(QtGui.QKeySequence("Ctrl+R"))
        window.addAction(std_refresh)
        window.addAction(nx_refresh)
        for name, act in (("Std_Refresh", std_refresh), ("NXStyle_Refresh", nx_refresh)):
            self.actions[name] = act
            self.commands[name] = types.SimpleNamespace(
                getAction=lambda a=act: [a],
                setShortcut=lambda key, a=act: a.setShortcut(QtGui.QKeySequence(key)),
            )
        with patch.object(self.gui, "getMainWindow", return_value=window, create=True):
            manager = self.shortcuts.Shortcuts(None)
            manager.entries = [e for e in self.shortcuts.TABLE if e.cmd == "NXStyle_Refresh"]
            try:
                manager.apply()
                self.assertEqual([s.toString() for s in nx_refresh.shortcuts()], ["F5"])
                self.assertEqual([s.toString() for s in std_refresh.shortcuts()], ["Ctrl+R"])
                self.assertEqual(stray.shortcuts(), [])
                self.assertEqual(manager.commands.get("Ctrl+R"), "Std_Refresh")
                self.assertEqual(manager.shortcuts_for("Std_Refresh"), ["Ctrl+R"])
                # a later workbench reload must not strip Ctrl+R from Std_Refresh
                manager.reapply()
                self.assertEqual([s.toString() for s in std_refresh.shortcuts()], ["Ctrl+R"])
            finally:
                self.app.removeEventFilter(manager.gate)
                manager.disconnect_guards()

    def test_recompute_moves_to_ctrl_r_on_windows(self):
        self.check(["F5"])                  # Qt's Refresh key on Windows, FreeCAD's only binding there

    def test_recompute_keeps_ctrl_r_where_it_had_both(self):
        self.check(["F5", "Ctrl+R"])


if __name__ == "__main__":
    unittest.main()
