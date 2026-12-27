# SPDX-License-Identifier: LGPL-2.1-or-later
"""The motors of drive_core compiled by the real JModelica, against closed-form solutions.

Skipped where JModelica is not installed, unless NXSTYLE_REQUIRE_JMODELICA=1 (CI sets it)."""

import math
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from nxstyle import jmodelica  # noqa: E402

REQUIRED = os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1"
try:
    import numpy as np
    READY = jmodelica.discover() is not None
except ImportError:
    if REQUIRED:
        raise
    READY = False
if READY or REQUIRED:
    import drive_models as dm
    from nxstyle import motion_run
    from nxstyle.motion_core import Function, MotionError
    from nxstyle.motion_modelica import generate

needs = unittest.skipUnless(READY or REQUIRED, "JModelica (or numpy) is not installed")


@needs
class Motors(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mechanism, cls.index = dm.motors()
        cls.model = generate(cls.mechanism)
        cls.model.extra = [f"{name}.{v}" for name in ("TableMotor", "LiftMotor", "LimitedMotor") for v in ("i", "u")]
        fmu, values = motion_run.program(cls.model, jmodelica.require())
        outputs = cls.model.outputs + cls.model.extra
        _failed, rows = jmodelica.simulate(fmu, 2.0, 2000, outputs, [values], 1e-10)
        cls.s = motion_run.solution_from(cls.model, rows[0], outputs).check()
        # the winding settles in L/R = 1 ms: the energy test integrates over samples much closer than that
        _failed, rows = jmodelica.simulate(fmu, 0.5, 10000, outputs, [values], 1e-10)
        cls.fine = motion_run.solution_from(cls.model, rows[0], outputs)

    def angle(self, name, row="rz", order=""):
        return self.s.coordinate(self.index[name], row, order)

    def column(self, name):
        return self.s._columns[name]

    def test_step_response_of_a_dc_motor(self):
        i, w, angle = dm.dc_response(self.s.time, 12.0, dm.DISC)
        self.assertLess(np.abs(self.column("TableMotor.i") - i).max(), 1e-5 * i.max())
        self.assertLess(np.abs(self.angle("Table", order="_v") * dm.RATIO - w).max(), 1e-5 * w.max())
        self.assertLess(np.abs(self.angle("Table") * dm.RATIO - angle).max(), 1e-5 * angle.max())

    def test_the_comparison_notices_a_wrong_ratio_and_a_wrong_unit(self):
        speed = self.angle("Table", order="_v")
        for ratio, scale in ((dm.RATIO * 1.05, 1.0), (dm.RATIO, 180 / math.pi)):
            _i, w, _angle = dm.dc_response(self.s.time, 12.0, dm.DISC, ratio=ratio)
            self.assertGreater(np.abs(speed * scale * ratio - w).max(), 1e-2 * w.max())

    def test_a_spindle_moves_its_lead_per_turn(self):
        ratio = 2 * math.pi / dm.LEAD
        weight = 3.0 * dm.G                                  # it lifts 3 kg
        _i, w, angle = dm.dc_response(self.s.time, 12.0, 3.0, weight, ratio)
        self.assertLess(np.abs(self.angle("Slide", "tz") - angle / 2 / math.pi * dm.LEAD).max(), 1e-7)

    def test_the_current_limit(self):
        i, u = self.column("LimitedMotor.i"), self.column("LimitedMotor.u")
        self.assertAlmostEqual(i.max(), 2.0, delta=1e-3)
        w = self.angle("Limited", order="_v")
        limited = (self.s.time > 0.05) & (u < 24.0 - 1e-6)
        J = dm.DISC + dm.ROTOR * dm.RATIO ** 2
        # constant torque while the current is limited: w' = (N k i - N^2 b w) / J
        rate = (dm.RATIO * 0.05 * 2.0 - dm.RATIO ** 2 * dm.VISCOUS * w[limited]) / J
        slope = np.gradient(w, self.s.time)[limited]
        self.assertGreater(limited.sum(), 100)
        self.assertLess(np.abs(slope - rate)[1:-1].max(), 2e-3 * rate.max())

    def test_energy_from_the_plug_to_the_lifted_mass(self):
        """Electrical work = heat in the winding + field + rotor and arm + gear loss + friction + lifting."""
        s, lift = self.fine, self.index["Lift"]
        t, i, u = s.time, s._columns["LiftMotor.i"], s._columns["LiftMotor.u"]
        q, w = s.coordinate(lift), s.coordinate(lift, "rz", "_v") * dm.RATIO
        power = u * i - 2.0 * i ** 2 - 0.2 * np.abs(0.05 * i) * np.tanh(w) * w - dm.VISCOUS * w ** 2
        put_in = np.concatenate([[0], np.cumsum((power[1:] + power[:-1]) / 2 * np.diff(t))])
        J = dm.ARM_MASS * dm.ARM ** 2 + 1e-6
        stored = (0.5 * 0.002 * i ** 2 + 0.5 * dm.ROTOR * w ** 2 + 0.5 * J * (w / dm.RATIO) ** 2
                  + dm.ARM_MASS * dm.G * dm.ARM * np.sin(q))
        self.assertGreater(stored.max(), 1.0)
        self.assertLess(np.abs(put_in - stored).max(), 2e-5 * stored.max())
        without_loss = put_in + 0.2 * np.concatenate([[0], np.cumsum(np.abs(0.05 * i * w)[1:] * np.diff(t))])
        self.assertGreater(np.abs(without_loss - stored).max(), 3e-2 * stored.max())

    def test_a_stepper_follows_and_sags_by_its_load(self):
        q = self.angle("Step")[-1]
        load = dm.ARM_MASS * dm.G * dm.ARM * math.cos(q) / 10        # at the motor
        sag = math.asin(load / dm.STEP_HOLD) / 50 / 10               # sine of 50 electrical turns, gear of 10
        self.assertAlmostEqual(q, 0.1 - sag, delta=2e-6)
        self.assertGreater(sag, 1e-4)

    def test_an_overloaded_stepper_loses_steps(self):
        self.assertGreater(dm.ARM_MASS * dm.G * dm.ARM / 10, 0.05)   # more than it can hold
        self.assertLess(self.angle("Weak")[-1], 0.0)

    def test_a_servo_reaches_its_target_under_load(self):
        q, w = self.angle("Servo"), self.angle("Servo", order="_v")
        self.assertAlmostEqual(q[-1], 1.2, delta=1e-4)
        self.assertLess(w.max(), 2.0 * 1.1)
        self.assertGreater(w.max(), 1.95)
        self.assertLess(q.max(), 1.2 * 1.05)
        self.assertAlmostEqual(self.s.load("ServoMotor")[-1], dm.ARM_MASS * dm.G * dm.ARM * math.cos(1.2), delta=2e-3)

    def test_a_servo_stops_at_its_largest_force(self):
        """The spring needs 30 N and the weight 19.6 N; both are within 100 N."""
        self.assertAlmostEqual(self.angle("Spring", "tz")[-1], 0.03, delta=1e-6)
        self.assertAlmostEqual(self.s.load("SpringServo")[-1], 30 + 2 * dm.G, delta=1e-3)


@needs
class Refusals(unittest.TestCase):
    def test_numbers_that_no_motor_has(self):
        good = {**dm.MOTOR, "ratio": 10}
        for change in ({"resistance": 0}, {"inductance": -1}, {"constant": float("nan")}, {"supply": 0}, {"ratio": 0},
                       {"efficiency": 0}, {"efficiency": 80}, {"inertia": -1}, {"off": "Holding Brake"}):
            with self.assertRaises(MotionError, msg=change) as caught:
                dm.DCMotor("M", "rz", Function("1"), label="Main motor", **{**good, **change})
            self.assertIn("Main motor", str(caught.exception))
        with self.assertRaises(MotionError):
            dm.Stepper("M", "rz", Function("1"), 201, 1.0, inertia=1e-5)
        with self.assertRaises(MotionError):
            dm.Servo("M", "rz", Function("1"), speed=0, most=1)


if __name__ == "__main__":
    unittest.main()
