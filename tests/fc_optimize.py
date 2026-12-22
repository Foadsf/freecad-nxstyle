# SPDX-License-Identifier: LGPL-2.1-or-later
"""The space of a motion and the optimization of mechanisms in a real FreeCAD (run with freecadcmd; not part of the
unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_optimize.py

Swept volumes and Volume Claims against circles; the lightest linkage for a swing against a global search on the
linkage's triangles; the damping of a joint against its closed form. Prints one line per check, writes them to
results.txt, exits non-zero when one fails. NXSTYLE_ONLY names the parts to run: space, spring, linkage, limits, refusals."""

import math
import os
import sys
import tempfile
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402

from nxstyle import (claims, jmodelica, motion_doc, motion_examples as ex, motion_fc, motion_run,  # noqa: E402
                     motion_space, optimize_fc)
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


def linkage(steps=180):
    doc = App.newDocument("Linkage")
    asm, links, joints = ex.fourbar(doc)
    sim = motion_doc.create_simulation(asm, 1.0, steps)
    motion_doc.create_element(sim, "Driver", Joint=joints["A"], Profile="Constant", Velocity=360.0)
    return doc, asm, links, joints, sim


def solve(sim):
    reading = motion_doc.read(sim)
    return reading, motion_run.solve(reading.mechanism, sim.Duration, sim.Steps, sim.Tolerance, jmodelica.require())


# --------------------------------------------------------------------------
def test_space_with_limits():
    """Limits on every joint add a massless link to the model; what is measured on the parts must stay the same."""
    from nxstyle import motion_clearance
    found = []
    for limited in (False, True):
        doc, asm, links, joints, sim = linkage(60)
        motion_doc.elements(sim)[0].Velocity = 90.0          # a quarter turn, away from every limit
        for j in joints.values():
            j.EnableAngleMin = j.EnableAngleMax = limited
            j.AngleMin, j.AngleMax = (-179, 179) if limited else (0, 0)
        doc.recompute()
        claims.create(doc, "Crank", [links["Crank"]], (150, 40, 160), P(V(-75, -40, -80), R()))
        reading, s = solve(sim)
        poses = (s.Q, s.d)
        low, high = motion_space.box(motion_space.outline(motion_space.bodies(reading)), poses)
        pairs = {(p.a.Label, p.b.Label): (p.kind, round(p.distance, 4), p.at) for p in motion_clearance.check(
            motion_clearance.gather(reading)[0], poses)}
        room = {(c.part.Label, c.claim.Name): round(c.room, 4) for c in motion_space.check_claims(
            motion_space.claim_checks(reading), poses)}
        forces = {t: v for t, _u, v in s.table() if " force " in t or " driver " in t}
        found.append((len(s.mechanism.links), np.concatenate([low, high]), pairs, room, forces))
        App.closeDocument(doc.Name)
    free, held = found
    check(held[0] == free[0] + 1 and np.abs(free[1] - held[1]).max() < 1e-4 and free[2] == held[2] and free[3] == held[3],
          "limits on every joint change no clearance, no claim and no space", (free[1].round(3).tolist(), held[2]))
    same = [t for t in free[4] if t in held[4]]
    off = max(np.abs(free[4][t] - held[4][t]).max() / max(1e-3, np.abs(free[4][t]).max()) for t in same)
    check(len(same) >= 9 and off < 1e-4, "nor a reaction or a driver's torque", (len(same), off))


