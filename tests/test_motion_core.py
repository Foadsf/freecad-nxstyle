# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mechanisms and the Modelica written for them, without a compiler (numpy only)."""

import math
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import numpy as np
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1":
        raise
    raise unittest.SkipTest("numpy is not installed") from None
import motion_models as mm  # noqa: E402
from nxstyle import motion_modelica  # noqa: E402
from nxstyle.motion_core import Function, Joint, JointLoad, Link, Mechanism, MotionError, Pose  # noqa: E402


class Functions(unittest.TestCase):
    def test_the_same_in_python_and_modelica(self):
        cases = {"2*pi*time": 2 * math.pi * 0.7, "0.3*sin(3*time)": 0.3 * math.sin(2.1), "0.8*time^2": 0.8 * 0.49,
                 "-time": -0.7, "exp(-time)*2": 2 * math.exp(-0.7), "5": 5.0}
        for text, expected in cases.items():
            with self.subTest(text):
                f = Function(text)
                self.assertAlmostEqual(f(0.7), expected, places=14)
                self.assertNotIn("**", f.modelica())

    def test_steps(self):
        f = Function("step5(time, 0, 0, 1, 2)")
        self.assertEqual((f(-1), f(0.5), f(1), f(3)), (0.0, 1.0, 2.0, 2.0))

    def test_only_formulas(self):
        for text in ("__import__('os')", "time.real", "[1]", "y*2", "sin(", "open('f')", "1 if time else 2"):
            with self.subTest(text), self.assertRaises(MotionError):
                Function(text)(0.0)


class Structure(unittest.TestCase):
    def test_degrees_of_freedom(self):
        # planar loops keep three constraints too many; the slider-crank as well; the spatial one none
        for make, dof, redundant, loops in ((mm.fourbar, 1, 3, 1), (mm.two_link_arm, 2, 0, 0), (mm.slider_crank, 1, 3, 1),
                                            (mm.spatial_loop, 2, 0, 1)):
            with self.subTest(make.__name__):
                tree = make().tree()
                self.assertEqual((tree.dof, tree.redundant, len(tree.loops)), (dof, redundant, loops))

    def test_a_structure_that_cannot_move(self):
        m = mm.fourbar(driver="")
        m.links.append(mm.rod("Brace", m.links[1].com, m.links[3].com, 0.1))
        m.joints += [Joint("E", "revolute", 1, 4, m.links[1].com, mm.MINUS_Y),
                     Joint("F", "revolute", 3, 4, m.links[3].com, mm.MINUS_Y)]
        self.assertEqual(m.tree().dof, 0)

    def test_too_many_drivers_are_refused_by_name(self):
        m = mm.fourbar()
        m.joints[3].driver["rz"] = Function("time")
        with self.assertRaises(MotionError) as caught:
            m.tree()
        self.assertRegex(str(caught.exception), "driver on J[AD]")
        self.assertIn("1 degree(s)", str(caught.exception))

    def test_reactions_equilibrium_cannot_give(self):
        known = mm.fourbar().determinate()
        self.assertIn((0, "tx"), known)
        self.assertNotIn((0, "tz"), known)               # along the pins of a planar linkage
        self.assertEqual(len(mm.two_link_arm().determinate()), 10)

    def test_a_link_nothing_holds_is_free(self):
        m = Mechanism([mm.ground(), Link("Stone", "Stone", 1.0, (0, 0, 1), np.eye(3))], [])
        self.assertEqual(m.tree().dof, 6)
        self.assertEqual(m.joints[0].kind, "free")

    def test_joint_with_itself(self):
        with self.assertRaises(MotionError):
            Mechanism([mm.ground(), mm.rod("R", (0, 0, 0), (1, 0, 0), 1)],
                      [Joint("Loop", "revolute", 1, 1, (0, 0, 0), np.eye(3))]).tree()


