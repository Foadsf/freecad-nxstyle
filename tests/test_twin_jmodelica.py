# SPDX-License-Identifier: LGPL-2.1-or-later
"""A machine file from the mechanism to the client: compiled by the real JModelica, run as ``python machine.fmu``, and
compared with the offline solution of the same mechanism and with closed-form solutions.

Skipped where JModelica is not installed, unless NXSTYLE_REQUIRE_JMODELICA=1 (CI sets it)."""

import json
import math
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from nxstyle import fmi2, jmodelica, twin_machine, twin_wiring  # noqa: E402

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
    from nxstyle import motion_run, twin_model
    from nxstyle.motion_core import MotionError
    from nxstyle.twin_model import DEG, Sensor

needs = unittest.skipUnless(READY or REQUIRED, "JModelica (or numpy) is not installed")
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
STEP = 0.005


def sensors():
    turn = 2 * math.pi
    return [Sensor("Coder", "Encoder", "Table", counts=2000 * dm.RATIO / turn),
            Sensor("Pot", "Potentiometer", "Servo", low=-90 * DEG, high=90 * DEG, volts=5.0),
            Sensor("Upper", "Limit Switch", "Servo", at=60 * DEG, hysteresis=2 * DEG),
            Sensor("Safety", "Limit Switch", "Servo", at=60 * DEG, closed=True),
            Sensor("True", "Position", "Table"), Sensor("Rail", "Position", "Slide", "tz")]


class Process:
    """``python machine.fmu`` as a client's child."""

    def __init__(self, path, *options):
        self.process = subprocess.Popen([sys.executable, "-I", str(path), "--port", "0", "--exit-with-stdin", *options],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **QUIET)
        line = self.process.stdout.readline()
        if not line:
            raise RuntimeError(self.process.stderr.read().decode())
        self.ready = json.loads(line)
        self.client = twin_wiring.LinkClient("127.0.0.1", self.ready["port"], 30)

    def ask(self, get=None, **values):
        message = {"op": "exchange", "set": {k.replace("_", "."): v for k, v in values.items()}}
        return self.client.request({**message, **({"get": get} if get else {})})["values"]

    def step(self, seconds=STEP):
        return self.client.request({"op": "control", "action": "step", "duration_s": seconds})["time"]

    def close(self):
        self.client.close()
        self.process.stdin.close()
        code = self.process.wait(20)
        self.process.stdout.close()
        self.process.stderr.close()
        return code


