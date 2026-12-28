# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Information window fits its text: a table keeps its columns (no FreeCAD needed)."""

import importlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "NXStyle"))


class Information(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        before = {n for n in sys.modules if n.split(".")[0] == "nxstyle"}
        with mock.patch.dict(sys.modules, {n: mock.MagicMock() for n in ("FreeCAD", "FreeCADGui", "Part")}):
            commands = importlib.import_module("nxstyle.commands")
            cls.size, cls.is_row = staticmethod(commands.information_size), staticmethod(commands.is_table_row)
            cls.prose = commands.PROSE_WIDTH
        for n in [n for n in sys.modules if n.split(".")[0] == "nxstyle" and n not in before]:
            del sys.modules[n]                            # other tests import it with stubs of their own

    def test_a_table_is_as_wide_as_its_rows(self):
        wide, tall = self.size([1300] * 20, 18, (60, 40), (1920, 1040), range(20))
        self.assertEqual(wide, 1360)
        self.assertEqual(tall, 20 * 18 + 40)

    def test_a_long_sentence_wraps_instead_of_making_the_window_wide(self):
        wide, tall = self.size([300] * 9 + [1300], 18, (60, 40), (1920, 1040))
        self.assertEqual(wide, self.prose + 60)
        self.assertEqual(tall, 11 * 18 + 40)                         # the sentence takes two rows
        wide, _ = self.size([300, 1300, 1000], 18, (60, 40), (1920, 1040), [2])
        self.assertEqual(wide, 1060)                                 # beside a table, as wide as the table

    def test_columns_make_a_table_row(self):
        self.assertTrue(self.is_row("  1  4X 5.000 +0.200/0      5.000   5.200    bore gauge or CMM"))
        self.assertFalse(self.is_row("      an indented sentence, however far it is indented"))

    def test_short_texts_keep_a_window_that_can_be_read(self):
        self.assertEqual(self.size([80], 18, (60, 40), (1920, 1040)), (560, 150))

    def test_long_texts_stay_inside_the_main_window(self):
        wide, tall = self.size([5000] * 200, 18, (60, 40), (1000, 600))
        self.assertEqual((wide, tall), (850, 450))

    def test_a_line_that_wraps_gets_its_rows(self):
        _, tall = self.size([3000], 18, (50, 40), (1000, 2000))       # 800 of room: five rows, fewer than the least height
        self.assertEqual(tall, 150)
        _, tall = self.size([3000] * 5, 18, (50, 40), (1000, 2000))
        self.assertEqual(tall, 5 * 5 * 18 + 40)                      # each row ends up to a word short of the edge


if __name__ == "__main__":
    unittest.main()
