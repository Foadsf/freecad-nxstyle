# SPDX-License-Identifier: LGPL-2.1-or-later
"""Motion Solutions in a real FreeCAD (run with freecadcmd; not part of the unit tests):

    NXSTYLE_OUT=folder freecadcmd tests/fc_motion_solution.py

Drivers, loads and masses made in the document and solved by JModelica, against closed-form solutions; the refusals; a
saved document; the parts put back. Prints one line per check, writes them to results.txt, exits non-zero when one fails."""

import math
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "NXStyle"))

import FreeCAD as App  # noqa: E402
import numpy as np  # noqa: E402

from nxstyle import jmodelica, motion_doc, motion_examples as ex, motion_run  # noqa: E402
from nxstyle.motion_core import MotionError  # noqa: E402

OUT = os.environ.get("NXSTYLE_OUT") or tempfile.mkdtemp()
RESULTS = os.path.join(OUT, "results.txt")
if os.path.exists(RESULTS):
    os.remove(RESULTS)
failures = []
V, R, P = App.Vector, App.Rotation, App.Placement
G = 9.80665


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


def box(asm, name, size, at, material="Steel-Generic"):
    o = asm.newObject("Part::Box", name)
    o.Length, o.Width, o.Height = size
    o.Placement = at if isinstance(at, App.Placement) else P(V(*at), R())
    if material:
        o.ShapeMaterial = ex.material(material)
    return o


def solve(sim):
    reading = motion_doc.read(sim)
    return reading, motion_run.solve(reading.mechanism, sim.Duration, sim.Steps, sim.Tolerance, jmodelica.require())


def bench():
    """Experiments side by side on one base: a slider, a cylindrical joint, a pendulum and a free block."""
    doc = App.newDocument("Bench")
    asm = ex.new_assembly(doc)
    base = box(asm, "Foot", (500, 50, 10), (0, 0, -100))
    ex.ground(asm, base)
    along = R(V(0, 0, 1), V(1, 0, 0))
    here = lambda part, at: part.Placement.inverse() * at
    parts, joints = {"Foot": base}, {}

    def joint(name, kind, part, at):
        parts[part.Name] = part
        joints[name] = ex.joint(asm, name, kind, (base, here(base, at)), (part, here(part, at)))
    joint("Slide", "Slider", box(asm, "Block", (20, 20, 20), (0, 0, 0)), P(V(10, 10, 10), along))
    joint("Tube", "Cylindrical", box(asm, "Plug", (20, 20, 20), (100, 0, 0), None), P(V(110, 10, 10), R()))
    joint("Pin", "Revolute", box(asm, "Rod", (10, 10, 200), (200, 0, -200)), P(V(205, 5, 0), R(V(0, 0, 1), V(0, -1, 0))))
    joint("Pull", "Revolute", box(asm, "Flag", (100, 10, 10), (300, 0, 0)), P(V(300, 5, 5), R(V(0, 0, 1), V(0, -1, 0))))
    doc.recompute()
    return doc, asm, parts, joints


