# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Expressions decisions (nxstyle/expressions_core.py, no FreeCAD needed).

Tranche 3 of the NX parity programme. These tests falsify on the pre-tranche tree
(expressions_core did not exist). Host semantics (unit symbols refused, rename
rewriting references, interpart links, suppression by expression) are measured on
the real host in tests/fc_expressions.py; here only the shape decisions are pinned.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import expressions_core as ec  # noqa: E402


class FakeUnit:
    def __init__(self, symbol, kind):
        self.symbol, self.Type = symbol, kind

    def __str__(self):
        return f"Unit: {self.symbol} (1,0,0,0,0,0,0,0) [{self.Type}]"


class FakeQuantity:
    def __init__(self, value, symbol="mm", kind="Length"):
        self.Value = value
        self.Unit = FakeUnit(symbol, kind)


class Names(unittest.TestCase):
    def test_good_names_pass(self):
        for name in ("width", "p1", "a_b_c", "x", "Width2", "hole_spacing"):
            self.assertEqual(ec.validate_name(name), [], name)

    def test_bad_shapes_refused_with_reason(self):
        for name in ("1abc", "a b", "a-b", "_x", "", "  "):
            problems = ec.validate_name(name)
            self.assertTrue(problems, name)
        self.assertIn("start with a letter", ec.validate_name("1abc")[0])

    def test_literals_and_duplicates_refused(self):
        self.assertTrue(ec.validate_name("True"))
        self.assertTrue(ec.validate_name("false"))
        self.assertIn("already exists", ec.validate_name("width", existing=["width"])[0])


class Formulas(unittest.TestCase):
    def test_clean_and_sheet_forms(self):
        self.assertEqual(ec.clean_formula("=40 mm"), "40 mm")
        self.assertEqual(ec.clean_formula(" width * 2 "), "width * 2")
        self.assertEqual(ec.sheet_formula("40 mm"), "=40 mm")
        self.assertEqual(ec.display_formula("=width * 2"), "width * 2")
        self.assertEqual(ec.display_formula("5"), "5")

    def test_references_bare_and_qualified(self):
        self.assertEqual(ec.references("width * 2 + depth"), ["width", "depth"])
        self.assertEqual(ec.references("Expressions.width + depth"), ["width", "depth"])
        self.assertEqual(ec.references("Pad.Length + width"), ["width"])

    def test_references_skip_functions_units_stay_bare(self):
        # 'mm' is a bare identifier here; callers intersect with real names, and the
        # host refuses an expression actually named mm, so it can never be a cycle.
        self.assertEqual(ec.references("sqrt(width) + 40 mm"), ["width", "mm"])
        self.assertEqual(ec.references("flag ? True : False"), ["flag"])

    def test_interpart_references(self):
        formula = "<<Other part>>#Expressions.other_len * 2 + width"
        self.assertEqual(ec.interpart_references(formula),
                         [("Other part", "Expressions", "other_len")])
        self.assertEqual(ec.references(formula), ["width"])

    def test_expression_reference_for_driven_scan(self):
        self.assertEqual(ec.expression_reference("Expressions.width"), "width")
        self.assertEqual(ec.expression_reference("Expressions.width * 2"), "width")
        self.assertEqual(ec.expression_reference("<<P>>#Expressions.w"), "<<P>>#Expressions.w")
        self.assertIsNone(ec.expression_reference("Parameters.width"))
        self.assertIsNone(ec.expression_reference("40 mm"))


class Cycles(unittest.TestCase):
    def test_direct_and_indirect_cycles_named(self):
        self.assertEqual(ec.find_cycle([("a", "a + 1")]), ["a", "a"])
        cycle = ec.find_cycle([("a", "b + 1"), ("b", "c + 1"), ("c", "a + 1")])
        self.assertEqual(cycle, ["a", "b", "c", "a"])

    def test_acyclic_and_unknown_refs_are_not_cycles(self):
        self.assertIsNone(ec.find_cycle([("a", "40 mm"), ("b", "a * 2")]))
        self.assertIsNone(ec.find_cycle([("a", "nosuch + 1")]))

    def test_validate_rows_collects_problems(self):
        problems = ec.validate_rows([("a", "b + 1"), ("b", "a + 1"), ("a", ""),
                                     ("1bad", "3")])
        text = "; ".join(problems)
        self.assertIn("circular definition: a -> b -> a", text)
        self.assertIn("already exists", text)
        self.assertIn("needs a formula", text)
        self.assertIn("not a usable expression name", text)

    def test_validate_rows_clean_set(self):
        self.assertEqual(ec.validate_rows(
            [("width", "40 mm"), ("derived", "width * 2"), ("flag", "1")]), [])


