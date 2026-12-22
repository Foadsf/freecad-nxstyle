# SPDX-License-Identifier: LGPL-2.1-or-later
"""The robot arm mathematics against published and independently computed values (no FreeCAD, no JModelica)."""

import math
import os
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
from motion_models import Y_AXIS, ground, rod, two_link_arm, two_link_torques  # noqa: E402
from nxstyle.motion_core import (Joint, Link, Mechanism, MotionError, Path, frame_from_z, rotation,  # noqa: E402
                                 rotation_vector)
from nxstyle.robot_core import Robot  # noqa: E402

PI = math.pi
# The Puma 560 of Armstrong, Khatib and Burdick (1986) in standard Denavit-Hartenberg form, SI units
PUMA = {"d": (0.67183, 0, 0.15005, 0.4318, 0, 0), "a": (0, 0.4318, 0.0203, 0, 0, 0),
        "alpha": (PI / 2, 0, -PI / 2, PI / 2, -PI / 2, 0), "m": (0, 17.4, 4.8, 0.82, 0.34, 0.09),
        "r": ((0, 0, 0), (-0.3638, 0.006, 0.2275), (-0.0203, -0.0141, 0.07), (0, 0.019, 0), (0, 0, 0), (0, 0, 0.032)),
        "I": ((0, 0.35, 0), (0.13, 0.524, 0.539), (0.066, 0.086, 0.0125), (0.0018, 0.0013, 0.0018),
              (0.0003, 0.0004, 0.0003), (0.00015, 0.00015, 0.00004))}
QN = np.array([0, PI / 4, -PI, 0, PI / 4, 0])                # its usual "nominal" position, elbow up


def dh(theta, d, a, alpha):
    c, s, ca, sa = math.cos(theta), math.sin(theta), math.cos(alpha), math.sin(alpha)
    return np.array([[c, -s * ca, s * sa, a * c], [s, c * ca, -c * sa, a * s], [0, sa, ca, d], [0, 0, 0, 1]])


def puma(limits=None, swap=(), gravity=9.81):
    """The Puma 560 drawn with all angles zero. ``swap``: joints drawn from the outer part to the inner one."""
    T, links, joints = np.eye(4), [ground()], []
    for k in range(6):
        axes, point = T[:3, :3].copy(), T[:3, 3].copy()
        T = T @ dh(0, PUMA["d"][k], PUMA["a"][k], PUMA["alpha"][k])
        R = T[:3, :3]
        links.append(Link(f"L{k + 1}", mass=max(PUMA["m"][k], 1e-12), com=T[:3, 3] + R @ PUMA["r"][k],
                          inertia=R @ np.diag(PUMA["I"][k]) @ R.T))
        ends = (k + 1, k) if k in swap else (k, k + 1)
        if k in swap:                                        # so that the angle still counts the same way
            axes = axes @ np.diag([1, -1, -1])
        joints.append(Joint(f"J{k + 1}", "revolute", *ends, point, axes, limits={"rz": limits[k]} if limits else None))
    m = Mechanism(links, joints, (0, 0, -gravity), "Puma")
    return Robot(m, 6, T[:3, 3], T[:3, :3])


def straight_arm(limits=None):
    """Six joints without offsets (z y y x y x), so that the wrist's centre can lie on axis 1."""
    points = [np.array(p, float) for p in ((0, 0, 0), (0, 0, .3), (.3, 0, .3), (.55, 0, .3), (.55, 0, .3), (.55, 0, .3))]
    links = [ground()] + [Link(f"L{k + 1}", mass=1.0, com=p, inertia=np.eye(3) * 0.01) for k, p in enumerate(points)]
    joints = [Joint(f"J{k + 1}", "revolute", k, k + 1, p, frame_from_z(a), limits={"rz": (limits or {}).get(k, (None, None))})
              for k, (p, a) in enumerate(zip(points, ((0, 0, 1), (0, 1, 0), (0, 1, 0), (1, 0, 0), (0, 1, 0), (1, 0, 0))))]
    return Robot(Mechanism(links, joints), 6, points[-1] + [0.08, 0, 0])


def same_set(test, found, expected, places=7):
    """The same configurations, angles taken modulo a full turn."""
    test.assertEqual(len(found), len(expected), (np.degrees(found).round(2), np.degrees(expected).round(2)))
    for q in expected:
        gap = min(np.abs((np.asarray(x) - q + PI) % (2 * PI) - PI).max() for x in found)
        test.assertLess(gap, 10 ** -places)


