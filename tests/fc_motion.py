# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assemblies read as mechanisms, in a real FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_motion.py

The reader is checked against FreeCAD's own kinematic solver, frame by frame, and refuses what it cannot convert. With
JModelica installed the four-bar is also compiled and solved. Prints one line per check, writes them to results.txt,
exits non-zero when one fails.
"""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402

from nxstyle import jmodelica, motion_examples as ex, motion_fc, motion_run  # noqa: E402
from nxstyle.motion_core import Function, MotionError, Pose  # noqa: E402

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


def native_motion(doc, asm, motions, end=1.0, step=0.05):
    """FreeCAD's own Simulation with [(joint, kind, formula)], without its GUI module; returns the number of frames."""
    sim = asm.newObject("Assembly::SimulationGroup", "Simulations").newObject("App::FeaturePython", "Simulation")
    for t, n, v in (("App::PropertyTime", "aTimeStart", 0.0), ("App::PropertyTime", "bTimeEnd", end),
                    ("App::PropertyTime", "cTimeStepOutput", step), ("App::PropertyFloat", "fGlobalErrorTolerance", 1e-8)):
        sim.addProperty(t, n)
        setattr(sim, n, v)
    sim.addExtension("App::GroupExtensionPython")
    for joint, kind, formula in motions:
        motion = doc.addObject("App::FeaturePython", "Motion")
        sim.addObject(motion)
        motion.addProperty("App::PropertyXLinkSubHidden", "Joint")
        motion.addProperty("App::PropertyString", "Formula")
        motion.addProperty("App::PropertyEnumeration", "MotionType")
        motion.MotionType = ["Angular", "Linear"]
        motion.MotionType, motion.Joint, motion.Formula = kind, joint, formula
    doc.recompute()
    assert asm.generateSimulation(sim) == 0
    return asm.numberOfFrames()


def difference(a, b):
    """The largest distance between two placements over a box of 200 mm."""
    corners = [V(x, y, z) for x in (0, 200) for y in (0, 200) for z in (0, 200)]
    return max((a.multVec(c) - b.multVec(c)).Length for c in corners)


def against_freecad(doc, asm, reading, rates, label, end=1.0):
    """Every frame of FreeCAD's solver against the mechanism's own, with joints driven at ``rates`` {name: rad/s or m/s}
    from where they are. FreeCAD's formula is the joint's coordinate, the mechanism's driver its displacement."""
    m, start = reading.mechanism, Pose(len(reading.mechanism.links))
    motions, driven = [], {}
    for name, rate in rates.items():
        index = reading.joint_of[name]
        row = "tz" if m.joints[index].kind == "slider" else "rz"
        unit = 1000.0 if row == "tz" else 1.0
        zero = m.joints[index].zero[row]
        motions.append((doc.getObject(name), "Linear" if row == "tz" else "Angular",
                        f"{zero * unit:.15f}+{rate * unit:.15f}*time"))
        driven[index, row] = rate
    frames = native_motion(doc, asm, motions, end)
    worst, pose, compared = 0.0, start, 0
    for k in range(1, frames):
        t = (k - 1) * 0.05
        if t > end + 1e-9:
            break
        asm.updateForFrame(k)
        theirs = {c.obj.Name: App.Placement(c.obj.Placement) for c in reading.parts}
        pose, error = m.solve({k: rate * t for k, rate in driven.items()}, pose)
        if error > 1e-9:
            check(False, label, f"no pose at {t}")
            return
        reading.show(pose, settle=False)
        worst = max([worst] + [difference(theirs[c.obj.Name], c.obj.Placement) for c in reading.parts])
        compared += 1
    reading.restore()
    check(worst < 1e-3 and compared > 15, label, f"{worst:.2e} mm over {compared} frames")


def box(asm, name, size, at, material="Steel-Generic"):
    o = asm.newObject("Part::Box", name)
    o.Length, o.Width, o.Height = size
    o.Placement = at if isinstance(at, App.Placement) else P(V(*at), R())
    if material:
        o.ShapeMaterial = ex.material(material)
    return o