def test_space():
    """The crank is a bar of 20 x 8 with round ends and holes of 8, from the axis to 60."""
    doc, asm, links, joints, sim = linkage()
    refused("no Volume Claim", ["no Volume Claim"], lambda: motion_space.claim_checks(motion_doc.read(sim)))
    # the axis is at X 0, Z 0; the crank's circle has a radius of 70
    room = claims.create(doc, "Crank", [links["Crank"]], (150, 40, 160), P(V(-75, -40, -80), R()))
    above = claims.create(doc, "Light", [], (20, 40, 20), P(V(-10, -40, 74.5), R()), "Keep-out", margin=1.5)
    reading, s = solve(sim)
    poses = (s.Q, s.d)
    rows = {(c.part.Label, c.claim.Name): c for c in motion_space.check_claims(motion_space.claim_checks(reading), poses)}
    inside, out = rows["Crank", room.Name], rows["Crank", above.Name]
    check(inside.inside and not inside.violated and abs(inside.room - 5.0) < 1e-6 and abs(out.room - 3.0) < 2e-6,
          "a crank's room in its claim and to a keep-out with its margin", f"{inside.room:.6f} of 5 mm, {out.room:.6f} of 3 mm")
    coupler = rows["Coupler", room.Name]
    check(coupler.violated and not coupler.inside, "the coupler enters the crank's claim",
          motion_space.claims_report(list(rows.values()), s.time, sim.Label).splitlines()[3])
    room.Length, room.Placement = 145, P(V(-72.5, -40, -80), R())
    above.Placement = P(V(-10, -40, 69), R())
    doc.recompute()
    rows = {(c.part.Label, c.claim.Name): c for c in motion_space.check_claims(motion_space.claim_checks(reading), poses)}
    out = rows["Crank", above.Name]
    check(abs(rows["Crank", room.Name].room - 2.5) < 1e-6 and out.violated and abs(out.room + 2.5) < 0.01,
          "a claim that is entered: the depth, margin included", f"{out.room:.4f} of -2.5 mm, {out.pair.volume:.1f} mm3")
    room.Length = 140
    doc.recompute()
    rows = {(c.part.Label, c.claim.Name): c for c in motion_space.check_claims(motion_space.claim_checks(reading), poses)}
    check(rows["Crank", room.Name].violated and abs(rows["Crank", room.Name].room + 2.5) < 0.01,
          "a part that leaves its claim during the motion", f"{rows['Crank', room.Name].room:.4f} of -2.5 mm")

    shapes = motion_space.bodies(reading, [links["Crank"]])
    low, high = motion_space.box(motion_space.outline(shapes), poses)
    check(np.abs(high - low - [140, 8, 140]).max() < 0.02, "the box of the crank's motion", (high - low).round(3).tolist())
    began = time.perf_counter()
    swept = motion_space.sweep(shapes, poses, 24)
    turn, chosen = 2 * math.pi / swept.count, motion_space.stations(shapes, poses, 24)[0]
    grid = np.arange(-70.05, 70.1, 0.1)                      # the same bars drawn in the plane, counted point by point
    x, z = np.meshgrid(grid, grid)
    drawn = np.zeros(x.shape, bool)
    for a in math.radians(60) + 2 * math.pi * s.time[chosen]:
        along, across = x * math.cos(a) + z * math.sin(a), z * math.cos(a) - x * math.sin(a)
        bar = np.hypot(along - np.clip(along, 0, 60), across) <= 10
        drawn |= bar & (np.hypot(along, across) > 4) & (np.hypot(along - 60, across) > 4)
    exact = drawn.sum() * 0.01 * 8
    check(abs(swept.shape.Volume - exact) < 2e-3 * exact and swept.shape.isValid(),
          f"the crank's swept volume from {swept.count} positions", f"{swept.shape.Volume:.0f} of {exact:.0f} mm3 in "
          f"{time.perf_counter() - began:.0f} s; a full disc has {math.pi * (70 ** 2 - 4 ** 2) * 8:.0f}")
    check(abs(swept.gap - 70 * turn / 2) < 0.1 * swept.gap, "how far it can stick out between two",
          f"{swept.gap:.2f} mm; half the way of the tip is {70 * turn / 2:.2f}")
    check(motion_space.sweep(shapes, poses, 24, cancelled=lambda: True) is None, "a sweep that is cancelled")
    back = (np.concatenate((s.Q, s.Q, s.Q[::-1])), np.concatenate((s.d, s.d, s.d[::-1])))
    chosen, gap = motion_space.stations(shapes, back, 13)
    angles = np.sort(np.degrees([math.atan2(back[0][k, 1, 2, 0], back[0][k, 1, 0, 0]) for k in chosen]) % 360)
    check(len(chosen) == 13 and np.diff(angles).min() > 10, "positions of a motion that repeats itself are all different",
          angles.round().tolist())
    App.closeDocument(doc.Name)


