# SPDX-License-Identifier: LGPL-2.1-or-later
"""The server of a machine without an FMU: Board Link, the drives' power, wires to a board. A small machine in Python
takes the FMU's place, so this needs neither JModelica nor numpy.

The protocol is checked against the conformance cases of its specification in a checkout of PyVSM next to this one (or
PYVSM_HOME); without it these cases are skipped, unless NXSTYLE_REQUIRE_BOARD_LINK=1."""

import json
import math
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"))
import twin_machine  # noqa: E402
import twin_server  # noqa: E402
import twin_wiring  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPEC = "pyvsm/link/spec/conformance.json"
CASES = next((p / SPEC for p in (Path(os.environ.get("PYVSM_HOME") or ROOT), ROOT.parent / "pyvsm")
              if (p / SPEC).is_file()), None)


class Fake:
    """A machine by hand: ``rule(inputs, power, size)`` gives its next outputs."""

    def __init__(self, signals, rule, step=0.01, **more):
        self.signals, self.rule, self.step_s, self.more = signals, rule, step, more
        self.closed = False
        self.reset()

    def reset(self):
        self.now = {s["name"]: s.get("initial") for s in self.signals if s["direction"] == "out"}
        self.count = 0

    def step(self, inputs, power, size):
        self.count += 1
        self.now = {**self.now, **self.rule(self, inputs, power, size)}

    def outputs(self, fault=""):
        return {**self.now, **({"fault": fault} if "fault" in self.now else {})}

    def poses(self):
        return [0.0, 0, 0, 0, 0, 0, 1]

    def describe(self):
        return {"format": "board-link-description/1", "title": "Fake", "step_s": self.step_s, "signals": self.signals,
                "capabilities": ["time", "control"], **self.more}

    def close(self):
        self.closed = True


def signal(name, direction, kind="float", **more):
    return {"name": name, "direction": direction, "type": kind, **more}


def motor(step=0.01, watchdog=0.3):
    """A motor whose speed is its voltage while it has power."""
    def rule(self, inputs, power, size):
        speed = inputs["M.voltage"] if power else 0.0
        return {"angle": self.now["angle"] + speed * size, "drives_on": power, "seen": inputs["M.voltage"]}
    return Fake([signal("enable", "in", "bool", initial=False, safe=False, bind={"enable": True}),
                 signal("M.voltage", "in", unit="V", min=-24, max=24, initial=0.0, safe=0.0),
                 signal("angle", "out", unit="deg", initial=0.0), signal("seen", "out", unit="V", initial=0.0),
                 signal("drives_on", "out", "bool", initial=False), signal("fault", "out", "string", initial="")],
                rule, step, watchdog_s=watchdog, auxiliary=[signal("poses", "out", size=7)])