def test_bench():
    doc, asm, parts, joints = bench()
    sim = motion_doc.create_simulation(asm, 1.0, 400)
    make = lambda kind, **v: motion_doc.create_element(sim, kind, **v)
    refused("a part without a material, by its name and with the way out", ["Plug", "Motion > Link"],
            lambda: motion_doc.read(sim))
    link = make("Link", Part=parts["Plug"], Source="Mass Properties", Mass=2.0, Center=V(110, 10, 10),
                Inertia=V(3000, 3000, 2000))
    m = motion_doc.read(sim).mechanism.links[2]
    check(m.mass == 2.0 and abs(m.inertia[2, 2] - 0.002) < 1e-15 and abs(m.com[0] - 0.11) < 1e-15,
          "mass properties given by a Link, in SI")
    link.Inertia = V(3000, 1000, 1000)
    refused("moments of inertia no body has", [link.Label, "inertia"], lambda: motion_doc.read(sim))
    link.Inertia = V(3000, 3000, 2000)

    block = 7900 * 20 ** 3 * 1e-9
    make("Spring", Attach="Joint", Joint=joints["Slide"], Stiffness=0.1, Damping=0.0005, FreeAsDrawn=False, Free=30.0)
    make("Driver", Joint=joints["Tube"], Along="Rotation", Profile="Harmonic", Amplitude=40.0, Frequency=1.5, Phase=30.0)
    make("Driver", Joint=joints["Tube"], Along="Translation", Profile="Constant", Velocity=20.0, Acceleration=100.0)
    make("JointProperties", Joint=joints["Pin"], InitialVelocity=200.0, Viscous=0.002)
    make("Torque", Attach="Joint", Joint=joints["Pull"], Formula="0.05+0.1*time")
    pull = make("Force", Part=parts["Flag"], Point=V(400, 5, 5), Direction=V(0, 0, 2), Formula="0.6*sin(8*time)")
    make("Spring", Attach="Two Points", Part=parts["Foot"], Point=V(400, 5, -90), Part2=parts["Flag"], Point2=V(400, 5, 5),
         Stiffness=0.02, Damping=0.0002)
    off = make("Force", Part=parts["Flag"], Formula="1000")
    off.Active = False
    if not installed():
        return
    reading, s = solve(sim)
    t = s.time
    j = {n: reading.joint_of[o.Name] for n, o in joints.items()}

    k, c, x0 = 100.0, 0.5, 0.03
    decay, w = c / (2 * block), math.sqrt(k / block - (c / (2 * block)) ** 2)
    exact = x0 - x0 * np.exp(-decay * t) * (np.cos(w * t) + decay / w * np.sin(w * t))
    off_by = float(np.abs(s.coordinate(j["Slide"], "tz") - exact).max())
    check(off_by < 1e-8, "a spring and damper in a slider (N/mm, mm), against the damped oscillation", f"{off_by:.1e} m")

    a, f = math.radians(40), 2 * math.pi * 1.5
    turn = a * np.sin(f * t + math.radians(30))
    off_by = float(np.abs(s.coordinate(j["Tube"], "rz") - turn).max())
    check(off_by < 1e-9, "a harmonic driver turns a cylindrical joint", f"{off_by:.1e} rad")
    torque = -0.002 * f ** 2 * turn
    off_by = float(np.abs(s.drive(j["Tube"], "rz") - torque).max() / np.abs(torque).max())
    check(off_by < 1e-6, "its torque is the given inertia times the acceleration", f"{off_by:.1e} relative")
    push = s.drive(j["Tube"], "tz")
    check(np.abs(push - 2.0 * (G + 0.1)).max() < 1e-8, "the force of the driver along it lifts and accelerates the mass",
          float(push[0]))

    from scipy.integrate import solve_ivp
    rho = 7900.0
    m = rho * 0.01 * 0.01 * 0.2
    inertia = m * (0.2 ** 2 + 0.01 ** 2) / 12 + m * 0.1 ** 2
    exact = solve_ivp(lambda _t, y: [y[1], (-m * G * 0.1 * math.sin(y[0]) - 0.002 * y[1]) / inertia], (0, 1),
                      [0, math.radians(200)], t_eval=t, rtol=1e-11, atol=1e-13).y[0]
    off_by = float(np.abs(s.coordinate(j["Pin"]) - exact).max())
    check(off_by < 1e-6, "a pendulum with initial speed and viscous friction, against its equation", f"{off_by:.1e} rad")

    m = rho * 0.1 * 0.01 * 0.01
    inertia = m * (0.1 ** 2 + 0.01 ** 2) / 12 + m * 0.05 ** 2

    def rate(time, y):
        c, sn = math.cos(y[0]), math.sin(y[0])
        tip, speed = np.array([0.1 * c, 0.1 * sn]), 0.1 * y[1] * np.array([-sn, c])
        strap = np.array([0.1, -0.095]) - tip
        length = np.linalg.norm(strap)
        u = strap / length
        force = u * (20.0 * (length - 0.095) + 0.2 * -(speed @ u)) + [0, 0.6 * math.sin(8 * time)]
        moment = tip[0] * force[1] - tip[1] * force[0] - m * G * 0.05 * c + 0.05 + 0.1 * time
        return [y[1], moment / inertia]
    exact = solve_ivp(rate, (0, 1), [0, 0], t_eval=t, rtol=1e-11, atol=1e-13).y[0]
    off_by = float(np.abs(s.coordinate(j["Pull"]) - exact).max())
    check(off_by < 1e-6 and np.ptp(exact) > 0.05, "a torque, a force and a spring between two points on one part, against "
          "its equation", f"{off_by:.1e} rad of {np.ptp(exact):.2g}")
    check("Status" in sim.PropertiesList and "driver: up to" in s.summary(), "the summary")

    # a saved document
    path = os.path.join(tempfile.mkdtemp(), "bench.FCStd")
    motion_doc.remember(sim, reading)
    reading.show(s.pose(200))
    doc.saveAs(path)
    moved = App.Placement(parts["Rod"].Placement)
    App.closeDocument(doc.Name)
    doc = App.openDocument(path)
    sim = motion_doc.simulations(doc)[0]
    kinds = sorted(motion_doc.kind_of(e) for e in motion_doc.elements(sim))
    check(kinds.count("Driver") == 2 and len(kinds) == 9 and sim.Steps == 400, "a saved Solution opens again", kinds)
    rod = doc.getObject("Rod")
    check(rod.Placement.isSame(moved, 1e-9) and motion_doc.restore(sim) and rod.Placement.isSame(
        P(V(200, 0, -200), R()), 1e-12), "a document saved while it shows a result still knows where the parts belong")
    model = motion_run.generate(motion_doc.read(sim).mechanism, "Bench")
    check(model.text == motion_run.generate(reading.mechanism, "Bench").text or model.structure == motion_run.generate(
        reading.mechanism, "Bench").structure, "and gives the same model")
    del pull


