# SPDX-License-Identifier: LGPL-2.1-or-later
"""Robot arms in a real FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_robot.py

The example arm positioned by inverse kinematics and measured on its parts, taught moves solved by JModelica against the
arm's own inverse dynamics, the refusals, the workspace and the URDF export. Prints one line per check, writes them to
results.txt, exits non-zero when one fails."""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402

from nxstyle import jmodelica, motion_doc, motion_examples as ex, motion_run, robot_fc, robot_urdf  # noqa: E402
from nxstyle.motion_core import MotionError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []
V = App.Vector
D = ex.ARM
WRIST = np.array([D["fore"], 0, D["base"] + D["shoulder"] + D["upper"] + D["elbow"]])
TIP = WRIST + [D["wrist"] + D["tool"], 0, 0]                 # mm, the end of the flange's pin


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


def arm(**tool):
    asm, parts, joints = ex.arm()
    sim = motion_doc.create_simulation(asm)
    values = {"Part": parts["Flange"], "Point": V(*TIP), "Direction": V(1, 0, 0), "Side": V(0, 0, -1), "JointSpeed": 180.0}
    motion_doc.create_element(sim, "Robot", **{**values, **tool})
    return asm, parts, joints, sim


def move(sim, target, **values):
    return motion_doc.create_element(sim, "RobotMove", values.pop("label", ""),
                                     **{"Target": ", ".join(str(v) for v in target), "Duration": 1.0, **values})


def pin_end(part):
    """The end of the flange's pin, measured on the part as FreeCAD has it."""
    import Part
    shape = Part.getShape(part)
    circles = [e.Curve for e in shape.Edges if isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - 8) < 1e-6]
    base = [e.Curve for e in shape.Edges if isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - 31.5) < 1e-6]
    far = max(circles, key=lambda c: (c.Center - base[0].Center).Length)
    return np.array(far.Center)


def test_positions():
    asm, parts, _joints, sim = arm()
    reading = motion_doc.read(sim)
    r = robot_fc.robot(robot_fc.tool_of(sim), reading)
    check(r.n == 6 and r.names == [f"J{k}" for k in range(1, 7)], "the arm's six joints, from the ground to the tool", r.names)
    axes, _point = r.tool(np.zeros(6))
    goal, turn = np.array([350.0, 400.0, 600.0]), robot_fc.axes_from(180.0, 20.0, 30.0)
    found = r.inverse(goal / 1000, turn)
    check(found.complete and len(found.inside) + len(found.outside) == 8, "all eight ways to reach a point",
          found.text(r))
    worst = 0.0
    for q in found.inside + [x[0] for x in found.outside]:
        reading.show(r.pose(q))
        worst = max(worst, np.abs(pin_end(parts["Flange"]) - goal).max())
    check(worst < 1e-7, "the flange's pin, measured on the part, is where it was asked", f"{worst:.1e} mm")
    q = found.inside[0]
    targets = {(i, row): v for i, row, v in zip(r.joints, r.rows, q)}
    pose, _error = reading.mechanism.solve(targets)
    worst = max(np.abs(pose.d - r.pose(q).d).max(), np.abs(pose.Q - r.pose(q).Q).max())
    check(worst < 1e-9, "the arm's poses are those of the mechanism's own solver", f"{worst:.1e}")
    reading.restore()
    check(np.abs(pin_end(parts["Flange"]) - TIP).max() < 1e-9, "the parts are back")
    limits = robot_fc.to_shown(r, r.low), robot_fc.to_shown(r, r.high)
    want = np.array([ex.ARM_LIMITS[n] for n in r.names]).T
    check(np.abs(np.array(limits) - want).max() < 1e-9, "the joints' limits are the assembly's")
    far = r.inverse(np.array([2.0, 0, 0.4]), axes)
    check(not far and "Out of reach" in far.text(r), "a point out of reach is said to be so", far.text(r))
    text = robot_fc.describe(r, np.zeros(6))
    check("Singular position: the tool cannot" in text and "holding load" in text, "the drawn pose is singular (straight wrist)",
          text.split("Yoshikawa")[1].splitlines()[1])
    # weight times lever about J2 of everything beyond it, from the parts themselves
    want = sum(p.Shape.Volume * 1e-9 * 2700 * 9.80665 * p.Shape.CenterOfGravity.x / 1000
               for n, p in parts.items() if n not in ("Pedestal", "Column"))
    density = reading.mechanism.links[1].mass / (parts["Column"].Shape.Volume * 1e-9)
    check(abs(abs(r.torques(np.zeros(6))[1]) - want * density / 2700) < 1e-9 * want, "the shoulder's holding torque",
          f"{abs(r.torques(np.zeros(6))[1]):.6g} N m")
    App.closeDocument(sim.Document.Name)


