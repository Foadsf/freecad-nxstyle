# SPDX-License-Identifier: LGPL-2.1-or-later
"""URDF files read back, and simulated by MuJoCo where it is installed (CI installs it), against the arm's own equations."""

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
from motion_models import Y_AXIS, fourbar, ground, rod, two_link_arm  # noqa: E402
from nxstyle import robot_urdf  # noqa: E402
from nxstyle.motion_core import Joint, Link, Mechanism, MotionError, frame_from_z  # noqa: E402
from nxstyle.robot_core import Robot  # noqa: E402
from test_robot_core import puma  # noqa: E402

try:
    import mujoco
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_MUJOCO") == "1":
        raise
    mujoco = None


def mixed():
    """Every kind of joint, some drawn from the outside in, with angles that are not zero as drawn."""
    skew = frame_from_z([0.3, -0.5, 0.8])
    links = [ground(), rod("Post", (0, 0, 0), (0, 0, .5), 3), rod("Rail", (0, 0, .5), (.4, .1, .5), 2),
             rod("Quill", (.4, .1, .5), (.4, .1, .2), 1), Link("Tool", "Tool", .5, (.45, .1, .15), np.diag([2e-3, 1e-3, 1.5e-3])),
             rod("Finger", (.45, .1, .15), (.5, .15, .1), .2)]
    joints = [Joint("Turn", "revolute", 1, 0, (0, 0, 0), np.eye(3), zero={"rz": 0.4}, limits={"rz": (-1, 2)}),
              Joint("Slide", "slider", 1, 2, (0, 0, .5), Y_AXIS, zero={"tz": 0.02}, limits={"tz": (-.1, .2)}),
              Joint("Quill joint", "cylindrical", 3, 2, (.4, .1, .5), skew),
              Joint("Clamp", "fixed", 3, 4, (.4, .1, .2), np.eye(3)),
              Joint("Finger joint", "revolute", 4, 5, (.45, .1, .15), frame_from_z([1, 0, 0]))]
    m = Mechanism(links, joints, (0, 0, -9.81), "Mixed arm")
    return Robot(m, 5, (.5, .15, .1))


class UrdfTest(unittest.TestCase):
    def test_poses(self):
        for robot in (puma(), puma(swap=(0, 2, 5)), mixed()):
            text, origins = robot_urdf.write(robot.mechanism)
            links, joints, pose = robot_urdf.read(text)
            moving = [j[0] for j in joints if j[1] != "fixed"]
            self.assertEqual(len(moving), robot.n)
            for q in np.random.default_rng(2).uniform(-1, 1, (5, robot.n)):
                got, want = pose(dict(zip(moving, q))), robot.pose(q)
                for i in range(1, len(robot.mechanism.links)):

                    name = robot_urdf.names([robot.mechanism.links[i].name])[0]
                    R, p = got[name]
                    np.testing.assert_allclose(R, want.Q[i], atol=1e-12)
                    np.testing.assert_allclose(p, want.point(i, origins[i]), atol=1e-12)

    def test_limits_are_shifted_to_the_drawn_pose(self):
        text, _o = robot_urdf.write(mixed().mechanism, speeds={(0, "rz"): 2.5})
        self.assertIn('lower="-1.4" upper="1.6" effort="1000000" velocity="2.5"', text)
        self.assertIn('lower="-0.12" upper="0.18"', text)
        self.assertIn('<link name="Quill_joint_between"/>', text)

    def test_names_and_refusals(self):
        self.assertEqual(robot_urdf.names(["Arm 1", "Arm-1", "é", "<x>"]), ["Arm_1", "Arm_1_2", "part", "x"])
        with self.assertRaisesRegex(MotionError, "closed loop"):
            robot_urdf.write(fourbar())
        m = two_link_arm()
        m.joints[1].kind = "ball"
        with self.assertRaisesRegex(MotionError, "Elbow is a ball joint"):
            robot_urdf.write(m)

    @unittest.skipUnless(mujoco, "MuJoCo is not installed")
    def test_mujoco_finds_the_same_dynamics(self):
        for robot in (puma(), puma(swap=(0, 2, 5)), mixed()):
            # MuJoCo refuses links without mass, and the published inertia of the Puma's first link, which only
            # counts about its axis and which no real body has
            for link in robot.mechanism.links[1:]:
                link.mass = max(link.mass, 1e-6)
                link.inertia = link.inertia + 1e-6 * np.eye(3)
                a, b, c = np.linalg.eigvalsh(link.inertia)
                if a + b < c:
                    link.inertia = c * np.eye(3)
            robot._bodies()
            text, _o = robot_urdf.write(robot.mechanism)
            text = text.replace("</robot>", '<mujoco><compiler fusestatic="false" balanceinertia="false" '
                                            'boundmass="0" boundinertia="0" inertiafromgeom="false"/></mujoco></robot>')
            # the empty link between a slide and a turn
            text = re.sub(r'(<link name="\w+_between")/>', r'\1><inertial><mass value="1e-9"/><inertia ixx="1e-12" ixy="0" '
                          'ixz="0" iyy="1e-12" iyz="0" izz="1e-12"/></inertial></link>', text)
            model = mujoco.MjModel.from_xml_string(text)
            model.opt.gravity[:] = robot.gravity
            data = mujoco.MjData(model)
            order = []
            for i, row in zip(robot.joints, robot.rows):
                j = robot.mechanism.joints[i]
                part = ("_slide" if row == "tz" else "_turn") if j.kind == "cylindrical" else ""
                order.append(model.joint(robot_urdf.names([j.label])[0] + part).qposadr[0])
            rng = np.random.default_rng(6)
            for q, qd, qdd in rng.uniform(-1, 1, (5, 3, robot.n)):
                data.qpos[order], data.qvel[order], data.qacc[order] = q, qd, qdd
                mujoco.mj_inverse(model, data)
                # joint limits push back in MuJoCo; they are no part of the arm's equations
                got = (data.qfrc_inverse + data.qfrc_constraint)[order]
                np.testing.assert_allclose(got, robot.torques(q, qd, qdd), atol=1e-7)


if __name__ == "__main__":
    unittest.main()
