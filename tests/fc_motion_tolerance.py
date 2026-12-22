# SPDX-License-Identifier: LGPL-2.1-or-later
"""Accuracy and clearance of mechanisms in a real FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_motion_tolerance.py

Tolerances typed in and taken from the parts' PMI against closed-form geometry and ISO 286's limits; clearances over a
solved motion against the distance between circles, and against measuring every position. Prints one line per check,
writes them to results.txt, exits non-zero when one fails."""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402
import Part  # noqa: E402

from nxstyle import (jmodelica, motion_clearance, motion_doc, motion_examples as ex, motion_fc, motion_run,  # noqa: E402
                     tolerance_fc)
from nxstyle.motion_core import MotionError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []
V, R, P = App.Vector, App.Rotation, App.Placement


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


def solve(sim):
    reading = motion_doc.read(sim)
    return reading, motion_run.solve(reading.mechanism, sim.Duration, sim.Steps, sim.Tolerance, jmodelica.require())


def rocker(angle, crank=60.0, coupler=150.0, rocker=120.0, base=180.0):
    """The rocker's angle in the example linkage, from the triangles."""
    bx, bz = crank * np.cos(angle), crank * np.sin(angle)
    dx, dz = base - bx, -bz
    d = np.hypot(dx, dz)
    a = (coupler ** 2 - rocker ** 2 + d ** 2) / (2 * d)
    h = np.sqrt(coupler ** 2 - a ** 2)
    return np.arctan2(bz + a * dz / d + h * dx / d, bx + a * dx / d - h * dz / d - base)


def linkage(duration=1.0, steps=120):
    asm, links, joints = ex.fourbar()
    sim = motion_doc.create_simulation(asm, duration, steps)
    motion_doc.create_element(sim, "Driver", Joint=joints["A"], Velocity=360.0 / duration)
    return asm, links, joints, sim


def test_typed():
    asm, links, joints, sim = linkage()
    make = lambda kind, **values: motion_doc.create_element(sim, kind, **values)
    need = make("Accuracy", Quantity="Joint", Joint=joints["D"], LargestError=0.08)
    refused("nothing to analyse", ["no Length Tolerance and no Joint Tolerance", "no PMI"],
            lambda: tolerance_fc.analyse(need, sim, motion_doc.read(sim)))
    t = 0.05
    for one, two in (("A", "B"), ("B", "C"), ("D", "C"), ("A", "D")):
        make("LengthTolerance", Joint=joints[one], Joint2=joints[two], Plus=t, Minus=t)
    reading = motion_doc.read(sim)
    outcome = tolerance_fc.analyse(need, sim, reading)
    a0 = math.radians(60)
    names = ("crank", "coupler", "rocker", "base")
    sizes = dict(zip(names, (60.0, 150.0, 120.0, 180.0)))
    slope = {n: (rocker(a0, **{n: sizes[n] + 1e-4}) - rocker(a0, **{n: sizes[n] - 1e-4})) / 2e-4 for n in names}
    worst = math.degrees(sum(abs(s) for s in slope.values()) * t)
    rss = math.degrees(math.sqrt(sum(s * s for s in slope.values())) * t)
    got = outcome.accuracy.worst * outcome.scale, outcome.accuracy.rss * outcome.scale
    check(abs(got[0] - worst) < 1e-6 and abs(got[1] - rss) < 1e-6, "the rocker's error from four lengths",
          f"worst {got[0]:.5f} deg, RSS {got[1]:.5f}; the triangles {worst:.5f}, {rss:.5f}")
    check("Ground: A to D" in outcome.text and "Largest error allowed: 0.08 deg" in outcome.text, "its report",
          outcome.text.splitlines()[-1])
    need.Position = "Over the Motion"
    refused("the whole motion without a solution", ["Solve"], lambda: tolerance_fc.analyse(need, sim, reading))
    reading, s = solve(sim)
    outcome = tolerance_fc.analyse(need, sim, reading, s)
    at = a0 + 2 * np.pi * outcome.series[0]
    curve = sum(np.abs(rocker(at, **{n: sizes[n] + 1e-4}) - rocker(at, **{n: sizes[n] - 1e-4})) / 2e-4 for n in names)
    curve = np.degrees(curve * t)
    off = np.abs(outcome.series[1] * outcome.scale - curve).max()
    check(off < 1e-5 and abs(outcome.accuracy.worst * outcome.scale - curve.max()) < 1e-5, "over the motion, position by position",
          f"{curve.min():.4f} to {curve.max():.4f} deg, within {off:.1e}")
    point = make("Accuracy", Quantity="Point", Part=links["Coupler"], Point=links["Coupler"].Placement.multVec(V(75, 0, 4)))
    play = make("JointTolerance", Joint=joints["B"], Clearance=0.1)
    outcome = tolerance_fc.analyse(point, sim, motion_doc.read(sim))
    check("B: play" in outcome.text and "Any direction" in outcome.text, "a point in any direction, with play in a pin",
          outcome.text.splitlines()[-4])
    play.Clearance = -1
    refused("a negative play", ["cannot be negative"], lambda: motion_doc.validate(play, reading))
    bad = make("LengthTolerance", Joint=joints["A"], Joint2=joints["C"])
    refused("joints of different parts", ["A and C are not two joints of the same part"],
            lambda: motion_doc.validate(bad, reading))
    App.closeDocument(sim.Document.Name)


