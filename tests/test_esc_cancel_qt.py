# SPDX-License-Identifier: LGPL-2.1-or-later
"""Esc in Extrude and Revolve (controller.py): one cancel per press, and none of it reaches FreeCAD's recompute."""
import importlib
import types
import unittest
from unittest.mock import patch

import test_finder_qt as fixture

QtCore = fixture.QtCore
QtGui, QtWidgets = getattr(fixture, "QtGui", None), getattr(fixture, "QtWidgets", None)


def recorder():
    """An event filter that notes the keys it sees: the view, or FreeCAD's progress bar during a recompute."""
    class Keys(QtCore.QObject):
        def __init__(self):
            super().__init__()
            self.seen = []

        def eventFilter(self, _obj, ev):
            if ev.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                self.seen.append((ev.type(), ev.key()))
            return False
    return Keys()


@unittest.skipIf(QtCore is None, "PySide6 required for key event checks")
class EscCancelQt(unittest.TestCase):
    setUpClass = classmethod(fixture.FinderQt.setUpClass.__func__)
    tearDownClass = classmethod(fixture.FinderQt.tearDownClass.__func__)

    def setUp(self):
        self.controller = importlib.import_module(self.package_name + ".controller")
        self.widget = QtWidgets.QWidget()
        self.addCleanup(self.widget.deleteLater)

    def send(self, kind, key):
        ev = QtGui.QKeyEvent(kind, key, QtCore.Qt.NoModifier)
        self.app.sendEvent(self.widget, ev)

    def click(self, key):
        self.send(QtCore.QEvent.KeyPress, key)
        self.send(QtCore.QEvent.KeyRelease, key)

    def filter(self, stage="parameterize"):
        cancels = []
        ctl = types.SimpleNamespace(cancel=lambda: cancels.append(1), session=types.SimpleNamespace(
            stage=stage, swapping=False, filtered=[self.app]))
        flt = self.controller._CancelFilter(ctl)
        view = recorder()
        for f in (view, flt):                                # the last one installed sees an event first
            self.app.installEventFilter(f)
            self.addCleanup(self.app.removeEventFilter, f)
        return view, cancels

    def test_press_and_release_of_esc_are_both_claimed_and_cancel_once(self):
        view, cancels = self.filter()
        self.click(QtCore.Qt.Key_Escape)
        self.app.processEvents()
        self.assertEqual(view.seen, [])                      # FreeCAD's view answers a release with an Esc of its own
        self.assertEqual(cancels, [1])

    def test_other_keys_and_a_command_without_its_panel_are_left_alone(self):
        view, cancels = self.filter()
        self.click(QtCore.Qt.Key_A)
        self.assertEqual(len(view.seen), 2)
        view, cancels = self.filter(stage="select")
        self.click(QtCore.Qt.Key_Escape)
        self.app.processEvents()
        self.assertEqual(cancels, [])
        self.assertIn((QtCore.QEvent.KeyRelease, QtCore.Qt.Key_Escape), view.seen)

    def test_cancel_finishes_once_when_the_poll_finished_it_while_the_panel_closed(self):
        ctl, ends = self.controller.Controller(), []

        def finish():
            ends.append(ctl.session.stage)                   # AttributeError on a session that has ended
            ctl.session = None
        for polled in (False, True):
            ctl.session = types.SimpleNamespace(stage="parameterize", swapping=False)
            with patch.multiple(ctl, _remove_box=lambda: None, _abort=lambda: None, _finish=finish,
                                _close_panel=finish if polled else lambda: None):
                ctl.cancel()
        self.assertEqual(ends, ["parameterize"] * 2)

    def test_recompute_of_a_cancel_never_sees_esc(self):
        bar, calls = recorder(), []

        class Progress:                                      # as FreeCAD's: its bar's filter goes in when it starts
            def start(_self, _text, _steps):
                calls.append("start")
                self.app.installEventFilter(bar)

            def stop(_self):
                calls.append("stop")
                self.app.removeEventFilter(bar)

        base = types.SimpleNamespace(ProgressIndicator=Progress)
        with patch.object(self.controller.App, "Base", base, create=True):
            with self.assertRaises(RuntimeError):
                with self.controller._EscHeldOff():
                    self.click(QtCore.Qt.Key_Escape)
                    self.click(QtCore.Qt.Key_A)
                    raise RuntimeError("the recompute failed")
        self.assertEqual([k for _t, k in bar.seen], [QtCore.Qt.Key_A] * 2)
        self.assertEqual(calls, ["start", "stop"])
        after = recorder()                                   # and Esc works again
        self.app.installEventFilter(after)
        self.addCleanup(self.app.removeEventFilter, after)
        self.click(QtCore.Qt.Key_Escape)
        self.assertEqual(len(after.seen), 2)


if __name__ == "__main__":
    unittest.main()
