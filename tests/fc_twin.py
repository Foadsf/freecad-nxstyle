# SPDX-License-Identifier: LGPL-2.1-or-later
"""Machines from real FreeCAD documents (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_twin.py

The three examples, run live by the server and compared with formulas written out here, with the offline solution of the
same document and with the arm's own kinematics; machine files that are out of date; the refusals. Prints one line per
check, writes them to results.txt, exits non-zero when one fails."""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402

from nxstyle import (jmodelica, motion_doc, motion_examples as ex, motion_run, robot_fc, twin_client, twin_doc,  # noqa: E402
                     twin_examples as tx, twin_wiring)
from nxstyle.motion_core import MotionError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []
G, STEEL = 9.80665, 7900.0


def check(ok, what, detail=""):
    line = ("PASS " if ok else "FAIL ") + what + (f": {detail}" if detail != "" else "")
    print(line, flush=True)
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    if not ok:
        failures.append(what)


def refused(what, words, action):
    try:
        action()
    except MotionError as e:
        check(all(w in str(e) for w in words), what, str(e))
    else:
        check(False, what, "was accepted")


class Live:
    """A machine file at work, stepped by the test."""

    def __init__(self, sim, name):
        self.path = os.path.join(OUT, f"{name}.fmu")
        self.reading, self.twin = twin_doc.machine(sim)
        self.twin.write(self.path)
        self.process = twin_client.Process(self.path, 0, "--paused")
        self.client = twin_wiring.LinkClient("127.0.0.1", self.process.wait()["port"])

    def ask(self, **values):
        return self.client.request({"op": "exchange", "set": {k.replace("_", "."): v for k, v in values.items()}})["values"]

    def on(self, **values):
        self.ask(enable=False)
        return self.ask(enable=True, **values)

    def step(self, seconds=0.005):
        self.client.request({"op": "control", "action": "step", "duration_s": seconds})
        return self.ask()

    def reset(self):
        self.client.request({"op": "control", "action": "reset"})

    def close(self):
        self.client.close()
        self.process.stop()


def axis_by_hand(length=0.150):
    """(mass, distance of the centre of mass from the axis) of the arm with its weight."""
    bar = (length * 0.02 + math.pi * 0.01 ** 2 - 2 * math.pi * 0.004 ** 2) * 0.008 * STEEL
    weight = math.pi * 0.02 ** 2 * 0.03 * STEEL
    return bar + weight, (bar * length / 2 + weight * length) / (bar + weight)


def test_axis():
    asm, _links, sim = tx.axis()
    motor = next(e for e in motion_doc.elements(sim) if e.Label == "Motor")
    mass, reach = axis_by_hand()
    link = motion_doc.read(sim).mechanism.links[1]
    check(abs(link.mass - mass) < 1e-9 * mass and abs(link.com[0] - reach) < 1e-9, "the arm's mass and its centre",
          f"{link.mass:.6f} kg, {1000 * link.com[0]:.4f} mm")
    live = Live(sim, "axis")
    try:
        torque = mass * G * reach
        volts = 4.0 * torque / (50 * 0.045)                  # R i, with i from the torque through the gear
        live.on(Motor_voltage=volts)
        now = live.step(1.0)
        check(abs(now["Level.angle"]) < 0.01 and abs(now["Motor.torque"] - torque) < 1e-3 * torque,
              "the voltage that balances gravity by hand holds the arm level", f"{volts:.5f} V, {now['Level.angle']:.5f} deg, "
              f"{now['Motor.torque']:.5f} N m of {torque:.5f}")
        live.ask(enable=False)
        held = live.step(0.2)["Level.angle"]
        later = live.step(3.0)["Level.angle"]
        check(abs(later - held) < 1e-3, "without power the brake holds the arm for 3 s", f"moved {later - held:.1e} deg")
        wrong = live.on(Motor_voltage=volts * 1.4) and live.step(1.0)     # 20 % of the torque is lost in the gear
        check(wrong["Level.angle"] > 2, "40 % more voltage lifts it (negative control)", f"{wrong['Level.angle']:.3f} deg")

        live.reset()
        live.on(Motor_voltage=8.0)
        rows = [live.step() for _ in range(200)]
        motor.Formula = "8"
        reading = motion_doc.read(sim)
        offline = motion_run.solve(reading.mechanism, 1.0, 200, 1e-9)
        exact = np.degrees(offline.coordinate(0))[1:]
        error = np.abs(np.array([r["Level.angle"] for r in rows]) - exact).max()
        check(error < 1e-3 * np.abs(exact).max(), "live and offline agree over 1 s at 8 V", f"{error:.2e} deg of "
              f"{np.abs(exact).max():.2f}")
        counts = [r["Encoder.counts"] - r["Level.angle"] / 360 * 50 * 2000 for r in rows]
        check(max(counts) <= 1e-6 and min(counts) > -1 - 1e-6, "the encoder counts whole steps on the motor's shaft",
              (min(counts), max(counts)))
        check(all(abs(r["Pot.voltage"] - 5 * (r["Level.angle"] + 90) / 180) < 1e-9 for r in rows), "the potentiometer")

        live.on(Motor_voltage=24.0)
        top = max(live.step(0.05)["Level.angle"] for _ in range(40))
        check(80 < top < 81, "the end stop holds the arm at full voltage", f"{top:.3f} deg")

        check(twin_doc.stale(live.path, sim) == "", "the formula for Solve, changed above, does not count for a machine file")
        motor.Resistance = 4.1
        check("Export it again" in twin_doc.stale(live.path, sim), "another resistance makes the machine file out of date")
        motor.Resistance = 4.0
        check(twin_doc.stale(live.path, sim) == "", "and it is up to date again with the resistance put back")
        sheet = asm.Document.getObject("Sizes")
        sheet.set("arm", "=160 mm")
        asm.Document.recompute()
        asm.Document.getObject("Weight").Placement.Base.x = 160.0
        clamp = next(o for o in asm.OutListRecursive if o.Label == "Clamp")
        clamp.Placement1 = App.Placement(App.Vector(160, 0, clamp.Placement1.Base.z), clamp.Placement1.Rotation)
        asm.Document.recompute()
        changed = twin_doc.stale(live.path, sim)
        check("Export it again" in changed, "a longer arm makes the machine file out of date", changed)
        mass2, reach2 = axis_by_hand(0.160)
        link = motion_doc.read(sim).mechanism.links[1]
        check(abs(link.mass - mass2) < 1e-6 and abs(link.com[0] - reach2) < 1e-6, "and the assembly has the longer arm",
              f"{1000 * link.com[0]:.3f} mm")
    finally:
        live.close()


