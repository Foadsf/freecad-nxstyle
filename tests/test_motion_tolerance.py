# SPDX-License-Identifier: LGPL-2.1-or-later
"""The accuracy of mechanisms against closed-form geometry (no FreeCAD, no JModelica)."""

import math
import os
import re
import sys
import unittest
from pathlib import Path as File

try:
    import numpy as np
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1":
        raise
    raise unittest.SkipTest("numpy is not installed") from None
sys.path.insert(0, str(File(__file__).resolve().parent))
from motion_models import MINUS_Y, circle_point, fourbar, ground, rod, slider_crank, two_link_arm  # noqa: E402
from nxstyle import motion_tolerance as mt  # noqa: E402
from nxstyle.motion_core import Joint, Mechanism, MotionError  # noqa: E402

from test_robot_core import puma  # noqa: E402

LENGTHS = {"crank": 0.1, "coupler": 0.25, "rocker": 0.2, "base": 0.3}


def rocker_angle(angle=math.pi / 3, **lengths):
    v = {**LENGTHS, **lengths}
    x, z = circle_point(v["crank"], v["coupler"], v["rocker"], v["base"], angle)
    return np.arctan2(z, x - v["base"])


def bars(m, t):
    """A tolerance on each bar's length. Joints: JA, JB, JC, JD."""
    return [mt.length(m, 0, 1, t, t, name="crank"), mt.length(m, 1, 2, t, t, name="coupler"),
            mt.length(m, 3, 2, t, t, name="rocker"), mt.length(m, 0, 3, t, t, name="base")]