def test_fourbar():
    asm, links, joints = ex.fourbar(App.newDocument("Fourbar"), angle=60)
    doc = asm.Document
    asm.Placement = P(V(300, -40, 25), R(V(1, 2, 3), 35))    # an assembly need not sit at the origin
    doc.recompute()
    reading = motion_fc.read(asm)
    m = reading.mechanism
    tree = m.tree()
    check(tree.dof == 1 and tree.redundant == 3 and len(tree.loops) == 1, "four-bar: 1 degree of freedom, 3 redundant "
          "constraints", f"{tree.dof}, {tree.redundant}")
    crank = m.links[reading.link_of["Crank"]]
    volume = links["Crank"].LinkedObject.Shape.Volume * 1e-9
    check(abs(crank.mass - 7900 * volume) < 1e-9, "mass from the solid and its material", crank.mass)
    middle = V(crank.com[0] * 1000, crank.com[1] * 1000, crank.com[2] * 1000)
    expected = links["Crank"].Placement.multVec(V(30, 0, 4))
    check((middle - expected).Length < 1e-6, "centre of mass in assembly coordinates")
    turned = motion_fc._matrix(links["Crank"].Placement.Rotation)
    own = links["Crank"].LinkedObject.Shape.Solids[0].MatrixOfInertia
    own = np.array([[own.A11, own.A12, own.A13], [own.A21, own.A22, own.A23], [own.A31, own.A32, own.A33]]) * 7900e-15
    check(np.abs(turned @ own @ turned.T - crank.inertia).max() < 1e-12 * np.abs(own).max() * 1e3,
          "inertia tensor turned into assembly coordinates")


def test_against_freecad():
    asm, _l, _j = ex.fourbar(App.newDocument("Kinematics"))
    doc = asm.Document
    reading = motion_fc.read(asm)
    zero = reading.mechanism.joints[reading.joint_of["A"]].zero["rz"]
    check(abs(abs(zero) - math.pi / 3) < 1e-6, "the crank's angle is measured as FreeCAD does", math.degrees(zero))
    against_freecad(doc, asm, reading, {"A": 2 * math.pi},
                    "crank turned once: the same poses as FreeCAD's solver")


def test_slider_crank():
    doc = App.newDocument("SliderCrank")
    asm = ex.new_assembly(doc)
    base = box(asm, "Frame", (300, 10, 10), (0, 0, -30))
    crank = box(asm, "Crank", (50, 5, 8), (0, 5, 0))
    rod = box(asm, "Rod", (150, 5, 8), (50, 10, 0))
    piston = box(asm, "Piston", (30, 30, 30), (200, 5, 0))
    ex.ground(asm, base)
    turn = R(V(1, 0, 0), 90)
    pin = lambda name, a, b, at, flip=False: ex.joint(asm, name, "Revolute", (a, a.Placement.inverse() * P(V(*at), turn)), (
        b, b.Placement.inverse() * P(V(*at), R(V(1, 0, 0), -90) if flip else turn)))
    pin("Main", base, crank, (0, 0, 0))
    pin("BigEnd", crank, rod, (50, 0, 0), flip=True)
    pin("SmallEnd", piston, rod, (200, 0, 0))
    along = R(V(0, 0, 1), V(1, 0, 0))
    slide = ex.joint(asm, "Bore", "Slider", (base, base.Placement.inverse() * P(V(150, 0, 0), along)),
                     (piston, piston.Placement.inverse() * P(V(200, 0, 0), along)))
    slide.EnableLengthMax = slide.EnableLengthMin = True
    slide.LengthMin, slide.LengthMax = -60, 60
    doc.recompute()
    asm.solve()
    reading = motion_fc.read(asm)
    m = reading.mechanism
    j = m.joints[reading.joint_of["Bore"]]
    check(abs(j.zero["tz"] - 0.05) < 1e-9 and j.limits["tz"] == (-0.06, 0.06), "slider: position and limits in FreeCAD's "
          "measure", (j.zero, j.limits))
    check(m.tree().dof == 1, "slider-crank: 1 degree of freedom")
    against_freecad(doc, asm, reading, {"Main": 2 * math.pi},
                    "slider-crank turned once: the same poses as FreeCAD's solver")
    # FreeCAD drives the slider as well: its positive direction has to be ours
    doc2 = App.newDocument("Slide")
    asm = ex.new_assembly(doc2)
    rail, block = box(asm, "Rail", (300, 10, 10), (0, 0, 0)), box(asm, "Block", (20, 20, 20), (60, 0, 10))
    ex.ground(asm, rail)
    ex.joint(asm, "Rail_slide", "Slider", (rail, P(V(20, 0, 0), along)), (block, P(V(0, 0, -10), along)))
    doc2.recompute()
    asm.solve()
    reading = motion_fc.read(asm)
    against_freecad(doc2, asm, reading, {"Rail_slide": 0.1},
                    "a slide driven along its rail: the same poses as FreeCAD's solver")


