# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 6 Assembly core: DOF graph, diagnostics, inference, pattern math.

Falsifies on the tranche 5 tree (assembly_core did not exist). Host-measured
semantics behind the DOF table are pinned in tests/fc_assembly.py.
"""
import importlib.util
import math
import pathlib
import unittest

CORE = pathlib.Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle" / "assembly_core.py"
spec = importlib.util.spec_from_file_location("assembly_core", CORE)
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


def joint(name, host_type, comps, residual=0.0, suppressed=False, signature=None,
          broken=""):
    return {"name": name, "host_type": host_type, "components": comps,
            "residual": residual, "residual_tol": 1e-3, "suppressed": suppressed,
            "signature": signature, "broken": broken}


class DofTest(unittest.TestCase):
    def test_fixed_and_free(self):
        out = core.analyse(["Plate", "Pin"],
                           [joint("Fix", "Grounded", ["Plate"])], ["Plate"])
        self.assertEqual(out["dof"], {"Plate": 0, "Pin": 6})

    def test_touch_removes_one_not_three(self):
        # host Distance removes the normal separation only (measured)
        out = core.analyse(["Plate", "Block"],
                           [joint("Fix", "Grounded", ["Plate"]),
                            joint("Touch", "Distance", ["Plate", "Block"])],
                           ["Plate"])
        self.assertEqual(out["dof"]["Block"], 5)

    def test_fit_leaves_spin(self):
        out = core.analyse(["Outer", "Pin"],
                           [joint("Fix", "Grounded", ["Outer"]),
                            joint("Axes", "Cylindrical", ["Outer", "Pin"]),
                            joint("Seat", "Distance", ["Outer", "Pin"])],
                           ["Outer"])
        self.assertEqual(out["dof"]["Pin"], 1)

    def test_concentric_leaves_spin_align_axes_leaves_two(self):
        out = core.analyse(["A", "B", "C"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("Conc", "Revolute", ["A", "B"]),
                            joint("Axes", "Cylindrical", ["A", "C"])], ["A"])
        self.assertEqual((out["dof"]["B"], out["dof"]["C"]), (1, 2))

    def test_bond_and_ball(self):
        out = core.analyse(["A", "B", "C"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("Bond", "Fixed", ["A", "B"]),
                            joint("Ball", "Ball", ["A", "C"])], ["A"])
        self.assertEqual((out["dof"]["B"], out["dof"]["C"]), (0, 3))

    def test_floating_cluster_relative_dof(self):
        out = core.analyse(["A", "B"],
                           [joint("Touch", "Distance", ["A", "B"])])
        self.assertEqual(out["dof"], {"A": 6, "B": 5})

    def test_suppressed_removes_nothing(self):
        out = core.analyse(["A", "B"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("Touch", "Distance", ["A", "B"], suppressed=True)],
                           ["A"])
        self.assertEqual(out["dof"]["B"], 6)
        self.assertEqual(out["status"]["Touch"][0], "suppressed")

    def test_unknown_joint_dof_not_invented(self):
        out = core.analyse(["A", "B"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("Gear", "Gears", ["A", "B"])], ["A"])
        self.assertIsNone(out["dof"]["B"])
        self.assertEqual(core.dof_text(None), "DOF unknown")


class DiagnosticsTest(unittest.TestCase):
    def test_duplicate_redundant(self):
        sig = ("Distance", ("A", "B"))
        out = core.analyse(["A", "B"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("T1", "Distance", ["A", "B"], signature=sig),
                            joint("T2", "Distance", ["A", "B"], signature=sig)],
                           ["A"])
        self.assertEqual(out["status"]["T2"][0], "redundant")
        self.assertEqual(out["dof"]["B"], 5)     # not double-counted

    def test_contradicting_conflicting(self):
        out = core.analyse(["A", "B"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("T1", "Distance", ["A", "B"]),
                            joint("D7", "Distance", ["A", "B"], residual=7.0)],
                           ["A"])
        self.assertEqual(out["status"]["D7"][0], "conflicting")
        self.assertIn("solver", out["status"]["D7"][1])

    def test_dropped_parallel_conflicting(self):
        # measured: Parallel from exactly perpendicular is dropped, residual 90
        out = core.analyse(["A", "B"],
                           [joint("Fix", "Grounded", ["A"]),
                            joint("Par", "Parallel", ["A", "B"], residual=90.0)],
                           ["A"])
        self.assertEqual(out["status"]["Par"][0], "conflicting")
        self.assertEqual(out["dof"]["B"], 6)   # dropped: removes no freedom

    def test_fully_constrained_extra_joint(self):
        base = [joint("Fix", "Grounded", ["A"]),
                joint("Bond", "Fixed", ["A", "B"])]
        out = core.analyse(["A", "B"], base + [
            joint("Extra", "Parallel", ["A", "B"])], ["A"])
        self.assertEqual(out["status"]["Extra"][0], "redundant")
        out = core.analyse(["A", "B"], base + [
            joint("Extra", "Parallel", ["A", "B"], residual=30.0)], ["A"])
        self.assertEqual(out["status"]["Extra"][0], "conflicting")

    def test_fix_is_satisfied_not_redundant(self):
        out = core.analyse(["A"], [joint("Fix", "Grounded", ["A"])], ["A"])
        self.assertEqual(out["status"]["Fix"][0], "satisfied")
        self.assertEqual(out["dof"]["A"], 0)

    def test_broken(self):
        out = core.analyse(["A", "B"],
                           [joint("T", "Distance", ["A", "B"],
                                  broken="Face99 no longer exists")], ["A"])
        self.assertEqual(out["status"]["T"], ("broken", "Face99 no longer exists"))


class InferenceTest(unittest.TestCase):
    def plane(self, normal):
        return {"kind": "plane", "normal": normal, "center": (0, 0, 0)}

    def cyl(self, radius=5.0, axis=(0, 0, 1)):
        return {"kind": "cylinder", "axis": axis, "radius": radius,
                "center": (0, 0, 0)}

    def test_touch_vs_align(self):
        self.assertEqual(core.infer_touch_align(self.plane((0, 0, 1)),
                                                self.plane((0, 0, -1)))["mode"],
                         "Touch")
        self.assertEqual(core.infer_touch_align(self.plane((0, 0, 1)),
                                                self.plane((0, 0, 1)))["mode"],
                         "Align")

    def test_touch_refuses_cylinder(self):
        plan = core.infer_touch_align(self.plane((0, 0, 1)), self.cyl())
        self.assertFalse(plan["ok"])
        self.assertIn("Fit", plan["reason"])

    def test_fit_plan_and_dof(self):
        plan = core.infer_fit(self.cyl(10), self.cyl(5), seat=True)
        self.assertTrue(plan["ok"])
        self.assertEqual([s["host_type"] for s in plan["plan"]],
                         ["Cylindrical", "Distance"])
        self.assertEqual(plan["dof_left"], 1)
        self.assertEqual(core.infer_fit(self.cyl(), self.cyl())["dof_left"], 2)

    def test_fit_refuses_planes_and_crossed_axes(self):
        self.assertFalse(core.infer_fit(self.plane((0, 0, 1)), self.cyl())["ok"])
        self.assertFalse(core.infer_fit(self.cyl(axis=(1, 0, 0)), self.cyl())["ok"])

    def test_center_math(self):
        offset, problem = core.center_distance(110, 150, 10)
        self.assertEqual((offset, problem), (15.0, ""))
        offset, problem = core.center_distance(0, 8, 10)
        self.assertIsNone(offset)
        self.assertIn("cannot centre", problem)

    def test_center_plan(self):
        comp = dict(self.plane((-1, 0, 0)), center=(115, 0, 0))
        b1 = dict(self.plane((1, 0, 0)), center=(110, 0, 0))
        b2 = dict(self.plane((-1, 0, 0)), center=(150, 0, 0))
        plan = core.infer_center(comp, b1, b2, 10)
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["distance"], 15.0)
        crossed = dict(self.plane((0, 1, 0)), center=(150, 0, 0))
        self.assertFalse(core.infer_center(comp, b1, crossed, 10)["ok"])


class PatternExplodedWaveTest(unittest.TestCase):
    def test_linear_offsets(self):
        out = core.pattern_offsets({"layout": "linear", "count": 3, "pitch": 15,
                                    "direction": (1, 0, 0)})
        self.assertEqual([t for t, _r in out],
                         [(0.0, 0.0, 0.0), (15.0, 0.0, 0.0), (30.0, 0.0, 0.0)])

    def test_circular_offsets(self):
        out = core.pattern_offsets({"layout": "circular", "count": 4,
                                    "angle_pitch": 90, "axis": (0, 0, 1),
                                    "center": (0, 60, 5)})
        # original origin at (0,0,0) relative to centre (0,60): rotated copies
        got = [tuple(round(v, 6) for v in t) for t, _r in out]
        self.assertEqual(got[0], (0.0, 0.0, 0.0))
        self.assertEqual(got[1], (60.0, 60.0, 0.0))
        self.assertEqual([r[1] for _t, r in out], [0, 90, 180, 270])

    def test_pattern_validation(self):
        self.assertTrue(core.validate_pattern({"count": 1}))
        self.assertTrue(core.validate_pattern(
            {"layout": "circular", "count": 5, "angle_pitch": 90}))
        self.assertEqual(core.validate_pattern({"count": 3, "pitch": 10}), [])

    def test_exploded_distance_scales_longest(self):
        steps = core.exploded_steps([("Pin", (0, 0, 10)), ("Block", (0, 0, 20))],
                                    distance=40)
        self.assertEqual([s[2] for s in steps], [20.0, 40.0])
        self.assertEqual(core.traceline((1, 2, 3), (0, 0, 10)),
                         ((1, 2, 3), (1, 2, 13)))

    def test_wave_types(self):
        self.assertEqual(core.wave_type("PartDesign::Body", "Face6"), "face")
        self.assertEqual(core.wave_type("Sketcher::SketchObject", ""), "sketch")
        self.assertEqual(core.wave_type("PartDesign::Plane", ""), "datum")
        self.assertIn("edge", core.wave_problem("edge", "Part::Box", "Face6"))

    def test_quantities_count_instances(self):
        comps = [{"name": "Bolt", "source": "Pin", "instances": 4},
                 {"name": "Bolt2", "source": "Pin", "instances": 4},
                 {"name": "Plate", "source": "Plate", "instances": 1}]
        self.assertEqual(core.quantities(comps), {"Pin": 8, "Plate": 1})

    def test_assembly_pmi_is_offered(self):
        self.assertNotIn("Assembly PMI", core.not_offered_note())

    def test_not_offered_named(self):
        note = core.not_offered_note()
        for name in ("Lightweight", "Interpart expressions"):
            self.assertIn(name, note)
        for name in ("Arrangements", "Reference sets"):          # there are such commands
            self.assertNotIn(name, note)

    def test_nx_names(self):
        self.assertEqual(core.nx_name("Distance", 0), "Touch/Align")
        self.assertEqual(core.nx_name("Distance", 5), "Distance")
        self.assertEqual(core.nx_name("Revolute"), "Concentric")
        self.assertEqual(core.nx_name("Grounded"), "Fix")
        self.assertTrue(math.isfinite(core.angle_between((1, 0, 0), (0, 1, 0))))


if __name__ == "__main__":
    unittest.main()