class Case(unittest.TestCase):
    def serve(self, machine, wiring=None, **options):
        simulation = twin_server.Simulation(machine, wiring=wiring, **options)
        server = twin_server.Server(simulation)
        self.addCleanup(simulation.close)
        self.addCleanup(server.close)
        return simulation, server

    def client(self, server):
        client = twin_wiring.LinkClient(server.host, server.port, 10)
        self.addCleanup(client.close)
        return client

    def until(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return True
            time.sleep(0.005)
        return False


class Protocol(Case):
    @unittest.skipUnless(CASES or os.environ.get("NXSTYLE_REQUIRE_BOARD_LINK") == "1", "no checkout of PyVSM")
    def test_the_conformance_cases_of_the_specification(self):
        cases = json.loads(CASES.read_text(encoding="utf-8"))
        # a mechanism has no streams of bytes, so the server does not carry them
        signals = [s for s in cases["description"]["signals"] if s["type"] != "bytes"]

        def rule(self, inputs, _power, _size):
            return {**{k: v for k, v in inputs.items() if v is not None}, "steps": self.count}
        self.assertGreater(len(cases["sessions"]), 8)
        for session in cases["sessions"]:
            with self.subTest(session["name"]):
                _simulation, server = self.serve(Fake(signals, rule), running=False)
                with socket.create_connection((server.host, server.port), 10) as s, s.makefile("rb") as stream:
                    for exchange in session["exchanges"]:
                        if "serial" in json.dumps(exchange["send"]) and "lamp" not in exchange["send"].get("set", {}):
                            continue
                        send = json.loads(json.dumps(exchange["send"]))
                        send.get("set", {}).pop("serial", None)
                        s.sendall((json.dumps(send) + "\n").encode())
                        reply, expected = json.loads(stream.readline()), json.loads(json.dumps(exchange["reply"]))
                        expected.get("values", {}).pop("serial", None)
                        for ignored in ("server", "description"):
                            reply.pop(ignored, None)
                            expected.pop(ignored, None)
                        self.assertEqual(reply, expected)
                    if session["closes"]:
                        self.assertEqual(stream.readline(), b"")

    @unittest.skipUnless(CASES, "no checkout of PyVSM")
    def test_the_conformance_cases_of_the_optional_capabilities(self):
        """Safe values and auxiliary outputs, proposed for the specification: skipped with a PyVSM that has no cases for
        them."""
        cases = json.loads(CASES.read_text(encoding="utf-8")).get("optional")
        if not cases:
            self.skipTest("this PyVSM's specification has no optional capabilities")
        known = cases["description"]
        for session in cases["sessions"]:
            with self.subTest(session["name"]):
                machine = Fake(known["signals"], lambda self, inputs, _power, _size: dict(inputs), known["step_s"],
                               watchdog_s=known["watchdog_s"], auxiliary=known["auxiliary"])
                machine.poses = lambda: [0.0] * known["auxiliary"][0]["size"]
                _simulation, server = self.serve(machine)
                clients = {}
                for step in session["exchanges"]:
                    time.sleep(step.get("wait_s", 0))
                    name = step.get("client")
                    if name and name not in clients:
                        clients[name] = self.client(server)
                    if step.get("close"):
                        clients[name].close()
                        time.sleep(0.2)
                    if "send" in step:
                        self.assertEqual(clients[name].request(step["send"])["values"], step["values"])

    def test_a_web_page_cannot_send_commands(self):
        _simulation, server = self.serve(motor())
        with socket.create_connection((server.host, server.port), 10) as s:
            s.sendall(b'POST / HTTP/1.1\r\n\r\n{"op": "hello", "protocol": "board-link", "version": "1.0"}\n')
            try:
                self.assertEqual(s.recv(100), b"")
            except ConnectionError:
                pass

    def test_auxiliary_outputs_only_when_named(self):
        _simulation, server = self.serve(motor())
        client = self.client(server)
        self.assertNotIn("poses", client.request({"op": "exchange"})["values"])
        self.assertEqual(len(client.request({"op": "exchange", "get": ["poses"]})["values"]["poses"]), 7)

    def test_it_keeps_to_real_time_and_says_so(self):
        simulation, server = self.serve(motor())
        client = self.client(server)
        time.sleep(1.0)
        first, begin = client.request({"op": "exchange"})["time"], time.monotonic()
        time.sleep(1.0)
        second, end = client.request({"op": "exchange"})["time"], time.monotonic()
        self.assertAlmostEqual((second["sim_s"] - first["sim_s"]) / (end - begin), 1.0, delta=0.05)
        self.assertAlmostEqual(second["realtime_factor"], 1.0, delta=0.05)

    def test_sync_waits_for_a_step_with_the_new_value(self):
        _simulation, server = self.serve(motor(step=0.05))
        client = self.client(server)
        for value in (3.0, -4.0, 5.0):
            seen = client.request({"op": "exchange", "set": {"M.voltage": value}, "sync": True})["values"]["seen"]
            self.assertEqual(seen, value)


class DrivesPower(Case):
    def setUp(self):
        self.simulation, self.server = self.serve(motor())
        self.panel = self.client(self.server)

    def ask(self, client=None, **values):
        return (client or self.panel).request({"op": "exchange", "set": {k.replace("_", "."): v for k, v in values.items()},
                                               "sync": True})["values"]

    def switch_on(self):
        self.ask(enable=False)
        return self.ask(enable=True, M_voltage=10.0)

    def test_power_needs_a_change_to_true(self):
        self.assertFalse(self.ask(enable=True)["drives_on"])
        self.assertIn("off and on", self.ask()["fault"])
        now = self.switch_on()
        self.assertTrue(now["drives_on"])
        self.assertEqual(now["fault"], "")
        self.assertGreater(self.ask()["angle"], 0)

    def test_the_emergency_stop(self):
        self.switch_on()
        self.assertFalse(self.ask(enable=False)["drives_on"])
        before = self.ask()["angle"]
        time.sleep(0.1)
        self.assertEqual(self.ask()["angle"], before)

    def test_a_client_that_says_on_all_the_time_does_not_undo_the_stop_of_another(self):
        self.switch_on()
        window = self.client(self.server)
        self.ask(window, enable=False)                       # a STOP button in another window
        self.assertFalse(self.ask(enable=True, M_voltage=10.0)["drives_on"])
        self.assertIn("off and on again", self.ask()["fault"])
        self.assertTrue(self.switch_on()["drives_on"])

    def test_a_lost_connection_stops_and_does_not_start_again(self):
        self.switch_on()
        self.panel.close()
        viewer = self.client(self.server)
        self.assertTrue(self.until(lambda: not self.ask(viewer)["drives_on"], 1))
        now = self.ask(viewer)
        self.assertIn("connection", now["fault"])
        self.assertEqual(now["seen"], 0.0)
        # a client that comes back with what it had sent before
        self.assertFalse(self.ask(viewer, enable=True, M_voltage=10.0)["drives_on"])
        self.ask(viewer, enable=False)
        self.assertTrue(self.ask(viewer, enable=True)["drives_on"])

    def test_a_silent_controller_stops_the_drives(self):
        self.switch_on()
        viewer = self.client(self.server)
        time.sleep(0.15)
        self.assertTrue(self.ask(viewer)["drives_on"])       # not yet
        self.assertTrue(self.until(lambda: not self.ask(viewer)["drives_on"], 1))
        self.assertIn("silent", self.ask(viewer)["fault"])

    def test_a_slow_step_is_not_the_silence_of_the_controller(self):
        """A simulated board can need longer for a step than the watchdog waits. The controller waits for its answer then
        and is not silent."""
        self.switch_on()
        step, stalls = self.simulation.machine.step, []

        def slow(*args):
            if stalls:
                time.sleep(stalls.pop())
            step(*args)
        self.simulation.machine.step = slow
        for _ in range(6):                                   # it depends on who gets the lock first after the step
            stalls.append(0.6)                               # the watchdog waits 0.3 s
            end = time.monotonic() + 0.8
            while time.monotonic() < end:
                now = self.panel.request({"op": "exchange", "set": {"M.voltage": 10.0}})["values"]
                time.sleep(0.02)
            self.assertTrue(now["drives_on"], now["fault"])
        self.assertFalse(stalls)
        time.sleep(0.6)                                      # one that is silent is still noticed
        self.assertFalse(self.client(self.server).request({"op": "exchange"})["values"]["drives_on"])

    def test_a_viewer_that_leaves_changes_nothing(self):
        self.switch_on()
        viewer = self.client(self.server)
        self.ask(viewer)
        viewer.close()
        for _ in range(10):
            self.assertTrue(self.ask()["drives_on"])

    def test_a_reset_takes_the_power(self):
        self.switch_on()
        self.panel.request({"op": "control", "action": "reset"})
        self.assertFalse(self.ask(enable=True)["drives_on"])

    def test_a_failed_solver_takes_the_power(self):
        self.switch_on()

        def broken(*_arguments):
            raise twin_server.fmi2.FmuError("The solver failed")
        rule, self.simulation.machine.rule = self.simulation.machine.rule, broken
        with self.assertRaisesRegex(twin_wiring.WiringError, "solver failed"):
            for _ in range(5):
                self.ask()
        self.assertFalse(self.simulation.power)
        self.simulation.machine.rule = rule
        self.panel.request({"op": "control", "action": "reset"})
        self.panel.request({"op": "control", "action": "run"})
        self.assertTrue(self.switch_on()["drives_on"])


def controller(step=0.02):
    """A board with a firmware: full voltage forward until the sensor passes the panel's set point."""
    def rule(self, inputs, _power, _size):
        return {"forward": 1.0 if inputs["sensor"] < inputs["goal"] else 0.0, "near": abs(inputs["sensor"]) > 1,
                "clock": self.count}
    return Fake([signal("sensor", "in", unit="V", min=0, max=5, initial=0.0), signal("goal", "in", unit="V", initial=0.0),
                 signal("forward", "out", initial=0.0), signal("near", "out", "bool", initial=False),
                 signal("clock", "out", "int", initial=0), signal("uart", "out", "bytes")], rule, step)


WIRES = [{"from": "board.forward", "to": "M.voltage", "scale": 24}, {"from": "angle", "to": "board.sensor", "scale": 0.1}]


class Wires(Case):
    def setUp(self):
        self.board, server = self.serve(controller())
        self.link = self.client(server)

    def wiring(self, wires, machine=None):
        return twin_wiring.Wiring(wires, (machine or motor()).signals, self.link)

    def test_both_run_with_one_clock(self):
        machine = motor(step=0.005)
        simulation, server = self.serve(machine, self.wiring(WIRES, machine), running=False, speed=0)
        panel = self.client(server)
        names = {(s["name"], s["direction"]) for s in panel.description["signals"]}
        self.assertIn(("board.goal", "in"), names)
        self.assertIn(("M.voltage", "out"), names)           # the board commands it, the panel sees it
        self.assertNotIn(("M.voltage", "in"), names)
        self.assertNotIn(("board.sensor", "in"), names)
        self.assertNotIn(("board.uart", "out"), names)
        ask = lambda **v: panel.request({"op": "exchange", "set": {k.replace("_", "."): x for k, x in v.items()}})
        ask(enable=False)
        ask(enable=True, board_goal=2.0)
        reply = panel.request({"op": "control", "action": "step", "duration_s": 2.0})
        self.assertAlmostEqual(reply["time"]["sim_s"], 2.0)
        now = ask()["values"]
        self.assertEqual(now["board.clock"], 100)            # 2 s in steps of 20 ms
        self.assertEqual(machine.count, 400)
        self.assertAlmostEqual(self.board.time, 2.0)
        # it stops past 20 degrees: by the way of the steps until the firmware has seen it and the motor has heard it
        self.assertGreaterEqual(now["angle"], 20.0)
        self.assertLessEqual(now["angle"], 20.0 + 3 * 24 * 0.02)
        self.assertEqual(now["M.voltage"], 0.0)

    def test_a_run_can_be_repeated_exactly(self):
        ends = []
        machine = motor(step=0.005)
        _simulation, server = self.serve(machine, self.wiring(WIRES, machine), running=False, speed=0)
        panel = self.client(server)
        for _ in range(2):
            panel.request({"op": "control", "action": "reset"})
            panel.request({"op": "exchange", "set": {"enable": False}})
            panel.request({"op": "exchange", "set": {"enable": True, "board.goal": 1.3}})
            panel.request({"op": "control", "action": "step", "duration_s": 0.7})
            ends.append(panel.request({"op": "exchange"})["values"])
        self.assertEqual(*ends)
        self.assertGreater(ends[0]["angle"], 10)

    def test_a_board_that_goes_away_stops_the_drives(self):
        machine = motor(step=0.005)
        simulation, server = self.serve(machine, self.wiring(WIRES, machine))
        panel = self.client(server)
        panel.request({"op": "exchange", "set": {"enable": False}})
        panel.request({"op": "exchange", "set": {"enable": True, "board.goal": 5.0}, "sync": True})
        self.assertTrue(simulation.power)
        self.link._socket.shutdown(socket.SHUT_RDWR)
        self.assertTrue(self.until(lambda: simulation.state == "failed"))
        self.assertFalse(simulation.power)

    def test_wires_that_do_not_fit_are_refused(self):
        good = WIRES[0]
        for wire, words in (({"from": "board.reverse", "to": "M.voltage"}, "no output reverse"),
                            ({"from": "board.forward", "to": "N.voltage"}, "no input N.voltage"),
                            ({"from": "angle", "to": "board.sensor"}, "is in deg and board.sensor in V"),
                            ({"from": "angle", "to": "M.voltage", "scale": 1}, "does not connect"),
                            ({"from": "board.near", "to": "enable"}, "on the panel"),
                            ({"from": "board.uart", "to": "M.voltage"}, "no wire can carry"),
                            ({**good, "scale": "twice"}, "are numbers"), ({"from": "angle"}, "needs the names")):
            with self.subTest(words), self.assertRaisesRegex(twin_wiring.WiringError, words):
                self.wiring([wire])

    def test_wiring_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.wiring.json"
            for text, words in (("{", "not a readable"), ("[]", "not a wiring file"), ('{"format": "mechanism-wiring/2"}',
                                "not a wiring file"), ('{"format": "mechanism-wiring/1", "wires": []}', "no wires")):
                path.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(twin_wiring.WiringError, words):
                    twin_wiring.read(path)
            path.write_text(json.dumps({"format": "mechanism-wiring/1", "wires": WIRES}), encoding="utf-8")
            self.assertEqual(twin_wiring.read(path), WIRES)


class Parts(unittest.TestCase):
    def test_a_stepper_is_counted_to_its_target_without_passing_it(self):
        for target, size in ((1000, 0.005), (-37, 0.005), (1, 0.01), (5000, 0.001)):
            driver = twin_machine.StepperDriver(800.0, 2000.0, 0.01)
            rates, positions = [0.0], [0.0]
            for _ in range(int(20 / size)):
                rates.append(driver.advance(target, size, True) / 0.01)
                positions.append(driver.position)
            self.assertEqual(driver.position, target)
            self.assertEqual(rates[-1], 0.0)
            self.assertLessEqual(max(map(abs, rates)), 800.0 + 1e-9)
            self.assertLessEqual(max(abs(p) for p in positions), abs(target))
            self.assertLessEqual(max(abs(b - a) for a, b in zip(rates, rates[1:])), 2 * 2000.0 * size + 1e-6)
            self.assertAlmostEqual(sum(rates) * size, target, delta=1e-6)

    def test_a_stepper_keeps_to_a_lower_speed_when_told(self):
        driver, fastest = twin_machine.StepperDriver(800.0, 2000.0, 0.01), 0.0
        for limit, ends in ((100.0, 1.0), (300.0, 1.0), (0.0, 1.0), (5000.0, 4.0)):
            before = driver.position
            for _ in range(round(ends / 0.005)):
                driver.advance(1000.0, 0.005, True, limit)
                fastest = max(fastest, driver.rate)
            moved = driver.position - before
            if limit < 500:                                  # ramps of up to 0.15 s on the way to the new speed
                self.assertAlmostEqual(moved, limit, delta=25)
        self.assertEqual(driver.position, 1000.0)
        self.assertLessEqual(fastest, 800.0)                 # and never above its own

    def test_a_stepper_without_power_counts_nothing(self):
        driver = twin_machine.StepperDriver(800.0, 2000.0, 0.01)
        self.assertEqual(driver.advance(100, 0.01, False), 0.0)
        self.assertEqual(driver.position, 0.0)

    def test_angles_and_quaternions(self):
        c, s = math.cos(0.3), math.sin(0.3)
        for m, angles in (([[c, -s, 0], [s, c, 0], [0, 0, 1]], (0, 0, math.degrees(0.3))),
                          ([[1, 0, 0], [0, c, -s], [0, s, c]], (math.degrees(0.3), 0, 0)),
                          ([[-1, 0, 0], [0, -1, 0], [0, 0, 1]], (0, 0, 180)),
                          ([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], (0, 90, 0))):
            for got, wanted in zip(twin_machine._angles(m), angles):
                self.assertAlmostEqual(got, wanted, places=9)
            x, y, z, w = twin_machine.quaternion(m)
            again = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
            for i in range(3):
                for j in range(3):
                    self.assertAlmostEqual(again[i][j], m[i][j], places=9)


if __name__ == "__main__":
    unittest.main()