def test_crank():
    _asm, _joints, sim = tx.crank()
    live = Live(sim, "crank")
    try:
        low, high = tx.rocker_swing()
        now = live.on(Motor_voltage=6.0)
        start = now["Turn.angle"]
        swings, contacts, edges = [], [], 0
        while now["Turn.angle"] - start < 3 * 360 and len(swings) < 4000:
            now = live.step()
            swings.append(now["Swing.angle"])
            contacts.append(now["Home.contact"])
            edges += len(contacts) > 1 and contacts[-1] and not contacts[-2]
        check(abs(min(swings) - low) < 0.02 and abs(max(swings) - high) < 0.02, "the rocker's swing, from its triangles",
              f"{min(swings):.3f} to {max(swings):.3f} deg; {low:.3f} to {high:.3f}")
        check(edges == 3, "the limit switch closes once per turn", edges)
        check(all(c or s < 150 for c, s in zip(contacts, swings)) and all(not c or s >= 149 for c, s in zip(contacts, swings)),
              "it closes at 150 deg and opens within 1 deg behind it")
        # power balance over whole turns: electrical power = heat in the winding, gear loss and friction (no net lifting)
        rows = []
        begin = now["Turn.angle"]
        while now["Turn.angle"] - begin < 720 and len(rows) < 4000:
            now = live.step()
            rows.append((now["Motor.current"], now["Turn.speed"]))
        i, w = np.array(rows).T
        w = np.radians(w) * 60
        put_in, heat = (6.0 * i).mean(), (3.0 * i ** 2).mean()
        lost = (0.25 * np.abs(0.02 * i) * np.tanh(w) * w + 1e-6 * w ** 2).mean()
        check(abs(put_in - heat - lost) < 0.02 * put_in, "electrical power = heat + gear loss + friction, over two turns",
              f"{put_in:.4f} W = {heat:.4f} + {lost:.4f}")
    finally:
        live.close()


def test_arm():
    _asm, _joints, sim = tx.arm()
    live = Live(sim, "arm")
    try:
        r = robot_fc.robot(robot_fc.tool_of(sim), live.reading)
        for target in ((30, 20, -40, 10, 50, 90), (-60, -30, 10, 0, -45, 0)):
            live.on(**{f"Axis{k + 1}_target": float(v) for k, v in enumerate(target)})
            now = live.step(4.0)
            axes, point = r.tool(robot_fc.from_shown(r, target))
            gap = np.linalg.norm([now[f"Tool.{x}"] - 1000 * p for x, p in zip("xyz", point)])
            check(gap < 0.05, "the tool is where the arm's own kinematics has it", f"{gap:.4f} mm from {1000 * point}")
            held = np.array([now[f"Axis{k}.torque"] for k in range(1, 7)])
            wanted = r.torques(robot_fc.from_shown(r, target))
            check(np.abs(held - wanted).max() < 0.02, "holding torques against the arm's own equations",
                  f"{np.round(held, 3)} {np.round(wanted, 3)}")
        level = live.step(0.0051)
        live.ask(enable=False)
        falls = live.step(2.0)
        check(abs(falls["Tool.z"] - level["Tool.z"]) < 0.5, "without power the brakes hold the arm",
              f"{falls['Tool.z'] - level['Tool.z']:.3f} mm")
        live.on(Axis1_target=0.0)
        out = live.ask(Axis2_target=500.0)
        now = live.step(4.0)
        check(now["Axis2.angle"] < 130.01 and out is not None, "a target beyond the joint's limit is limited to it",
              now["Axis2.angle"])
    finally:
        live.close()