def test_moves():
    asm, parts, _joints, sim = arm()
    first = (40, 25, -20, 30, 60, 10)
    move(sim, first, Duration=0.0, label="Approach")
    reading = motion_doc.read(sim)
    r = robot_fc.robot(robot_fc.tool_of(sim), reading)
    goal = robot_fc.from_shown(r, first)
    _axes, start = r.tool(goal)
    end = r.inverse(start + [0.1, -0.35, -0.2], r.tool(goal)[0], goal).inside[0]
    motion = reading.moves[0][1]
    speed = np.degrees(np.abs(motion.at(np.linspace(0, motion.time[-1], 5001), 1)).max())
    check(abs(speed - 180) < 1e-3, "the shortest move reaches the largest speed", f"{motion.time[-1]:.4f} s, {speed:.4f} deg/s")
    move(sim, robot_fc.to_shown(r, end), Motion="Straight Line", Begin=0.7, Duration=1.5, label="Line")
    sim.Duration, sim.Steps = 2.4, 480
    path = os.path.join(OUT, "arm.FCStd")
    sim.Document.saveAs(path)
    name = sim.Name
    App.closeDocument(sim.Document.Name)
    doc = App.openDocument(path)
    sim = doc.getObject(name)
    reading = motion_doc.read(sim)
    check([m[0].Label for m in reading.moves] == ["Approach", "Line"], "the moves are in the saved document")
    r = robot_fc.robot(robot_fc.tool_of(sim), reading)
    s = motion_run.solve(reading.mechanism, sim.Duration, sim.Steps, sim.Tolerance, jmodelica.require())
    paths = [reading.mechanism.joints[i].driver["rz"] for i in r.joints]
    q, qd, qdd = (np.stack([p.sample(s.time, k) for p in paths], -1) for k in range(3))
    tau, got = r.torques(q, qd, qdd), np.stack([s.drive(i) for i in r.joints], -1)
    check(np.abs(got - tau).max() < 1e-9 * np.abs(tau).max(), "JModelica's joint torques are those of the arm's equations",
          f"{np.abs(got - tau).max():.1e} of up to {np.abs(tau).max():.4g} N m")
    place = np.array([s.pose(k).point(6, TIP / 1000) for k in range(len(s))])
    on = (s.time >= 0.7) & (s.time <= 2.2)
    line = np.array([0.1, -0.35, -0.2])
    away = place[on] - start
    along = away @ line / (line @ line)
    off = np.linalg.norm(away - along[:, None] * line, axis=1).max()
    check(off < 1e-7 and abs(along[-1] - 1) < 1e-9 and abs(along[0]) < 1e-9, "the solved tool stays on its line",
          f"{off * 1e6:.2g} micrometres off")
    x = (s.time[on] - 0.7) / 1.5
    check(np.abs(along - x ** 3 * (10 - 15 * x + 6 * x * x)).max() < 1e-6, "and moves along it as smoothly as it should")
    still = s.time > 2.2 + 1e-9
    check(np.ptp(place[still], axis=0).max() < 1e-12, "it stays at the end")
    App.closeDocument(doc.Name)


