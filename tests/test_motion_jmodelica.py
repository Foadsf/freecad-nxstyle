# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Motion application's models compiled by the real JModelica, against closed-form solutions.

Skipped where JModelica is not installed, unless NXSTYLE_REQUIRE_JMODELICA=1 (CI sets it)."""

import math
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from nxstyle import jmodelica  # noqa: E402

REQUIRED = os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1"
try:
    import numpy as np
    from scipy.integrate import solve_ivp
    from scipy.special import ellipk
    READY = jmodelica.discover() is not None
except ImportError:
    if REQUIRED:
        raise
    READY = False
if READY or REQUIRED:
    import motion_models as mm
    from nxstyle import motion_modelica, motion_run
    from nxstyle.motion_core import JointLoad, MotionError

needs = unittest.skipUnless(READY or REQUIRED, "JModelica (or numpy and scipy) is not installed")
_solutions, _lock = {}, threading.Lock()


def solved(key, make, *args, **kwargs):
    """Each mechanism is solved once."""
    with _lock:
        if key not in _solutions:
            _solutions[key] = motion_run.solve(make(), *args, **kwargs)
        return _solutions[key]


@needs
class Experiments(unittest.TestCase):
    """The independent experiments of motion_models.collection, one compilation."""

    @classmethod
    def setUpClass(cls):
        cls.mechanism, cls.index = mm.collection()
        cls.s = solved("collection", lambda: cls.mechanism, 2.0, 2000, 1e-10)

    def test_pendulum_period_at_a_large_angle(self):
        length, width = 0.5, 0.01
        k = (length ** 2 + width ** 2) / 12 + (length / 2) ** 2
        period = 4 * math.sqrt(k / (mm.G * length / 2)) * ellipk(math.sin(1.0) ** 2)
        angle = 2.0 + self.s.coordinate(self.index["Pendulum pin"])
        # the first time it is back at rest, from the zero of the speed after one full swing
        w, t = self.s.coordinate(self.index["Pendulum pin"], "rz", "_v"), self.s.time
        zeros = [t[i] + (t[i + 1] - t[i]) * w[i] / (w[i] - w[i + 1]) for i in range(1, len(t) - 1) if w[i] * w[i + 1] < 0]
        self.assertAlmostEqual(zeros[0], period / 2, delta=1e-5)
        self.assertAlmostEqual(angle.min(), -2.0, delta=1e-5)

    def test_pendulum_pin_carries_weight_and_centripetal_force(self):
        i = self.index["Pendulum pin"]
        force, _torque = self.s.reaction(i)
        angle, w = 2.0 + self.s.coordinate(i), self.s.coordinate(i, "rz", "_v")
        along = force @ self.mechanism.joints[i].axes_a.T
        rod = np.column_stack([np.sin(angle), 0 * angle, -np.cos(angle)])
        # along the rod: the pin pulls with m g cos + m r w^2
        self.assertLess(np.abs(-(along * rod).sum(1) - 2.0 * (mm.G * np.cos(angle) + 0.25 * w ** 2)).max(), 1e-6)

    def test_damped_spring(self):
        m, k, c, x0 = 2.0, 800.0, 4.0, 0.05
        t, decay = self.s.time, c / (2 * m)
        w = math.sqrt(k / m - decay ** 2)
        exact = x0 - x0 * np.exp(-decay * t) * (np.cos(w * t) + decay / w * np.sin(w * t))
        i = self.index["Spring slide"]
        self.assertLess(np.abs(self.s.coordinate(i, "tz") - exact).max(), 1e-7)
        pull = -k * (self.s.coordinate(i, "tz") - x0) - c * self.s.coordinate(i, "tz", "_v")
        self.assertLess(np.abs(self.s.load("Spring") - pull).max(), 1e-6)

    def test_coulomb_friction_stops_a_puck(self):
        i = self.index["Friction slide"]                    # joint from the puck to the ground: signs turn round
        v = self.s.coordinate(i, "tz", "_v")
        stop = 2.0 * 1.5 / 3.0                              # v m / F = 1 s
        self.assertAlmostEqual(np.interp(0.5, self.s.time, v), 1.0, delta=1e-6)
        self.assertLess(abs(v[-1]), 1e-3)
        self.assertAlmostEqual(self.s.coordinate(i, "tz")[-1], 2.0 * stop / 2, delta=2e-3)

    def test_end_stops_return_the_energy(self):
        x = self.s.coordinate(self.index["Stop slide"], "tz")
        v = self.s.coordinate(self.index["Stop slide"], "tz", "_v")
        free = (x > -0.1) & (x < 0.2)
        self.assertGreater(x.max(), 0.2)
        self.assertLess(x.max(), 0.2 + 0.01)
        self.assertGreater(x.min(), -0.1 - 0.01)
        self.assertLessEqual(np.abs(v[free]).max(), 1.0 + 1e-6)

    def test_thrown_box(self):
        i = self.index["Throw"]
        k = self.mechanism.joints[i].b
        t = self.s.time
        exact = np.column_stack([4 + t, -0.5 * t, 6 * t - mm.G * t ** 2 / 2])
        self.assertLess(np.abs(self.s.point(k, (4, 0, 0)) - exact).max(), 1e-7)
        Q, inertia = self.s.Q[:, k], self.mechanism.links[k].inertia
        momentum = np.einsum("kij,kj->ki", Q @ inertia @ np.swapaxes(Q, 1, 2), self.s.omega[:, k])
        self.assertLess(np.abs(momentum - inertia @ [0.3, 8.0, 0.2]).max(), 1e-6)
        self.assertGreater(np.abs(self.s.omega[:, k, 0]).max(), 0.5)     # it does tumble

    def test_pendulum_on_a_ball_joint(self):
        k = self.mechanism.joints[self.index["Ball pin"]].b
        i = 1e-9 + 0.4 ** 2
        exact = solve_ivp(lambda _t, y: [y[1], -0.4 * mm.G / i * math.sin(y[0])], (0, 2), [0.3, 0], rtol=1e-11,
                          atol=1e-12, t_eval=self.s.time).y[0]
        path = self.s.point(k, self.mechanism.links[k].com) - [5, 0, 0]
        self.assertLess(np.abs(np.arctan2(path[:, 1], -path[:, 2]) - exact).max(), 1e-6)

    def test_motor_against_drag(self):
        i, c, a = 0.02, 0.03, 0.5
        t = self.s.time
        exact = a / c * (t - i / c * (1 - np.exp(-c * t / i)))
        self.assertLess(np.abs(self.s.coordinate(self.index["Wheel pin"], "rz", "_v") - exact).max(), 1e-6)

    def test_forces_on_a_bar(self):
        def rate(_t, y):
            c, s = math.cos(y[0]), math.sin(y[0])
            tip = np.array([0.5 * c, 0.5 * s])
            strap = np.array([0.5, 0.5]) - tip
            length = np.linalg.norm(strap)
            pull = 4.0 * (length - 0.3) * strap / length
            force = pull + [0, 0.2] + 0.1 * np.array([-s, c])
            return [y[1], (tip[0] * force[1] - tip[1] * force[0] - 0.15) / 0.1]
        exact = solve_ivp(rate, (0, 2), [0, 0], rtol=1e-11, atol=1e-12, t_eval=self.s.time).y[0]
        self.assertGreater(np.ptp(exact), 0.5)
        self.assertLess(np.abs(self.s.coordinate(self.index["Bar pin"]) - exact).max(), 1e-6)

    def test_csv_has_every_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "motion.csv"
            self.s.write_csv(path)
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        self.assertEqual(len(lines), 2002)
        self.assertIn("Pendulum pin angle [deg]", lines[0])
        self.assertEqual(len(lines[1].split(",")), len(lines[0].split(",")))


@needs
class Loops(unittest.TestCase):
    def test_driven_fourbar(self):
        s = solved("fourbar", mm.fourbar, 1.0, 360, 1e-10)
        x, z = mm.circle_point(0.1, 0.25, 0.2, 0.3, math.pi / 3 + 2 * math.pi * s.time)
        pin = s.point(2, s.mechanism.joints[2].point_a)
        self.assertLess(np.abs(pin - np.column_stack([x, 0 * x, z])).max(), 1e-9)
        self.assertLess(max(s.closure()), 1e-9)
        # the driver's work is the change of energy
        kinetic, potential = s.energy()
        power = s.drive(0) * s.coordinate(0, "rz", "_v")
        work = np.concatenate([[0], np.cumsum((power[1:] + power[:-1]) / 2 * np.diff(s.time))])
        self.assertLess(np.abs(work - (kinetic + potential - kinetic[0] - potential[0])).max(), 2e-4 * np.ptp(potential))
        # Newton's law for the whole linkage, in the plane
        m = s.mechanism
        inertia = sum(k.mass * (s.acceleration[:, i] - m.gravity) for i, k in enumerate(m.links))
        a = s.reaction(0)[0] @ m.joints[0].axes_a.T
        d = -np.einsum("kij,kj->ki", s.Q[:, 3] @ m.joints[3].axes_a, s.reaction(3)[0])
        self.assertLess(np.abs(a + d - inertia)[:, [0, 2]].max(), 1e-9)
        self.assertEqual(len(s.not_determined()), 4)
        # the rates of the joint that closes the loop, against the differences of its angle
        for order, of in (("_v", ""), ("_a", "_v")):
            for make, joint, row in ((s, 3, "rz"), (solved("slider crank", mm.slider_crank, 0.4, 400, 1e-10), 3, "tz")):
                rate, slope = make.coordinate(joint, row, order), np.gradient(make.coordinate(joint, row, of), make.time)
                self.assertLess(np.abs(rate - slope)[2:-2].max(), 2e-3 * np.abs(rate).max())

    def test_sides_of_a_joint_do_not_matter(self):
        s, t = solved("fourbar", mm.fourbar, 1.0, 360, 1e-10), solved("swapped", lambda: mm.fourbar(swap=True), 1.0, 360,
                                                                       1e-10)
        self.assertLess(np.abs(s.d - t.d).max(), 1e-9)
        self.assertLess(np.abs(s.coordinate(1) + t.coordinate(1)).max(), 1e-9)
        for joint in (1, 3):                                # what side 1 puts on side 2 changes sides
            turn = lambda x, i, j: np.einsum("kij,kj->ki", x.Q[:, x.mechanism.joints[j].a]
                                             @ x.mechanism.joints[j].axes_a, x.reaction(j)[i])
            self.assertLess(np.abs(turn(s, 0, joint) + turn(t, 0, joint))[:, [0, 2]].max(), 1e-8)

    def test_slider_crank(self):
        s = solved("slider crank", mm.slider_crank, 0.4, 400, 1e-10)
        angle = 20 * s.time
        exact = 0.05 * np.cos(angle) + np.sqrt(0.15 ** 2 - (0.05 * np.sin(angle)) ** 2)
        self.assertLess(np.abs(s.point(3, s.mechanism.links[3].com)[:, 0] - exact).max(), 1e-9)

    def test_free_spatial_loop_keeps_its_energy(self):
        s = solved("spatial", lambda: mm.spatial_loop(speed=4.0), 1.5, 600, 1e-10)
        kinetic, potential = s.energy()
        self.assertGreater(np.ptp(kinetic), 0.05)
        self.assertLess(np.ptp(kinetic + potential), 1e-5 * np.ptp(kinetic))
        self.assertLess(max(s.closure()), 1e-7)

    def test_friction_in_every_joint_of_a_loop(self):
        def make():
            m = mm.fourbar(driver="")
            m.joints[0].speed["rz"] = 6.0
            for j in m.joints:
                j.loads.append(JointLoad(f"Oil {j.name}", "friction", damping=2e-3))
            return m
        s = solved("oiled", make, 1.0, 1000, 1e-10)
        self.assertLess(max(s.closure()), 1e-6)
        kinetic, potential = s.energy()
        lost = sum(2e-3 * s.coordinate(i, "rz", "_v") ** 2 for i in range(4))
        lost = np.concatenate([[0], np.cumsum((lost[1:] + lost[:-1]) / 2 * np.diff(s.time))])
        self.assertGreater(lost[-1], 0.02)
        self.assertLess(np.abs(kinetic + potential + lost - kinetic[0] - potential[0]).max(), 1e-4 * lost[-1])


    def test_limits_on_every_joint_of_a_loop(self):
        """The loop then closes at a joint that has a coordinate of its own, on a massless copy of the link, whose pose
        has to be the link's. Limits that are never reached must change nothing."""
        def make(limits):
            m = mm.fourbar(driver="", swap=True)             # the last joint from the ground to the rocker
            for j in m.joints if limits else ():
                j.limits["rz"] = (-3.1, 3.1)
            return m
        free, held = solved("loose", lambda: make(False), 0.25, 50, 1e-10), solved("limited", lambda: make(True), 0.25, 50, 1e-10)
        self.assertGreater(np.abs(free.d[-1] - free.d[0]).max(), 0.01)
        self.assertGreater(len(held.mechanism.links), len(free.mechanism.links))
        self.assertLess(max(held.closure()), 1e-6)
        for what in ("Q", "d", "omega", "alpha", "velocity", "acceleration"):
            one, two = getattr(free, what), getattr(held, what)[:, :4]
            self.assertLess(np.abs(one - two).max(), 1e-5 * max(1.0, np.abs(one).max()), what)
        side = held.mechanism.links[4]
        self.assertEqual((side.mass, side.name.endswith("_side")), (0.0, True))
        for what in ("Q", "d", "omega", "alpha"):
            np.testing.assert_array_equal(getattr(held, what)[:, 4], getattr(held, what)[:, 3], what)
        for i in range(4):
            (f, t), (g, u) = free.reaction(i), held.reaction(i)
            self.assertLess(np.abs(f[:, :2] - g[:, :2]).max(), 1e-4 * np.abs(f).max(), i)      # across the axis: determined
            self.assertLess(np.abs(free.coordinate(i) - held.coordinate(i)).max(), 1e-6)
            self.assertLess(np.abs(t[:, 2] - u[:, 2]).max(), 1e-6)
        titles = [t for t, _u, _v in held.table()]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertFalse([t for t in titles if t.startswith("Side of")])