def test_spring():
    """The damper of a bar on a pin with a spring: as large as a torque limit allows when the bar is struck; and
    d = sqrt(k I), half the critical damping, for the smallest mean square of the angle when it is let go."""
    doc = App.newDocument("Spring")
    asm = ex.new_assembly(doc)
    make = lambda name, size, at: _box(asm, name, size, at)
    foot, bar = make("Foot", (40, 40, 10), (0, 0, -20)), make("Bar", (100, 10, 10), (0, 0, 0))
    ex.ground(asm, foot)
    here = lambda part: part.Placement.inverse() * P(V(5, 5, 0), R())
    pin = ex.joint(asm, "Pin", "Revolute", (foot, here(foot)), (bar, here(bar)))
    doc.recompute()
    sim = motion_doc.create_simulation(asm, 4.0, 800)
    spring = motion_doc.create_element(sim, "Spring", Joint=pin, Stiffness=0.02, Damping=0.0002, FreeAsDrawn=False, Free=30.0)
    spring.Free, sim.Gravity = 0.0, V(0, 0, 0)
    motion_doc.create_element(sim, "JointProperties", Joint=pin, InitialVelocity=200.0)
    m = motion_doc.read(sim).mechanism.links[1]
    inertia = m.inertia[2, 2] + m.mass * ((m.com[0] - 0.005) ** 2 + (m.com[1] - 0.005) ** 2)
    # struck at rest, with a speed w: more damping always swings less, until the torque reaches its limit
    motion_doc.create_element(sim, "DesignVariable", Parameter=f"{spring.Name}.Damping", Lower=1e-5, Upper=0.004)
    motion_doc.create_element(sim, "DesignGoal", Aim="Minimize", Quantity="Motion Result", Result="Pin angle",
                              Measure="Largest Size")
    torque = motion_doc.create_element(sim, "DesignGoal", Aim="At Most", Quantity="Motion Result", Result=f"{spring.Label} load",
                                       Measure="Largest Size", Limit=0.012)
    study = optimize_fc.Study(sim, jmodelica.require())
    w = math.radians(200.0)
    # the damper's torque at the start, d w, reaches the limit first when d is large
    expected = 0.012 / w
    began = time.perf_counter()
    result = study.run()
    d = result.best.x[0]
    z = d / (2 * math.sqrt(0.02 * inertia))
    wn = math.sqrt(0.02 / inertia)
    if z < 1:
        s = math.sqrt(1 - z * z)
        peak = w / wn * math.exp(-z / s * math.acos(z))
    else:
        s = math.sqrt(z * z - 1)
        peak = w / wn * math.exp(-z / s * math.acosh(z))
    check(abs(d - expected) < 1e-4 * expected, "a damper as large as the torque limit allows",
          f"{d:.7f} of {expected:.7f} N m s/rad, damping ratio {z:.2f}; {len(result.history)} designs in "
          f"{time.perf_counter() - began:.0f} s")
    check(abs(result.best.values[0] - math.degrees(peak)) < 1e-3 * math.degrees(peak), "the angle it then swings to",
          f"{result.best.values[0]:.5f} of {math.degrees(peak):.5f} deg")
    check(spring.Damping == 0.0002 and torque.Limit == 0.012, "nothing is changed before it is applied")

    # let go from 30 degrees: the mean square of the angle is smallest at d = sqrt(k I), half the critical damping
    for o in list(sim.Group):
        if motion_doc.kind_of(o) in ("DesignGoal", "JointProperties"):
            doc.removeObject(o.Name)
    bar.Placement = P(V(5, 5, 0), R(V(0, 0, 1), 30)) * P(V(-5, -5, 0), R())
    doc.recompute()
    motion_doc.create_element(sim, "DesignGoal", Aim="Minimize", Quantity="Motion Result", Result="Pin angle", Measure="RMS")
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run()
    exact = math.sqrt(0.02 * inertia)
    check(abs(result.best.x[0] - exact) < 0.01 * exact, "the damping that brings it to rest with the least error",
          f"{result.best.x[0]:.6f} of {exact:.6f} N m s/rad ({len(result.history)} designs)")
    App.closeDocument(doc.Name)


def _box(asm, name, size, at):
    o = asm.newObject("Part::Box", name)
    o.Length, o.Width, o.Height = size
    o.Placement = P(V(*at), R())
    o.ShapeMaterial = ex.material(ex.STEEL)
    return o


# --------------------------------------------------------------------------
def triangle(x, y, opposite):
    return np.arccos(np.clip((x * x + y * y - opposite * opposite) / (2 * x * y), -1, 1))


def swing(a, c, r, b=180.0):
    """The rocker's swing in degrees, between the positions where crank and coupler are in line."""
    return np.degrees(triangle(b, r, c + a) - triangle(b, r, c - a))