class Values(unittest.TestCase):
    def test_describe_quantity_number_bool(self):
        self.assertEqual(ec.describe_value(FakeQuantity(40.0)), ("40 mm", "Length"))
        self.assertEqual(ec.describe_value(FakeQuantity(90.0, "deg", "Angle")),
                         ("90 deg", "Angle"))
        self.assertEqual(ec.describe_value(5), ("5", "Number"))
        self.assertEqual(ec.describe_value(2.5), ("2.5", "Number"))
        self.assertEqual(ec.describe_value(True), ("True", "Boolean"))
        self.assertEqual(ec.describe_value(False), ("False", "Boolean"))

    def test_describe_error_string_passes_through(self):
        text, _unit = ec.describe_value("ERR: Unit mismatch")
        self.assertIn("Unit mismatch", text)


class Staging(unittest.TestCase):
    CURRENT = [{"name": "width", "formula": "40 mm", "cell": "B2"},
               {"name": "depth", "formula": "10 mm", "cell": "B3"},
               {"name": "old", "formula": "1", "cell": "B4"}]

    def test_plan_delete_rename_edit_create_order(self):
        staged = [{"name": "breadth", "formula": "50 mm", "cell": "B2"},
                  {"name": "depth", "formula": "10 mm", "cell": "B3"},
                  {"name": "flag", "formula": "1", "cell": None}]
        deletes, renames, edits, creates = ec.plan_apply(self.CURRENT, staged)
        self.assertEqual([r["name"] for r in deletes], ["old"])
        self.assertEqual([(o["name"], r["name"]) for o, r in renames],
                         [("width", "breadth")])
        self.assertEqual([(o["name"], r["formula"]) for o, r in edits],
                         [("width", "50 mm")])
        self.assertEqual([r["name"] for r in creates], ["flag"])

    def test_plan_name_swap_goes_through_temp(self):
        staged = [{"name": "depth", "formula": "40 mm", "cell": "B2"},
                  {"name": "width", "formula": "10 mm", "cell": "B3"},
                  {"name": "old", "formula": "1", "cell": "B4"}]
        _d, renames, _e, _c = ec.plan_apply(self.CURRENT, staged)
        moves = [(o["name"], r["name"]) for o, r in renames]
        # every target is free at the moment it is taken
        taken = {"width", "depth", "old"}
        for old, new in moves:
            self.assertNotIn(new, taken, moves)
            taken.discard(old)
            taken.add(new)
        self.assertEqual(taken, {"width", "depth", "old"})

    def test_filter_rows_searches_name_and_formula(self):
        rows = [{"name": "width", "formula": "40 mm"},
                {"name": "depth", "formula": "width / 2"}]
        self.assertEqual([r["name"] for r in ec.filter_rows(rows, "wid")],
                         ["width", "depth"])
        self.assertEqual([r["name"] for r in ec.filter_rows(rows, "40")], ["width"])
        self.assertEqual(len(ec.filter_rows(rows, "")), 2)


class PNames(unittest.TestCase):
    def test_driven_dimensions_numbered_in_order(self):
        rows = ec.driven_dimensions([("Pad", "Length", "Expressions.width"),
                                     ("Sketch", "Constraints.bar", "Expressions.width")])
        self.assertEqual([r["p"] for r in rows], ["p0", "p1"])
        self.assertEqual(rows[1]["object"], "Sketch")

    def test_not_offered_named(self):
        note = ec.not_offered_note()
        self.assertIn("Persistent p-number identity", note)
        self.assertIn("Measured", note)


if __name__ == "__main__":
    unittest.main()