@needs
class Arm(unittest.TestCase):
    def test_torques_of_a_two_link_arm(self):
        s = solved("arm", mm.two_link_arm, 1.2, 240, 1e-10)
        t = s.time
        q = (0.3 * np.sin(3 * t), 0.8 * t ** 2)
        qd = (0.9 * np.cos(3 * t), 1.6 * t)
        qdd = (-2.7 * np.sin(3 * t), 1.6 + 0 * t)
        for joint, exact in enumerate(mm.two_link_torques(q, qd, qdd)):
            self.assertLess(np.abs(s.drive(joint) - exact).max(), 1e-8 * np.abs(exact).max())


@needs
class Failures(unittest.TestCase):
    def test_compile_error_names_the_line(self):
        found = jmodelica.require()
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.compile_model("model Bad\n  Real x;\nequation\n  x = y;\nend Bad;\n", "Bad", found)
        self.assertIn("line 4", str(caught.exception))
        self.assertIn("y", str(caught.exception))
        self.assertNotIn(str(jmodelica.cache_dir()), str(caught.exception))

    def test_cancel_ends_the_compiler(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, NXSTYLE_FMU_CACHE=folder):
            begin, asked = time.monotonic(), []
            with self.assertRaises(jmodelica.Cancelled):     # the third time it asks, whatever the computer's speed
                jmodelica.compile_model("model Slow\n  Real x = time;\nend Slow;\n", "Slow", jmodelica.require(),
                                        cancelled=lambda: asked.append(1) or len(asked) > 2)
            self.assertLess(time.monotonic() - begin, 20)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_solver_failure_is_an_error_with_its_time(self):
        text = "model Blow\n  Real x(start = 1, fixed = true);\nequation\n  der(x) = x^2;\nend Blow;\n"
        fmu = jmodelica.compile_model(text, "Blow", jmodelica.require())
        with self.assertRaises(jmodelica.JModelicaError) as caught:
            jmodelica.simulate(fmu, 2.0, 20, ["x"])          # x = 1 / (1 - t) has no value at 1
        self.assertIn("simulating from", str(caught.exception))
        failed, rows = jmodelica.simulate(fmu, 2.0, 20, ["x"], [{}, {}], keep_going=True)
        self.assertEqual(sorted(failed), [0, 1])
        self.assertTrue(all(math.isnan(v) for v in rows[0]))

    def test_unknown_or_fixed_parameter(self):
        s = solved("arm", mm.two_link_arm, 1.2, 240, 1e-10)
        fmu = jmodelica.compile_model(s.model.text, s.model.name, jmodelica.require())
        for name in ("Upper.nonsense", "Upper.frame_a.r_0[1]"):
            with self.assertRaises(jmodelica.JModelicaError) as caught:
                jmodelica.simulate(fmu, 0.1, 2, ["Shoulder.phi"], [{name: 1.0}])
            self.assertIn(name, str(caught.exception))

    def test_a_linkage_that_locks_is_not_shown_as_a_result(self):
        # crank 0.2, coupler 0.25, rocker 0.1, base 0.3: the crank cannot turn round
        def make():
            m = mm.fourbar(0.2, 0.25, 0.1, 0.3, 0.6, "2*time")
            return m
        with self.assertRaises((MotionError, jmodelica.JModelicaError)):
            motion_run.solve(make(), 3.0, 100, 1e-8)


