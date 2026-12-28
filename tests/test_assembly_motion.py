# SPDX-License-Identifier: LGPL-2.1-or-later
"""The free motion of an assembly against mechanisms whose freedom is known."""

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

try:
    from nxstyle.assembly_motion import free_motion
except ImportError:                       # numpy comes with FreeCAD
    free_motion = None

X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
UP = (X, Y, Z)                            # a joint frame with its z along the world's
ALONG_X = (Y, Z, X)


def joint(kind, a, b, point, frame=UP, **more):
    return dict(name=f"{kind} {a}-{b}", type=kind, a=a, b=b, point=point, frame=frame, **more)


@unittest.skipIf(free_motion is None, "numpy required")
class FreeMotion(unittest.TestCase):
    def near(self, got, want):
        for g, w in zip(got, want):
            self.assertAlmostEqual(g, w, places=6)

    def test_a_free_part_and_a_held_one(self):
        got = free_motion({"base": (0, 0, 0), "part": (50, 0, 0)}, [], ["base"])
        self.assertEqual(got["total"], 6)
        self.assertEqual((got["parts"]["part"]["dof"], got["parts"]["base"]["dof"]), (6, 0))
        self.assertEqual(len(got["parts"]["part"]["slides"]), 3)
        self.assertEqual(len(got["parts"]["part"]["turns"]), 3)

    def test_single_joints(self):
        for kind, dof, slides, turns in (("Fixed", 0, 0, 0), ("Revolute", 1, 0, 1), ("Slider", 1, 1, 0),
                                         ("Cylindrical", 2, 1, 1), ("Ball", 3, 0, 3), ("Parallel", 4, 3, 1),
                                         ("Perpendicular", 5, 3, 2)):
            got = free_motion({"a": (0, 0, 0), "b": (30, 40, 0)},
                              [joint(kind, "a", "b", (10, 0, 5), other_z=X)], ["a"])["parts"]["b"]
            self.assertEqual((got["dof"], len(got["slides"]), len(got["turns"])), (dof, slides, turns), kind)

    def test_the_directions_are_the_joints(self):
        got = free_motion({"a": (0, 0, 0), "b": (30, 40, 0)}, [joint("Slider", "a", "b", (0, 0, 0), ALONG_X)], ["a"])
        self.near(got["parts"]["b"]["slides"][0], X)
        got = free_motion({"a": (0, 0, 0), "b": (30, 40, 7)}, [joint("Revolute", "a", "b", (10, 5, 0))], ["a"])
        point, way = got["parts"]["b"]["turns"][0]
        self.near(way, Z)
        self.near(point[:2], (10, 5))             # the hinge's axis, not the part's middle

    def test_touching_planes_and_two_of_them(self):
        touch = joint("Distance", "a", "b", (0, 0, 0), kinds=("plane", "plane"))
        got = free_motion({"a": (0, 0, 0), "b": (5, 5, 5)}, [touch], ["a"])["parts"]["b"]
        self.assertEqual((got["dof"], len(got["slides"]), len(got["turns"])), (3, 2, 1))
        side = joint("Distance", "a", "b", (0, 0, 0), ALONG_X, kinds=("plane", "plane"))
        got = free_motion({"a": (0, 0, 0), "b": (5, 5, 5)}, [touch, side], ["a"])["parts"]["b"]
        self.assertEqual(got["dof"], 1)
        self.near(got["slides"][0], Y)

    def test_a_plane_four_bar_has_one_freedom(self):
        # counting joints says 18 - 4 * 5 = -2: the loop is what a count gets wrong
        pins = {"A": (0, 0, 0), "B": (10, 30, 0), "C": (60, 40, 0), "D": (70, 0, 0)}
        got = free_motion({"base": (35, -5, 0), "crank": (5, 15, 0), "coupler": (35, 35, 0), "rocker": (65, 20, 0)},
                          [joint("Revolute", "base", "crank", pins["A"]), joint("Revolute", "crank", "coupler", pins["B"]),
                           joint("Revolute", "coupler", "rocker", pins["C"]),
                           joint("Revolute", "base", "rocker", pins["D"])], ["base"])
        self.assertEqual(got["total"], 1)
        self.assertEqual([got["parts"][n]["dof"] for n in ("crank", "coupler", "rocker")], [1, 1, 1])
        # the coupler turns about its instant centre: where the lines A-B and D-C meet
        point, _way = got["parts"]["coupler"]["turns"][0]
        # A-B: (10, 30) t; D-C: (70, 0) + (-10, 40) s  ->  t = 28/7 * ... solved below
        t = 70 * 40 / (10 * 40 + 30 * 10)
        self.near(point[:2], (10 * t, 30 * t))

    def test_couplings_and_unknown_joints(self):
        a = {"base": (0, 0, 0), "one": (0, 0, 0), "two": (30, 0, 0)}
        pins = [joint("Revolute", "base", "one", (0, 0, 0)), joint("Revolute", "base", "two", (30, 0, 0))]
        self.assertEqual(free_motion(a, pins, ["base"])["total"], 2)
        gears = joint("Gears", "one", "two", (0, 0, 0), other_point=(30, 0, 0), ratio=10, ratio2=20)
        self.assertEqual(free_motion(a, pins + [gears], ["base"])["total"], 1)
        screw = free_motion({"base": (0, 0, 0), "nut": (5, 0, 0)}, [
            joint("Cylindrical", "base", "nut", (0, 0, 0)), joint("Screw", "base", "nut", (0, 0, 0), ratio=2)], ["base"])
        self.assertEqual(screw["total"], 1)
        self.assertEqual(free_motion(a, [joint("Something", "one", "two", (0, 0, 0))], ["base"])["unknown"],
                         ["Something one-two"])

    def test_a_second_joint_that_adds_nothing(self):
        pins = [joint("Revolute", "a", "b", (0, 0, 0)), dict(joint("Revolute", "a", "b", (0, 0, 40)), name="again")]
        got = free_motion({"a": (0, 0, 0), "b": (0, 0, 20)}, pins, ["a"])
        self.assertEqual((got["total"], got["redundant"]), (1, ["again"]))

    def test_size_does_not_matter(self):
        for size in (0.1, 1, 1e4):
            c = {"a": (0, 0, 0), "b": (3 * size, 4 * size, 0)}
            hinge = joint("Revolute", "a", "b", (size, 0, 0), (X, (0, math.sqrt(.5), math.sqrt(.5)),
                                                               (0, -math.sqrt(.5), math.sqrt(.5))))
            self.assertEqual(free_motion(c, [hinge], ["a"], size=size)["total"], 1)


if __name__ == "__main__":
    unittest.main()