def test_robot():
    asm, _parts, joints = ex.arm(App.newDocument("Robot"))
    reading = motion_fc.read(asm)
    m = reading.mechanism
    tree = m.tree()
    check(tree.dof == 6 and not tree.loops, "robot arm: 6 degrees of freedom, no loops", tree.dof)
    limits = [tuple(round(math.degrees(x), 6) for x in j.limits["rz"]) for j in m.joints]
    check(limits == [tuple(float(x) for x in ex.ARM_LIMITS[n]) for n in joints], "robot arm: joint limits")
    against_freecad(asm.Document, asm, reading, {"J1": 0.9, "J2": 0.8, "J3": -1.1, "J4": 1.3, "J5": -0.7, "J6": 2.0},
                    "robot arm with all six joints turning: the same poses as FreeCAD's solver")


def test_groups():
    """Fixed joints weld, sub-assemblies go rigid or flexible, link arrays count each element."""
    inner_doc = App.newDocument("Inner")
    inner = ex.new_assembly(inner_doc, "Hinge")
    leaf1, leaf2 = box(inner, "Leaf1", (40, 5, 40), (0, 0, 0)), box(inner, "Leaf2", (40, 5, 40), (40, 0, 0))
    ex.ground(inner, leaf1)
    ex.joint(inner, "Pin", "Revolute", (leaf1, P(V(40, 0, 0), R())), (leaf2, P(V(0, 0, 0), R())))
    folder = tempfile.mkdtemp()
    inner_doc.saveAs(os.path.join(folder, "Inner.FCStd"))
    doc = App.newDocument("Outer")
    doc.saveAs(os.path.join(folder, "Outer.FCStd"))
    asm = ex.new_assembly(doc)
    plate = box(asm, "Plate", (200, 100, 10), (0, 0, -10))
    hinge = asm.newObject("Assembly::AssemblyLink", "HingeLink")
    hinge.LinkedObject = inner
    hinge.Placement = P(V(20, 30, 0), R())
    doc.recompute()
    weld = ex.joint(asm, "Weld", "Fixed", (plate, P(V(20, 30, 10), R())), (hinge, P()))
    bolt = box(asm, "Bolt", (5, 5, 5), (100, 50, 0))
    ex.joint(asm, "Screw_down", "Fixed", (plate, P(V(100, 50, 10), R())), (bolt, P()))
    ex.ground(asm, plate)
    doc.recompute()
    names = lambda r: sorted((k.label, tuple(k.parts)) for k in r.mechanism.links)
    try:
        reading = motion_fc.read(asm)
        check(len(reading.mechanism.links) == 1, "a rigid sub-assembly and a bolt fixed to a grounded plate are the ground",
              names(reading))
    except MotionError as e:
        check(False, "a rigid sub-assembly is one part", e)
    doc.removeObject(weld.Name)              # a joint on the whole sub-assembly has no meaning once it is flexible
    hinge.Rigid = False
    doc.recompute()
    inside = [c for c in motion_fc.components(asm) if c.obj.Name not in ("Plate", "Bolt")]
    leaf = next(c for c in inside if "Leaf1" in (c.obj.getLinkedObject(True).Name, c.obj.Label))
    ex.joint(asm, "Weld2", "Fixed", (plate, P(V(20, 30, 10), R())), (leaf.obj, P()))
    doc.recompute()
    try:
        reading = motion_fc.read(asm)
        tree = reading.mechanism.tree()
        check(len(reading.mechanism.links) == 2 and tree.dof == 1, "a flexible sub-assembly keeps its hinge",
              (names(reading), tree.dof))
        pose, _e = reading.mechanism.solve({(0, "rz"): math.pi / 2})
        reading.show(pose)
        moving = next(c for c in reading.parts if reading.link_of[c.obj.Name] == 1)
        box_ = motion_fc.solids(moving, reading.home)[0][2].BoundBox
        check(max(abs(box_.XMin - 55), abs(box_.XMax - 60), abs(box_.YMin - 30), abs(box_.YMax - 70)) < 1e-6,
              "a part of a flexible sub-assembly turned about its pin is shown where it is", str(box_))
        reading.restore()
        back = motion_fc.solids(moving, reading.home)[0][2].BoundBox
        check(not reading.moved() and abs(back.XMax - 100) < 1e-9, "every part goes back", str(back))
    except (MotionError, StopIteration) as e:
        check(False, "a flexible sub-assembly keeps its hinge", e)


