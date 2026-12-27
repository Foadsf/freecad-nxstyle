# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 2 integration: the ribbon's modelling commands are the NX dialogs, and
Edit Parameters routes each modelling interior to its dialog (not the stock one).

File-level checks (no FreeCAD host here): the ribbon JSON names the NXStyle commands,
commands.py registers the dressup/pattern command tables after the old collector (so the
single Edge Blend dialog supersedes it), Rib is sketch-first, and the Edit Parameters
dispatch checks Rib before the controller's Extrude adapter would claim its Pad.
These fail on the tranche 0+1 tree, where none of this wiring exists.
"""

import json
import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
RIBBON = ROOT / "NXStyle/nxstyle/resources/ribbons/modeling.json"
COMMANDS = ROOT / "NXStyle/nxstyle/commands.py"


def ribbon_commands():
    data = json.loads(RIBBON.read_text(encoding="utf-8"))
    names = []

    def walk(node):
        if isinstance(node, dict):
            cmd = node.get("cmd")
            if isinstance(cmd, str):
                names.append(cmd)
            elif isinstance(cmd, list):
                names.extend(cmd)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return names


class RibbonWiring(unittest.TestCase):
    def test_modelling_interiors_are_nxstyle_commands(self):
        names = ribbon_commands()
        for command in ("NXStyle_EdgeBlend", "NXStyle_Chamfer", "NXStyle_Draft",
                        "NXStyle_Shell", "NXStyle_Rib", "NXStyle_PatternFeature",
                        "NXStyle_PatternCircular", "NXStyle_MirrorFeature"):
            self.assertIn(command, names)

    def test_rib_is_in_the_feature_group(self):
        data = json.loads(RIBBON.read_text(encoding="utf-8"))
        home = next(t for t in data["tabs"] if t["name"] == "Home")
        feature = next(g for g in home["groups"] if g["name"] == "Feature")
        labels = [item.get("label") for item in feature["items"]]
        self.assertIn("Rib", labels)
        self.assertLess(labels.index("Shell"), labels.index("Rib"))


class CommandWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = COMMANDS.read_text(encoding="utf-8")

    def test_dressup_supersedes_collector_edge_blend(self):
        collector = self.source.index("table.update(collector_ui.COMMANDS)")
        dressup = self.source.index("table.update(dressup_ui.COMMANDS)")
        pattern = self.source.index("table.update(pattern_ui.COMMANDS)")
        self.assertLess(collector, dressup)
        self.assertLess(dressup, pattern)

    def test_rib_is_sketch_first(self):
        self.assertIn('"NXStyle_Rib": RibFeature(', self.source)
        self.assertIn('pending_feature["command"] = "NXStyle_Rib"', self.source)
        self.assertIn('if cmd == "NXStyle_Rib":', self.source)
        self.assertIn("rib_ui.profile_problem(sketch)", self.source)

    def test_edit_parameters_checks_rib_first(self):
        rib = self.source.index("rib_ui.editable(sel[0])")
        dressup = self.source.index("dressup_ui.editable(sel[0])")
        pattern = self.source.index("pattern_ui.editable(sel[0])")
        mirror = self.source.index("pattern_ui.mirror_editable(sel[0])")
        self.assertLess(rib, dressup)
        self.assertLess(dressup, pattern)
        self.assertLess(pattern, mirror)

    def test_modelling_commands_are_repeatable(self):
        # tranche 9: F4 repeats generally; the policy lives in customize_core.repeatable
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
        from nxstyle import customize_core
        for name in ("Chamfer", "Draft", "Shell", "Rib", "PatternFeature",
                     "PatternCircular", "MirrorFeature"):
            self.assertTrue(customize_core.repeatable("NXStyle_" + name), name)


if __name__ == "__main__":
    unittest.main()