def transmission(a, c, r, b=180.0):
    """The smallest and the largest angle between coupler and rocker."""
    return np.degrees(triangle(c, r, b - a)), np.degrees(triangle(c, r, b + a))


def turns(a, c, r, b=180.0):
    """Positive when the crank can turn fully: it is the shortest bar, and Grashof's condition."""
    s = sorted((a, b, c, r))
    return min(s[1] + s[2] - s[0] - s[3], min(b, c, r) - a)


BOUNDS = [(40, 90), (100, 200), (80, 160)]


def lightest():
    """The same problem on the triangles alone, by a global search: the bars differ in length only."""
    from scipy.optimize import NonlinearConstraint, differential_evolution
    limits = lambda x: [swing(*x) - 75, transmission(*x)[0] - 40, 140 - transmission(*x)[1], turns(*x)]
    found = differential_evolution(sum, BOUNDS, constraints=NonlinearConstraint(limits, 0, np.inf), seed=1, tol=1e-12,
                                   maxiter=3000, popsize=25)
    return found.x


def test_linkage():
    doc, asm, links, joints, sim = linkage(360)
    names = ("crank", "coupler", "rocker")
    make = lambda kind, **v: motion_doc.create_element(sim, kind, **v)
    variables = [make("DesignVariable", Parameter=f"Lengths.{n}", Lower=low, Upper=high)
                 for n, (low, high) in zip(names, BOUNDS)]
    make("DesignGoal", Aim="Minimize", Quantity="Mass")
    make("DesignGoal", Aim="At Least", Quantity="Motion Result", Result="D angle", Measure="Range", Limit=75.0)
    reading, s = solve(sim)
    angle = dict((t, v) for t, _u, v in s.table())["C angle"]
    # the joint's own angle grows with the angle between the bars, or against it, from some zero
    a, b = transmission(60, 150, 120)
    rising = abs((angle.max() - angle.min()) - (b - a)) < 0.01
    zero = angle.min() - a
    against = angle.max() + a
    first = np.argmin(np.linalg.norm(s.point(2, reading.mechanism.joints[1].point_a) - [0.06, 0, 0], axis=1))
    grows = abs(angle[first] - angle.min()) < abs(angle[first] - angle.max())
    check(rising, "the angle between coupler and rocker against the triangles", f"{angle.min():.3f} to {angle.max():.3f}")
    low, high = (40 + zero, 140 + zero) if grows else (against - 140, against - 40)
    make("DesignGoal", Aim="At Least", Quantity="Motion Result", Result="C angle", Measure="Smallest", Limit=low)
    make("DesignGoal", Aim="At Most", Quantity="Motion Result", Result="C angle", Measure="Largest", Limit=high)

    study = optimize_fc.Study(sim, jmodelica.require())
    sheet, placed = doc.getObject("Lengths"), {n: P(o.Placement) for n, o in links.items()}
    cells, volume = [sheet.getContents(f"B{k}") for k in (1, 2, 3, 4)], doc.getObject("RockerBar").Shape.Volume
    folder = os.path.join(OUT, "fmu")
    os.environ["NXSTYLE_FMU_CACHE"] = folder
    began = time.perf_counter()
    result = study.run()
    seconds = time.perf_counter() - began
    exact, best = lightest(), result.best
    check(best.feasible and np.abs(np.array(best.x) - exact).max() < 0.05, "the lightest linkage that swings 75 degrees",
          f"{', '.join(f'{x:.3f}' for x in best.x)}; the triangles: {', '.join(f'{x:.3f}' for x in exact)}; "
          f"{len(result.history)} designs in {seconds:.0f} s")
    rho = motion_fc.density(links["Crank"])
    mass = sum(rho * 8 * (20 * x + math.pi * 100 - 2 * math.pi * 16) * 1e-9 for x in best.x)
    check(abs(best.values[0] - mass) < 1e-9, "its mass", f"{best.values[0]:.6f} kg; from the bars' area {mass:.6f}")
    made = [f for f in os.listdir(folder) if not f.startswith("new-")]
    check(len(made) == 1, "one compiled model for all of them", len(made))
    check([sheet.getContents(f"B{k}") for k in (1, 2, 3, 4)] == cells
          and abs(doc.getObject("RockerBar").Shape.Volume - volume) < 1e-9 and all(links[n].Placement.isSame(p, 0.0) for n, p in placed.items()), "the document is put back exactly")
    print(optimize_fc.report(result, sim.Label), flush=True)

    for v in variables:
        v.Step = 5.0
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run()
    fits = [(sum(x), x) for x in ((a, c, r) for a in range(40, 91, 5) for c in range(100, 201, 5) for r in range(80, 161, 5))
            if turns(*x) > 0 and swing(*x) >= 75 and transmission(*x)[0] >= 40 and transmission(*x)[1] <= 140]
    check(tuple(result.best.x) == min(fits)[1], "in multiples of 5 mm, against all combinations",
          f"{result.best.x} of {min(fits)[1]}; {len(result.history)} designs")
    doc.UndoMode = 1
    study.apply(result.best.x)
    _reading, s = solve(sim)
    swung = dict((t, v) for t, _u, v in s.table())["D angle"]
    check(abs(swung.max() - swung.min() - swing(*result.best.x)) < 0.01 and float(sheet.get("crank")) == 50.0,
          "the applied design, solved as any other", f"{swung.max() - swung.min():.4f} deg; {sheet.getContents('B2')}")
    start = _reading.mechanism.joints[_reading.joint_of["A"]].zero["rz"]
    check(abs(math.remainder(start - reading.mechanism.joints[reading.joint_of["A"]].zero["rz"], 2 * math.pi)) < 1e-7,
          "its crank stands where it was drawn")
    doc.undo()
    doc.recompute()
    check([sheet.getContents(f"B{k}") for k in (1, 2, 3, 4)] == cells, "Undo takes it back in one step")

    count = []

    def progress(fraction, text):
        count.append(text)
    study = optimize_fc.Study(sim, jmodelica.require())
    check(study.run(cancelled=lambda: len(count) > 3, progress=progress) is None, "a search that is cancelled", count[-1])
    check([sheet.getContents(f"B{k}") for k in (1, 2, 3, 4)] == cells, "and leaves the document as it was")
    App.closeDocument(doc.Name)