def lever():
    """A bracket with a hole Ø10 H7, and a lever with a pin Ø10 g6 and a second pin 80 away."""
    from nxstyle import pmi_ui
    doc = App.newDocument("Lever")
    asm = ex.new_assembly(doc)
    steel = ex.material("Steel-Generic")
    bracket = doc.addObject("Part::Feature", "Bracket")
    bracket.Shape = Part.makeBox(40, 40, 20, V(-20, -20, 0)).cut(Part.makeCylinder(5, 20))
    arm = doc.addObject("Part::Feature", "Arm")
    arm.Shape = Part.makeBox(100, 20, 8, V(-10, -10, 0)).fuse([
        Part.makeCylinder(5, 20, V(0, 0, 0), V(0, 0, -1)), Part.makeCylinder(4, 10, V(80, 0, 8)),
        Part.makeCylinder(7, 3, V(0, 0, 8))]).removeSplitter()
    for o in (bracket, arm):
        o.ShapeMaterial = steel
    # both parts somewhere else, and turned, in the assembly
    away = P(V(30, 40, 50), R(V(0, 1, 0), 90))
    links = [ex._link(asm, bracket, "BracketLink", away),
             ex._link(asm, arm, "ArmLink", away.multiply(P(V(0, 0, 20), R(V(0, 0, 1), 25))))]
    doc.recompute()
    ex.ground(asm, links[0])
    joint = ex.joint(asm, "Pivot", "Revolute", (links[0], P(V(0, 0, 20), R())), (links[1], P()))
    doc.recompute()

    def face(o, radius, x=0.0):
        for k, f in enumerate(o.Shape.Faces, 1):
            if isinstance(f.Surface, Part.Cylinder) and abs(f.Surface.Radius - radius) < 1e-9 and abs(
                    f.Surface.Center.x - x) < 1e-6:
                return o, f"Face{k}"
        raise RuntimeError("no such face")
    pmi = lambda kind, picks, **values: pmi_ui.create(kind, picks, doc, **values)
    hole, pin, end = face(bracket, 5), face(arm, 5), face(arm, 4, 80.0)
    pmi("Dimension", [hole], DimensionType="Diameter", Fit="H7")
    pmi("Dimension", [pin], DimensionType="Diameter", Fit="g6")
    pmi("Dimension", [pin, end], DimensionType="Distance", UpperDeviation=0.02, LowerDeviation=0.06)
    pmi("Feature Control Frame", [hole], Characteristic="Position", Tolerance=0.1, ZoneDiameter=True,
        MaterialCondition="MMC", DatumReferences=["A"])
    pmi("Feature Control Frame", [hole], Characteristic="Perpendicularity", Tolerance=0.02, ZoneDiameter=True,
        DatumReferences=["A"])
    doc.recompute()
    return doc, asm, links, joint