def test_refusals():
    doc = App.newDocument("Refusals")
    asm = ex.new_assembly(doc)
    refused("an assembly without parts", ["no parts"], lambda: motion_fc.read(asm))
    base, arm = box(asm, "Foot", (50, 50, 10), (0, 0, 0)), box(asm, "Lever", (80, 10, 10), (0, 0, 10), None)
    refused("nothing grounded", ["grounded"], lambda: motion_fc.read(asm))
    ex.ground(asm, base)
    pin = ex.joint(asm, "Hinge", "Revolute", (base, P(V(0, 0, 10), R())), (arm, P()))
    doc.recompute()
    refused("a part without a material is refused by name, not given a density", ["Lever", "material"],
            lambda: motion_fc.read(asm))
    given = motion_fc.read(asm, overrides={"Lever": {"density": 1000.0}}).mechanism.links[1].mass
    check(abs(given - 0.008) < 1e-12, "a density the user gives is used", given)
    arm.ShapeMaterial = ex.material("Steel-Generic")
    motion_fc.read(asm)
    before = App.Placement(arm.Placement)
    arm.Placement.Base.x += 0
    arm.Placement = P(V(0, 0.5, 10), R())
    refused("an open joint", ["Hinge", "0.5 mm", "Solve"], lambda: motion_fc.read(asm))
    arm.Placement = before
    gear = ex.joint(asm, "Gearing", "Gears", (base, P(V(0, 0, 10), R())), (arm, P()))
    refused("a joint it cannot convert, by name and kind", ["Gearing", "Gears"], lambda: motion_fc.read(asm))
    gear.Suppressed = True
    motion_fc.read(asm)
    distance = ex.joint(asm, "Gap", "Distance", (base, P(V(0, 0, 10), R())), (arm, P()))
    refused("a distance that is not between planes", ["Gap", "planar"], lambda: motion_fc.read(asm))
    distance.Suppressed = True
    point = asm.newObject("Part::Vertex", "Dot")
    doc.recompute()
    check("Dot" not in motion_fc.read(asm).link_of, "a point in the assembly is no link")
    ex.joint(asm, "Dot_pin", "Revolute", (arm, P()), (point, arm.Placement))
    refused("a jointed part without a solid", ["Dot", "solid"], lambda: motion_fc.read(asm))
    del pin


def bench(name):
    doc = App.newDocument(name)
    asm = ex.new_assembly(doc)
    base = box(asm, "Foot", (50, 50, 10), (0, 0, 0))
    ex.ground(asm, base)
    return doc, asm, base