def test_refusals():
    asm, links, joints = ex.fourbar(App.newDocument("Refused"))
    sim = motion_doc.create_simulation(asm)
    make = lambda kind, label="", **v: motion_doc.create_element(sim, kind, label, **v)

    def once(what, words, kind, **values):
        e = make(kind, **values)
        refused(what, [*words, e.Label], lambda: motion_doc.read(sim))
        sim.Document.removeObject(e.Name)
    once("a driver without a joint", ["names no joint"], "Driver")
    once("sliding in a revolute joint", ["Revolute", "translation"], "Driver", Joint=joints["A"], Along="Translation")
    once("a formula that is none", ["unknown"], "Driver", Joint=joints["A"], Profile="Function", Formula="3*y")
    once("an empty formula", ["no formula"], "Driver", Joint=joints["A"], Profile="Function")
    once("a step that ends before it begins", ["ends before"], "Driver", Joint=joints["A"], Profile="Step", Begin=1.0, End=0.5)
    once("a force on the ground", ["fixed to the ground"], "Force", Part=links["Base"])
    once("a force without a direction", ["direction"], "Force", Part=links["Crank"], Direction=V(0, 0, 0))
    once("a spring within one part", ["same rigid body"], "Spring", Attach="Two Points", Part=links["Crank"],
         Part2=links["Crank"], Point2=V(1, 0, 0), Stiffness=1.0)
    once("negative friction", ["negative"], "JointProperties", Joint=joints["A"], Friction=-1.0)
    once("no density", ["no density"], "Link", Part=links["Crank"], Source="Density")
    first = make("Driver", Joint=joints["A"], Velocity=10.0)
    second = make("Driver", "Second", Joint=joints["A"], Velocity=10.0)
    refused("two drivers on one joint", ["Second", "both drive A"], lambda: motion_doc.read(sim))
    sim.Document.removeObject(second.Name)
    start = make("JointProperties", Joint=joints["A"], InitialVelocity=1.0)
    refused("an initial velocity on a driven joint", ["is driven"], lambda: motion_doc.read(sim))
    sim.Document.removeObject(start.Name)
    sim.Tolerance = 0
    refused("no tolerance", ["tolerance"], lambda: motion_doc.read(sim))
    sim.Tolerance = 1e-8
    path = os.path.join(tempfile.mkdtemp(), "other.mo")
    with open(path, "w") as f:
        f.write("model Other\nend Other;\n")
    sim.ModelFile = path
    model = motion_run.generate(motion_doc.read(sim).mechanism, asm.Label)
    refused("an edited model of something else", ["Four_bar_linkage"], lambda: motion_doc.source_text(sim, model))
    if installed():                                          # an edited model is what is solved
        with open(path, "w") as f:
            f.write(model.text.replace("g = 9.80665", "g = 0"))
        text = motion_doc.source_text(sim, model)
        reading = motion_doc.read(sim)
        with_g, without = (motion_run.solve(reading.mechanism, 1.0, 50, 1e-8, jmodelica.require(), model=model, text=x)
                           for x in (None, text))
        check(np.abs(with_g.drive(0)).max() > 0.01 and np.abs(with_g.drive(0) - without.drive(0)).max() > 0.01,
              "an edited model is solved in place of the generated one",
              (float(np.abs(with_g.drive(0)).max()), float(np.abs(without.drive(0)).max())))
    del first


def test_a_surface_with_a_mass():
    import Part
    doc, asm, parts, _joints = bench()
    parts["Plug"].ShapeMaterial = ex.material("Steel-Generic")
    skin = asm.newObject("Part::Feature", "Skin")
    skin.Shape = Part.makeBox(30, 30, 30).Shells[0]
    doc.recompute()
    ex.joint(asm, "Glue", "Fixed", (parts["Rod"], P()), (skin, skin.Placement.inverse() * parts["Rod"].Placement))
    doc.recompute()
    sim = motion_doc.create_simulation(asm)
    refused("a surface on a part, by its name and with the way out", ["Skin", "Motion > Link"], lambda: motion_doc.read(sim))
    link = motion_doc.create_element(sim, "Link", Part=skin, Source="Density", Density=1000.0)
    refused("a density does not help it", ["Skin", "solid"], lambda: motion_doc.read(sim))
    link.Source, link.Mass, link.Inertia = "Mass Properties", 0.25, V(100, 100, 100)
    reading = motion_doc.read(sim)
    mass = reading.mechanism.links[reading.link_of["Rod"]].mass
    check(abs(mass - 0.25 - 7900 * 10 * 10 * 200 * 1e-9) < 1e-12, "with a Link that gives its mass, it counts", mass)
    App.closeDocument(doc.Name)


def installed():
    try:
        found = jmodelica.discover()
    except jmodelica.JModelicaError:
        found = None
    if found is None:
        if os.environ.get("NXSTYLE_REQUIRE_JMODELICA") == "1":
            check(False, "JModelica is installed, as NXSTYLE_REQUIRE_JMODELICA asks")
        else:
            print("SKIP JModelica is not installed", flush=True)
    return found


def main():
    tests = (test_bench, test_refusals, test_a_surface_with_a_mass)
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
