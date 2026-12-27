# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for NXStyle's Part Navigator; the host is a fake adapter.

Tranche 3 of the NX parity programme. Covers the timeline tree with status marks
and rollback bar, Dependencies/Details panels, selection sync both ways, the MB3
action set, Make Current, suppress, rename, delete with dependents warning, and
drag-reorder (handle_drop, the drop event's target). Real-host operations are
pinned in tests/fc_expressions.py. Falsifies on the pre-tranche tree
(navigator_ui did not exist).
"""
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
PKG = "_nxstyle_navigator_qt"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_navigator_core import make_doc  # noqa: E402


class FakeAdapter:
    def __init__(self, doc):
        self.doc = doc
        self.selected = []
        self.edited = []
        self.confirm_answer = True
        self.confirm_texts = []
        self.rename_answer = ("Renamed", True)
        self.observer_callback = None

    def active_document(self):
        return self.doc

    def selected_names(self, doc):
        return list(self.selected)

    def select(self, doc, name):
        self.selected = [name] if name else []

    def edit_parameters(self, doc, name):
        self.edited.append(name)
        return True

    def icon_for(self, obj):
        return None

    def confirm(self, title, text):
        self.confirm_texts.append((title, text))
        return self.confirm_answer

    def prompt_rename(self, label):
        return self.rename_answer

    def observe(self, callback):
        self.observer_callback = callback
        return object()

    def unobserve(self, observer):
        pass


@unittest.skipIf(QtCore is None, "PySide6 required for Part Navigator checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.host = mock.patch.dict(sys.modules, {PKG: package, "PySide": wrapper})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".navigator_ui")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def setUp(self):
        self.doc, self.body, self.pad, self.boss, self.sheet = make_doc()
        self.adapter = FakeAdapter(self.doc)
        self.nav = self.ui.PartNavigator(adapter=self.adapter)

    def tearDown(self):
        self.nav.deleteLater()

    def rows(self):
        out = []

        def walk(item, depth=0):
            out.append((depth, item.text(0), item.text(1), item.text(2),
                        item.data(0, QtCore.Qt.UserRole)))
            for i in range(item.childCount()):
                walk(item.child(i), depth + 1)
        for i in range(self.nav.tree.topLevelItemCount()):
            walk(self.nav.tree.topLevelItem(i))
        return out

    def select(self, name):
        self.nav.tree.setCurrentItem(self.nav._items[name])

    def test_timeline_with_rollback_bar_and_other_objects(self):
        rows = self.rows()
        names = [r[4] for r in rows]
        self.assertEqual(names, ["Body", "Sketch", "Pad", "Sketch2", "Boss",
                                 "__rollback__Body", "", "Expressions"])
        boss = next(r for r in rows if r[4] == "Boss")
        self.assertEqual(boss[2], "Extrude")
        self.assertIn("Current", boss[3])
        self.assertIn("Work part: Doc", self.nav.status.text())

    def test_panel_shrinks_so_it_does_not_hold_up_the_window_height(self):
        # its 300 px minimum kept the window at 550 px: no fit at 1366x768 and 125-200 %, no auto-minimise
        self.assertLess(self.nav.minimumSizeHint().height(), 160)

    def test_suppressed_struck_through_failed_red(self):
        self.boss.Suppressed = True
        self.pad.State = ["Invalid"]
        self.nav.refresh(force=True)
        boss_item, pad_item = self.nav._items["Boss"], self.nav._items["Pad"]
        self.assertTrue(boss_item.font(0).strikeOut())
        self.assertEqual(pad_item.foreground(0).color().name(), "#c62828")
        self.assertIn("Failed: 1", self.nav.status.text())

    def test_selection_sync_both_ways(self):
        self.select("Pad")
        self.assertEqual(self.adapter.selected, ["Pad"])
        # host selection changes (graphics pick) move the tree highlight
        self.adapter.selected = ["Boss"]
        self.nav._sync_selection()
        self.assertEqual(self.nav._selected_name(), "Boss")

    def test_dependencies_and_details_panels(self):
        self.select("Pad")
        dep_texts = []
        it = QtWidgets.QTreeWidgetItemIterator(self.nav.deps)
        while it.value():
            dep_texts.append(it.value().text(0))
            it += 1
        self.assertTrue(any(t.startswith("Parents (1)") for t in dep_texts), dep_texts)
        self.assertTrue(any(t.startswith("Children (1)") for t in dep_texts), dep_texts)
        details = [self.nav.details.topLevelItem(i).text(0)
                   for i in range(self.nav.details.topLevelItemCount())]
        self.assertIn("Length", details)
        self.assertIn("Suppressed", details)

    def test_double_click_edits_parameters(self):
        self.nav._double_clicked(self.nav._items["Boss"])
        self.assertEqual(self.adapter.edited, ["Boss"])

    def test_context_actions_for_feature(self):
        self.select("Pad")
        labels = [a[0] for a in self.nav.context_actions()]
        self.assertEqual(labels, ["Edit Parameters", "Edit with Rollback", "Suppress",
                                  "Make Current", "Rename", "Delete…"])
        self.select("Boss")
        actions = {a[0]: a for a in self.nav.context_actions()}
        self.assertFalse(actions["Make Current"][1])       # already current, reason given
        self.assertIn("already", actions["Make Current"][2])
        self.assertFalse(actions["Edit with Rollback"][1])

    def test_make_current_moves_rollback_bar(self):
        self.select("Pad")
        self.assertTrue(self.nav.make_current_selected())
        self.assertIs(self.body.Tip, self.pad)
        names = [r[4] for r in self.rows()]
        self.assertLess(names.index("__rollback__Body"), names.index("Boss"))
        boss = next(r for r in self.rows() if r[4] == "Boss")
        self.assertEqual(boss[3], "Rolled back")

    def test_drag_reorder_and_rollback_drag(self):
        ok, problem = self.nav.handle_drop("Boss", "Pad", after=False)
        self.assertTrue(ok, problem)
        self.assertEqual([o.Name for o in self.body.Group],
                         ["Sketch2", "Boss", "Sketch", "Pad"])
        ok, problem = self.nav.handle_drop("__rollback__Body", "Pad", after=True)
        self.assertTrue(ok, problem)
        self.assertIs(self.body.Tip, self.pad)

    def test_drag_sketch_refused_with_reason(self):
        ok, problem = self.nav.handle_drop("Sketch", "Boss", after=True)
        self.assertFalse(ok)
        self.assertIn("only solid features", problem)

    def test_rollback_bar_can_be_dragged_with_the_mouse(self):
        tree = self.nav.tree
        tree.resize(400, 300)
        tree.show()
        self.app.processEvents()
        bar = next(tree.topLevelItem(0).child(i)
                   for i in range(tree.topLevelItem(0).childCount())
                   if tree.topLevelItem(0).child(i).data(0, QtCore.Qt.UserRole)
                   .startswith("__rollback__"))
        started = []

        def start_drag(_actions):
            started.append(tree.currentItem())
            tree.setState(QtWidgets.QAbstractItemView.NoState)

        tree.startDrag = start_drag
        viewport = tree.viewport()
        at = tree.visualItemRect(bar).center()

        def send(kind, pos, button, buttons):
            QtWidgets.QApplication.sendEvent(viewport, QtGui.QMouseEvent(
                kind, QtCore.QPointF(pos), QtCore.QPointF(viewport.mapToGlobal(pos)),
                button, buttons, QtCore.Qt.NoModifier))

        send(QtCore.QEvent.MouseButtonPress, at, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton)
        # the timer refresh between press and move must not take the bar away
        self.adapter.selected = ["Boss"]
        self.nav.refresh()
        for dy in (5, 20, 40):
            send(QtCore.QEvent.MouseMove, at - QtCore.QPoint(0, dy), QtCore.Qt.NoButton,
                 QtCore.Qt.LeftButton)
        self.assertEqual(started, [bar])

    def test_details_follow_a_changed_value_without_a_forced_refresh(self):
        def value():
            return next(self.nav.details.topLevelItem(i).text(1)
                        for i in range(self.nav.details.topLevelItemCount())
                        if self.nav.details.topLevelItem(i).text(0) == "Length")

        self.select("Pad")
        before = value()
        self.pad.Length = 33.0
        self.nav.refresh()
        self.assertNotEqual(value(), before)
        self.assertIn("33", value())

    def test_a_row_the_filter_refuses_keeps_its_menu(self):
        """The Type Filter keeps the row out of the selection, not out of reach of MB3."""
        self.adapter.selected = ["Boss"]
        self.nav.refresh(force=True)
        self.adapter.selection_refusal = lambda _doc, name: "Cannot select Pad: a feature" if name == "Pad" else ""
        self.select("Pad")
        self.assertEqual(self.adapter.selected, ["Boss"], "nothing new is selected")
        self.assertIn("Cannot select Pad", self.nav.status.text())
        self.nav.refresh()                        # the timer's tick must not move the row away either
        labels = [label for label, _on, _why, _call in self.nav.context_actions()]
        for wanted in ("Suppress", "Make Current", "Rename"):
            self.assertIn(wanted, labels)
        self.assertEqual(self.nav._selected_name(), "Pad")
        self.adapter.selected = ["Sketch"]        # a new pick elsewhere is followed again
        self.nav.refresh()
        self.assertEqual(self.nav._selected_name(), "Sketch")

    def test_disabled_reasons_show_as_menu_tooltips(self):
        self.select("Boss")
        seen = []
        with mock.patch.object(self.ui, "exec_menu",
                               lambda menu, _pos: seen.append(
                                   (menu.toolTipsVisible(),
                                    [a.toolTip() for a in menu.actions()]))):
            self.nav._context_menu(QtCore.QPoint(-1, -1))
        visible, tips = seen[0]
        self.assertTrue(visible)
        self.assertIn("already the current feature", tips)

    def test_suppress_and_rename(self):
        self.select("Boss")
        self.assertTrue(self.nav.toggle_suppress_selected())
        self.assertTrue(self.boss.Suppressed)
        self.assertTrue(self.nav.rename_selected())
        self.assertEqual(self.boss.Label, "Renamed")

    def test_delete_warns_about_dependents(self):
        pattern = self.doc.getObject("Boss")
        pattern.InList = [self.body]
        self.pad.InList = [self.body, self.boss]
        # a pattern originals-style dependent beyond the chain
        from test_navigator_core import FakeFeature
        pat = FakeFeature("Pattern", "PartDesign::LinearPattern")
        pat.Document = self.doc
        self.doc.Objects.append(pat)
        self.pad.InList.append(pat)
        self.select("Pad")
        self.assertTrue(self.nav.delete_selected())
        title, text = self.adapter.confirm_texts[-1]
        self.assertIn("Pattern", text)
        self.assertIsNone(self.doc.getObject("Pad"))
        self.assertIsNone(self.boss.BaseFeature)           # chain repaired

    def test_delete_declined_keeps_feature(self):
        self.adapter.confirm_answer = False
        self.select("Boss")
        self.assertFalse(self.nav.delete_selected())
        self.assertIsNotNone(self.doc.getObject("Boss"))

    def test_not_offered_named(self):
        note = self.nav.findChild(QtWidgets.QLabel, "nxNavNotOffered")
        # tranche 6 built the Assembly/Constraint Navigators: no longer not-offered
        self.assertNotIn("Assembly / Constraint Navigator", note.text())
        self.assertIn("Reference sets", note.text())


if __name__ == "__main__":
    unittest.main()
