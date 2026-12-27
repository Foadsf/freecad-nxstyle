# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 9 shell customisation model: QAT, ribbon differences, shortcut rebinding,
roles and their persistence. Falsifies on the tranche 8 tree (customize_core absent)."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import customize_core as core  # noqa: E402

TABS = [
    {"name": "Home", "groups": [
        {"name": "Feature", "items": [{"cmd": "NXStyle_Extrude", "label": "Extrude"},
                                      {"dropdown": "More", "items": [{"cmd": "NXStyle_Block"}]},
                                      {"cmd": ["NXStyle_Hole", "PartDesign_Hole"], "label": "Hole"}]},
        {"name": "Pattern", "items": [{"cmd": "NXStyle_PatternFeature"}]}]},
    {"name": "Curve", "groups": [{"name": "Curve", "items": [{"cmd": "Part_Primitives"}]}]},
    {"name": "Application", "groups": []},
]


class Qat(unittest.TestCase):
    def test_add_remove_move(self):
        qat = core.qat_add(core.DEFAULT_QAT, "NXStyle_Extrude")
        self.assertEqual(qat[-1], "NXStyle_Extrude")
        self.assertEqual(core.qat_add(qat, "NXStyle_Extrude"), qat)      # no duplicates
        self.assertNotIn("Std_Cut", core.qat_remove(qat, "Std_Cut"))
        moved = core.qat_move(qat, "NXStyle_Extrude", -1)
        self.assertEqual(moved[-2], "NXStyle_Extrude")
        self.assertEqual(core.qat_move(qat, qat[0], -1), qat)            # at the end: no-op
        self.assertEqual(core.qat_move(qat, "Nope", 1), qat)


class RibbonCustomisation(unittest.TestCase):
    def test_hidden_and_order_applied(self):
        custom = {"hidden_tabs": ["Curve"], "tab_order": ["Application", "Home"],
                  "hidden_groups": ["Home/Pattern"], "hidden_commands": ["dropdown:More"],
                  "command_order": {"Home/Feature": ["NXStyle_Hole|PartDesign_Hole",
                                                     "NXStyle_Extrude"]}}
        out = core.apply_ribbon_customisation(TABS, custom)
        self.assertEqual([t["name"] for t in out], ["Application", "Home"])
        feature = out[1]["groups"][0]
        self.assertEqual([core.item_key(i) for i in feature["items"]],
                         ["NXStyle_Hole|PartDesign_Hole", "NXStyle_Extrude"])
        self.assertEqual(len(out[1]["groups"]), 1)

    def test_application_tab_cannot_be_hidden(self):
        out = core.apply_ribbon_customisation(TABS, {"hidden_tabs": ["Application", "Curve"]})
        self.assertIn("Application", [t["name"] for t in out])

    def test_new_default_items_still_appear(self):
        # an old order must not freeze out a command a later NXStyle adds
        custom = {"command_order": {"Home/Feature": ["NXStyle_Extrude"]}}
        out = core.apply_ribbon_customisation(TABS, custom)
        keys = [core.item_key(i) for i in out[0]["groups"][0]["items"]]
        self.assertEqual(keys[0], "NXStyle_Extrude")
        self.assertEqual(set(keys), {"NXStyle_Extrude", "dropdown:More",
                                     "NXStyle_Hole|PartDesign_Hole"})

    def test_garbage_customisation_is_ignored(self):
        self.assertEqual(core.clean_ribbon_customisation("nope"), {})
        self.assertEqual(core.clean_ribbon_customisation(
            {"hidden_tabs": ["Curve", 3], "group_order": {"Home": "x"}}),
            {"hidden_tabs": ["Curve"], "group_order": {}})


class Shortcuts(unittest.TestCase):
    ENTRIES = [("Extrude", "X", "doc"), ("Profile", "Z", "sketch"),
               ("Finder", "Alt+Q", "global"), ("Fit", "Ctrl+F", "doc")]

    def test_normalize(self):
        self.assertEqual(core.normalize_key("shift+ctrl+x"), "Ctrl+Shift+X")
        self.assertEqual(core.normalize_key("f4"), "F4")
        self.assertEqual(core.normalize_key(""), "")
        self.assertIsNone(core.normalize_key("Ctrl+Q,Ctrl+W"))   # chords not offered
        self.assertIsNone(core.normalize_key("Ctrl+"))

    def test_conflict_same_context_and_global(self):
        self.assertEqual(core.key_conflicts(self.ENTRIES, {"Fit": "X"}),
                         [("X", ["Extrude", "Fit"])])
        self.assertEqual(core.key_conflicts(self.ENTRIES, {"Profile": "Alt+Q"}),
                         [("Alt+Q", ["Profile", "Finder"])])
        # a sketch key may share with a document key (NX does this)
        self.assertEqual(core.key_conflicts(self.ENTRIES, {"Profile": "X"}), [])
        # unbinding never conflicts
        self.assertEqual(core.key_conflicts(self.ENTRIES, {"Extrude": "", "Fit": "X"}), [])

    def test_effective_keys(self):
        keys = core.effective_keys(self.ENTRIES, {"Extrude": "ctrl+shift+e", "Fit": ""})
        self.assertEqual(keys["Extrude"], "Ctrl+Shift+E")
        self.assertEqual(keys["Fit"], "")
        self.assertEqual(keys["Profile"], "Z")