class FourBar(unittest.TestCase):
    def setUp(self):
        self.m = fourbar()
        self.pose, _e = self.m.solve()

    def test_length_sensitivities(self):
        study = mt.Study(self.m, bars(self.m, 1e-4))
        got = study.sensitivity(mt.Coordinate(3), self.pose)     # JD: rocker to ground, so its angle counts backwards
        for s, name in zip(got, ("crank", "coupler", "rocker", "base")):
            h = 1e-6
            exact = (rocker_angle(**{name: LENGTHS[name] + h}) - rocker_angle(**{name: LENGTHS[name] - h})) / (2 * h)
            self.assertAlmostEqual(abs(s[0, 0]), abs(exact), delta=1e-6 * abs(exact) + 1e-8)
        order = ("crank", "coupler", "rocker", "base")
        signs = {np.sign(s[0, 0] * (rocker_angle(**{n: LENGTHS[n] + 1e-4}) - rocker_angle())) for s, n in zip(got, order)}
        self.assertEqual(len(signs), 1)

    def test_monte_carlo_is_that_of_the_circles(self):
        t = 5e-5
        a = mt.Accuracy(mt.Study(self.m, bars(self.m, t)), mt.Coordinate(3), self.pose, samples=200000)
        rng = np.random.default_rng(99)
        draws = {k: v + rng.normal(0, t / 3, 200000) for k, v in LENGTHS.items()}
        x, z = circle_point(draws["crank"], draws["coupler"], draws["rocker"], draws["base"], math.pi / 3)
        exact = np.arctan2(z, x - draws["base"]) - rocker_angle()
        self.assertAlmostEqual(a.samples.std() / exact.std(), 1, delta=0.01)
        self.assertAlmostEqual(a.rss / 3 / exact.std(), 1, delta=0.01)
        self.assertLess(a.linear_error, 0.01 * a.scale)
        # the worst case: every length at the end that turns the rocker further
        signs = {k: np.sign(rocker_angle(**{k: LENGTHS[k] + t}) - rocker_angle()) for k in LENGTHS}
        worst = rocker_angle(**{k: LENGTHS[k] + signs[k] * t for k in LENGTHS}) - rocker_angle()
        self.assertAlmostEqual(a.worst / worst, 1, delta=2e-3)
        text = a.report("Rocker", 180 / math.pi, "deg")
        for word in ("worst case", "RSS", "Monte Carlo: 200000", "solved exactly", "coupler"):
            self.assertIn(word, text)

    def test_the_estimate_knows_how_play_and_uniform_tolerances_spread(self):
        """Anywhere in a circle is half its radius per axis, evenly over a line 1/sqrt(3) of it, not a third."""
        t, limit = 5e-5, 9e-4
        ds = [mt.length(self.m, 0, 1, t, t, True), mt.length(self.m, 1, 2, t, t, True), mt.length(self.m, 3, 2, t, t)]
        for j in range(4):
            ds += mt.play(self.m, j, 1e-4)
        ds.append(mt.place(self.m, 1, "a", 1e-4))
        a = mt.Accuracy(mt.Study(self.m, ds), mt.Coordinate(3), self.pose, samples=200000, limit=limit)
        self.assertAlmostEqual(a.rss / 3 / a.samples.std(), 1, delta=0.01)
        text = a.report("Rocker", 1.0, "rad", 7)
        sigma = float(re.search(r"sigma of the result ([\d.]+)", text).group(1))
        self.assertAlmostEqual(sigma / a.samples.std(), 1, delta=0.01)
        normal, counted = float(re.search(r"out of spec ([\d.]+) ppm", text).group(1)), a.outside * 1e6
        self.assertGreater(counted, 1000)
        beyond = 1 - math.erf(limit / a.samples.std() / math.sqrt(2))
        self.assertAlmostEqual(normal / (beyond * 1e6), 1, delta=0.05)
        self.assertLess(abs(math.log2(normal / counted)), 1)     # play has an end, a normal curve has not: only roughly
        rows = {line[:26].strip(): float(line[26:].split()[0]) for line in text.splitlines() if line.startswith(("RSS", "worst"))}
        self.assertAlmostEqual(rows["RSS"] / a.rss, 1, delta=1e-3)
        self.assertLess(rows["RSS"], rows["worst case"])
        one = mt.Accuracy(mt.Study(self.m, mt.play(self.m, 1, 1e-4)), mt.Coordinate(3), self.pose, samples=20000)
        self.assertAlmostEqual(one.rss, one.worst)           # three sigma of a play alone would be more than all of it

    def test_exact_solution_is_the_circles(self):
        study = mt.Study(self.m, bars(self.m, 1e-3))
        change = study.exact(mt.Coordinate(3), self.pose, [[1e-3], [-2e-3], [5e-4], [-1e-3]])
        exact = rocker_angle(crank=0.101, coupler=0.248, rocker=0.2005, base=0.299) - rocker_angle()
        self.assertAlmostEqual(abs(change[0]), abs(exact), delta=1e-12)

    def test_play_in_a_pin(self):
        """Play in pin B acts as a crank of another length and angle: the pin's place anywhere in a small circle."""
        c = 2e-4
        study = mt.Study(self.m, mt.play(self.m, 1, c))
        a = mt.Accuracy(study, mt.Point(2, self.m.joints[2].point_a), self.pose, samples=50000)
        exact = []
        for turn in np.linspace(0, 2 * math.pi, 721):
            b = 0.1 * np.array([math.cos(math.pi / 3), math.sin(math.pi / 3)]) + c / 2 * np.array([math.cos(turn), math.sin(turn)])
            x, z = circle_point(math.hypot(*b), 0.25, 0.2, 0.3, math.atan2(b[1], b[0]))
            x0, z0 = circle_point(0.1, 0.25, 0.2, 0.3, math.pi / 3)
            exact.append(math.hypot(x - x0, z - z0))
        self.assertAlmostEqual(a.worst, max(exact), delta=2e-3 * max(exact))
        self.assertLessEqual(a.samples.max(), a.worst * (1 + 1e-9))

    def test_a_dead_centre_is_refused(self):
        # crank and coupler in line, the rocker driven: the crank's own angle is not held by the length of the links
        m = fourbar(driver=None)
        m.joints[3].driver["rz"] = lambda t: 0.0
        x = (0.25 + 0.1, 0.2, 0.3)                           # triangle with crank + coupler as one side
        angle = math.acos((x[0] ** 2 + x[2] ** 2 - x[1] ** 2) / (2 * x[0] * x[2]))
        pose, _error = m.solve({(0, "rz"): angle - math.pi / 3})
        study = mt.Study(m, bars(m, 1e-5))
        with self.assertRaisesRegex(MotionError, "dead centre"):
            study.sensitivity(mt.Coordinate(0), pose)


