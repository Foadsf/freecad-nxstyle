# SPDX-License-Identifier: LGPL-2.1-or-later
"""The optimizer on problems whose answer is known (numpy and SciPy, no FreeCAD, no JModelica)."""

import itertools
import math
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import numpy as np
    import scipy.optimize  # noqa: F401
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1":
        raise
    raise unittest.SkipTest("numpy or SciPy is not installed") from None
from nxstyle.optimize_core import Failure, Goal, OptimizeError, Variable, optimize  # noqa: E402


class Known(unittest.TestCase):
    def test_a_can_of_given_volume_with_the_least_sheet(self):
        # height = diameter: r = (V / 2 pi)^(1/3)
        volume = 330.0
        r = (volume / (2 * math.pi)) ** (1 / 3)
        found = optimize(lambda x: (2 * math.pi * x[0] * (x[0] + x[1]), math.pi * x[0] ** 2 * x[1]),
                         [Variable("radius", 1, 10, 3), Variable("height", 1, 30, 20)],
                         [Goal("sheet", "Minimize"), Goal("volume", "At Least", volume)])
        self.assertTrue(found.complete and found.best.feasible)
        self.assertAlmostEqual(found.best.x[0], r, delta=2e-3 * r)
        self.assertAlmostEqual(found.best.values[0], 6 * math.pi * r * r, delta=1e-5 * 6 * math.pi * r * r)
        self.assertLess(len(found.history), 120)

    def test_from_wherever_it_starts(self):
        random = np.random.default_rng(3)
        for volume, radius, height in random.uniform((50, 2, 5), (2000, 12, 50), (60, 3)):
            with self.subTest(volume=volume, radius=radius, height=height):
                found = optimize(lambda x: (2 * math.pi * x[0] * (x[0] + x[1]), math.pi * x[0] ** 2 * x[1]),
                                 [Variable("radius", 1, 15, radius), Variable("height", 1, 60, height)],
                                 [Goal("sheet", "Minimize"), Goal("volume", "At Least", volume)])
                exact = 6 * math.pi * (volume / (2 * math.pi)) ** (2 / 3)
                self.assertAlmostEqual(found.best.values[0], exact, delta=1e-5 * exact)

    def test_a_corner_of_the_limits(self):
        # Hock and Schittkowski's problem 24 has its optimum where two limits meet: (3, sqrt 3), value -1
        def evaluate(x):
            a, b = x
            return (((a - 3) ** 2 - 9) * b ** 3 / (27 * math.sqrt(3)), a / math.sqrt(3) - b, a + math.sqrt(3) * b,
                    a + math.sqrt(3) * b)
        found = optimize(evaluate, [Variable("a", 0, 6, 1), Variable("b", 0, 6, 0.5)],
                         [Goal("f", "Minimize"), Goal("one", "At Least", 0), Goal("two", "At Least", 0),
                          Goal("three", "At Most", 6)])
        self.assertAlmostEqual(found.best.values[0], -1.0, places=5)
        self.assertAlmostEqual(found.best.x[0], 3.0, places=3)

    def test_the_largest_of_several_peaks_needs_several_starts(self):
        f = lambda x: (math.sin(3 * x[0]) + 0.3 * x[0],)
        variables, goals = [Variable("x", 0, 6, 0.4)], [Goal("height", "Maximize")]
        exact = max(f((x,))[0] for x in np.linspace(0, 6, 600001))
        self.assertLess(optimize(f, variables, goals).best.values[0], exact - 0.5)
        found = optimize(f, variables, goals, starts=8)
        self.assertAlmostEqual(found.best.values[0], exact, places=6)
        self.assertIn("of 8 starting points led to the best design", found.notes[0])

    def test_steps_against_every_combination(self):
        # a beam's width and height in steps of 5: the lightest that is stiff and strong enough
        def evaluate(x):
            b, h = x
            return b * h, b * h ** 3 / 12, b * h * h / 6
        variables = [Variable("width", 10, 80, 60, 5), Variable("height", 10, 100, 80, 5)]
        goals = [Goal("area", "Minimize"), Goal("I", "At Least", 1.31e6), Goal("W", "At Least", 3.3e4),
                 ]
        found = optimize(evaluate, variables, goals)
        fits = [(b * h, b, h) for b, h in itertools.product(range(10, 81, 5), range(10, 101, 5))
                if evaluate((b, h))[1] >= 1.31e6 and evaluate((b, h))[2] >= 3.3e4]
        self.assertEqual(found.best.values[0], min(fits)[0])
        self.assertTrue(all(abs(x / 5 - round(x / 5)) < 1e-9 for x in found.best.x))

    def test_steps_do_not_lose_the_design_there_was(self):
        """The present design can be the best one on the steps: it has been tried, and still counts."""
        bowl = lambda x: [(x[0] - 10) ** 2 + 1]
        found = optimize(bowl, [Variable("x", 0, 20, 10, 1)], [Goal("f", "Minimize")])
        self.assertEqual(found.best.x, (10.0,))
        found = optimize(lambda x: [x[0], x[0]], [Variable("x", 40, 90, 50, 5)], [Goal("m", "Minimize"), Goal("g", "At Least", 50)])
        self.assertEqual(found.best.x, (50.0,))
        found = optimize(lambda x: [x[0], x[0]], [Variable("x", 40, 90, 60, 5)], [Goal("m", "Minimize"), Goal("g", "At Least", 50)])
        self.assertEqual(found.best.x, (50.0,))              # exactly, not the 49.99999999999 that the search ran into
        # better than what the search finds near its own optimum: a narrow valley at the start, on the steps
        narrow = lambda x: [min(abs(x[0] - 4) * 50, 1 + (x[0] - 15.5) ** 2)]
        found = optimize(narrow, [Variable("x", 0, 20, 4, 1)], [Goal("f", "Minimize")], starts=4)
        self.assertEqual(found.best.x, (4.0,))
        rng = np.random.default_rng(8)
        for _ in range(25):
            top, start = rng.uniform(1, 19, 2), rng.integers(0, 21, 2).astype(float)
            f = lambda x, top=top: [(x[0] - top[0]) ** 2 + 2 * (x[1] - top[1]) ** 2 + (x[0] - top[0]) * (x[1] - top[1])]
            found = optimize(f, [Variable(n, 0, 20, s, 1) for n, s in zip("xy", start)], [Goal("f", "Minimize")])
            every = min(f(x)[0] for x in itertools.product(range(21), repeat=2))
            self.assertAlmostEqual(found.best.values[0], every)

    def test_the_largest_number_of_designs_while_going_to_the_steps(self):
        """Whenever it ends, there is a design, never worse than the first one, and it is said when it is off its steps."""
        bowl = lambda x: [(x[0] - 13.4) ** 2 + (x[1] - 7.3) ** 2]
        kinds = set()
        for limit in range(1, 60):
            found = optimize(bowl, [Variable("x", 0, 20, 2, 1), Variable("y", 0, 20, 2, 1)], [Goal("f", "Minimize")], limit=limit)
            self.assertIsNotNone(found.best, limit)
            self.assertLessEqual(found.best.values[0], found.first.values[0])
            if limit >= 12:                                  # the optimum is known: at most a step away from it from now on
                self.assertLessEqual(found.best.values[0], 1.0, limit)
            off = any(abs(x - round(x)) > 1e-9 for x in found.best.x)
            self.assertEqual(off, any("not on their steps" in n for n in found.notes), limit)
            kinds.add((found.complete, off))
        self.assertEqual(kinds, {(True, False), (False, False), (False, True)})
        # on the steps already, but not yet within the limit: the design that keeps it is worth more
        for limit in range(3, 60):
            found = optimize(lambda x: [x[0] + x[1], x[0] * x[1]], [Variable("x", 1, 20, 9, 1), Variable("y", 1, 20, 9.5)],
                             [Goal("f", "Minimize"), Goal("g", "At Least", 30.5)], limit=limit)
            self.assertTrue(found.best.feasible, limit)

    def test_one_variable_on_steps_and_one_free(self):
        # a flat bar of 3, 4, 5... mm sheet whose width follows
        found = optimize(lambda x: (x[0] * x[1] + 0.1 * x[1] ** 2, x[0] * x[1] ** 2),
                         [Variable("thickness", 3, 12, 8, 1), Variable("width", 5, 60, 40)],
                         [Goal("cost", "Minimize"), Goal("strength", "At Least", 2000)])
        exact = min((t * math.sqrt(2000 / t) + 200 / t, t) for t in range(3, 13))
        self.assertAlmostEqual(found.best.values[0], exact[0], delta=1e-4 * exact[0])
        self.assertAlmostEqual(found.best.x[0], exact[1], places=9)