class Kinematics(unittest.TestCase):
    def test_fourbar_all_the_way_round(self):
        m, pose = mm.fourbar(), Pose(4)
        pin = m.joints[2].point_a
        for turn in np.linspace(0, 2 * math.pi, 73):
            pose, error = m.solve({(0, "rz"): turn}, pose)
            self.assertLess(error, 1e-10)
            x, z = mm.circle_point(0.1, 0.25, 0.2, 0.3, math.pi / 3 + turn)
            np.testing.assert_allclose(pose.point(2, pin), [x, 0, z], atol=1e-10)

    def test_a_pose_that_does_not_exist(self):
        _pose, error = mm.fourbar(0.2, 0.25, 0.1, 0.3, 0.6).solve({(0, "rz"): 2.5})
        self.assertGreater(error, 1e-3)

    def test_the_jacobian_is_the_derivative(self):
        m = mm.spatial_loop()
        pose, _e = m.solve({(0, "rz"): 0.4})
        J, rng, h = m.jacobian(pose), np.random.default_rng(1), 1e-6
        twist = np.concatenate([np.zeros(6), rng.standard_normal(18)])
        scale = np.concatenate([[m.size if r[0] == "t" else 1.0 for r in j.locks] for j in m.joints])
        gap = lambda p: np.concatenate([m.residual(j, p) for j in m.joints]) / scale
        numeric = (gap(m.move(pose, h * twist)) - gap(m.move(pose, -h * twist))) / (2 * h)
        np.testing.assert_allclose(J @ twist, numeric, atol=1e-6)


class Modelica(unittest.TestCase):
    def test_every_name_is_there_and_every_joint_and_link(self):
        for make in (mm.fourbar, mm.two_link_arm, mm.slider_crank, mm.spatial_loop, lambda: mm.collection()[0]):
            model = motion_modelica.generate(make())
            with self.subTest(model.name):
                self.assertTrue(model.text.startswith("model ") or "\nmodel " in model.text)
                self.assertIn(f"end {model.name};", model.text)
                for link in model.mechanism.links[1:]:
                    self.assertIn(f"\"{link.label}", model.text)
                components = {o.split(".")[0].split("(")[-1].split("[")[0] for o in model.outputs}
                for c in components:
                    self.assertRegex(model.text, rf"\b{c}\b")

    def test_adjustable_models_share_their_structure(self):
        a, b, c = (motion_modelica.generate(m, adjustable=True) for m in
                   (mm.two_link_arm(), mm.two_link_arm(l1=0.5, m2=3.0), mm.two_link_arm(drivers=("time", ""))))
        self.assertEqual(a.structure, b.structure)
        self.assertEqual(a.parameters.keys(), b.parameters.keys())
        self.assertNotEqual(a.structure, c.structure)

    def test_the_library_keeps_its_name(self):
        """An assembly called Modelica would hide the library that its own model uses."""
        m = mm.fourbar()
        for name in ("Modelica", "modelica", "ModelicaServices", "Complex"):
            model = motion_modelica.generate(m, name)
            self.assertNotIn(model.name.lower(), ("modelica", "modelicaservices", "complex"))
            self.assertIn(f"end {model.name};", model.text)

    def test_names_that_modelica_does_not_allow(self):
        used = set()
        names = [motion_modelica.identifier(t, used) for t in ("Part 1", "Part-1", "1st", "end", "Körper", "")]
        self.assertEqual(len(set(names)), len(names))
        for n in names:
            self.assertRegex(n, r"^[A-Za-z_][A-Za-z0-9_]*$")
        self.assertNotIn("end", names)

    def test_a_label_cannot_break_out_of_its_comment(self):
        m = mm.two_link_arm()
        m.links[1].label = 'Arm"; annotation(x) \\'
        text = motion_modelica.generate(m).text
        self.assertIn('Arm\\"; annotation(x) \\\\', text)

    def test_a_load_on_the_joint_that_closes_the_loop(self):
        m = mm.fourbar()
        for j in m.joints:
            j.loads.append(JointLoad(f"Oil {j.name}", "friction", damping=1e-3))
        model = motion_modelica.generate(m)
        self.assertEqual(sorted(model.loads), ["Oil JA", "Oil JB", "Oil JC", "Oil JD"])


if __name__ == "__main__":
    unittest.main()