def test_refusals():
    asm, parts, joints, sim = arm()
    tool = robot_fc.tool_of(sim)
    read = lambda: motion_doc.read(sim)
    m = move(sim, (40, 25, -20, 30, 60, 10), Duration=0.05, label="Rush")
    refused("a move that is too fast", ["Rush", "J5 would have to move", "at least 0.625 s"], read)
    m.Duration, m.Target = 1.0, "40, 25, -20"
    refused("too few joint positions", ["Rush", "3 joint position(s), but the arm has 6"], read)
    m.Target = "40, 25, x"
    refused("joint positions that are no numbers", ["Rush", "6 numbers"], read)
    m.Target = "200, 25, -20, 30, 60, 10"
    refused("a joint beyond its limit", ["Rush", "beyond the limit of J1 by 30 degrees"], read)
    m.Target, m.Motion = "40, 25, -20, 30, 60, 10", "Straight Line"
    refused("a line from the straight wrist", ["Rush", "singular"], read)
    m.Motion = "Point to Point"
    n = move(sim, (0, 25, -20, 30, 60, 10), Begin=0.5, label="Early")
    refused("moves at the same time", ["Early begins at 0.5 s, before Rush ends at 1 s"], read)
    n.Begin = 1.0
    d = motion_doc.create_element(sim, "Driver", "Motor", Joint=joints["J3"], Velocity=10.0)
    refused("a driver on a joint of the arm", ["Motor and Rush both drive J3"], read)
    d.Active = False
    tool.JointSpeed = 0.0
    n.Duration = 0.0
    refused("a move without a duration or a largest speed", ["Early", "Give the move a duration"], read)
    n.Duration = 1.0
    tool.Direction = V(0, 0, 0)
    refused("a tool without a direction", ["direction has no length"], read)
    tool.Direction, tool.Part = V(1, 0, 0), parts["Pedestal"]
    refused("a tool on the ground", ["fixed to the ground"], read)
    tool.Part = parts["Flange"]
    second = motion_doc.create_element(sim, "Robot", "Second", Part=parts["Wrist"])
    refused("two tools", ["several Robot Tools"], read)
    second.Active = tool.Active = False
    refused("no tool", ["has no Robot Tool"], read)
    App.closeDocument(sim.Document.Name)
    asm, links, _joints = ex.fourbar()
    sim = motion_doc.create_simulation(asm)
    motion_doc.create_element(sim, "Robot", Part=links["Coupler"], Point=V(0, 0, 0))
    refused("a closed loop", ["closed loop", "Solve handles loops"], lambda: motion_doc.read(sim))
    App.closeDocument(sim.Document.Name)


def test_workspace():
    asm, parts, _joints, sim = arm()
    o, text = robot_fc.workspace(sim, 20000)
    points = np.array([tuple(p) for p in o.Points.Points])
    # the farthest from the shoulder: upper arm, then the elbow's offset and the forearm with the tool in one line
    most = D["upper"] + math.hypot(D["elbow"], D["fore"]) + D["wrist"] + D["tool"]
    radius = np.linalg.norm(points - [0, 0, D["base"] + D["shoulder"]], axis=1).max()
    check(len(points) == 20000 and 0.97 * most < radius < most + 1e-6, "the reach from the shoulder",
          f"{radius:.1f} of at most {most:.1f} mm")
    check("Distance from the axis of J1" in text and "Collisions" in text, "the workspace's text", text.splitlines()[2])
    again, _text = robot_fc.workspace(sim, 1000)
    check(again is o and o.Points.CountPoints == 1000, "asked again, it is made anew in place")
    App.closeDocument(sim.Document.Name)


def test_urdf():
    import Mesh
    asm, parts, _joints, sim = arm()
    reading = motion_doc.read(sim)
    path = os.path.join(OUT, "arm.urdf")
    text = robot_fc.export_urdf(reading, path, robot_fc.tool_of(sim))
    check("6 moving link(s)" in text and "7 mesh(es)" in text, "URDF export", text.splitlines()[2])
    with open(path, encoding="utf-8") as f:
        links, joints, pose = robot_urdf.read(f.read())
    r = robot_fc.robot(robot_fc.tool_of(sim), reading)
    q = np.array([0.4, -0.3, 0.5, 1.0, 0.7, -2.0])
    _text, origins = robot_urdf.write(reading.mechanism)
    R, p = pose(dict(zip([j[0] for j in joints], q)))[links[6]]
    tip = p + R @ (TIP / 1000 - origins[6])
    check(np.abs(tip - r.tool(q)[1]).max() < 1e-12, "the URDF's tool is where the arm's is", f"{np.abs(tip - r.tool(q)[1]).max():.1e} m")
    worst = 0.0
    for i, name in enumerate(links):
        mesh = Mesh.Mesh(os.path.join(OUT, "arm_meshes", f"{name}.stl"))
        part = reading.members(i)[0].obj
        worst = max(worst, abs(mesh.Volume / part.Shape.Volume - 1))
        box, own = mesh.BoundBox, part.Shape.BoundBox
        if abs(box.XMin + origins[i][0] * 1000 - own.XMin) > 0.2 or abs(box.ZMax + origins[i][2] * 1000 - own.ZMax) > 0.2:
            check(False, f"the mesh of {name} is where its part is")
    check(worst < 0.01, "the meshes have the parts' volumes", f"within {worst * 100:.2g} %")
    App.closeDocument(sim.Document.Name)


def main():
    only = [s for s in os.environ.get("NXSTYLE_ONLY", "").split(",") if s]
    for name, test in list(globals().items()):
        if name.startswith("test_") and (not only or name in only):
            try:
                test()
            except Exception:
                check(False, name, traceback.format_exc())
    print(f"{len(failures)} failed", flush=True)
    sys.stdout.flush()
    os._exit(1 if failures else 0)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    check(False, "the test ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