def test_limits():
    """The longest crank under a ceiling and past a post, whose distances from the axis are given: its end is a circle of
    10 around the pin."""
    import Part
    doc, asm, links, joints, sim = linkage(360)
    make = lambda kind, **v: motion_doc.create_element(sim, kind, **v)
    make("DesignVariable", Parameter="Lengths.crank", Lower=40.0, Upper=80.0)
    make("DesignGoal", Aim="Maximize", Quantity="Volume", Part=links["Crank"])
    make("DesignGoal", Aim="At Least", Quantity="Volume Claims", Limit=0.0)
    space = make("DesignGoal", Aim="At Most", Quantity="Space of the Motion", Limit=1e8)
    claims.create(doc, "Ceiling", [], (40, 4, 20), P(V(-20, -14, 74), R()), "Keep-out", margin=1.0)
    reading, s = solve(sim)
    low, high = motion_space.box(motion_space.outline(motion_space.bodies(reading)), (s.Q, s.d))
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run()
    check(result.best.feasible and abs(result.best.x[0] - 63) < 1e-3, "the longest crank under a keep-out claim",
          f"{result.best.x[0]:.5f} of 63 mm; {len(result.history)} designs")
    check(abs(result.first.values[2] / np.prod(high - low) - 1) < 1e-9, "the space of the motion as a goal",
          f"{result.first.values[2]:.0f} mm3")
    turn = math.radians(200)
    post = asm.newObject("Part::Feature", "Post")
    post.Shape = Part.makeCylinder(3, 40, V(75 * math.cos(turn), 15, 75 * math.sin(turn)), V(0, -1, 0))
    post.ShapeMaterial = ex.material(ex.STEEL)
    ex.ground(asm, post)
    space.Active = False
    make("DesignGoal", Aim="At Least", Quantity="Clearance over Motion", Limit=1.0)
    doc.recompute()
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run()
    check(result.best.feasible and abs(result.best.x[0] - 61) < 1e-3, "and 1 mm clear of a post; bars that touch do not count",
          f"{result.best.x[0]:.5f} of 61 mm; {len(result.history)} designs")
    text = optimize_fc.report(result, sim.Label)
    named = "touch as drawn" in text and "Crank and Coupler" in text and "Base and Crank" in text
    check(named and "into each other" not in text, "the report names the pairs that do not count", text[-900:])

    # what a trial simulates and measures in another thread needs nothing from the document
    whole = optimize_fc.Study(sim, jmodelica.require())
    job = whole.build([v.start for v in whole.variables])
    before = whole.values(job)
    whole.sim = whole.elements = whole.asm = whole.document = None
    try:
        same = whole.values(job) == before
    except AttributeError as e:
        same = str(e)
    check(same is True, "a trial is measured without the document", same)

    # a stop that the crank touches as drawn, and runs into when it turns
    turn = math.radians(60) + 2 * math.asin(13 / 2 / 60)
    stop = asm.newObject("Part::Feature", "Stop")
    stop.Shape = Part.makeCylinder(3, 40, V(60 * math.cos(turn), 15, 60 * math.sin(turn)), V(0, -1, 0))
    stop.ShapeMaterial = ex.material(ex.STEEL)
    ex.ground(asm, stop)
    doc.recompute()
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run(limit=8)
    text = optimize_fc.report(result, sim.Label)
    row = next(r for r in optimize_fc.rows(result)[1] if "Clearance" in r[0])
    check("Crank and Stop" in text and "into each other" in text and row[-1] not in ("kept", "just kept"),
          "a left-out pair that collides in the best design is reported, not called kept", (row, text[-900:]))
    App.closeDocument(doc.Name)


