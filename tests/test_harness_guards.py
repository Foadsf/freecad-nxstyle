# SPDX-License-Identifier: LGPL-2.1-or-later
"""The self-tests must be able to fail: the judging/guard logic behind the smoke probes, the tutorial
plan, the fc_*.py FreeCAD scripts and the catalogue counts, checked headlessly (no FreeCAD). The
FreeCAD-only paths themselves are pinned by source checks here, labelled as such."""

import ast
import json
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "NXStyle"), str(Path(__file__).parent)]

import launch_nx  # noqa: E402
from nxstyle import harness_result  # noqa: E402

try:
    import carbon_fake  # noqa: E402
    import vendor_guard  # noqa: E402
except ImportError:                      # pragma: no cover - the guard module is part of the fix
    carbon_fake = vendor_guard = None


def source(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


GOOD_NXT = {"menu": {"View > FreeCAD-Nxt": True},
            "rollback": {"tip after rolling back": "Sketch", "tip after rolling forward": "Pad"},
            "isolate": {"active": True, "body hidden": True, "exited, body shown": True},
            "section view": {"open": True, "objects": []},
            "property inspector": {"open": True},
            "quick mass": {"shown": True},
            "pad gizmos": {"linear handles": 2, "rotation handles": 0, "EnableGizmos": True,
                           "floating value boxes": ["Length"]},
            "fillet": {"task open": True, "made": [("Blend", "PartDesign::FeaturePython", "Blend")],
                       "valid": [True]}}


class NxtFeatureVerdict(unittest.TestCase):
    """smoke_nxt's probes: 'tried' is not a pass (the check used to be unconditional)."""

    def problems(self, res):
        fn = getattr(harness_result, "nxt_features_problems", None)
        self.assertIsNotNone(fn, "harness_result.nxt_features_problems missing")
        return fn(res)

    def test_all_features_working_passes(self):
        self.assertEqual(self.problems(GOOD_NXT), [])

    def test_a_caught_exception_fails(self):
        res = dict(GOOD_NXT, fillet={"error": "RuntimeError('no such command')"})
        self.assertTrue(any("fillet" in p for p in self.problems(res)))

    def test_each_feature_not_doing_its_job_fails(self):
        broken = {"menu": {"View > FreeCAD-Nxt": False},
                  "rollback": {"tip after rolling back": "Pad", "tip after rolling forward": "Pad"},
                  "isolate": {"active": False, "body hidden": False, "exited, body shown": True},
                  "section view": {"open": False},
                  "property inspector": {"open": False},
                  "quick mass": {"shown": False},
                  "pad gizmos": {"linear handles": 0, "EnableGizmos": True},
                  "fillet": {"made": [], "valid": []}}
        for name, outcome in broken.items():
            with self.subTest(feature=name):
                self.assertTrue(self.problems(dict(GOOD_NXT, **{name: outcome})), name)

    def test_smoke_nxt_no_longer_passes_unconditionally(self):
        # source check (FreeCAD-only path): the verdict function is what the check asserts
        text = source("NXStyle", "nxstyle", "smoke_nxt.py")
        self.assertIn("nxt_features_problems(res)", text)
        self.assertNotIn('"Nxt\'s features tried (see info.nxt.features)", True', text)
        self.assertIn("double-click on the Pad's top face edits the Pad", text)
        self.assertIn("sketch repair closes a 0.01 mm gap", text)


class TutorialPlan(unittest.TestCase):
    def problems(self, wanted, workbenches=(), expected=None):
        fn = getattr(harness_result, "tutorial_request_problems", None)
        self.assertIsNotNone(fn, "harness_result.tutorial_request_problems missing")
        return fn(wanted, list(workbenches), expected or {})

    def test_unknown_tutorial_is_a_problem(self):
        self.assertTrue(any("ZZ" in p for p in self.problems(["A", "ZZ"])))

    def test_missing_workbench_expected_loaded_is_a_problem(self):
        problems = self.problems(["A", "O", "W", "AD"])
        self.assertEqual(len(problems), 3, problems)

    def test_missing_workbench_turned_off_is_not_a_problem(self):
        off = {"NXSTYLE_KATYDID_EXPECTED": False, "NXSTYLE_SHEETMETAL_EXPECTED": False,
               "NXSTYLE_LCINTERLOCKING_EXPECTED": False}
        self.assertEqual(self.problems(["O", "W", "AD"], expected=off), [])

    def test_workbenches_present_is_not_a_problem(self):
        wb = ["KatydidWorkbench", "SMWorkbench", "LCInterlockingWorkbench"]
        self.assertEqual(self.problems(["O", "P", "Q", "R", "W", "AD"], wb), [])

    def test_launcher_rejects_unknown_tutorials(self):
        fn = getattr(launch_nx, "unknown_tutorials", None)
        self.assertIsNotNone(fn, "launch_nx.unknown_tutorials missing")
        self.assertEqual(fn("A,ZZ"), ["ZZ"])
        self.assertEqual(fn("a,bc"), [])
        self.assertTrue(fn(""))

    def test_smoke_only_typo_is_a_problem(self):
        fn = getattr(harness_result, "smoke_only_problems", None)
        self.assertIsNotNone(fn, "harness_result.smoke_only_problems missing")
        self.assertEqual(fn(["s_keys_doc", "s_keys_dco"], {"s_keys_doc"}), ["s_keys_dco"])


class TypedReadback(unittest.TestCase):
    def problem(self, got, value=3.175):
        fn = getattr(harness_result, "typed_readback_problem", None)
        self.assertIsNotNone(fn, "harness_result.typed_readback_problem missing")
        return fn(got, value, 1e-9, "3.175", "lengthEdit")

    def test_numeric_and_quantity_readbacks_pass(self):
        self.assertIsNone(self.problem(3.175))
        self.assertIsNone(self.problem(SimpleNamespace(Value=3.175)))

    def test_unreadable_or_wrong_readback_is_a_problem_not_a_skip(self):
        for got in (None, "3.175", True, SimpleNamespace(Value="3.175"), 3175.0):
            with self.subTest(got=got):
                self.assertIsNotNone(self.problem(got))


class FcScripts(unittest.TestCase):
    """Every tests/fc_*.py: an uncaught exception is a failure and the exit code is os._exit's
    (freecadcmd exits 0 on an uncaught exception, and may swallow sys.exit the same way)."""

    def test_every_fc_script_is_guarded_and_exits_with_os_exit(self):
        for path in sorted((ROOT / "tests").glob("fc_*.py")):
            with self.subTest(script=path.name):
                text = path.read_text(encoding="utf-8")
                if "launch_nx.py --run tests/" + path.name in text:
                    continue        # needs the window: its exit code is the one --run passes on (sys.exit)
                tree = ast.parse(text)
                guarded = any(isinstance(node, ast.Try) and
                              any(isinstance(h, ast.ExceptHandler) for h in node.handlers) and
                              "main()" in ast.get_source_segment(text, node)
                              for node in tree.body)
                self.assertTrue(guarded, f"{path.name}: main() is not wrapped in try/except")
                self.assertIn("os._exit(1 if failures else 0)", text)
                self.assertNotIn("sys.exit(", text)
                self.assertIn("results.txt", text, f"{path.name}: tools/verify.py fails a script without its results file")


class CatalogueCounts(unittest.TestCase):
    """Deleting a binding/catalogue entry must shrink nothing silently: exact counts, pinned here
    and asserted by the smoke checks themselves."""

    def test_shortcut_table_counts(self):
        tree = ast.parse(source("NXStyle", "nxstyle", "shortcuts.py"))
        table = next(node.value for node in tree.body
                     if isinstance(node, ast.Assign) and node.targets[0].id == "TABLE")
        contexts = []
        for entry in table.elts:
            ctx = entry.args[3].value if len(entry.args) >= 4 else "doc"
            contexts.append(ctx)
        self.assertEqual(len(contexts), 76)
        self.assertEqual(contexts.count("doc"), 52)
        self.assertEqual(contexts.count("sketch"), 14)
        self.assertEqual(contexts.count("global"), 10)      # 65 NXtips bindings + Alt+F8 + 10 access keys

    def test_icon_catalogue_count(self):
        # 91 through tranche 8; tranche 9 extended coverage to 166; NX .prt import/inspect
        # and Tube add 3 (169); Superior Suite adds 11 (180); First-class STEP/.prt
        # exchange and Feature Recognition add 3 (183); Resize Blend & Face Analysis
        # add 2 (185); Model Health, Make Coplanar/Coaxial & Edit with Rollback add 4 (189);
        # Divide Face, Emboss, Mirror Assembly, Replace Component & Show DOF add 5 (194);
        # Model Compare, CNC/Molding DFM Check, Variable-Radius Blend & Law Extension add 4 (198);
        # Cost-Optimal Tolerance Allocation, Principal Inertia/FEA/DFA, Derived 3D Curves &
        # ISO 10303-42 Clothoid add 4 (202); Move Face & Delete Face add 2 (204); Move to Layer 1 (205);
        # Assembly Constraints, Distance and Bond 3 (208); Topology Optimization 1 (209);
        # Save Back to NX, JT or Parasolid 1 (210).
        # Smoke asserts 100% materialize.
        groups = json.loads(source("NXStyle", "nxstyle", "resources", "icon-theme.json"))
        self.assertEqual(len({c for commands in groups.values() for c in commands}), 210)

    def test_smoke_asserts_the_exact_counts(self):
        # source check (FreeCAD-only path)
        smoke = source("NXStyle", "nxstyle", "smoke.py")
        self.assertIn("len(nxtips) == 66", smoke)
        self.assertIn("tested == 53", smoke)                 # 52 doc bindings + Space
        self.assertIn("tested == 14", smoke)                 # sketch bindings
        icons = source("NXStyle", "nxstyle", "smoke_icons.py")
        self.assertIn("len(actions) == len(catalogue)", icons)


class CleanupFailures(unittest.TestCase):
    def test_scenario_cleanup_failure_is_a_failing_check(self):
        # source check (FreeCAD-only paths): cleanup exceptions used to land in info only
        for name in ("smoke_move", "smoke_primitives", "smoke_selection", "smoke_thread", "smoke_section"):
            with self.subTest(module=name):
                text = source("NXStyle", "nxstyle", f"{name}.py")
                self.assertIn("cleaned up\", False", text)


class VendorGuard(unittest.TestCase):
    def test_missing_vendor_skips_unless_required(self):
        self.assertIsNotNone(vendor_guard, "tests/vendor_guard.py missing")
        calls = []
        fake = SimpleNamespace(fail=lambda m: calls.append(("fail", m)),
                               skipTest=lambda m: calls.append(("skip", m)))
        missing = ROOT / "vendor" / "NoSuchAddOn"
        with mock.patch.dict(os.environ, {}, clear=True):
            vendor_guard.require_vendor(fake, missing, "NoSuchAddOn")
        with mock.patch.dict(os.environ, {"NXSTYLE_REQUIRE_VENDOR": "1"}):
            vendor_guard.require_vendor(fake, missing, "NoSuchAddOn")
        self.assertEqual([kind for kind, _m in calls], ["skip", "fail"])
        calls.clear()
        with mock.patch.dict(os.environ, {"NXSTYLE_REQUIRE_VENDOR": "1"}):
            vendor_guard.require_vendor(fake, ROOT / "tests", "tests")
        self.assertEqual(calls, [])

    def test_ci_checks_out_submodules_and_requires_them(self):
        ci = source(".github", "workflows", "ci.yml")
        self.assertIn("submodules: true", ci)
        self.assertIn('NXSTYLE_REQUIRE_VENDOR: "1"', ci)


class CarbonSchemaGate(unittest.TestCase):
    def test_additional_properties_and_unknown_types_bite(self):
        self.assertIsNotNone(carbon_fake)
        validate = carbon_fake.validate
        self.assertTrue(validate({"type": "object", "additionalProperties": {"type": "string"}}, {"a": 1}))
        self.assertEqual(validate({"type": "object", "additionalProperties": {"type": "string"}}, {"a": "x"}), [])
        self.assertTrue(validate({"type": "object", "properties": {}, "additionalProperties": False}, {"a": 1}))
        self.assertTrue(validate({"type": "wat"}, 1))
        self.assertEqual(validate({"type": "object", "additionalProperties": {}}, {"a": 1}), [])


if __name__ == "__main__":
    unittest.main()