class Others(unittest.TestCase):
    def test_slider_crank(self):
        """The piston's place for a crank at 40 degrees."""
        m = slider_crank()
        pose, _e = m.solve({(0, "rz"): math.radians(40)})
        study = mt.Study(m, [mt.length(m, 0, 1, 1e-5, 1e-5), mt.length(m, 1, 2, 3e-5, 1e-5)])
        got = study.sensitivity(mt.Coordinate(3, "tz"), pose)
        r, l, a = 0.05, 0.15, math.radians(40)
        root = math.sqrt(l * l - (r * math.sin(a)) ** 2)
        self.assertAlmostEqual(got[0][0, 0], math.cos(a) - r * math.sin(a) ** 2 / root, places=9)
        self.assertAlmostEqual(got[1][0, 0], l / root, places=9)
        a = mt.Accuracy(study, mt.Coordinate(3, "tz"), pose, samples=1000, limit=1e-5)
        self.assertAlmostEqual(a.means.sum(), 1e-5 * l / root, places=12)        # +3/-1 is 1 +- 2
        self.assertGreater(a.outside, 0)

    def test_joint_positions_of_an_arm_are_its_jacobian(self):
        robot = puma()
        m, q = robot.mechanism, np.array([.3, .5, -2, .7, .9, .2])
        study = mt.Study(m, [mt.setting(m, i, "rz", 1e-4) for i in range(6)])
        got = np.hstack(study.sensitivity(mt.Point(6, robot.point), robot.pose(q)))
        np.testing.assert_allclose(got, robot.jacobian(q)[:3], atol=1e-10)

    def test_place_and_tilt_of_a_pin(self):
        m = two_link_arm(drivers=("0*time", "0*time"))
        pose, _e = m.solve()
        tip = mt.Point(2, (0.7, 0, 0))
        place, tilt = mt.place(m, 1, "a", 2e-4), mt.tilt(m, 1, "b", 1e-3)
        study = mt.Study(m, [place, tilt])
        s = study.sensitivity(tip, pose)
        self.assertAlmostEqual(np.linalg.norm(s[0], 2), 1.0, places=12)          # the pin's place carries over 1 to 1
        # tilting the elbow's axis (along Y) turns the forearm (along X, 0.3) sideways, not along itself
        self.assertAlmostEqual(np.linalg.norm(s[1], 2), 0.3, places=9)
        self.assertLess(np.abs(s[1][[0, 2]]).max(), 1e-12)
        a = mt.Accuracy(study, tip, pose, samples=20000, limit=1e-4)
        self.assertAlmostEqual(a.worst, 1e-4 + 3e-4, places=12)
        text = a.report("Tip")
        self.assertIn("Never more than 0.4000", text)
        self.assertIn("beyond 0.1 mm", text)

    def test_refusals(self):
        m = fourbar()
        with self.assertRaisesRegex(MotionError, "not two joints of the same part"):
            mt.length(m, 0, 2, 1e-5, 1e-5)
        with self.assertRaisesRegex(MotionError, "no tolerance and no clearance"):
            mt.Study(m, [])
        with self.assertRaisesRegex(MotionError, "negative"):
            mt.play(m, 1, -1e-5)
        both = Mechanism([ground(), rod("Bar", (0, 0, 0), (1, 0, 0), 1)],
                         [Joint("One", "revolute", 0, 1, (0, 0, 0), MINUS_Y), Joint("Two", "revolute", 0, 1, (0, .1, 0), MINUS_Y)])
        with self.assertRaisesRegex(MotionError, "at the same place"):
            mt.length(both, 0, 1, 1e-5, 1e-5)



if __name__ == "__main__":
    unittest.main()