def test_refusals():
    _asm, links, sim = tx.axis()
    doc = sim.Document
    joint = next(e for e in motion_doc.elements(sim) if e.Label == "Motor").Joint
    make = lambda kind, **v: motion_doc.create_element(sim, kind, "Extra", Joint=joint, **v)

    def with_extra(what, words, kind, **values):
        e = make(kind, **values)
        refused(what, words, lambda: twin_doc.machine(sim))
        doc.removeObject(e.Name)
    with_extra("two motors on a joint", ["Motor", "Extra", "both on"], "Servo")
    with_extra("a driver on a motor's joint", ["Axis1", "also moved by a Driver"], "Driver", Velocity=10.0)
    with_extra("a potentiometer without a range", ["Extra", "two different end positions"], "Sensor", Type="Potentiometer",
               From=5.0, To=5.0)
    motor = next(e for e in motion_doc.elements(sim) if e.Label == "Motor")
    motor.Active = False
    refused("an encoder on a motor that is not there", ["Encoder", "Add the motor first"], lambda: twin_doc.machine(sim))
    motor.Active = True
    motor.Resistance = 0.0
    refused("a motor without resistance", ["Motor", "resistance"], lambda: twin_doc.machine(sim))
    motor.Resistance = 4.0
    motor.Efficiency = 0.8
    check(twin_doc.machine(sim) is not None, "an efficiency of 0.8 % is odd, but a number")
    path = os.path.join(OUT, "axis_saved.FCStd")
    doc.saveAs(path)
    App.closeDocument(doc.Name)
    again = App.openDocument(path)
    saved = motion_doc.simulations(again)[0]
    kinds = sorted(motion_doc.kind_of(e) for e in motion_doc.elements(saved))
    check(kinds == ["DCMotor", "Sensor", "Sensor", "Sensor"] and twin_doc.machine(saved)[1].document["drives"],
          "motors and sensors are saved with the document", kinds)


def test_encoders_of_two_motors():
    """A cylindrical joint with a motor that turns and one that slides: each encoder has the ratio of its own."""
    doc = App.newDocument("Spindle")
    bodies = [doc.addObject("Part::Box", name) for name in ("Block", "Quill")]
    for body in bodies:
        body.ShapeMaterial = ex.material(ex.STEEL)
    doc.recompute()
    asm = ex.new_assembly(doc, "Spindle")
    links = [ex._link(asm, body, name, App.Placement(App.Vector(0, 0, z), App.Rotation()))
             for body, name, z in zip(bodies, ("Fixed", "Moving"), (0, 20))]
    doc.recompute()
    ex.ground(asm, links[0])
    joint = ex.joint(asm, "Both", "Cylindrical", (links[0], App.Placement()), (links[1], App.Placement()))
    doc.recompute()
    asm.solve()
    sim = motion_doc.create_simulation(asm)
    for along, turns, lead in (("Rotation", 10.0, 5.0), ("Translation", 3.0, 4.0)):
        motion_doc.create_element(sim, "DCMotor", f"{along} motor", Joint=joint, Along=along, Ratio=turns, Lead=lead)
        motion_doc.create_element(sim, "Sensor", f"{along} encoder", Joint=joint, Along=along, Type="Encoder", Shaft="Motor",
                                  Counts=1000.0)
    reading = motion_doc.read(sim)
    counts = {e.Label: twin_doc.sensor(e, reading).counts for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == "Sensor"}
    turn, slide = counts["Rotation encoder"] * 2 * math.pi, counts["Translation encoder"] * 0.004
    check(abs(turn - 10000) < 1e-6 and abs(slide - 3000) < 1e-6,
          "each encoder on a cylindrical joint counts its own motor, per turn and per 4 mm", (turn, slide))


def main():
    if jmodelica.discover() is None:
        print("SKIP: JModelica is not installed")
        return
    wanted = [n for n in os.environ.get("NXSTYLE_ONLY", "").split(",") if n]
    for test in (test_axis, test_crank, test_arm, test_refusals, test_encoders_of_two_motors):
        if wanted and test.__name__ not in wanted:
            continue
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())
    print(f"{len(failures)} failed" if failures else "all passed", flush=True)


try:
    main()
except Exception:
    check(False, "unhandled", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