def test_parts_without_a_solid():
    """A surface or a mesh has no volume, so its mass must not be left out without a word."""
    import Mesh
    import Part
    for kind in ("surface", "mesh"):
        for place in ("welded", "in a group", "alone"):
            doc, asm, base = bench("Hollow")
            arm = box(asm, "Lever", (80, 10, 10), (0, 0, 10))
            ex.joint(asm, "Hinge", "Revolute", (base, P(V(0, 0, 10), R())), (arm, P()))
            owner = asm.newObject("App::Part", "Bag") if place == "in a group" else asm
            if kind == "surface":
                weight = owner.newObject("Part::Feature", "Weight")
                weight.Shape = Part.makeBox(30, 30, 30).Shells[0]
            else:
                weight = owner.newObject("Mesh::Feature", "Weight")
                weight.Mesh = Mesh.createBox(30, 30, 30)
            fixed = weight if place == "welded" else owner
            if place == "in a group":
                inner = owner.newObject("Part::Box", "Inner")
                inner.ShapeMaterial = ex.material("Steel-Generic")
            if place != "alone":
                doc.recompute()
                ex.joint(asm, "Weld", "Fixed", (arm, P(V(80, 0, 0), R())), (fixed, fixed.Placement.inverse().multiply(
                    arm.Placement).multiply(P(V(80, 0, 0), R()))))
            doc.recompute()
            refused(f"a {kind} {place} is refused by its name", ["Weight", "solid"], lambda: motion_fc.read(asm))
            check(len(motion_fc.read(asm, masses=False).mechanism.links) >= 2, "but it can move, without masses")
            own = {"mass": 0.5, "com": [0, 0, 0], "inertia": np.eye(3) * 1e-4}
            name = fixed.Name if place != "alone" else "Weight"
            masses = [k.mass for k in motion_fc.read(asm, overrides={name: own}).mechanism.links[1:]]
            check(abs(sum(masses) - 0.5 - 7900 * 80 * 100e-9) < 1e-9, "and a mass that is given counts", masses)
            App.closeDocument(doc.Name)
    doc, asm, base = bench("Datums")
    arm = box(asm, "Lever", (80, 10, 10), (0, 0, 10))
    ex.joint(asm, "Hinge", "Revolute", (base, P(V(0, 0, 10), R())), (arm, P()))
    asm.newObject("Sketcher::SketchObject", "Sketch").addGeometry(Part.LineSegment(V(0, 0, 0), V(10, 0, 0)))
    asm.newObject("App::LocalCoordinateSystem", "Frame")
    body = asm.newObject("PartDesign::Body", "Empty")
    body.newObject("PartDesign::Plane", "Datum")
    doc.recompute()
    try:
        links = motion_fc.read(asm).mechanism.links
        check(len(links) == 2, "sketches, coordinate systems and datum planes are no parts", [k.label for k in links])
    except MotionError as e:
        check(False, "sketches, coordinate systems and datum planes are no parts", e)
    App.closeDocument(doc.Name)


def test_link_array():
    for shown in (True, False):
        doc, asm, base = bench("Array")
        source = doc.addObject("Part::Box", "Source")
        source.ShapeMaterial = ex.material("Steel-Generic")
        array = asm.newObject("App::Link", "Row")
        array.LinkedObject, array.ElementCount, array.ShowElement = source, 3, shown
        array.Placement = P(V(0, 0, 40), R())
        doc.recompute()
        links = motion_fc.read(asm).mechanism.links[1:]
        total = sum(k.mass for k in links)
        check(abs(total - 3 * 7900 * 1e-6) < 1e-12 and len(links) == (3 if shown else 1),
              "the elements of a link array count one by one" if shown else "a link array without elements in the tree is one part",
              [(k.label, k.mass) for k in links])
        App.closeDocument(doc.Name)


