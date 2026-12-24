# SPDX-License-Identifier: LGPL-2.1-or-later
"""Machines to try live control on: an axis with a DC motor, a crank with a limit switch, and the robot arm with servos.
Ordinary assemblies with a Solution, motors and sensors in it, made like motion_examples' own."""

import math

import FreeCAD as App
import Part

from . import motion_doc
from . import motion_examples as ex

V, R, P = App.Vector, App.Rotation, App.Placement


def element(sim, kind, label, **values):
    return motion_doc.create_element(sim, kind, label, **values)


def motor(asm, carrier, at, parts):
    """The body of a gear motor behind the part ``carrier``, fixed to it, its shaft through the pivot ``at`` (a place on
    the front of the parts' plane y = 0, which the axis of rotation crosses). It only shows where the motor sits: what it
    does comes from the DC Motor element of the joint."""
    doc, up = asm.Document, R(V(1, 0, 0), 90)
    solid = Part.makeCylinder(22, 24, V(0, 0, -24)).fuse([                 # gearbox, motor, end cap, shaft
        Part.makeCylinder(17, 48, V(0, 0, -72)), Part.makeCylinder(7, 5, V(0, 0, -77)), Part.makeCylinder(3.9, 20)])
    body = doc.addObject("Part::Feature", "MotorBody")
    body.Shape = solid
    body.ShapeMaterial = ex.material(ex.STEEL)
    parts.addObject(body)
    link = ex._link(asm, body, "GearMotor", P(V(*at), up))
    body.Visibility = False
    doc.recompute()
    ex.joint(asm, "Mount", "Fixed", (carrier, carrier.Placement.inverse().multiply(link.Placement)), (link, P()))
    ex._paint(body, (0.90, 0.70, 0.15))
    return link


def axis(doc=None, length=150.0, height=200.0):
    """An arm on a horizontal axis with a weight at its end. A DC motor with a gear, behind the post, turns the arm and
    has to lift the weight. The arm's length is in the spreadsheet
    "Sizes". The joint reads 0 with the arm level and counts upwards. Returns (assembly, parts by name, Solution)."""
    doc = doc or App.newDocument("Axis")
    sheet = doc.addObject("Spreadsheet::Sheet", "Sizes")
    for row, (name, value) in enumerate((("arm", length), ("post", height)), 1):
        sheet.set(f"A{row}", name)
        sheet.set(f"B{row}", f"={value} mm")
        sheet.setAlias(f"B{row}", name)
    doc.recompute()
    parts = doc.addObject("App::DocumentObjectGroup", "Parts")
    bodies = {"Post": ex.bar(doc, "PostBar", "Sizes.post", height, width=40.0), "Arm": ex.bar(doc, "ArmBar", "Sizes.arm", length)}
    weight = doc.addObject("Part::Cylinder", "WeightCylinder")
    weight.Radius, weight.Height = 30, 40 / 3               # a flat disc, like a weight and not like a motor
    bodies["Weight"] = weight
    steel = ex.material(ex.STEEL)
    for body in bodies.values():
        body.ShapeMaterial = steel
        parts.addObject(body)
    doc.recompute()
    asm = ex.new_assembly(doc, "Axis")
    up = R(V(1, 0, 0), 90)                                   # a bar's own XY plane into the assembly's XZ plane
    links = {"Post": ex._link(asm, bodies["Post"], "Post", P(V(0, 0, 0), R(V(0, 1, 0), -90).multiply(up))),
             "Arm": ex._link(asm, bodies["Arm"], "Arm", P(V(0, -8, height), up)),
             "Weight": ex._link(asm, bodies["Weight"], "Weight", P(V(length, -16, height), up))}
    for body in bodies.values():
        body.Visibility = False
    doc.recompute()
    ex.ground(asm, links["Post"])

    def frame(part, at):
        """A place in the assembly, its Z along the axis of rotation (towards -Y) and X level, as seen from the part."""
        return links[part].Placement.inverse().multiply(P(V(*at), up))
    hinge, end = (0, -8, height), (length, -16, height)
    j = ex.joint(asm, "Axis1", "Revolute", (links["Post"], frame("Post", hinge)), (links["Arm"], frame("Arm", hinge)))
    j.EnableAngleMin = j.EnableAngleMax = True
    j.AngleMin, j.AngleMax = -80, 80
    ex.joint(asm, "Clamp", "Fixed", (links["Arm"], frame("Arm", end)), (links["Weight"], frame("Weight", end)))
    doc.recompute()
    asm.solve()
    for name, colour in (("Post", (0.45, 0.48, 0.52)), ("Arm", (0.25, 0.50, 0.65)), ("Weight", (0.20, 0.20, 0.22))):
        ex._paint(bodies[name], colour)
    motor(asm, links["Post"], (0, 0, height), parts)
    sim = motion_doc.create_simulation(asm, 1.0, 200)
    element(sim, "DCMotor", "Motor", Joint=j, Supply=24.0, TorqueConstant=0.045, Resistance=4.0, Inductance=1.5,
            RotorInertia=60.0, Viscous=2e-6, Ratio=50.0, Efficiency=80.0, WithoutPower="Holding Brake", BrakeTorque=0.05,
            Formula="step(time, 0, 0, 0.1, 6)")
    element(sim, "Sensor", "Encoder", Joint=j, Type="Encoder", Counts=2000.0, Shaft="Motor")
    element(sim, "Sensor", "Pot", Joint=j, Type="Potentiometer", From=-90.0, To=90.0, Voltage=5.0)
    element(sim, "Sensor", "Level", Joint=j, Type="Position")
    return asm, links, sim