@needs
class ExportedMachine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(prefix="twin-", ignore_cleanup_errors=True)
        cls.mechanism, cls.index = dm.motors()
        tool = twin_model.Tool("Tip", cls.index["Servo"] + 1, (6 + dm.ARM, 0, 0), np.eye(3))
        cls.twin = twin_model.build(cls.mechanism, sensors(), tool, "Motors", STEP)
        cls.path = Path(cls.folder.name) / "motors.fmu"
        cls.twin.write(cls.path)
        offline, _index = dm.motors()
        cls.offline = motion_run.solve(offline, 2.0, 400, 1e-9)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def machine(self, *options):
        machine = Process(self.path, *(options or ("--paused",)))
        self.addCleanup(machine.close)
        return machine

    def test_it_is_still_an_fmu(self):
        description = fmi2.read_description(self.path)
        inputs = {n for n, v in description.variables.items() if v.causality == "input"}
        self.assertEqual(inputs, set(self.twin.model.inputs))
        with zipfile.ZipFile(self.path) as archive:
            self.assertIn("resources/mechanism.json", archive.namelist())

    def test_live_and_offline_agree(self):
        """The same constant commands, 2 s: the values of the panel against motion_run's solution."""
        machine = self.machine()
        machine.ask(enable=False)
        volts = {"TableMotor_voltage": 12.0, "LiftMotor_voltage": 24.0, "SlideMotor_voltage": 12.0,
                 "LimitedMotor_voltage": 24.0, "ServoMotor_target": 1.2 / DEG, "SpringServo_target": 30.0}
        machine.ask(enable=True, **volts)
        names = ["True.angle", "True.speed", "Rail.position", "ServoMotor.angle", "ServoMotor.torque",
                 "TableMotor.torque", "SpringServo.position"]
        rows = [list(machine.ask(names).values())]
        for _ in range(400):
            machine.step()
            rows.append(list(machine.ask(names).values()))
        live, s, at = np.array(rows), self.offline, self.index
        for name, exact in (("True.angle", s.coordinate(at["Table"]) / DEG),
                            ("True.speed", s.coordinate(at["Table"], "rz", "_v") / DEG),
                            ("Rail.position", s.coordinate(at["Slide"], "tz") * 1000),
                            ("ServoMotor.angle", s.coordinate(at["Servo"]) / DEG),
                            ("TableMotor.torque", s.load("TableMotor")),
                            ("SpringServo.position", s.coordinate(at["Spring"], "tz") * 1000)):
            with self.subTest(name):
                # the first row is before the first step: no command has worked yet
                difference = np.abs(live[1:, names.index(name)] - exact[1:]).max()
                self.assertLess(difference, 2e-4 * np.abs(exact).max())
        # and the closed-form solution, seen through the server
        _i, _w, angle = dm.dc_response(s.time, 12.0, dm.DISC)
        self.assertLess(np.abs(live[:, 0] - angle / dm.RATIO / DEG).max(), 2e-4 * angle.max() / dm.RATIO / DEG)

    def test_sensors(self):
        machine = self.machine()
        machine.ask(enable=False)
        machine.ask(enable=True, TableMotor_voltage=12.0, ServoMotor_target=70.0)
        seen = []
        for _ in range(200):
            machine.step()
            now = machine.ask()
            seen.append(now["Upper.contact"])
            self.assertEqual(now["Coder.counts"], math.floor(now["True.angle"] / 360 * 2000 * dm.RATIO + 1e-6))
            self.assertAlmostEqual(now["Pot.voltage"], 5 * (now["ServoMotor.angle"] + 90) / 180, places=9)
            self.assertEqual(now["Safety.contact"], not now["ServoMotor.angle"] >= 60)
            angle = math.radians(now["ServoMotor.angle"])
            self.assertAlmostEqual(now["Tip.x"], 6000 + 1000 * dm.ARM * math.cos(angle), places=6)
            self.assertAlmostEqual(now["Tip.z"], 1000 * dm.ARM * math.sin(angle), places=6)
            self.assertAlmostEqual(now["Tip.ry"], -now["ServoMotor.angle"], places=6)
        self.assertGreater(now["Coder.counts"], 1000)
        self.assertEqual((seen[0], seen[-1]), (False, True))
        machine.ask(ServoMotor_target=58.5)                  # inside of the hysteresis
        machine.step(1.0)
        self.assertTrue(machine.ask()["Upper.contact"])
        machine.ask(ServoMotor_target=57.0)
        machine.step(1.0)
        self.assertFalse(machine.ask()["Upper.contact"])

    def test_a_stepper_goes_to_its_target(self):
        machine = self.machine()
        machine.ask(enable=False)
        machine.ask(enable=True, StepMotor_target=3200, WeakMotor_target=3200)     # a turn of the motor: 36 degrees
        machine.step(4.0)
        now = machine.ask()
        self.assertEqual((now["StepMotor.steps"], now["WeakMotor.steps"]), (3200, 3200))
        poses = machine.ask(["poses"])["poses"]
        turn = lambda k: 2 * math.degrees(math.atan2(-poses[7 * k + 4], poses[7 * k + 6]))
        links = [link["name"] for link in self.twin.document["links"]]
        self.assertAlmostEqual(turn(links.index("Step")), 36.0, delta=0.1)
        self.assertGreater(abs(turn(links.index("Weak")) - 36.0), 5.0)             # it has lost steps

    def test_a_stepper_goes_slower_when_told(self):
        machine = self.machine()
        k = [link["name"] for link in self.twin.document["links"]].index("Step")
        machine.ask(enable=False)
        machine.ask(enable=True, StepMotor_target=3200, StepMotor_rate=800.0)
        for seconds, steps in ((2.0, 1600), (3.0, 3200)):    # 3200 steps are 36 degrees
            machine.step(seconds)
            now = machine.ask(["StepMotor.steps", "poses"])
            self.assertAlmostEqual(now["StepMotor.steps"], steps, delta=20)
            angle = 2 * math.degrees(math.atan2(-now["poses"][7 * k + 4], now["poses"][7 * k + 6]))
            self.assertAlmostEqual(angle, now["StepMotor.steps"] * 36 / 3200, delta=0.1)
    def test_without_power(self):
        machine = self.machine()
        machine.ask(ServoMotor_target=70.0, TableMotor_voltage=12.0)
        machine.step(0.5)
        now = machine.ask()
        self.assertLess(now["ServoMotor.angle"], -10)        # the arm falls: this servo has no brake
        self.assertEqual(now["TableMotor.torque"], 0.0)
        self.assertAlmostEqual(now["True.angle"], 0.0, places=9)

    def test_it_runs_by_itself_and_ends_with_its_parent(self):
        machine = self.machine("--speed", "1")
        time.sleep(1.5)
        clock = machine.client.request({"op": "exchange"})["time"]
        self.assertEqual(clock["state"], "running")
        self.assertGreater(clock["sim_s"], 1.0)
        self.assertGreater(clock["realtime_factor"], 0.9)
        machine.client.close()
        machine.process.stdin.close()
        self.assertEqual(machine.process.wait(10), 0)
        machine.close = lambda: None
        self.doCleanups()
        machine.process.stdout.close()
        machine.process.stderr.close()

    def test_what_it_says_about_files_it_cannot_run(self):
        plain = Path(self.folder.name) / "plain.fmu"
        jmodelica.pack(self.twin.compile(), plain)
        for path, words in ((plain, "not a machine file"), (Path(self.folder.name) / "none.fmu", "not a readable")):
            with self.assertRaisesRegex(twin_machine.MachineError, words):
                twin_machine.Machine(path)
        run = subprocess.run([sys.executable, "-I", str(self.path), "--step", "5"], capture_output=True, text=True,
                             timeout=60, check=False, **QUIET)
        self.assertEqual(run.returncode, 2)
        self.assertIn("step must be between", run.stderr)

    def test_nothing_is_left_behind(self):
        before = set(Path(tempfile.gettempdir()).glob("nxstyle-machine-*"))
        machine = Process(self.path, "--paused")
        self.assertGreater(len(set(Path(tempfile.gettempdir()).glob("nxstyle-machine-*")) - before), 0)
        self.assertEqual(machine.close(), 0)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("nxstyle-machine-*")) - before, set())


