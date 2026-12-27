# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 9 shell polish in real offscreen Qt: Customise dialog (QAT, ribbon, keyboard
conflicts, roles, theme), Measure dialog keep/units, Clip Section dialog, dark icons.
Falsifies on the tranche 8 tree: none of these dialogs or the dark variant existed."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
from nxstyle import customize_core as core  # noqa: E402
from nxstyle import theme  # noqa: E402

TABS = [
    {"name": "Home", "groups": [
        {"name": "Feature", "items": [{"cmd": "NXStyle_Extrude", "label": "Extrude"},
                                      {"dropdown": "More", "items": [{"cmd": "NXStyle_Block"}]}]},
        {"name": "Pattern", "items": [{"cmd": "NXStyle_PatternFeature", "label": "Pattern"}]}]},
    {"name": "Curve", "groups": [{"name": "Curve", "items": [{"cmd": "Part_Primitives"}]}]},
    {"name": "Application", "groups": []},
]
ENTRIES = [("Extrude", "X", "doc"), ("Fit", "Ctrl+F", "doc"), ("Profile", "Z", "sketch")]


@unittest.skipIf(QtCore is None, "PySide6 required; exercised by the qt CI job")
class ShellPolishQt(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        qt_stub = types.SimpleNamespace(
            QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets, Qt=QtCore.Qt,
            QAction=QtGui.QAction,
            exec_menu=lambda menu, at: menu.exec(at),
            exec_dialog=lambda dlg: dlg.exec())
        self.modules = patch.dict(sys.modules, {"nxstyle.qt": qt_stub})
        self.modules.start()
        for name in ("nxstyle.customize_ui", "nxstyle.measure_ui", "nxstyle.clip_ui"):
            sys.modules.pop(name, None)
        from nxstyle import clip_ui, customize_ui, measure_ui
        self.customize_ui, self.measure_ui, self.clip_ui = customize_ui, measure_ui, clip_ui
        self.folder = tempfile.TemporaryDirectory()
        self.store = core.ShellStore(self.folder.name)
        self.calls = []
        self.dlg = customize_ui.CustomizeDialog(
            self.store,
            commands=[("NXStyle_Extrude", "Extrude"), ("Std_Save", "Save")],
            ribbon_tabs=TABS, app_id="modeling", shortcut_entries=ENTRIES,
            callbacks={
                "qat_changed": lambda: self.calls.append("qat"),
                "ribbon_changed": lambda: self.calls.append("ribbon"),
                "shortcuts_changed": lambda: self.calls.append("keys"),
                "role_applied": lambda name, role: self.calls.append(("role", name)),
                "theme_changed": lambda mode: self.calls.append(("theme", mode)),
                "current_layout": lambda: {"application": "modeling", "first_tab": "Home",
                                           "hidden_tabs": ["Curve"], "navigator": "part",
                                           "qat": ["Std_Save"]},
            })

    def tearDown(self):
        self.dlg.close()
        self.dlg.deleteLater()
        theme.set_variant("light")
        self.modules.stop()
        self.folder.cleanup()

    def test_qat_add_remove_reorder_persists(self):
        dlg = self.dlg
        dlg.qat_available.setCurrentRow(0)                    # Extrude
        dlg._qat_add()
        self.assertEqual(self.store.qat[-1], "NXStyle_Extrude")
        self.assertIn("qat", self.calls)
        dlg._qat_move(-1)
        self.assertEqual(self.store.qat[-2], "NXStyle_Extrude")
        dlg.qat_list.setCurrentRow(len(self.store.qat) - 2)
        dlg._qat_remove()
        self.assertNotIn("NXStyle_Extrude", self.store.qat)
        self.assertEqual(core.ShellStore(self.folder.name).qat, self.store.qat)

    def test_ribbon_hide_and_reorder_persists(self):
        dlg = self.dlg
        root = dlg.ribbon_tree.invisibleRootItem()
        curve = root.child(1)
        self.assertEqual(curve.text(0), "Curve")
        curve.setCheckState(0, QtCore.Qt.Unchecked)           # itemChanged -> store + callback
        self.assertEqual(self.store.ribbon_customisation("modeling")["hidden_tabs"], ["Curve"])
        self.assertIn("ribbon", self.calls)
        home = root.child(0)
        dlg.ribbon_tree.setCurrentItem(home)
        dlg._ribbon_move(1)
        self.assertEqual(self.store.ribbon_customisation("modeling")["tab_order"][0], "Curve")
        # Application cannot be unchecked
        app_item = root.child(2)
        self.assertFalse(app_item.flags() & QtCore.Qt.ItemIsUserCheckable)

    def test_keyboard_conflict_refused_and_rebind_saved(self):
        dlg = self.dlg
        fit = dlg.key_editors["Fit"]
        fit.setKeySequence(QtGui.QKeySequence("X"))           # Extrude's key, same context
        dlg._key_edited("Fit", fit)
        self.assertIn("Refused", dlg.key_status.text())
        self.assertIn("Extrude", dlg.key_status.text())
        self.assertEqual(self.store.shortcut_overrides, {})
        self.assertEqual(fit.keySequence().toString(), "Ctrl+F")
        fit.setKeySequence(QtGui.QKeySequence("Ctrl+Shift+F"))
        dlg._key_edited("Fit", fit)
        self.assertEqual(self.store.shortcut_overrides, {"Fit": "Ctrl+Shift+F"})
        self.assertIn("keys", self.calls)

    def test_roles_apply_save_export_import(self):
        dlg = self.dlg
        dlg._fill_roles("PMI")
        dlg._role_apply()
        self.assertEqual(self.store.active_role, "PMI")
        self.assertIn(("role", "PMI"), self.calls)
        dlg.role_name.setText("Mine")
        dlg._role_save()
        self.assertEqual(self.store.role("Mine")["hidden_tabs"], ["Curve"])
        dlg._fill_roles("Mine")
        path = os.path.join(self.folder.name, "mine.json")
        self.assertTrue(dlg.export_role_to(path))
        self.store.delete_role("Mine")
        self.assertEqual(dlg.import_role_from(path), "Mine")
        self.assertIn("Mine", self.store.roles())

    def test_theme_toggle_persists_and_stylesheet_darkens(self):
        dlg = self.dlg
        dlg.theme_buttons["dark"].setChecked(True)
        self.assertEqual(self.store.theme_mode, "dark")
        self.assertIn(("theme", "dark"), self.calls)
        theme.set_variant("dark")
        self.assertIn(theme.DARK["panel"], theme.stylesheet("nx_theme.qss"))
        self.assertIn(theme.DARK["chrome"], theme.stylesheet("ribbon.qss"))

    def test_qat_edits_the_list_an_active_role_shows(self):
        dlg = self.dlg
        dlg._fill_roles("Essentials")
        dlg._role_apply()
        shipped = list(core.DEFAULT_ROLES["Essentials"]["qat"])
        self.assertEqual(dlg.qat_list.count(), len(shipped))
        dlg.qat_available.setCurrentRow(0)                    # Extrude
        dlg._qat_add()
        self.assertEqual(self.store.effective_qat, shipped + ["NXStyle_Extrude"])
        self.assertEqual(core.ShellStore(self.folder.name).effective_qat,
                         shipped + ["NXStyle_Extrude"])
        self.assertEqual(self.store.qat, list(core.DEFAULT_QAT))   # the own list is untouched
        dlg.qat_list.setCurrentRow(0)
        dlg._qat_remove()
        self.assertNotIn(shipped[0], self.store.effective_qat)
        dlg._qat_reset()
        self.assertEqual(self.store.effective_qat, shipped)
        self.assertNotIn("Essentials", self.store.data["roles"])

    def test_reset_all_keeps_the_saved_roles(self):
        self.store.save_role("Mine", {"application": "modeling"})
        self.store.set_active_role("Mine")
        self.dlg._reset_all()
        self.assertIn("Mine", self.store.data["roles"])
        self.assertEqual(self.store.active_role, "")

    def _overwrite(self, answer, act):
        """act with every question answered; returns how many were asked."""
        asked = []
        reply = QtWidgets.QMessageBox.Yes if answer else QtWidgets.QMessageBox.No
        with patch.object(QtWidgets.QMessageBox, "question", lambda *a, **k: asked.append(a) or reply):
            act()
        return len(asked)

    def test_saving_or_importing_over_a_role_asks_first(self):
        kept = {"application": "drafting", "first_tab": "Curve"}
        self.store.save_role("Mine", kept)
        before = self.store.role("Mine")
        path = os.path.join(self.folder.name, "in.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(core.export_role("Mine", core.clean_role({"application": "modeling"})))
        self.dlg.role_name.setText("Mine")
        self.assertEqual(self._overwrite(False, self.dlg._role_save), 1)
        self.assertEqual(self.store.role("Mine"), before)
        self.assertEqual(self._overwrite(False, lambda: self.dlg.import_role_from(path)), 1)
        self.assertEqual(self.store.role("Mine"), before)
        self.assertEqual(self._overwrite(True, lambda: self.dlg.import_role_from(path)), 1)
        self.assertEqual(self.store.role("Mine")["application"], "modeling")
        self.dlg.role_name.setText("Brand new")
        self.assertEqual(self._overwrite(False, self.dlg._role_save), 0)
        self.assertIn("Brand new", self.store.data["roles"])

    def test_a_moved_tab_stays_moved_after_the_next_change(self):
        tree = self.dlg.ribbon_tree
        tabs = lambda: [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
        tree.setCurrentItem(tree.topLevelItem(1))
        self.dlg._ribbon_move(-1)
        self.dlg.close()
        again = self.customize_ui.CustomizeDialog(self.store, ribbon_tabs=TABS, app_id="modeling")
        self.addCleanup(again.deleteLater)
        tree = again.ribbon_tree
        self.assertEqual(tabs()[:2], ["Curve", "Home"])
        tree.topLevelItem(1).child(0).setCheckState(0, QtCore.Qt.Unchecked)     # a next tick
        self.assertEqual(self.store.ribbon_customisation("modeling")["tab_order"][:2], ["Curve", "Home"])

    def test_theme_tab_shows_the_settings_default_and_reset_keeps_it(self):
        dlg = self.customize_ui.CustomizeDialog(
            self.store, theme_default="dark",
            callbacks={"theme_changed": lambda mode: self.calls.append(("theme", mode))})
        self.addCleanup(dlg.deleteLater)
        self.assertTrue(dlg.theme_buttons["dark"].isChecked())
        dlg.theme_buttons["light"].setChecked(True)
        dlg._reset_all()
        self.assertTrue(dlg.theme_buttons["dark"].isChecked())
        self.assertEqual(self.store.theme_mode, "")           # nxstyle.json decides again

    def test_closing_the_clip_dialog_removes_its_section(self):
        removed = []
        for applied in (True, False):
            dlg = self.clip_ui.ClipSectionDialog(on_apply=lambda *a: None,
                                                 on_clear=lambda: removed.append(1))
            dlg.show()
            if applied:
                dlg.apply_now()
            dlg.close()
            dlg.deleteLater()
        self.assertEqual(removed, [1])          # an unused dialog leaves the view alone

    def test_measure_dialog_keep_and_units(self):
        rows = iter([[("Distance", 25.4, "mm")], [("Angle", 90.0, "°")]])
        dlg = self.measure_ui.MeasureDialog(on_measure=lambda: next(rows))
        dlg.measure_now()
        self.assertIn("25.400 mm", dlg.result_text())
        dlg.keep.setChecked(True)
        dlg.measure_now()
        self.assertIn("Distance", dlg.result_text())
        self.assertIn("Angle: 90.000 °", dlg.result_text())
        dlg.units.setCurrentIndex(1)                          # inch
        self.assertIn("1.000 in", dlg.result_text())
        dlg.clear()
        self.assertEqual(dlg.result_text(), "")
        dlg.close()

    def test_clip_dialog_plane_and_face_refusal(self):
        applied = []
        dlg = self.clip_ui.ClipSectionDialog(
            on_apply=lambda *a: applied.append(a), on_clear=lambda: applied.append("clear"),
            face_plane=lambda: None)
        dlg.source.setCurrentIndex(0)                         # XY
        dlg.offset.setValue(10)
        self.assertTrue(dlg.apply_now())
        self.assertEqual(applied[0][:2], ((0.0, 0.0, 10.0), (0.0, 0.0, 1.0)))
        self.assertEqual(applied[0][2:], (True, True))        # cap + curves default on
        dlg.source.setCurrentIndex(3)                         # selected face, none selected
        self.assertFalse(dlg.apply_now())
        self.assertIn("planar face", dlg.status.text())
        dlg._remove()
        self.assertEqual(applied[-1], "clear")
        dlg.close()

    def test_dark_icon_variant_differs_and_renders(self):
        from nxstyle import icon_theme
        with patch.object(icon_theme, "enabled", return_value=True):
            theme.set_variant("light")
            light = icon_theme.icon("NXStyle_Extrude", None)
            theme.set_variant("dark")
            dark = icon_theme.icon("NXStyle_Extrude", None)
            self.assertIsNotNone(light)
            self.assertIsNotNone(dark)
            self.assertNotEqual(light.cacheKey(), dark.cacheKey())
            self.assertFalse(dark.pixmap(24, 24).isNull())


if __name__ == "__main__":
    unittest.main()