def test_pmi():
    doc, asm, links, joint = lever()
    sim = motion_doc.create_simulation(asm)
    reading = motion_doc.read(sim)
    found, notes = tolerance_fc.from_pmi(reading)
    by = {d.source: d for d in found}
    text = "; ".join(f"{d.name} {d.size * 1000:.4g} [{d.source}]" for d in found)
    play = next((d for d in found if d.kind == "assembly shift"), None)
    # ISO 286-1 at 10 mm: H7 is +0.015/0, g6 is -0.005/-0.014
    check(play is not None and abs(play.size * 1000 - (0.015 + 0.014) / 2) < 1e-9, "the play that H7 on g6 leaves", text)
    place = next((d for d in found if d.kind == "position"), None)
    check(place is not None and abs(place.size * 1000 - (0.1 + 0.015) / 2) < 1e-9, "a position at MMC with its bonus",
          place and place.source)
    lean = next((d for d in found if d.kind == "orientation"), None)
    check(lean is not None and abs(lean.size - 0.02 / 20) < 1e-9, "a perpendicularity as a tilt over the hole's 20 mm",
          lean and f"{lean.size:.6f} rad")
    check(len(by) == 3 and not notes, "the distance to a pin that is no joint does not count", notes)
    end = links[1].Placement.multVec(V(80, 0, 0))
    need = motion_doc.create_element(sim, "Accuracy", Quantity="Point", Part=links[1], Point=end, LargestError=0.1)
    outcome = tolerance_fc.analyse(need, sim, reading)
    # everything at once: play and place shift the pin; the tilt lifts the end, 80 from the axis, out of the plane
    shift, lift = (0.029 + 0.115) / 2, 80 * 0.001
    check(abs(outcome.accuracy.worst * 1000 - shift - lift) < 1e-6, "the lever's end from the PMI alone",
          f"{outcome.accuracy.worst * 1000:.5f} of {shift + lift:.5f} mm")
    mine = motion_doc.create_element(sim, "JointTolerance", Joint=joint, Clearance=0.2)
    found, _notes = tolerance_fc.deviations(sim, reading)
    plays = [d.size * 1000 for d in found if d.kind == "assembly shift"]
    check(plays == [0.1], "a play typed in replaces that of the PMI", plays)
    mine.Active = False
    need.UsePMI = False
    need.UsePMI = True
    from nxstyle import pmi_ui
    arm = doc.getObject("Arm")
    round_faces = {f.Surface.Radius: f"Face{k}" for k, f in enumerate(arm.Shape.Faces, 1)
                   if isinstance(f.Surface, Part.Cylinder)}
    pmi_ui.create("Dimension", [(arm, round_faces[5]), (arm, round_faces[7])], doc, DimensionType="Distance",
                  UpperDeviation=0.02, LowerDeviation=0.02)
    doc.recompute()
    try:
        found, notes = tolerance_fc.from_pmi(motion_doc.read(sim))
        whole = tolerance_fc.analyse(need, sim, motion_doc.read(sim)).accuracy.worst * 1000
    except MotionError as e:
        found, notes, whole = [], [str(e)], 0
    check(len(found) == 3 and abs(whole - shift - lift) < 1e-6 and "Pivot" in " ".join(notes),
          "a distance between two faces on one joint's axis is left out with a note, the rest is analysed", notes)
    need.UsePMI = False
    refused("without the PMI", ["no Length Tolerance and no Joint Tolerance"], lambda: tolerance_fc.analyse(need, sim, reading))
    App.closeDocument(doc.Name)


def post(asm, name, x, z, radius):
    """A round post parallel to the pins, fixed to the ground, past all the bars."""
    o = asm.newObject("Part::Feature", name)
    o.Shape = Part.makeCylinder(radius, 60, V(x, 20, z), V(0, -1, 0))
    o.ShapeMaterial = ex.material("Steel-Generic")
    ex.ground(asm, o)
    return o