class PumaTest(unittest.TestCase):
    """Reference numbers: Robotics Toolbox for Python 1.1 (rtb.models.DH.Puma560, motor inertia and friction off)."""

    def setUp(self):
        self.robot = puma()

    def test_forward_kinematics(self):
        E, p = self.robot.tool(QN)
        np.testing.assert_allclose(p, [0.5963031486, -0.15005, 0.6574757323], atol=1e-9)
        np.testing.assert_allclose(E, [[0, 0, 1], [0, 1, 0], [-1, 0, 0]], atol=1e-12)

    def test_forward_kinematics_is_the_chain_of_dh_matrices(self):
        for q in np.random.default_rng(3).uniform(-PI, PI, (20, 6)):
            T = np.eye(4)
            for k in range(6):
                T = T @ dh(q[k], PUMA["d"][k], PUMA["a"][k], PUMA["alpha"][k])
            E, p = self.robot.tool(q)
            np.testing.assert_allclose(p, T[:3, 3], atol=1e-12)
            np.testing.assert_allclose(E, T[:3, :3], atol=1e-12)

    def test_gravity_and_inverse_dynamics(self):
        np.testing.assert_allclose(self.robot.torques(QN), [0, 31.6398803784, 6.035138023, 0, 0.0282528, 0], atol=2e-9)
        tau = self.robot.torques(QN, [.1, .2, .3, .4, .5, .6], [1, 2, 3, 4, 5, 6])
        np.testing.assert_allclose(tau, [2.3114516945, 36.5649014171, 7.9079607367, 0.0046743194, 0.0407938935,
                                         0.0003571371], atol=2e-9)

    def test_manipulability(self):
        self.assertAlmostEqual(self.robot.dexterity(QN)["manipulability"], 0.07861716534600001, places=12)

    def test_forward_dynamics_undoes_inverse_dynamics(self):
        rng = np.random.default_rng(1)
        q, qd, qdd = rng.uniform(-1, 1, (3, 6))
        f, t = rng.uniform(-5, 5, (2, 3))
        tau = self.robot.torques(q, qd, qdd, force=f, torque=t)
        np.testing.assert_allclose(self.robot.accelerations(q, qd, tau, f, t), qdd, atol=1e-9)
        M = self.robot.mass_matrix(q)
        np.testing.assert_allclose(M, M.T, atol=1e-12)
        self.assertGreater(np.linalg.eigvalsh(M)[0], 0)

    def test_tool_load_is_the_transposed_jacobian(self):
        q = np.array([.3, .5, -2, .7, .9, .2])
        load = np.array([10, -20, 30, 1, 2, -3.0])
        more = self.robot.torques(q, force=load[:3], torque=load[3:]) - self.robot.torques(q)
        np.testing.assert_allclose(more, self.robot.jacobian(q).T @ load, atol=1e-11)

    def test_jacobian_is_the_derivative(self):
        q, h = np.array([.3, .5, -2, .7, .9, .2]), 1e-6
        J = self.robot.jacobian(q)
        for k in range(6):
            step = h * np.eye(6)[k]
            (E1, p1), (E0, p0) = self.robot.tool(q + step), self.robot.tool(q - step)
            np.testing.assert_allclose((p1 - p0) / (2 * h), J[:3, k], atol=1e-8)
            np.testing.assert_allclose(rotation_vector(E1 @ E0.T) / (2 * h), J[3:, k], atol=1e-8)

    def test_many_at_once(self):
        q = np.random.default_rng(5).uniform(-2, 2, (7, 6))
        tau, J, p = self.robot.torques(q, q, q), self.robot.jacobian(q), self.robot.tool(q)[1]
        for k in range(7):
            np.testing.assert_allclose(tau[k], self.robot.torques(q[k], q[k], q[k]), atol=1e-12)
            np.testing.assert_allclose(J[k], self.robot.jacobian(q[k]), atol=1e-13)
            np.testing.assert_allclose(p[k], self.robot.tool(q[k])[1], atol=1e-13)

    def test_joints_drawn_the_other_way(self):
        other, rng = puma(swap=(1, 3, 4)), np.random.default_rng(8)
        q, qd, qdd = rng.uniform(-2, 2, (3, 6))
        np.testing.assert_allclose(other.tool(q)[1], self.robot.tool(q)[1], atol=1e-12)
        np.testing.assert_allclose(other.torques(q, qd, qdd), self.robot.torques(q, qd, qdd), atol=1e-10)

    def test_inverse_kinematics_finds_all_eight(self):
        """Every reachable pose away from singularities has 8 solutions on a Puma, or 4 near the edge of the reach."""
        rng, counts = np.random.default_rng(11), []
        for q in rng.uniform(-PI, PI, (40, 6)):
            E, p = self.robot.tool(q)
            found = self.robot.inverse(p, E)
            self.assertTrue(found.complete)
            for x in found.inside:
                E1, p1 = self.robot.tool(x)
                np.testing.assert_allclose(p1, p, atol=1e-9)
                np.testing.assert_allclose(E1, E, atol=1e-8)
            gap = min(np.abs((x - q + PI) % (2 * PI) - PI).max() for x in found.inside)
            self.assertLess(gap, 1e-6)
            counts.append(len(found.inside))
        self.assertLessEqual(set(counts), {4, 8})
        self.assertGreater(counts.count(8), 20)

    def test_search_agrees_with_geometry(self):
        q = np.array([.3, .5, -2, .7, .9, .2])
        E, p = self.robot.tool(q)
        exact = self.robot.inverse(p, E).inside
        self.robot._closed_form = lambda *a: None
        searched = self.robot.inverse(p, E, seeds=400)
        self.assertFalse(searched.complete)
        same_set(self, searched.inside, exact, 6)

    def test_reference_chooses_the_solution(self):
        q = np.array([.3, .5, -2, .7, .9, .2])
        E, p = self.robot.tool(q)
        np.testing.assert_allclose(self.robot.inverse(p, E, reference=q + 0.05).inside[0], q, atol=1e-8)

    def test_limits_and_out_of_reach(self):
        q = np.array([.3, .5, -2, .7, .9, .2])
        E, p = self.robot.tool(q)
        tight = puma([(-0.2, 0.2), (-PI, PI), (-PI, PI), (-PI, PI), (-PI, PI), (-PI, PI)])
        found = tight.inverse(p, E)
        self.assertFalse(found)
        self.assertEqual(len(found.outside), 8)
        self.assertIn("exceeds J1 by", found.text(tight))
        near = [s for s in found.outside if abs(s[0][0] - 0.3) < 1e-9]
        self.assertAlmostEqual(near[0][1][0], 0.1, places=9)

        far = self.robot.inverse(np.array([2.0, 0, 0.67183]), E)
        self.assertFalse(far)
        self.assertEqual(far.outside, [])
        self.assertIn("Out of reach", far.text(self.robot))
        # the farthest the wrist gets from joint 1's axis at the shoulder's height is a known length
        wrist = math.hypot(0.4318 + math.hypot(0.4318, 0.0203), 0.15005)
        far = self.robot.inverse(np.array([2.0, 0, 0.67183]), mode="position")
        self.assertAlmostEqual(far.distance, 2 - wrist, places=6)

    def test_wrist_singularity(self):
        q = np.array([.3, .5, -2, .4, 0, .2])
        E, p = self.robot.tool(q)
        self.assertLess(self.robot.dexterity(q)["smallest"], 1e-12)
        self.assertEqual(self.robot.dexterity(q)["condition"], math.inf)
        found = self.robot.inverse(p, E)
        self.assertTrue(found)
        self.assertTrue(found.infinite)
        self.assertIn("infinitely many", found.text(self.robot))
        self.assertAlmostEqual(min(abs(x[4]) for x in found.inside), 0, places=6)

    def test_a_straight_wrist_keeps_to_the_limits(self):
        """Only the sum (or difference) of joints 4 and 6 counts; any split of it within the limits will do."""
        rng = np.random.default_rng(5)
        for turn in (0.0, PI):                               # stretched, and folded back
            for _ in range(6):
                q = rng.uniform(-1, 1, 6)
                q[4] = turn
                four, six = rng.uniform(0.02, 0.5, 2)
                arm = straight_arm({3: (q[3] - four, q[3] + four / 2), 5: (q[5] - six / 3, q[5] + six)})
                E, p = arm.tool(q)
                found = arm.inverse(p, E, np.zeros(6))
                self.assertTrue(found, (np.degrees(q).round(2), found.text(arm)))
                for x in found.inside:
                    self.assertEqual(arm.beyond(x), {})
                    np.testing.assert_allclose(arm.error(x, p, E), 0, atol=1e-9)
                self.assertTrue(any(np.abs((x - q + PI) % (2 * PI) - PI)[[0, 1, 2, 4]].max() < 1e-6 for x in found.inside))
        arm = straight_arm({3: (-0.5, 0.5), 5: (-0.5, 0.5)})         # 4 and 6 add up to more than both allow
        E, p = arm.tool([0.2, 0.3, 0.6, 0.8, 0, 0.7])
        self.assertFalse(any(abs(x[4]) < 1e-6 for x in arm.inverse(p, E).inside))

    def test_the_reference_splits_a_straight_wrist(self):
        E, p = straight_arm().tool([0.2, 0.3, 0.6, 0.8, 0, 0.2])
        found = straight_arm().inverse(p, E, [0.2, 0.3, 0.6, 0.35, 0, 0.65])
        np.testing.assert_allclose(found.inside[0], [0.2, 0.3, 0.6, 0.35, 0, 0.65], atol=1e-9)

    def test_wrist_centre_on_the_first_axis(self):
        """Joint 1 is free there, and what the wrist has to do depends on it."""
        rng = np.random.default_rng(6)
        for _ in range(4):
            second = rng.uniform(1.0, 1.4)
            third = math.acos(-0.3 * math.cos(second) / 0.25) - second
            q = np.array([rng.uniform(-2, 2), second, third, *rng.uniform(-1.2, 1.2, 3)])
            free = straight_arm()
            E, p = free.tool(q)
            at = free.frames(q)
            wrist = at[0][2] @ [.55, 0, .3] + at[1][2]
            self.assertLess(np.linalg.norm(wrist[:2]), 1e-12)
            near = free.inverse(p, E, q)
            self.assertTrue(near.infinite)
            np.testing.assert_allclose(near.inside[0], q, atol=1e-7)
            arm = straight_arm({k: (q[k] - 0.1, q[k] + 0.15) for k in (0, 3, 4, 5)})
            found = arm.inverse(p, E, np.zeros(6))
            self.assertTrue(found, (np.degrees(q).round(2), found.text(arm)))
            for x in found.inside:
                self.assertEqual(arm.beyond(x), {})
                np.testing.assert_allclose(arm.error(x, p, E), 0, atol=1e-9)
            self.assertLess(len(found.inside), 9)            # one for each shape of the arm, not a continuum

    def test_reach(self):
        points = self.robot.workspace(20000)
        shoulder = np.array([0, 0, 0.67183])
        most = math.hypot(0.4318 + math.hypot(0.4318, 0.0203), 0.15005)
        radius = np.linalg.norm(points - shoulder, axis=1).max()
        self.assertLess(radius, most + 1e-9)
        self.assertGreater(radius, 0.995 * most)

    def test_straight_line(self):
        start = np.array([0.1, 0.8, -2.6, 0.2, 0.9, 0.1])
        E, p = self.robot.tool(start)
        goal, turn = p + [0.1, 0.2, -0.15], rotation([0.2, -0.3, 0.4])
        motion = self.robot.line(start, goal, turn @ E, duration=2.0, count=41)
        t = np.linspace(0, 2, 301)
        x = t / 2
        s = x ** 3 * (10 - 15 * x + 6 * x * x)
        E1, p1 = self.robot.tool(motion.at(t))
        np.testing.assert_allclose(p1, p + s[:, None] * np.array([0.1, 0.2, -0.15]), atol=2e-7)
        self.assertLess(motion.deviation, 2e-7)
        for k in (100, 200, 300):
            np.testing.assert_allclose(E1[k], rotation(s[k] * np.array([0.2, -0.3, 0.4])) @ E, atol=1e-6)
        h = 1e-5
        np.testing.assert_allclose((motion.at(t[5:-5] + h) - motion.at(t[5:-5] - h)) / (2 * h), motion.at(t[5:-5], 1),
                                   atol=1e-6)
        np.testing.assert_allclose((motion.at(t[5:-5] + h, 1) - motion.at(t[5:-5] - h, 1)) / (2 * h),
                                   motion.at(t[5:-5], 2), atol=1e-5)

    def test_a_line_that_ends_in_another_shape_says_so(self):
        """The line cannot pass from one shape of the arm to another; the tool gets there, the joints do not."""
        start, goal = np.array([0.1, 0.8, -2.6, 0.2, 0.9, 0.1]), np.array([0.2, 0.9, -2.5, 0.3, 1.0, 0.2])
        E, p = self.robot.tool(goal)
        flipped = max(self.robot.inverse(p, E, goal).inside, key=lambda x: np.abs(x[:3] - goal[:3]).max())
        motion = self.robot.line(start, p, E, duration=1.0, count=25)
        self.assertEqual(motion.other_shape(goal), "")
        text = motion.other_shape(flipped)
        self.assertIn("another arm position", text)
        k = int(np.abs(motion.q[-1] - flipped).argmax())
        self.assertIn(f"J{k + 1} ends at {math.degrees(motion.q[-1][k]):.4g} degrees, not {math.degrees(flipped[k]):.4g}", text)

    def test_straight_line_refusals(self):
        start = np.array([0.1, 0.8, -2.6, 0.2, 0.9, 0.1])
        E, p = self.robot.tool(start)
        with self.assertRaisesRegex(MotionError, "leaves the arm's reach after"):
            self.robot.line(start, p + [2.0, 0, 0], duration=1)
        tight = puma([(None, None)] * 4 + [(0.85, 0.95), (None, None)])
        with self.assertRaisesRegex(MotionError, "takes J5 beyond its limit after"):
            tight.line(start, p + [0.1, 0.2, -0.15], duration=1)
        q = np.array([0.1, 0.8, -2.6, 0.0, 0.3, 0.1])        # through the straight wrist
        E, p = self.robot.tool(q)
        through = self.robot.tool(np.array([0.1, 0.8, -2.6, 0.0, -0.3, 0.1]))
        with self.assertRaisesRegex(MotionError, "singular"):
            self.robot.line(q, through[1], through[0], duration=1, count=41)
        with self.assertRaisesRegex(MotionError, "already there"):
            self.robot.line(q, p, E)


