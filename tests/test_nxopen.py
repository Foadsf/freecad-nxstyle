# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXOpen without FreeCAD: formulas, journal identifiers, the strict objects, and the launcher's --journal."""

import json
import os
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))
sys.path.insert(0, str(ROOT))

import launch_nx  # noqa: E402
from nxstyle.nxopen import core, formula, ident  # noqa: E402

PACKAGE = ROOT / "NXStyle" / "nxstyle" / "nxopen"


def value(text, **names):
    return formula.evaluate(formula.parse(text), lambda n: names[n])


class FormulaTests(unittest.TestCase):
    def test_arithmetic(self):
        self.assertEqual(value("2+3*4"), 14)
        self.assertEqual(value("(2+3)*4"), 20)
        self.assertEqual(value("2^3^2"), 512)
        self.assertEqual(value("-2^2"), -4)
        self.assertEqual(value("10/4"), 2.5)

    def test_angles_are_in_degrees(self):
        self.assertAlmostEqual(value("sin(30)"), 0.5)
        self.assertAlmostEqual(value("arctan2(1, 1)"), 45.0)

    def test_names_and_conditions(self):
        self.assertEqual(value("L/2 + 5", L=40), 25)
        self.assertEqual(value("if (n > 3) (10) else (20)", n=4), 10)
        self.assertEqual(value("if (n > 3) (10) else (20)", n=3), 20)
        self.assertEqual(set(formula.names(formula.parse("L/2 + sin(A)"))), {"L", "A"})

    def test_what_is_no_formula_is_refused(self):
        for text in ("", "2+", "(3", "foo(2)", "3 4", "__import__('os')", "a.b"):
            with self.subTest(text), self.assertRaises(formula.FormulaError):
                formula.evaluate(formula.parse(text), lambda n: 1.0)

    def test_assignment(self):
        self.assertEqual(formula.split_assignment("W = 40"), ("W", "40"))
        self.assertEqual(formula.split_assignment("40")[0], None)
        self.assertEqual(formula.split_assignment("a == b")[0], None)

    def test_a_plain_reference_stays_plain_in_freecad(self):
        self.assertEqual(formula.to_freecad(formula.parse("L"), "Length", lambda n: ("Expressions.L", "Length")),
                         "Expressions.L")

    def test_a_sum_with_a_number_strips_the_units(self):
        text = formula.to_freecad(formula.parse("L/2 + 10"), "Length", lambda n: ("Expressions.L", "Length"))
        self.assertIn("1 mm", text)
        plain = re.sub(r"\(?Expressions\.L / 1 mm\)?", "(40)", text).replace("* 1 mm", "")
        self.assertEqual(eval(plain), 30)                       # noqa: S307 (numbers only, written just above)


class IdentifierTests(unittest.TestCase):
    def test_features(self):
        self.assertEqual(ident.feature("EXTRUDE(2)"), ("EXTRUDE", 2, ""))
        self.assertEqual(ident.feature("SKETCH(1:1B)"), ("SKETCH", 1, "1B"))
        self.assertEqual(ident.feature("HOLE PACKAGE(5)"), ("HOLE PACKAGE", 5, ""))
        self.assertIsNone(ident.feature("FACE 130 {(60,10,25) EXTRUDE(2)}"))

    def test_faces_and_edges(self):
        self.assertEqual(ident.topology("FACE 130 {(60,10,25) EXTRUDE(2)}"), ("FACE", [(60, 10, 25)], "EXTRUDE(2)"))
        kind, points, owner = ident.topology("EDGE * 130 * 140 {(120,20,25)(60,20,25)(0,20,25) EXTRUDE(2)}")
        self.assertEqual((kind, len(points), owner), ("EDGE", 3, "EXTRUDE(2)"))

    def test_what_is_written_can_be_read(self):
        text = ident.write("EDGE", [(0.1, -0.0, 1 / 3), (1, 2, 3)], "BLOCK(1)")
        self.assertNotIn("-0,", text)
        kind, points, owner = ident.topology(text)
        self.assertEqual((kind, owner), ("EDGE", "BLOCK(1)"))
        self.assertAlmostEqual(points[0][2], 1 / 3, places=9)

    def test_datums(self):
        self.assertEqual(ident.datum("DATUM_CSYS(0) XY plane"), (0, "XY plane"))
        self.assertIsNone(ident.datum("DATUM_CSYS(0) QQ plane"))


class Shape(core.TaggedObject):
    Size = core.Prop(1.0)
    Fixed = property(lambda self: 3)

    @property
    def Missing(self):
        raise core.NotSupported("Shape.Missing", "this is why")

    def Method(self):
        pass


