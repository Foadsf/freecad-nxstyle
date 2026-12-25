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
            stage=stage, swapping=False, filtered=[self.app], box=None, anchor=self.widget))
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

    def test_esc_in_a_text_field_outside_the_panel_is_the_fields_press_and_release(self):
        view, cancels = self.filter()
        outside, inside = QtWidgets.QLineEdit(), QtWidgets.QLineEdit(self.widget)
        self.addCleanup(outside.deleteLater)
        for field, reach, count in ((inside, [], 1), (outside, [QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease], 1)):
            for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
                self.app.sendEvent(field, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
            self.app.processEvents()
            self.assertEqual([kind for kind, _key in view.seen], reach)
            self.assertEqual(len(cancels), count)                    # only Esc in the panel's own field is Cancel

    def test_abort_holds_esc_off_also_when_the_open_transaction_is_not_ours(self):
        held, steps = [], []

        class HeldOff:
            def __enter__(self):
                held.append(1)

            def __exit__(self, *_exc):
                held.pop()
        for ours in (True, False):
            ctl = self.controller.Controller()
            ctl.session = types.SimpleNamespace(error=None, doc=types.SimpleNamespace(
                recompute=lambda: steps.append(len(held))))
            with patch.object(self.controller.App, "getActiveTransaction", lambda: ("Extrude", 1), create=True), \
                    patch.object(self.controller, "_EscHeldOff", HeldOff), \
                    patch.object(ctl, "_close_own_transaction", lambda _s, _abort, ours=ours: ours):
                ctl._abort()
            self.assertEqual(ctl.session.error is None, ours)        # another command's transaction is left alone
        self.assertEqual(steps, [1, 1])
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
