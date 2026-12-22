# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mechanisms with known behaviour, for the Motion tests. SI units."""

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
from nxstyle.motion_core import (Function, Joint, JointLoad, LineSpring, Link, Mechanism, PointLoad,  # noqa: E402
                                 frame_from_z)

G = 9.80665
Y_AXIS = np.column_stack([[1, 0, 0], [0, 0, -1], [0, 1, 0]]).astype(float)       # z along +Y
MINUS_Y = np.column_stack([[1, 0, 0], [0, 0, 1], [0, -1, 0]]).astype(float)      # z along -Y: X towards Z is positive


def ground():
    return Link("ground", "Ground")


def rod(name, a, b, mass, width=0.01):
    """A slender square bar from a to b."""
    a, b = np.array(a, float), np.array(b, float)
    length = np.linalg.norm(b - a)
    e = frame_from_z(b - a)
    small, large = mass * width ** 2 / 6, mass * (length ** 2 + width ** 2) / 12
    return Link(name, name, mass, (a + b) / 2, e @ np.diag([large, large, small]) @ e.T)


def fourbar(crank=0.1, coupler=0.25, rocker=0.2, base=0.3, angle=math.pi / 3, driver="2*pi*time", swap=False):
    A, D = np.zeros(3), np.array([base, 0, 0])
    B = crank * np.array([math.cos(angle), 0, math.sin(angle)])
    line = D - B
    d = np.linalg.norm(line)
    a = (coupler ** 2 - rocker ** 2 + d ** 2) / (2 * d)
    h = math.sqrt(coupler ** 2 - a ** 2)
    C = B + a * line / d + h * np.array([-line[2], 0, line[0]]) / d
    links = [ground(), rod("Crank", A, B, 0.1), rod("Coupler", B, C, 0.25), rod("Rocker", D, C, 0.2)]
    joints = [Joint("JA", "revolute", 0, 1, A, MINUS_Y),
              Joint("JB", "revolute", *((2, 1) if swap else (1, 2)), B, MINUS_Y),
              Joint("JC", "revolute", 2, 3, C, MINUS_Y),
              Joint("JD", "revolute", *((0, 3) if swap else (3, 0)), D, MINUS_Y)]
    if driver:
        joints[0].driver["rz"] = Function(driver)
    return Mechanism(links, joints, (0, 0, -G), "Fourbar")


def circle_point(crank, coupler, rocker, base, angle):
    """Pin C of the four-bar above, from the two circles it lies on."""
    bx, bz = crank * np.cos(angle), crank * np.sin(angle)
    dx, dz = base - bx, -bz
    d = np.hypot(dx, dz)
    a = (coupler ** 2 - rocker ** 2 + d ** 2) / (2 * d)
    h = np.sqrt(coupler ** 2 - a ** 2)
    return bx + a * dx / d - h * dz / d, bz + a * dz / d + h * dx / d


def two_link_arm(l1=0.4, l2=0.3, m1=2.0, m2=1.5, drivers=("0.3*sin(3*time)", "0.8*time^2")):
    """A planar arm in the XZ plane, stretched along X at the design pose; angles from X towards Z."""
    links = [ground(), rod("Upper", (0, 0, 0), (l1, 0, 0), m1), rod("Fore", (l1, 0, 0), (l1 + l2, 0, 0), m2)]
    joints = [Joint("Shoulder", "revolute", 0, 1, (0, 0, 0), MINUS_Y),
              Joint("Elbow", "revolute", 1, 2, (l1, 0, 0), MINUS_Y)]
    for j, f in zip(joints, drivers):
        if f:
            j.driver["rz"] = Function(f)
    return Mechanism(links, joints, (0, 0, -G), "TwoLinkArm")


def two_link_torques(q, qd, qdd, l1=0.4, l2=0.3, m1=2.0, m2=1.5, width=0.01):
    """Lagrange's equations of the arm above, written out."""
    a1, a2 = l1 / 2, l2 / 2
    i1, i2 = m1 * (l1 ** 2 + width ** 2) / 12, m2 * (l2 ** 2 + width ** 2) / 12
    c2, s2 = np.cos(q[1]), np.sin(q[1])
    m11 = i1 + i2 + m1 * a1 ** 2 + m2 * (l1 ** 2 + a2 ** 2 + 2 * l1 * a2 * c2)
    m12 = i2 + m2 * (a2 ** 2 + l1 * a2 * c2)
    m22 = i2 + m2 * a2 ** 2
    h = m2 * l1 * a2 * s2
    g1 = (m1 * a1 + m2 * l1) * G * np.cos(q[0]) + m2 * a2 * G * np.cos(q[0] + q[1])
    g2 = m2 * a2 * G * np.cos(q[0] + q[1])
    return (m11 * qdd[0] + m12 * qdd[1] - h * (2 * qd[0] * qd[1] + qd[1] ** 2) + g1,
            m12 * qdd[0] + m22 * qdd[1] + h * qd[0] ** 2 + g2)


def slider_crank(r=0.05, l=0.15, driver="20*time", swap=False):
    B, C = np.array([r, 0, 0]), np.array([r + l, 0, 0])
    links = [ground(), rod("Crank", (0, 0, 0), B, 0.2), rod("Conrod", B, C, 0.3),
             Link("Piston", "Piston", 0.5, C, np.eye(3) * 1e-4)]
    joints = [Joint("Main", "revolute", 0, 1, (0, 0, 0), MINUS_Y), Joint("Big end", "revolute", 1, 2, B, MINUS_Y),
              Joint("Small end", "revolute", 2, 3, C, MINUS_Y),
              Joint("Bore", "slider", *((3, 0) if swap else (0, 3)), C, frame_from_z([1, 0, 0]))]
    if driver:
        joints[0].driver["rz"] = Function(driver)
    return Mechanism(links, joints, (0, 0, -G), "SliderCrank")


