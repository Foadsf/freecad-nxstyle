# SPDX-License-Identifier: LGPL-2.1-or-later
"""tools/verify.py: the plan it builds, how it finds freecadcmd, and when it
fails. No FreeCAD, Qt or ruff needed: discovery and subprocesses are faked,
and the fakes are checked to have been asked the right thing. The point of
several tests is that a stage which left no evidence it ran must not pass.
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("verify", ROOT / "tools" / "verify.py")
verify = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = verify   # dataclasses look the module up by name
_spec.loader.exec_module(verify)

NO_WHICH = lambda name: None  # noqa: E731 - nothing is on PATH in these tests


def make_root(folder, fc=("fc_alpha.py", "fc_beta.py"), qt=("test_x_qt.py",),
              smoke=("smoke.py", "smoke_move.py")):
    root = Path(folder)
    (root / "tests").mkdir(parents=True)
    (root / "NXStyle" / "nxstyle").mkdir(parents=True)
    for name in fc:
        (root / "tests" / name).write_text("# fc script\n", encoding="utf-8")
    for name in qt:
        (root / "tests" / name).write_text("# qt test\n", encoding="utf-8")
    for name in smoke:
        (root / "NXStyle" / "nxstyle" / name).write_text("# smoke\n", encoding="utf-8")
    return root


def plan_for(root, env=None, which=NO_WHICH, ruff_argv=None):
    return verify.build_plan(root, env or {}, python="pythonX",
                             which=which, ruff_argv=ruff_argv)


def stage(plan, name):
    return next(s for s in plan if s.name == name)


class PlanConstruction(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_stages_in_order_with_the_ci_commands(self):
        plan = plan_for(self.root, ruff_argv=["ruffX"])
        self.assertEqual([s.name for s in plan], ["unit", "qt", "lint", "freecad"])
        self.assertEqual(stage(plan, "unit").commands[0].argv,
                         ["pythonX", "-m", "unittest", "discover", "-s", "tests"])
        qt = stage(plan, "qt").commands[0]
        self.assertEqual(qt.argv, ["pythonX", "-m", "unittest", "discover",
                                   "-s", "tests", "-p", "*_qt.py"])
        self.assertEqual(qt.env, {"QT_QPA_PLATFORM": "offscreen",
                                  "NXSTYLE_REQUIRE_QT": "1"})
        self.assertEqual(stage(plan, "lint").commands[0].argv,
                         ["ruffX", "check", "--select", "F,E9", "."])

    def test_unit_stage_does_not_inherit_require_qt(self):
        # an exported NXSTYLE_REQUIRE_QT must not turn the unit stage's
        # legitimate Qt skips into failures; the qt stage sets it itself
        self.assertIsNone(stage(plan_for(self.root), "unit").commands[0]
                          .env["NXSTYLE_REQUIRE_QT"])

    def test_no_qt_files_skips_the_qt_stage(self):
        with tempfile.TemporaryDirectory() as folder:
            root = make_root(folder, qt=())
            self.assertIn("no tests/*_qt.py", stage(plan_for(root), "qt").skip_reason)

    def test_no_ruff_skips_lint_with_the_pinned_version_named(self):
        lint = stage(plan_for(self.root, ruff_argv=None), "lint")
        self.assertIn("ruff==0.17.7", lint.skip_reason)
        self.assertEqual(lint.commands, [])

    def test_smoke_modules_are_discovered_but_not_run(self):
        fc = stage(plan_for(self.root), "freecad")
        notes = "\n".join(fc.notes)
        self.assertIn("NOT run here", notes)
        self.assertIn("smoke_move.py", notes)
        self.assertIn("--smoke-test", notes)
        ran = [c.label for c in fc.commands]
        self.assertNotIn("smoke.py", ran)


class FreecadDiscovery(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_absent_freecadcmd_skips_with_a_reason(self):
        fc = stage(plan_for(self.root), "freecad")
        self.assertEqual(fc.commands, [])
        self.assertIn("no freecadcmd on PATH", fc.skip_reason)
        self.assertIn("NXSTYLE_FREECADCMD", fc.skip_reason)

    def test_env_path_to_a_file_is_used_for_every_fc_script(self):
        exe = Path(self.tmp.name) / "my freecadcmd"   # a space must survive
        exe.write_text("", encoding="utf-8")
        fc = stage(plan_for(self.root, env={"NXSTYLE_FREECADCMD": str(exe)}), "freecad")
        self.assertIsNone(fc.skip_reason)
        self.assertEqual([c.argv for c in fc.commands],
                         [[str(exe), os.path.join("tests", "fc_alpha.py")],
                          [str(exe), os.path.join("tests", "fc_beta.py")]])

    def test_env_command_prefix_for_an_appimage(self):
        img = Path(self.tmp.name) / "FreeCAD.AppImage"
        img.write_text("", encoding="utf-8")
        prefix, how = verify.discover_freecadcmd(
            {"NXSTYLE_FREECADCMD": "%s freecadcmd" % img}, which=NO_WHICH)
        self.assertEqual(prefix, [str(img), "freecadcmd"])
        self.assertIn("NXSTYLE_FREECADCMD", how)

    def test_bogus_env_is_reported_not_replaced_by_path(self):
        prefix, why = verify.discover_freecadcmd(
            {"NXSTYLE_FREECADCMD": "/no/such/freecadcmd"},
            which=lambda name: "/usr/bin/freecadcmd")
        self.assertIsNone(prefix)
        self.assertIn("/no/such/freecadcmd", why)

    def test_path_discovery(self):
        prefix, how = verify.discover_freecadcmd(
            {}, which=lambda name: "/opt/fc/bin/freecadcmd" if name == "freecadcmd" else None)
        self.assertEqual(prefix, ["/opt/fc/bin/freecadcmd"])
        self.assertEqual(how, "PATH")


class SelectionAndAggregation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plan = plan_for(make_root(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_and_skip(self):
        self.assertEqual([s.name for s in verify.select_stages(self.plan, only=["qt", "unit"])],
                         ["unit", "qt"])   # plan order, not flag order
        self.assertEqual([s.name for s in verify.select_stages(self.plan, skip=["lint", "freecad"])],
                         ["unit", "qt"])

    def test_unknown_or_empty_selection_is_an_error(self):
        with self.assertRaises(ValueError):
            verify.select_stages(self.plan, only=["bogus"])
        with self.assertRaises(ValueError):
            verify.select_stages(self.plan, skip=["unit", "qt", "lint", "freecad"])
        with self.assertRaises(ValueError):
            verify.select_stages(self.plan, only=["unit"], skip=["unit"])

    def test_aggregate(self):
        r = verify.StageResult
        self.assertEqual(verify.aggregate([r("unit", "PASS"), r("freecad", "SKIPPED")]), 0)
        self.assertEqual(verify.aggregate([r("unit", "FAIL")]), 1)
        self.assertEqual(verify.aggregate([r("freecad", "SKIPPED")], required=("freecad",)), 1)
        self.assertEqual(verify.aggregate([r("unit", "PASS")], required=("freecad",)), 1)
        self.assertEqual(verify.aggregate([r("freecad", "PASS")], required=("freecad",)), 0)


class Running(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)
        self.lines = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_stage(self, name, runner, env=None):
        plan = plan_for(self.root, env=env)
        return verify.run_stage(stage(plan, name), self.root, {},
                                runner=runner, emit=self.lines.append)

    def test_unit_pass_parses_the_unittest_counts(self):
        def runner(argv, env, cwd, timeout):
            return 0, "....\nRan 930 tests in 12.3s\n\nOK (skipped=18)\n"
        result = self.run_stage("unit", runner)
        self.assertEqual(result.status, "PASS")
        self.assertIn("930 ran", result.detail)
        self.assertIn("18 skipped", result.detail)

    def test_unit_exit_zero_without_a_summary_is_not_a_pass(self):
        result = self.run_stage("unit", lambda *a: (0, "nothing ran\n"))
        self.assertEqual(result.status, "FAIL")

    def test_unit_failure_exit_code_fails(self):
        def runner(argv, env, cwd, timeout):
            return 1, "Ran 3 tests in 0.1s\n\nFAILED (failures=1)\n"
        result = self.run_stage("unit", runner)
        self.assertEqual(result.status, "FAIL")
        self.assertIn("1 failures", result.detail)

    def freecad_env(self):
        exe = Path(self.tmp.name) / "freecadcmd"
        exe.write_text("", encoding="utf-8")
        return {"NXSTYLE_FREECADCMD": str(exe)}

    def test_freecad_pass_needs_results_evidence_per_script(self):
        seen_out = []

        def runner(argv, env, cwd, timeout):
            out = Path(env["NXSTYLE_OUT"])
            self.assertTrue(out.is_dir(), "harness must create NXSTYLE_OUT")
            seen_out.append(str(out))
            (out / "results.txt").write_text("PASS one\nPASS two\nall passed\n",
                                             encoding="utf-8")
            return 0, ""
        result = self.run_stage("freecad", runner, env=self.freecad_env())
        self.assertEqual(result.status, "PASS")
        self.assertIn("fc_alpha.py: 2 passed, 0 failed", result.detail)
        self.assertEqual(len(set(seen_out)), 2, "each script gets its own NXSTYLE_OUT")

    def test_freecad_exit_zero_with_no_results_is_not_a_pass(self):
        # freecadcmd exits 0 on an uncaught exception: a script that died
        # before its guard leaves no results file and must fail the stage
        result = self.run_stage("freecad", lambda *a: (0, ""),
                                env=self.freecad_env())
        self.assertEqual(result.status, "FAIL")
        self.assertIn("no results file", result.detail)

    def test_freecad_fail_line_fails_even_with_exit_zero(self):
        def runner(argv, env, cwd, timeout):
            (Path(env["NXSTYLE_OUT"]) / "results.txt").write_text(
                "PASS one\nFAIL broken\n", encoding="utf-8")
            return 0, ""
        result = self.run_stage("freecad", runner, env=self.freecad_env())
        self.assertEqual(result.status, "FAIL")
        self.assertIn("1 failed", result.detail)

    def test_skipped_stage_never_calls_the_runner(self):
        def runner(argv, env, cwd, timeout):
            raise AssertionError("skipped stage ran a command")
        result = self.run_stage("freecad", runner)   # no freecadcmd anywhere
        self.assertEqual(result.status, "SKIPPED")


class Cli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_root(self.tmp.name)
        self.lines = []

    def tearDown(self):
        self.tmp.cleanup()

    def main(self, argv, runner=None, env=None):
        return verify.main(argv + ["--root", str(self.root)],
                           env=env or {"NXSTYLE_FREECADCMD": "/no/such/freecadcmd"}, runner=runner or (lambda *a: (0, "")),
                           emit=self.lines.append)

    def test_list_prints_the_plan_and_runs_nothing(self):
        def runner(argv, env, cwd, timeout):
            raise AssertionError("--list ran a command")
        code = self.main(["--list"], runner=runner)
        self.assertEqual(code, 0)
        text = "\n".join(self.lines)
        self.assertIn("unit:", text)
        self.assertIn("SKIPPED -- $NXSTYLE_FREECADCMD=", text)
        self.assertIn("NOT run here", text)

    def test_list_marks_a_required_skip(self):
        self.assertEqual(self.main(["--list", "--only", "freecad",
                                    "--require-freecad"]), 0)
        self.assertIn("REQUIRED", "\n".join(self.lines))

    def test_require_freecad_turns_the_skip_into_failure(self):
        code = self.main(["--only", "freecad", "--require-freecad"])
        self.assertEqual(code, 1)

    def test_plain_skip_does_not_fail(self):
        self.assertEqual(self.main(["--only", "freecad"]), 0)

    def test_required_but_excluded_stage_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught:
            self.main(["--only", "unit", "--require-freecad"])
        self.assertEqual(caught.exception.code, 2)

    def test_unknown_stage_is_a_usage_error(self):
        with self.assertRaises(SystemExit) as caught:
            self.main(["--only", "bogus"])
        self.assertEqual(caught.exception.code, 2)


class Parsing(unittest.TestCase):
    def test_unittest_counts(self):
        counts = verify.parse_unittest_output(
            "Ran 12 tests in 1s\n\nFAILED (failures=2, errors=1, skipped=3)\n")
        self.assertEqual(counts, {"ran": 12, "failures": 2, "errors": 1, "skipped": 3})
        self.assertEqual(verify.parse_unittest_output("no summary"), {})

    def test_fc_results_counts(self):
        self.assertEqual(verify.parse_fc_results("PASS a\nFAIL b\nPASS c\n"), (2, 1))
        self.assertEqual(verify.parse_fc_results(""), (0, 0))


if __name__ == "__main__":
    unittest.main()