def crank(doc=None):
    """The four-bar linkage of motion_examples with a DC motor on its crank and a limit switch on its rocker. Returns
    (assembly, joints by name, Solution)."""
    doc = doc or App.newDocument("Crank")
    asm, links, joints = ex.fourbar(doc)
    motor(asm, links["Base"], (0, 0, 0), doc.getObject("Parts"))
    sim = motion_doc.create_simulation(asm, 2.0, 400)
    element(sim, "DCMotor", "Motor", Joint=joints["A"], Supply=12.0, TorqueConstant=0.02, Resistance=3.0, Inductance=1.0,
            RotorInertia=20.0, Viscous=1e-6, Ratio=60.0, Efficiency=75.0, WithoutPower="Short Circuit", Formula="6")
    element(sim, "Sensor", "Home", Joint=joints["D"], Type="Limit Switch", At=150.0, Side="Above", Hysteresis=1.0)
    element(sim, "Sensor", "Turn", Joint=joints["A"], Type="Position")
    element(sim, "Sensor", "Swing", Joint=joints["D"], Type="Position")
    return asm, joints, sim


def rocker_swing(crank_=60.0, coupler=150.0, rocker=120.0, base=180.0):
    """(smallest, largest) angle in degrees between the base line and the rocker of the example, from its triangles."""
    out = []
    for reach in (coupler + crank_, coupler - crank_):       # crank and coupler in line
        cosine = (rocker ** 2 + base ** 2 - reach ** 2) / (2 * rocker * base)
        out.append(180.0 - math.degrees(math.acos(cosine)))
    return tuple(sorted(out))


SERVOS = {"J1": (150, 400), "J2": (150, 400), "J3": (150, 250), "J4": (200, 60), "J5": (200, 60), "J6": (250, 30)}


def arm(doc=None):
    """The six-axis arm with a servo on every joint and its tool. Returns (assembly, joints by name, Solution)."""
    doc = doc or App.newDocument("ServoArm")
    asm, parts, joints = ex.arm(doc)
    sim = motion_doc.create_simulation(asm, 2.0, 200)
    d = ex.ARM
    tip = V(d["fore"] + d["wrist"] + d["tool"], 0, d["base"] + d["shoulder"] + d["upper"] + d["elbow"])
    element(sim, "Robot", "Tool", Part=parts["Flange"], Point=tip, Direction=V(1, 0, 0), Side=V(0, 0, -1), JointSpeed=150.0)
    for name, (speed, torque) in SERVOS.items():
        element(sim, "Servo", name.replace("J", "Axis"), Joint=joints[name], LargestSpeed=float(speed), LargestTorque=float(torque),
                PositionGain=12.0, IntegralTime=0.1)
    return asm, joints, sim