def test_refusals():
    doc, asm, links, joints, sim = linkage(60)
    make = lambda kind, **v: motion_doc.create_element(sim, kind, **v)
    check(len({p.path for p in optimize_fc.parameters(doc)} & {"Lengths.crank", "CrankBarPad.Length", "MotionDriver.Velocity"})
          == 3 and not any("Sketch.Length" in p.path for p in optimize_fc.parameters(doc)),
          "the parameters on offer: not those that others set", [p.path for p in optimize_fc.parameters(doc)])
    refused("no Variable", ["no Variable"], lambda: optimize_fc.Study(sim))
    v = make("DesignVariable", Parameter="Lengths.crank", Lower=20.0, Upper=100.0)
    refused("no Goal", ["no Goal"], lambda: optimize_fc.Study(sim))
    goal = make("DesignGoal", Aim="Minimize", Quantity="Motion Result", Result="A driver torque", Measure="Largest Size")
    reading = motion_doc.read(sim)
    for what, words, change in (
            ("a parameter that is not there", ["no parameter Lengthy.crank"], ("Parameter", "Lengthy.crank")),
            ("a dimension that the spreadsheet sets", ["set by something else"], ("Parameter", "CrankBarSketch.Length")),
            ("limits that leave out the present value", ["60 now", "not between"], ("Upper", 50.0)),
            ("limits the wrong way round", ["not below"], ("Lower", 200.0))):
        before = getattr(v, change[0])
        setattr(v, *change)
        refused(what, words, lambda: motion_doc.validate(v, reading))
        setattr(v, change[0], before)
    goal.Result = "E angle"
    refused("a result the motion does not have", ["no result E angle"], lambda: motion_doc.validate(goal, reading))
    goal.Result = "A driver torque"
    goal.Aim, goal.Limit = "At Most", 1.0
    refused("no goal to minimize", ["minimized or maximized"], lambda: optimize_fc.Study(sim, jmodelica.require()).run())
    goal.Aim = "Minimize"
    # a crank of 100 mm cannot turn fully: such designs are avoided, not fatal
    make("DesignGoal", Aim="At Least", Quantity="Motion Result", Result="D angle", Measure="Range", Limit=200.0)
    study = optimize_fc.Study(sim, jmodelica.require())
    result = study.run(limit=25)
    text = optimize_fc.report(result, sim.Label)
    check(any(d.error for d in result.history) and not result.best.feasible and "Not possible:" in text
          and "No design was found that keeps every limit" in text, "designs that cannot move, and no design that fits",
          text.split("Not possible:")[-1].strip().splitlines()[0])
    sim.ModelFile = "edited.mo"
    refused("an edited model", ["edited model"], lambda: optimize_fc.Study(sim))
    App.closeDocument(doc.Name)


def main():
    only = [x for x in os.environ.get("NXSTYLE_ONLY", "").split(",") if x]
    for name, test in (("space", test_space), ("held", test_space_with_limits), ("spring", test_spring), ("linkage", test_linkage), ("limits", test_limits), ("refusals", test_refusals)):
        if only and name not in only:
            continue
        try:
            test()
        except Exception:
            check(False, name, traceback.format_exc())
    print(f"{len(failures)} failed" if failures else "all passed", flush=True)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    check(False, "the test ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