class CoreTests(unittest.TestCase):
    def test_structs_refuse_integers_as_nx_does(self):
        with self.assertRaises(TypeError):
            core.Point3d(0, 0, 0)
        p = core.Point3d(1.0, 2.0, 3.0)
        with self.assertRaises(TypeError):
            p.X = 5
        self.assertEqual(tuple(p), (1.0, 2.0, 3.0))

    def test_enums(self):
        class Kind(core.NXEnum):
            One = 1
            Two = 2
        self.assertEqual(Kind.Two, 2)
        self.assertEqual(Kind.ValueOf(1).name, "One")
        with self.assertRaises(core.NXException):
            Kind.ValueOf(7)
        with self.assertRaises(core.NotSupported):
            Kind.Three

    def test_a_misspelt_property_is_refused(self):
        s = Shape()
        s.Size = 2.5
        self.assertEqual(s.Size, 2.5)
        with self.assertRaises(AttributeError):
            s.Sise = 3.0
        with self.assertRaises(AttributeError):
            s.Method = 3

    def test_missing_names_are_named_and_hasattr_works(self):
        s = Shape()
        self.assertFalse(hasattr(s, "Volume"))
        with self.assertRaises(core.NXException) as e:
            s.Volume
        self.assertIn("Shape.Volume", str(e.exception))
        with self.assertRaises(core.NotSupported) as e:
            s.Missing
        self.assertIn("this is why", str(e.exception))

    def test_tags(self):
        s = Shape()
        self.assertIs(core.object_of(s.Tag), s)
        self.assertIs(core.object_of(s), s)
        with self.assertRaises(core.NXException):
            core.object_of(1)

    def test_error_codes(self):
        err = core.NXException("in use", 1050029)
        err.AssertErrorCode(1050029)
        with self.assertRaises(core.NXException):
            err.AssertErrorCode(1)

    def test_ignored_settings_are_taken_and_said_once(self):
        core.notes.take()
        p = core.Ignored(None, "Part.Preferences")
        p.Modeling.Sheet.Tolerance = 3
        p.Modeling.Sheet.Color = 4
        self.assertEqual(p.Modeling.Sheet.Tolerance, 3)
        self.assertEqual(core.notes.take(), ["Part.Preferences.Modeling.Sheet has no effect here"])


class RulesTests(unittest.TestCase):
    """What keeps the package apart from Siemens' and in one style."""

    def test_the_pure_modules_need_no_freecad(self):
        for name in ("core", "formula", "ident"):
            self.assertNotIn("FreeCAD as", (PACKAGE / f"{name}.py").read_text(encoding="utf-8"), name)

    def test_nothing_of_the_nx_file_format_is_here(self):
        for f in PACKAGE.iterdir():
            self.assertNotIn("sch_", f.name.lower())

    def test_the_commands_are_on_the_ribbon(self):
        spec = json.loads((ROOT / "NXStyle/nxstyle/resources/ribbons/common.json").read_text(encoding="utf-8"))
        tools = next(t for t in spec["tabs"] if t["name"] == "Tools")
        group = next(g for g in tools["groups"] if g["name"] == "Journal")
        commands = [i["cmd"] for i in group["items"]]
        self.assertEqual(commands, ["NXStyle_PlayJournal", "NXStyle_RecordJournal", "NXStyle_StopJournal"])
        source = (ROOT / "NXStyle/nxstyle/journal_ui.py").read_text(encoding="utf-8")
        for c in commands:
            self.assertIn(f'"{c}": ', source)


class LauncherTests(unittest.TestCase):
    def run_main(self, *argv):
        with mock.patch.object(launch_nx, "pick_install", return_value=mock.Mock(version=(1, 1, 4))), \
                mock.patch.object(launch_nx, "run_journal", return_value=0) as run:
            self.assertEqual(launch_nx.main(list(argv)), 0)
        return run.call_args.args

    def test_the_arguments_after_the_dashes_reach_the_journal(self):
        args = self.run_main("--journal", str(ROOT / "launch_nx.py"), "--", "100", "a b")
        self.assertEqual(args[1], ROOT / "launch_nx.py")
        self.assertEqual(args[2], ["100", "a b"])

    def test_a_missing_journal_is_refused(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            launch_nx.main(["--journal", str(ROOT / "no-such-journal.py")])

    def test_the_command(self):
        with mock.patch.object(launch_nx, "console_command", return_value=["freecadcmd"]), \
                mock.patch.object(launch_nx, "prepare_profile") as profile, \
                mock.patch.object(launch_nx, "build_env", side_effect=lambda p, extra: extra), \
                mock.patch.object(launch_nx.subprocess, "run", return_value=mock.Mock(returncode=1)) as run:
            profile.return_value = {}
            code = launch_nx.run_journal(mock.Mock(), Path("x.py"), ["1", "b c"], {"A": "2"})
        self.assertEqual(code, 1)
        self.assertEqual(run.call_args.args[0][-1], str(launch_nx.JOURNAL_SCRIPT))
        env = run.call_args.kwargs["env"]
        self.assertEqual(json.loads(env["NXSTYLE_JOURNAL_ARGS"]), ["1", "b c"])
        self.assertEqual((env["A"], os.path.basename(env["NXSTYLE_JOURNAL"])), ("2", "x.py"))
        self.assertTrue(launch_nx.JOURNAL_SCRIPT.is_file())


class CoverageToolTests(unittest.TestCase):
    """tools/nxopen_coverage.py counts by reading; it must not run a journal."""

    def test_it_never_executes(self):
        text = (ROOT / "tools" / "nxopen_coverage.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"\b(exec|eval|runpy|import_module)\b\(")


if __name__ == "__main__":
    unittest.main()