# SPDX-License-Identifier: LGPL-2.1-or-later
"""Independent little machines with a motor each, for the tests of the drives, and what they do by textbook formulas.
SI units. Each hangs on the ground by itself, so one compilation serves all."""

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
from nxstyle.drive_core import DCMotor, Servo, Stepper  # noqa: E402
from nxstyle.motion_core import Function, Joint, JointLoad, Link, Mechanism  # noqa: E402

G = 9.80665
Z_UP = np.eye(3)
MINUS_Y = np.column_stack([[1, 0, 0], [0, 0, 1], [0, -1, 0]]).astype(float)      # X towards Z is positive

MOTOR = {"constant": 0.05, "resistance": 2.0, "inductance": 0.002, "supply": 24.0}
ROTOR, VISCOUS, RATIO = 2e-5, 1e-5, 20.0
DISC = 0.02                                                  # kg m2 of the disc on the turntable
ARM_MASS, ARM = 0.8, 0.15                                    # a mass on a massless arm
LEAD = 0.005                                                 # m per turn of the spindle
STEP_HOLD, STEP_ROTOR = 0.4, 5e-6


def motors(voltage="12"):
    """(Mechanism, {joint's name: index})."""
    links, joints = [Link("ground", "Ground")], []

    def add(name, kind, point, axes, mass, com, inertia, *loads, limits=None):
        links.append(Link(name + "Body", name, mass, com, np.diag(inertia)))
        joints.append(Joint(name, kind, 0, len(links) - 1, point, axes, limits=limits))
        joints[-1].loads.extend(loads)

    def dc(name, row="rz", function=voltage, **more):
        return DCMotor(name, row, Function(function), **{**MOTOR, "ratio": RATIO, "inertia": ROTOR, "viscous": VISCOUS,
                                                       **more})
    add("Table", "revolute", (0, 0, 0), Z_UP, 1.0, (0, 0, 0), (0.01, 0.01, DISC), dc("TableMotor"))
    at = lambda x: (x + ARM, 0, 0)
    small = (1e-6, 1e-6, 1e-6)
    add("Lift", "revolute", (1, 0, 0), MINUS_Y, ARM_MASS, at(1), small, dc("LiftMotor", function="24", efficiency=0.8))
    add("Slide", "slider", (2, 0, 0), Z_UP, 3.0, (2, 0, 0), (0.01, 0.01, 0.01),
        dc("SlideMotor", "tz", ratio=2 * math.pi / LEAD))
    add("Limited", "revolute", (3, 0, 0), Z_UP, 1.0, (3, 0, 0), (0.01, 0.01, DISC),
        dc("LimitedMotor", function="24", current=2.0))
    add("Step", "revolute", (4, 0, 0), MINUS_Y, ARM_MASS, at(4), small,
        Stepper("StepMotor", "rz", Function("step5(time, 0, 0, 1, 1)"), 200, STEP_HOLD, 16, ratio=10,
                inertia=STEP_ROTOR, damping=0.3))
    add("Weak", "revolute", (5, 0, 0), MINUS_Y, ARM_MASS, at(5), small,
        Stepper("WeakMotor", "rz", Function("step5(time, 0, 0, 1, 1)"), 200, 0.05, 16, ratio=10, inertia=STEP_ROTOR,
                damping=0.3))
    add("Servo", "revolute", (6, 0, 0), MINUS_Y, ARM_MASS, at(6), small,
        Servo("ServoMotor", "rz", Function("1.2"), speed=2.0, most=5.0, gain=15.0, integral=0.05, inertia=0.002))
    add("Spring", "slider", (7, 0, 0), Z_UP, 2.0, (7, 0, 0), (0.01, 0.01, 0.01),
        Servo("SpringServo", "tz", Function("0.03"), speed=0.1, most=100.0, gain=20.0, integral=0.05),
        JointLoad("Return", "spring", "tz", stiffness=1000.0))
    return Mechanism(links, joints, (0, 0, -G), "Motors"), {j.name: i for i, j in enumerate(joints)}


def dc_response(t, volts, load_inertia, load_torque=0.0, ratio=RATIO):
    """(motor current, motor speed, motor angle) of a DC motor from rest: the two linear equations
    L i' = v - R i - k w,  J w' = k i - b w - T, solved by their eigenvalues."""
    m = MOTOR
    J = ROTOR + load_inertia / ratio ** 2
    A = np.array([[-m["resistance"] / m["inductance"], -m["constant"] / m["inductance"]],
                  [m["constant"] / J, -VISCOUS / J]])
    b = np.array([volts / m["inductance"], -load_torque / ratio / J])
    values, vectors = np.linalg.eig(A)
    rest = -np.linalg.solve(A, b)                            # the steady state
    c = np.linalg.solve(vectors, -rest)
    t = np.asarray(t, float)
    grow = np.exp(np.outer(t, values))
    state = rest + ((grow * c) @ vectors.T)
    angle = rest[1] * t + ((grow - 1) / values * c) @ vectors[1]
    return state[:, 0].real, state[:, 1].real, angle.real