@needs
class Documents(unittest.TestCase):
    def test_the_fingerprint_belongs_to_the_numbers(self):
        build = lambda change=None: twin_model.build(self.changed(change), sensors()).document["fingerprint"]
        same = build()
        self.assertEqual(same, build())
        self.assertEqual(same, build(lambda m: setattr(m.links[1], "mass", m.links[1].mass * (1 + 1e-14))))
        self.assertNotEqual(same, build(lambda m: setattr(m.links[1], "mass", 1.001)))
        self.assertNotEqual(same, build(lambda m: m.joints[0].loads[0].values.update(ratio=21.0)))

    @staticmethod
    def changed(change):
        mechanism, _index = dm.motors()
        if change:
            change(mechanism)
        return mechanism

    def test_refusals(self):
        mechanism, _index = dm.motors()
        for bad, words in (([Sensor("A", "Position", "Nothing")], "no such motion"),
                           ([Sensor("A", "Position", "Table", "tz")], "no such motion"),
                           ([Sensor("A", "Position", "Table"), Sensor("A", "Position", "Table")], "two signals A.angle")):
            with self.assertRaisesRegex(MotionError, words):
                twin_model.build(mechanism, bad)
        with self.assertRaisesRegex(MotionError, "counts per turn"):
            Sensor("A", "Encoder", "Table")


if __name__ == "__main__":
    unittest.main()