def spatial_loop(speed=None, driver=None):
    """Crank and rocker on skew axes joined by a rod with a ball joint at each end (RSSR): two degrees of freedom,
    one of them the rod's spin about itself."""
    P, Q = np.array([0.0, 0.08, 0.0]), np.array([0.3, 0.05, 0.2])
    links = [ground(), rod("Crank", (0, 0, 0), P, 0.3), rod("Rod", P, Q, 0.4), rod("Rocker", (0.3, 0.05, 0), Q, 0.5)]
    joints = [Joint("Crank pin", "revolute", 0, 1, (0, 0, 0), frame_from_z([1, 0, 0])),
              Joint("Ball 1", "ball", 1, 2, P, np.eye(3)), Joint("Ball 2", "ball", 2, 3, Q, np.eye(3)),
              Joint("Rocker pin", "revolute", 0, 3, (0.3, 0.05, 0), frame_from_z([0, 1, 0.1]))]
    if driver:
        joints[0].driver["rz"] = Function(driver)
    if speed:
        joints[0].speed["rz"] = speed
    return Mechanism(links, joints, (0, 0, -G), "SpatialLoop")


def collection():
    """Independent experiments in one mechanism, so that one compilation serves many checks. Returns it and the
    index of each joint by name."""
    links, joints = [ground()], []

    def link(k):
        links.append(k)
        return len(links) - 1

    ball = lambda name, m, at, i=1e-3: Link(name, name, m, at, np.eye(3) * i)
    # a physical pendulum released from 2 rad: period from the elliptic integral
    at = np.array([0.0, 0, 0])
    angle = 2.0
    k = link(rod("Pendulum", at, at + 0.5 * np.array([math.sin(angle), 0, -math.cos(angle)]), 2.0))
    joints.append(Joint("Pendulum pin", "revolute", 0, k, at, MINUS_Y))
    # a mass on a spring with a damper, horizontal
    k = link(ball("Mass", 2.0, (1, 0, 0)))
    j = Joint("Spring slide", "slider", 0, k, (1, 0, 0), frame_from_z([1, 0, 0]))
    j.loads.append(JointLoad("Spring", "spring", "tz", stiffness=800.0, damping=4.0, free=0.05))
    joints.append(j)
    # a mass braked by friction
    k = link(ball("Puck", 1.5, (2, 0, 0)))
    j = Joint("Friction slide", "slider", k, 0, (2, 0, 0), frame_from_z([1, 0, 0]))
    j.speed["tz"] = 2.0
    j.loads.append(JointLoad("Brake", "friction", "tz", coulomb=3.0, transition=1e-3))
    joints.append(j)
    # a mass flying between end stops without loss
    k = link(ball("Shuttle", 1.0, (3, 0, 0)))
    j = Joint("Stop slide", "slider", 0, k, (3, 0, 0), frame_from_z([1, 0, 0]), limits={"tz": (-0.1, 0.2)})
    j.speed["tz"] = 1.0
    joints.append(j)
    # a thrown, spinning box: a parabola, and constant angular momentum
    k = link(Link("Box", "Box", 3.0, (4, 0, 0), np.diag([0.02, 0.05, 0.06])))
    j = Joint("Throw", "free", 0, k, (4, 0, 0), np.eye(3))
    j.speed.update(tx=1.0, ty=-0.5, tz=6.0, rx=0.3, ry=8.0, rz=0.2)
    joints.append(j)
    # a pendulum on a ball joint, released from rest at 0.3 rad: swings in its plane like a simple pendulum
    at = np.array([5.0, 0, 0])
    k = link(Link("Bob", "Bob", 1.0, at + [0, 0.4 * math.sin(0.3), -0.4 * math.cos(0.3)], np.eye(3) * 1e-9))
    joints.append(Joint("Ball pin", "ball", 0, k, at, np.eye(3)))
    # a wheel spun up by a torque t(time), with viscous friction
    k = link(ball("Wheel", 1.0, (6, 0, 0), 0.02))
    j = Joint("Wheel pin", "revolute", k, 0, (6, 0, 0), Y_AXIS)
    j.loads += [JointLoad("Motor", "torque", "rz", function=Function("0.5*time")),
                JointLoad("Drag", "friction", "rz", damping=0.03)]
    joints.append(j)
    m = Mechanism(links, joints, (0, 0, -G), "Collection")
    # a bar held by a force in space, one that turns with it, and a spring between two points
    bar = len(links)
    m.links.append(Link("Bar", "Bar", 1.0, (7, 0, 0), np.eye(3) * 0.1))
    m.joints.append(Joint("Bar pin", "revolute", 0, bar, (7, 0, 0), MINUS_Y))
    m.point_loads.append(PointLoad("Push", "force", bar, (7.5, 0, 0), (0, 0, 1), Function("0.2")))
    m.point_loads.append(PointLoad("Thruster", "force", bar, (7.5, 0, 0), (0, 0, 1), Function("0.1"), follows=True))
    m.point_loads.append(PointLoad("Twist", "torque", bar, (7, 0, 0), (0, -1, 0), Function("-0.15")))
    m.springs.append(LineSpring("Strap", 0, bar, (7.5, 0, 0.5), (7.5, 0, 0), 4.0, 0.0, 0.3))
    return m, {j.name: i for i, j in enumerate(m.joints)}


__all__ = [n for n in dir() if not n.startswith("_")]