def test_turns():
    """The angle between two parts does not say how often they have turned: the limits do."""
    doc, asm, base = bench("Turns")
    arm = box(asm, "Lever", (80, 10, 10), P(V(0, 0, 10), R(V(0, 0, 1), 200)))
    joint = ex.joint(asm, "Hinge", "Revolute", (base, P(V(0, 0, 10), R())), (arm, P()))
    doc.recompute()

    def zero(low, high):
        joint.EnableAngleMin, joint.EnableAngleMax = low is not None, high is not None
        joint.AngleMin, joint.AngleMax = low or 0, high or 0
        return math.degrees(motion_fc.read(asm).mechanism.joints[0].zero["rz"])
    for low, high, want in ((None, None, -160), (90, 270, 200), (190, None, 200), (None, -170, -520), (-350, 350, -160)):
        try:
            got = zero(low, high)
        except MotionError as e:
            got = str(e)
        check(not isinstance(got, str) and abs(got - want) < 1e-6, f"200 degrees between {low} and {high} is {want}", got)
    refused("an angle that no turn brings within the limits", ["Hinge", "outside its own limits"], lambda: zero(0, 90))
    App.closeDocument(doc.Name)


def test_solve():
    try:
        installed = jmodelica.discover()
    except jmodelica.JModelicaError:
        installed = None
    if installed is None:
        if os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1":
            check(False, "JModelica is installed, as NXSTYLE_REQUIRE_JMODELICA asks")
        else:
            print("SKIP JModelica is not installed", flush=True)
        return
    asm, _links, joints = ex.fourbar(App.newDocument("Limited"))
    for j in joints.values():
        j.EnableAngleMin = j.EnableAngleMax = True
        j.AngleMin, j.AngleMax = -179, 179
    asm.Document.recompute()
    try:
        s = motion_run.solve(motion_fc.read(asm).mechanism, 0.5, 50, installation=installed)
        check(max(s.closure()) < 1e-6, "a four-bar with limits on all four joints", max(s.closure()))
    except MotionError as e:
        check(False, "a four-bar with limits on all four joints", e)
    asm, _links, _joints = ex.fourbar(App.newDocument("Solved"))
    reading = motion_fc.read(asm)
    m, index = reading.mechanism, reading.joint_of["A"]
    m.joints[index].driver["rz"] = Function("2*pi*time")
    s = motion_run.solve(m, 1.0, 72, 1e-9, installed)
    pose, worst = Pose(len(m.links)), 0.0
    for k in range(len(s)):
        pose, _e = m.solve({(index, "rz"): 2 * math.pi * s.time[k]}, pose)
        worst = max(worst, float(np.abs(s.d[k] - pose.d).max()))
    check(worst < 1e-8, "JModelica's motion of the four-bar is that of the joints", worst)
    kinetic, potential = s.energy()
    power = s.drive(index) * s.coordinate(index, "rz", "_v")
    work = np.concatenate([[0.0], np.cumsum((power[1:] + power[:-1]) / 2 * np.diff(s.time))])
    energy = kinetic + potential
    off = float(np.abs(work - energy + energy[0]).max() / np.ptp(energy))
    check(off < 2e-3, "the driver's work is the change of energy throughout the turn", f"{off:.1e} of {np.ptp(energy):.3g} J")


def main():
    tests = (test_fourbar, test_against_freecad, test_slider_crank, test_robot, test_groups, test_refusals,
             test_parts_without_a_solid, test_link_array, test_turns, test_solve)
    only = os.environ.get("NXSTYLE_ONLY", "").split(",")
    for test in [t for t in tests if t.__name__ in only] or tests:
        try:
            test()
        except Exception:
            check(False, test.__name__, traceback.format_exc())
    with open(RESULTS, "a", encoding="utf-8") as f:
        f.write("DONE\n")
    print(f"{len(failures)} failure(s)", flush=True)


try:
    main()
except Exception:                      # freecadcmd exits 0 on an uncaught exception: count it as a failure
    check(False, "the test ran to its end", traceback.format_exc())
sys.stdout.flush()
os._exit(1 if failures else 0)