def test_clearance():
    asm, links, joints, sim = linkage(steps=360)
    # the crank's round end turns on a circle of 60 + 10 about A
    near = post(asm, "Near", 85 * math.cos(math.radians(200)), 85 * math.sin(math.radians(200)), 3)
    hit = post(asm, "Hit", 71 * math.cos(math.radians(270)), 71 * math.sin(math.radians(270)), 4)
    sim.Document.recompute()
    reading, s = solve(sim)
    pairs, notes = motion_clearance.gather(reading)
    rows = motion_clearance.check(pairs, (s.Q, s.d))
    by = {frozenset((p.a.Label, p.b.Label)): p for p in rows}
    apart = [p for p in rows if abs(motion_clearance.room(p)) > 1e-3]
    least = motion_clearance.closest([(p.a, p.b) for p in apart], (s.Q, s.d))
    check(motion_clearance.room(least) == min(map(motion_clearance.room, apart)), "the closest pair without measuring the others "
          "in full", f"{least.a.Label}, {least.b.Label}: {motion_clearance.room(least):.6f} mm")
    p = by[frozenset(("Crank", "Near"))]
    check(abs(p.distance - (85 - 70 - 3)) < 1e-6 and abs(s.time[p.at] * 360 - 140) < 1e-6 and p.kind is None,
          "the crank passes a post at the distance between the circles", f"{p.distance:.6f} mm at {s.time[p.at]:.4f} s")
    p = by[frozenset(("Crank", "Hit"))]
    # two circles of 10 and 4 whose centres come within 11: they overlap by 3 mm in depth
    area = _lens(10, 4, 11) * 8
    check(p.kind == "hard" and p.worse and abs(p.volume - area) < 1e-3 * area, "it runs into another, by the volume of the lens",
          f"{p.volume:.3f} of {area:.3f} mm3, depth {p.penetration:.3f} mm")
    # the first contact: the centres 14 apart
    turn = math.degrees(math.acos((60 ** 2 + 71 ** 2 - 14 ** 2) / (2 * 60 * 71)))
    first = (270 - turn - 60) / 360
    check(0 <= s.time[p.first] - first < 1 / 360 + 1e-9, "from the first position after they touch",
          f"{s.time[p.first]:.4f} s; the circles touch at {first:.4f} s")
    pin = by[frozenset(("Crank", "Coupler"))]
    check(pin.kind == pin.drawn == "touching" and not pin.worse, "bars that lie on each other stay as drawn", pin.kind)
    from nxstyle import clearance
    worst = 0.0
    for name in ("Coupler", "Rocker"):
        p = by[frozenset((name, "Near"))]
        a, b = (p.a, p.b)
        every = []
        for k in range(len(s)):
            pose = s.pose(k)
            shapes = []
            for body in (a, b):
                shape = body.shape.copy()
                shape.Placement = motion_fc._placement(pose.Q[body.link], pose.d[body.link] * 1000).multiply(shape.Placement)
                shapes.append(shape)
            every.append(clearance.distance(*shapes))
        worst = max(worst, abs(min(every) - p.distance))
    check(worst < 1e-6, "skipping positions misses nothing: the same as measuring all of them", f"{worst:.1e} mm")
    cset = clearance.create(sim.Document, [links["Crank"]], [near, hit], 12.5)
    cset.PairRules = ["Crank|Hit=exclude"]
    pairs, notes = motion_clearance.gather(reading, cset)
    rows = motion_clearance.check(pairs, (s.Q, s.d))
    check(len(rows) == 1 and rows[0].kind == "soft" and rows[0].worse, "a Clearance Set's pairs, zone and rules",
          motion_clearance.report(rows, s.time, "test").splitlines()[3])
    everything = {frozenset((a.Label, b.Label)) for a, b, _z in motion_clearance.gather(reading)[0]}
    for what, own, level in (("that lists the assembly", [asm], "Top level"), ("without objects", [], "Top level"),
                             ("of components", [asm], "Components")):
        cset = clearance.create(sim.Document, own, [], 0.0, level=level)
        try:
            pairs = {frozenset((a.Label, b.Label)) for a, b, _z in motion_clearance.gather(reading, cset)[0]}
        except MotionError as e:
            pairs = str(e)
        check(pairs == everything, f"a Clearance Set {what} checks its moving parts", pairs if pairs != everything else "")
    block = sim.Document.addObject("Part::Box", "Block")     # outside the assembly: it stands still
    block.Placement = P(V(0, 0, -300), R())
    sim.Document.recompute()
    cset = clearance.create(sim.Document, [asm], [block], 0.0)
    try:
        pairs = {a.Label for a, _b, _z in motion_clearance.gather(reading, cset)[0]}
    except MotionError as e:
        pairs = str(e)
    check(pairs == {"Crank", "Coupler", "Rocker"}, "and the assembly against an object outside: its moving parts", pairs)
    App.closeDocument(sim.Document.Name)


def _lens(r1, r2, d):
    """The common area of two circles."""
    a1 = math.acos((d * d + r1 * r1 - r2 * r2) / (2 * d * r1))
    a2 = math.acos((d * d + r2 * r2 - r1 * r1) / (2 * d * r2))
    return r1 * r1 * (a1 - math.sin(2 * a1) / 2) + r2 * r2 * (a2 - math.sin(2 * a2) / 2)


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