@needs
class Parameters(unittest.TestCase):
    def test_a_new_mass_and_load_are_solved_by_the_program_that_is_there(self):
        def make(mass, coulomb):
            m = mm.two_link_arm()
            m.links[2].mass *= mass
            m.links[2].source = f"times {mass}"
            m.links[2].inertia = m.links[2].inertia * mass
            m.joints[0].loads.append(JointLoad("Drag", "friction", "rz", coulomb=coulomb))
            return m
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, NXSTYLE_FMU_CACHE=folder):
            motion_run.solve(make(1.0, 0.1), 1.0, 50, 1e-10)
            s = motion_run.solve(make(2.0, 0.3), 1.0, 50, 1e-10)
            self.assertEqual(len([p for p in Path(folder).iterdir() if not p.name.startswith("new-")]), 1)
        t = s.time
        exact = mm.two_link_torques((0.3 * np.sin(3 * t), 0.8 * t ** 2), (0.9 * np.cos(3 * t), 1.6 * t),
                                    (-2.7 * np.sin(3 * t), 1.6 + 0 * t), m2=3.0)
        drag = 0.3 * np.tanh(0.9 * np.cos(3 * t) / 0.01)
        self.assertLess(np.abs(s.drive(0) - exact[0] - drag).max(), 1e-7 * np.abs(exact[0]).max())

    def test_a_path_is_followed_and_needs_the_torques_of_the_arm(self):
        from nxstyle.robot_core import Robot
        m = mm.two_link_arm(drivers=(None, None))
        robot = Robot(m, 2, (0.7, 0, 0))
        motion = robot.line(np.array([0.4, 0.9]), [0.45, 0, -0.1], duration=1.2, count=13, mode="position")
        for j, path in zip(m.joints, motion.paths):
            j.driver["rz"] = path
        s = motion_run.solve(m, 1.5, 150, 1e-10)
        q, qd, qdd = (motion.at(s.time, k) for k in range(3))
        exact = robot.torques(q, qd, qdd)
        for i in (0, 1):
            self.assertLess(np.abs(s.coordinate(i) - q[:, i]).max(), 1e-12)
            self.assertLess(np.abs(s.drive(i) - exact[:, i]).max(), 1e-10)

    def test_a_linkage_with_other_dimensions_needs_no_new_compilation(self):
        # the drive also starts away from the design pose, whose loop then closes elsewhere
        sizes = [(0.1, 0.25, 0.2, 0.3, 1.0), (0.08, 0.27, 0.22, 0.31, 1.0), (0.12, 0.24, 0.23, 0.3, 1.2)]
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, NXSTYLE_FMU_CACHE=folder):
            for crank, coupler, rocker, base, angle in sizes:
                m = mm.fourbar(crank, coupler, rocker, base, angle, "0.5 + 2*pi*time")
                s = motion_run.solve(m, 1.0, 180, 1e-10, adjustable=True)
                x, z = mm.circle_point(crank, coupler, rocker, base, angle + 0.5 + 2 * np.pi * s.time)
                path = s.point(3, m.joints[2].point_a)
                self.assertLess(np.abs(path[:, 0] - x).max() + np.abs(path[:, 2] - z).max(), 1e-7)
                fresh = motion_run.solve(mm.fourbar(crank, coupler, rocker, base, angle, "0.5 + 2*pi*time"), 1.0, 180, 1e-10)
                self.assertLess(np.abs(s.drive(0) - fresh.drive(0)).max(), 1e-5 * np.abs(fresh.drive(0)).max())
            made = [p for p in Path(folder).iterdir() if not p.name.startswith("new-")]
        self.assertEqual(len(made), 1 + len(sizes))          # one for the adjustable model, one for each fixed one

    def test_a_changed_length_needs_no_new_compilation(self):
        first, second = mm.two_link_arm(), mm.two_link_arm(l1=0.5, m2=2.5)
        a, b = (motion_modelica.generate(m, adjustable=True) for m in (first, second))
        self.assertEqual(a.structure, b.structure)
        self.assertNotEqual(a.text, b.text)
        fmu = jmodelica.compile_model(a.text, a.name, jmodelica.require())
        outputs = b.outputs
        _failed, rows = jmodelica.simulate(fmu, 1.0, 50, outputs, [b.parameters], 1e-10)
        s = motion_run.solution_from(b, rows[0], outputs).check()
        t = s.time
        exact = mm.two_link_torques((0.3 * np.sin(3 * t), 0.8 * t ** 2), (0.9 * np.cos(3 * t), 1.6 * t),
                                    (-2.7 * np.sin(3 * t), 1.6 + 0 * t), l1=0.5, m2=2.5)
        self.assertLess(np.abs(s.drive(0) - exact[0]).max(), 1e-8 * np.abs(exact[0]).max())


if __name__ == "__main__":
    unittest.main()