class Trouble(unittest.TestCase):
    def test_designs_that_cannot_be_built_are_avoided(self):
        def evaluate(x):
            if x[0] + x[1] < 3:
                raise Failure("the sketch does not close")
            return x[0] ** 2 + x[1] ** 2, x[0]
        found = optimize(evaluate, [Variable("a", 0, 5, 4), Variable("b", 0, 5, 4)],
                         [Goal("size", "Minimize"), Goal("a", "At Most", 5)])
        self.assertTrue(any(d.error for d in found.history))
        self.assertLess(found.best.values[0], 4.75)          # 4.5 lies on the edge of what can be built

    def test_no_design_keeps_the_limits(self):
        found = optimize(lambda x: (x[0], x[0]), [Variable("x", 0, 1, 0.5)],
                         [Goal("x", "Minimize"), Goal("x", "At Least", 2)])
        self.assertFalse(found.best.feasible)
        self.assertAlmostEqual(found.best.x[0], 1.0)         # the one that comes closest

    def test_the_start_has_to_work(self):
        def evaluate(x):
            raise Failure("Sketch cannot be solved")
        with self.assertRaisesRegex(OptimizeError, "as it is now cannot be evaluated: Sketch cannot be solved"):
            optimize(evaluate, [Variable("x", 0, 1, 0.5)], [Goal("x", "Minimize")])

    def test_the_largest_number_of_designs(self):
        found = optimize(lambda x: (100 * (x[1] - x[0] ** 2) ** 2 + (1 - x[0]) ** 2,),
                         [Variable("a", -2, 2, -1.2), Variable("b", -2, 2, 1)], [Goal("f", "Minimize")], limit=9)
        self.assertEqual(len(found.history), 9)
        self.assertFalse(found.complete)
        self.assertIn("Stopped after 9 designs", found.notes[-1])
        self.assertTrue(found.best.better_than(found.first))

    def test_cancel(self):
        count = []

        def evaluate(x):
            count.append(x)
            return ((x[0] - 0.3) ** 2,)
        self.assertIsNone(optimize(evaluate, [Variable("x", 0, 1, 0.9)], [Goal("f", "Minimize")],
                                   cancelled=lambda: len(count) >= 2))
        self.assertEqual(len(count), 2)

    def test_refusals(self):
        x, f = Variable("x", 0, 1, 0.5), lambda x: x
        for variables, goals, words in (
                ([], [Goal("f", "Minimize")], "no Variable"), ([x], [Goal("f", "At Most", 1)], "within the limits"),
                ([x], [Goal("mass", "Minimize"), Goal("torque", "Minimize")], "only be limits: mass, torque")):
            with self.subTest(words), self.assertRaisesRegex(OptimizeError, words):
                optimize(f, variables, goals)
        for values, words in (((1, 0, 0.5), "not below"), ((0, 1, 2), "which is not between"),
                              ((0.1, 0.4, 0.2, 0.5), "no multiple of 0.5"), ((0, math.nan, 0), "must be numbers")):
            with self.subTest(words), self.assertRaisesRegex(OptimizeError, words):
                Variable("x", *values)


if __name__ == "__main__":
    unittest.main()