class OtherArmsTest(unittest.TestCase):
    def test_two_links(self):
        m = two_link_arm()
        robot = Robot(m, 2, (0.7, 0, 0))
        rng = np.random.default_rng(4)
        for q, qd, qdd in rng.uniform(-3, 3, (10, 3, 2)):
            E, p = robot.tool(q)
            np.testing.assert_allclose(p, [0.4 * math.cos(q[0]) + 0.3 * math.cos(q.sum()), 0,
                                           0.4 * math.sin(q[0]) + 0.3 * math.sin(q.sum())], atol=1e-12)
            np.testing.assert_allclose(robot.torques(q, qd, qdd), two_link_torques(q, qd, qdd), atol=1e-10)
            found = robot.inverse(p, mode="position")        # elbow up and elbow down
            expected = [q, [q[0] + 2 * math.atan2(0.3 * math.sin(q[1]), 0.4 + 0.3 * math.cos(q[1])), -q[1]]]
            same_set(self, found.inside, np.array(expected), 6)
        d = robot.dexterity([0.3, 0.0], "position")
        self.assertLess(d["smallest"], 1e-12)

    def test_cylindrical_and_slider(self):
        """A SCARA: two parallel turns and a spindle that slides and turns."""
        links = [ground(), rod("Arm", (0, 0, .2), (.3, 0, .2), 2), rod("Fore", (.3, 0, .2), (.55, 0, .2), 1.5),
                 rod("Spindle", (.55, 0, .2), (.55, 0, 0), .5)]
        z = np.eye(3)
        joints = [Joint("J1", "revolute", 0, 1, (0, 0, .2), z), Joint("J2", "revolute", 1, 2, (.3, 0, .2), z),
                  Joint("J3", "cylindrical", 2, 3, (.55, 0, .2), z, limits={"tz": (-0.1, 0.1)})]
        robot = Robot(Mechanism(links, joints), 3, (.55, 0, 0), np.eye(3))
        self.assertEqual((robot.n, list(robot.slides)), (4, [False, False, True, False]))
        q = np.array([0.4, 0.9, 0.05, -0.3])
        E, p = robot.tool(q)
        np.testing.assert_allclose(p, [.3 * math.cos(.4) + .25 * math.cos(1.3), .3 * math.sin(.4) + .25 * math.sin(1.3),
                                       .05], atol=1e-12)
        np.testing.assert_allclose(E, rotation([0, 0, 1.0]), atol=1e-12)
        self.assertEqual(len(robot.inverse(p, E).inside), 2)
        self.assertIn("exceeds J3", robot.inverse(p + [0, 0, 0.1], E).text(robot))
        np.testing.assert_allclose(robot.torques(np.zeros(4))[2], 0.5 * 9.80665, atol=1e-12)
        tilted = robot.inverse(p, rotation([0.1, 0, 0]) @ E)       # it cannot tilt its tool
        self.assertFalse(tilted)
        self.assertAlmostEqual(tilted.angle, 0.1, places=2)

    def test_refusals(self):
        from motion_models import fourbar
        with self.assertRaisesRegex(MotionError, "closed loop"):
            Robot(fourbar(), 3, (0, 0, 0))
        with self.assertRaisesRegex(MotionError, "fixed to the ground"):
            Robot(two_link_arm(), 0, (0, 0, 0))
        m = Mechanism([ground(), rod("Bar", (0, 0, 0), (1, 0, 0), 1)], [Joint("Ball", "ball", 0, 1, (0, 0, 0), np.eye(3))])
        with self.assertRaisesRegex(MotionError, "Ball is a ball joint"):
            Robot(m, 1, (1, 0, 0))
        m = Mechanism([ground(), rod("Bar", (0, 0, 0), (1, 0, 0), 1)],
                      [Joint("Rail", "slider", 0, 1, (0, 0, 0), frame_from_z([1, 0, 0]))])
        with self.assertRaisesRegex(MotionError, "slides without limits"):
            Robot(m, 1, (1, 0, 0)).workspace(100)

    def test_side_branch_and_payload(self):
        m = two_link_arm(drivers=(None, None))
        m.links.append(Link("Box", "Box", 2.0, (0.7, 0, 0), np.eye(3) * 1e-3))
        m.joints.append(Joint("Glue", "fixed", 2, 3, (0.7, 0, 0), Y_AXIS))
        robot = Robot(m, 3, (0.7, 0, 0))
        bare = Robot(two_link_arm(), 2, (0.7, 0, 0))
        more = robot.torques(np.zeros(2)) - bare.torques(np.zeros(2))
        np.testing.assert_allclose(more, 2 * 9.80665 * np.array([0.7, 0.3]), atol=1e-12)
        m.joints[-1] = Joint("Hinge", "revolute", 2, 3, (0.7, 0, 0), Y_AXIS)
        side = Robot(m, 2, (0.7, 0, 0))
        self.assertEqual(side.locked, ["Hinge"])
        np.testing.assert_allclose(side.torques(np.zeros(2)), robot.torques(np.zeros(2)), atol=1e-12)

    def test_point_to_point(self):
        robot = Robot(two_link_arm(), 2, (0.7, 0, 0))
        motion = robot.point_to_point([0, 0], [1.0, -0.5], speed=[2.0, 2.0], acceleration=[8.0, 8.0])
        t = np.linspace(0, motion.time[-1], 2001)
        self.assertAlmostEqual(np.abs(motion.at(t, 1)).max(), 1.875 / motion.time[-1], places=5)
        self.assertLessEqual(np.abs(motion.at(t, 1)).max(), 2.0 + 1e-9)
        self.assertAlmostEqual(motion.time[-1], max(1.875 / 2, math.sqrt(10 / math.sqrt(3) / 8)), places=12)
        np.testing.assert_allclose(motion.at(t, 0)[-1], [1.0, -0.5], atol=1e-14)
        self.assertIn("Elbow", motion.report())
        with self.assertRaisesRegex(MotionError, "same"):
            robot.point_to_point([0, 0], [0, 0], speed=[1, 1])


class PathTest(unittest.TestCase):
    def test_a_quintic_is_exact(self):
        f = np.polynomial.Polynomial([1, -2, 0.5, 3, -1, 0.2])
        knots = np.array([0.0, 0.3, 1.1, 2.0])
        path = Path(knots, f(knots), f.deriv()(knots), f.deriv(2)(knots))
        t = np.linspace(0, 2, 101)
        for order, g in enumerate((f, f.deriv(), f.deriv(2))):
            np.testing.assert_allclose(path.sample(t, order), g(t), atol=1e-11)
        self.assertAlmostEqual(path(5.0), f(2.0))
        self.assertEqual(path.sample(np.array([-1.0, 5.0]), 1).tolist(), [0, 0])
        for bad in ([0, 0], [1, 0]):
            with self.assertRaises(MotionError):
                Path(bad, [0, 0], [0, 0], [0, 0])


if __name__ == "__main__":
    unittest.main()
