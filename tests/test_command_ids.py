# SPDX-License-Identifier: LGPL-2.1-or-later
"""Two command tables must not register the same command id: the later one silently takes the earlier one's button
(the Drafting ribbon's Rapid Dimension ran the sketcher's, greyed out on a sheet)."""

import ast
import collections
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
# the single NX Edge Blend dialog takes over the collector-then-stock route on purpose (commands.register)
SUPERSEDED = {"NXStyle_EdgeBlend"}


def tables():
    found = collections.defaultdict(set)
    for path in sorted(PACKAGE.glob("*_ui.py")):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                    and getattr(node.targets[0], "id", "") == "COMMANDS"):
                for key in node.value.keys:
                    if isinstance(key, ast.Constant):
                        found[key.value].add(path.name)
    return found


class CommandIds(unittest.TestCase):
    def test_each_command_id_has_one_table(self):
        found = tables()
        self.assertGreater(len(found), 20)
        shared = {name: sorted(files) for name, files in found.items() if len(files) > 1 and name not in SUPERSEDED}
        self.assertEqual(shared, {})


if __name__ == "__main__":
    unittest.main()