class Roles(unittest.TestCase):
    def test_shipped_roles(self):
        for name in ("Modeling", "Assembly", "Drafting", "PMI", "Essentials"):
            self.assertIn(name, core.DEFAULT_ROLES)
        self.assertEqual(core.DEFAULT_ROLES["PMI"]["first_tab"], "PMI")
        self.assertNotIn("Application", core.DEFAULT_ROLES["Essentials"]["hidden_tabs"])

    def test_export_import_round_trip(self):
        text = core.export_role("Mine", {"application": "modeling", "first_tab": "PMI",
                                         "hidden_tabs": ["Curve", "Application"],
                                         "navigator": "assembly", "qat": ["Std_Save"]})
        name, role = core.import_role(text)
        self.assertEqual(name, "Mine")
        self.assertEqual(role["hidden_tabs"], ["Curve"])       # Application stripped
        self.assertEqual(role["qat"], ["Std_Save"])

    def test_import_refuses_other_files(self):
        for bad in ("not json", "{}", json.dumps({"kind": "nxstyle-role", "version": 99,
                                                  "name": "X", "role": {"application": "m"}}),
                    json.dumps({"kind": "nxstyle-role", "version": 1, "name": "",
                                "role": {"application": "m"}})):
            with self.assertRaises(ValueError):
                core.import_role(bad)


class Store(unittest.TestCase):
    def test_persistence_round_trip(self):
        with tempfile.TemporaryDirectory() as folder:
            store = core.ShellStore(folder)
            self.assertEqual(store.qat, core.DEFAULT_QAT)
            store.set_qat(["Std_Save", "NXStyle_Extrude"])
            store.set_ribbon_customisation("modeling", {"hidden_tabs": ["Curve"]})
            store.set_shortcut_overrides({"Extrude": "ctrl+shift+e"})
            store.save_role("Mine", {"application": "modeling", "first_tab": "Home",
                                     "hidden_tabs": [], "navigator": "part", "qat": None})
            store.set_active_role("Mine")
            store.set_theme_mode("dark")
            again = core.ShellStore(folder)
            self.assertEqual(again.qat, ["Std_Save", "NXStyle_Extrude"])
            self.assertEqual(again.ribbon_customisation("modeling"), {"hidden_tabs": ["Curve"]})
            self.assertEqual(again.shortcut_overrides, {"Extrude": "Ctrl+Shift+E"})
            self.assertEqual(again.active_role, "Mine")
            self.assertEqual(again.theme_mode, "dark")
            self.assertIn("Mine", again.roles())
            # deleting a user role brings a shipped role of the same name back
            again.save_role("PMI", {"application": "drafting", "first_tab": "",
                                    "hidden_tabs": [], "navigator": "part", "qat": None})
            self.assertEqual(again.role("PMI")["application"], "drafting")
            self.assertTrue(again.delete_role("PMI"))
            self.assertEqual(again.role("PMI")["application"], "modeling")
            again.reset()
            self.assertEqual(again.qat, core.DEFAULT_QAT)
            self.assertEqual(again.active_role, "")
            self.assertEqual(again.theme_mode, "")

    def test_unreadable_store_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, core.ShellStore.FILE).write_text("{broken", encoding="utf-8")
            store = core.ShellStore(folder)
            self.assertTrue(store.error)
            self.assertEqual(store.qat, core.DEFAULT_QAT)


class RepeatPolicy(unittest.TestCase):
    def test_general_repeat(self):
        for name in ("NXStyle_Extrude", "NXStyle_PMIRapidDimension", "PartDesign_Pad",
                     "Sketcher_CreateLine", "NXStyle_Expressions", "TechDraw_View"):
            self.assertTrue(core.repeatable(name), name)
        for name in ("Std_ViewFitAll", "Std_Save", "NXStyle_Customize", "NXStyle_App_modeling",
                     "NXStyle_ThemeDark", "NXStyle_ViewStyle_shaded", "NXStyle_RepeatCommand",
                     "NXStyle_Measure", "", None):
            self.assertFalse(core.repeatable(name), name)


if __name__ == "__main__":
    unittest.main()
