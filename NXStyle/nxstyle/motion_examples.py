# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assemblies to try the Motion application on: a crank-rocker linkage whose lengths are in a spreadsheet, a piston
engine cut open, and a six-axis robot arm. They are ordinary assemblies, made with FreeCAD's own bodies, links and joints; the
tutorials and the tests start from them."""

import math
import os
import sys

import FreeCAD as App
import Part

V, R, P = App.Vector, App.Rotation, App.Placement
STEEL = "Steel-Generic"
ALUMINIUM = "Aluminum-Generic"


def assembly_module(name):
    """A module of FreeCAD's Assembly workbench, whose folder freecadcmd does not put on the path by itself."""
    folder = os.path.join(App.getHomePath(), "Mod", "Assembly")
    if folder not in sys.path:
        sys.path.append(folder)
    import Assembly  # noqa: F401  (the C++ types)
    return __import__(name)


def material(name):
    import Materials
    manager = Materials.MaterialManager()
    for found in manager.Materials.values():
        if found.Name == name:
            return manager.getMaterial(found.UUID)
    raise RuntimeError(f"FreeCAD's material library has no {name}")


def _paint(o, colour):
    """A plain colour over the look the material brings (dark steel)."""
    if App.GuiUp:
        look = App.Material()
        look.DiffuseColor = (*colour, 1.0)
        look.AmbientColor, look.SpecularColor, look.Shininess = (0.33, 0.33, 0.33, 1.0), (0.2, 0.2, 0.2, 1.0), 0.3
        for each in [o, *getattr(o, "Group", [])]:
            if hasattr(each.ViewObject, "ShapeAppearance"):
                each.ViewObject.ShapeAppearance = (look,)


def new_assembly(doc, label="Assembly"):
    assembly_module("JointObject")
    asm = doc.addObject("Assembly::AssemblyObject", "Assembly")
    asm.Type = "Assembly"
    asm.Label = label
    asm.newObject("Assembly::JointGroup", "Joints")
    return asm


def _joints(asm):
    return next(o for o in asm.Group if o.isDerivedFrom("Assembly::JointGroup"))


def ground(asm, part):
    module = assembly_module("JointObject")
    g = _joints(asm).newObject("App::FeaturePython", "GroundedJoint")
    module.GroundedJoint(g, part)
    if App.GuiUp:
        module.ViewProviderGroundedJoint(g.ViewObject)
    g.Label = f"Ground {part.Label}"
    return g


def joint(asm, name, kind, one, two):
    """A joint of ``kind`` ("Revolute"...) between two sides: (part, element) such as (link, "Edge5"), or
    (part, placement in the part's own coordinates)."""
    module = assembly_module("JointObject")
    j = _joints(asm).newObject("App::FeaturePython", name)
    module.Joint(j, module.JointTypes.index(kind))
    if App.GuiUp:
        module.ViewProviderJoint(j.ViewObject)
    for k, (part, where) in ((1, one), (2, two)):
        if isinstance(where, str):
            setattr(j, f"Reference{k}", [part, [where, where]])
        else:
            setattr(j, f"Detach{k}", True)
            setattr(j, f"Reference{k}", [part, ["", ""]])
            setattr(j, f"Placement{k}", where)
    j.Proxy.updateJCSPlacements(j)
    j.Label = name
    return j


def circle_edge(part, centre, up=True, radius=None):
    """The name of the circular edge of ``part`` with this centre (its own coordinates)."""
    shape = part.getLinkedObject(True).Shape
    for k, e in enumerate(shape.Edges, 1):
        if isinstance(e.Curve, Part.Circle) and e.isClosed() and (e.Curve.Center - V(*centre)).Length < 1e-6 and (
                radius is None or abs(e.Curve.Radius - radius) < 1e-6):
            return f"Edge{k}"
    raise RuntimeError(f"{part.Label} has no hole edge at {centre}")


def bar(doc, name, sheet_cell, length, width=20.0, thickness=8.0, hole=8.0):
    """A flat bar with round ends and a hole at each, along X from the origin; its length comes from a cell."""
    import Sketcher
    body = doc.addObject("PartDesign::Body", name)
    sketch = body.newObject("Sketcher::SketchObject", f"{name}Sketch")
    r, h, z = width / 2, hole / 2, V(0, 0, 1)
    top = sketch.addGeometry(Part.LineSegment(V(0, r, 0), V(length, r, 0)))
    bottom = sketch.addGeometry(Part.LineSegment(V(length, -r, 0), V(0, -r, 0)))
    left = sketch.addGeometry(Part.ArcOfCircle(Part.Circle(V(0, 0, 0), z, r), math.pi / 2, 3 * math.pi / 2))
    right = sketch.addGeometry(Part.ArcOfCircle(Part.Circle(V(length, 0, 0), z, r), -math.pi / 2, math.pi / 2))
    a = sketch.addGeometry(Part.Circle(V(0, 0, 0), z, h))
    b = sketch.addGeometry(Part.Circle(V(length, 0, 0), z, h))
    C = Sketcher.Constraint
    sketch.addConstraint([
        C("Tangent", top, 1, left, 1), C("Tangent", bottom, 2, left, 2),
        C("Tangent", top, 2, right, 2), C("Tangent", bottom, 1, right, 1),
        C("Coincident", left, 3, -1, 1), C("Coincident", a, 3, left, 3), C("Coincident", b, 3, right, 3),
        C("PointOnObject", right, 3, -1), C("Radius", left, r), C("Equal", left, right), C("Equal", a, b), C("Radius", a, h)])
    k = sketch.addConstraint(C("DistanceX", left, 3, right, 3, length))
    sketch.renameConstraint(k, "Length")
    if sheet_cell:
        sketch.setExpression("Constraints.Length", sheet_cell)
    pad = body.newObject("PartDesign::Pad", f"{name}Pad")
    pad.Profile = sketch
    pad.Length = thickness
    if App.GuiUp:
        sketch.Visibility = False
    return body


def _link(asm, body, name, placement):
    lk = asm.newObject("App::Link", name)
    lk.LinkedObject = body
    lk.Label = name
    lk.Placement = placement
    return lk


def fourbar(doc=None, crank=60.0, coupler=150.0, rocker=120.0, base=180.0, angle=60.0, thickness=8.0):
    """A crank-rocker linkage in the XZ plane, the crank at ``angle`` degrees. Returns (assembly, links by name,
    joints by name). The spreadsheet "Lengths" holds the four lengths."""
    doc = doc or App.newDocument("FourBar")
    sheet = doc.addObject("Spreadsheet::Sheet", "Lengths")
    for row, (name, value) in enumerate((("base", base), ("crank", crank), ("coupler", coupler), ("rocker", rocker)), 1):
        sheet.set(f"A{row}", name)
        sheet.set(f"B{row}", f"={value} mm")
        sheet.setAlias(f"B{row}", name)
    doc.recompute()
    parts = doc.addObject("App::DocumentObjectGroup", "Parts")
    bodies = {}
    for name, value in (("Base", base), ("Crank", crank), ("Coupler", coupler), ("Rocker", rocker)):
        bodies[name] = bar(doc, f"{name}Bar", f"Lengths.{name.lower()}", value, thickness=thickness)
        parts.addObject(bodies[name])
    doc.recompute()
    steel = material(STEEL)
    for body in bodies.values():
        body.ShapeMaterial = steel
    asm = new_assembly(doc, "Four-bar linkage")
    t = math.radians(angle)
    bx, bz = crank * math.cos(t), crank * math.sin(t)
    dx, dz = base - bx, -bz
    d = math.hypot(dx, dz)
    a = (coupler ** 2 - rocker ** 2 + d ** 2) / (2 * d)
    h = math.sqrt(coupler ** 2 - a ** 2)
    cx, cz = bx + a * dx / d - h * dz / d, bz + a * dz / d + h * dx / d
    # a bar's own X along the link, its own Z along -Y: turned up from the XY plane into XZ
    up = R(V(1, 0, 0), 90)

    def place(x, z, layer, x2, z2):
        slope = math.degrees(math.atan2(z2 - z, x2 - x))
        return P(V(x, -layer * thickness, z), R(V(0, -1, 0), slope).multiply(up))

    links = {"Base": _link(asm, bodies["Base"], "Base", place(0, 0, 0, base, 0)),
             "Crank": _link(asm, bodies["Crank"], "Crank", place(0, 0, 1, bx, bz)),
             "Coupler": _link(asm, bodies["Coupler"], "Coupler", place(bx, bz, 2, cx, cz)),
             "Rocker": _link(asm, bodies["Rocker"], "Rocker", place(base, 0, 1, cx, cz))}
    for body in bodies.values():
        body.Visibility = False
    doc.recompute()
    T = thickness
    near, far = (0, 0, 0), lambda length: (length, 0, 0)
    e = lambda name, at, z: (links[name], circle_edge(links[name], (at[0], 0, z)))
    ground(asm, links["Base"])
    joints = {
        "A": joint(asm, "A", "Revolute", e("Base", near, T), e("Crank", near, 0)),
        "B": joint(asm, "B", "Revolute", e("Crank", far(crank), T), e("Coupler", near, 0)),
        "C": joint(asm, "C", "Revolute", e("Rocker", far(rocker), T), e("Coupler", far(coupler), 0)),
        "D": joint(asm, "D", "Revolute", e("Base", far(base), T), e("Rocker", near, 0))}
    doc.recompute()
    asm.solve()
    for name, colour in (("Base", (0.45, 0.48, 0.52)), ("Crank", (0.80, 0.35, 0.20)), ("Coupler", (0.25, 0.50, 0.65)),
                         ("Rocker", (0.45, 0.60, 0.35))):
        _paint(bodies[name], colour)
    return asm, links, joints


# --------------------------------------------------------------------------
# The piston engine: crank radius, rod length between the pins, piston diameter; mm
ENGINE = {"crank": 25.0, "rod": 88.0, "bore": 44.0}


def piston_height(angle, crank=ENGINE["crank"], rod=ENGINE["rod"]):
    """The gudgeon pin's height over the crankshaft, with the crank at angle (radians) from the level."""
    return crank * math.sin(angle) + math.sqrt(rod ** 2 - (crank * math.cos(angle)) ** 2)


def engine(doc=None, angle=55.0):
    """A single-cylinder engine, its cylinder cut open: crankcase, crankshaft with its flywheel, connecting rod and
    piston. The crankshaft turns about Y, the piston moves along Z. Returns (assembly, parts by name, joints by name)."""
    doc = doc or App.newDocument("PistonEngine")
    asm = new_assembly(doc, "Piston engine")
    r, long, bore = ENGINE["crank"], ENGINE["rod"], ENGINE["bore"] / 2
    a = math.radians(angle)
    px, pz, top = r * math.cos(a), r * math.sin(a), piston_height(a)
    y = lambda radius, y0, length, x=0.0, z=0.0: _cylinder(radius, length, (x, y0, z), (0, 1, 0))         # noqa: E731
    up = lambda radius, z0, height: _cylinder(radius, height, (0, 0, z0), (0, 0, 1))                      # noqa: E731
    crown, low = long + r + 21, 52.0                # the cylinder's roof, and where it begins
    case = up(bore + 7, low, crown + 9 - low)
    for k in range(6):
        case = case.fuse(up(bore + 19, low + 14 + 11.5 * k, 4))
    case = case.fuse([up(bore + 12, low, 7), up(9, crown + 9, 12), Part.makeBox(96, 10, low + 62, V(-48, 24, -62)),
                      Part.makeBox(120, 74, 10, V(-60, -28, -62)), y(19, 24, 26)])
    case = case.cut([up(bore, low - 1, crown - low + 1), up(4, crown, 30), y(9, 0, 80),
                     Part.makeBox(200, 100, 200, V(-100, -100, low - 0.01))])
    case = case.cut([_cylinder(4.5, 20, (x, -14, -70), (0, 0, 1)) for x in (-46, 46)])
    turn = lambda shape: shape.rotate(V(), V(0, 1, 0), -angle) or shape                                   # noqa: E731
    web = y(15, 10, 9, r).fuse([y(17, 10, 9), Part.makeBox(r, 9, 28, V(0, 10, -14))])
    weight = y(38, 10, 9).common(Part.makeBox(60, 40, 90, V(-68, 0, -45)))
    wheel = y(56, 54, 14).cut([y(44, 53, 5), y(44, 63, 6)]).fuse(y(16, 52, 18))
    wheel = wheel.cut([y(8, 40, 40, 30 * math.cos(math.radians(60 * k)), 30 * math.sin(math.radians(60 * k)))
                       for k in range(6)])
    shaft = web.fuse([weight, y(8.9, 10, 62), wheel, y(6.5, -11, 24, r)])
    slope = math.degrees(math.atan2(top - pz, -px))
    rod = y(14, -8, 14).fuse([y(10, -8, 14, long), Part.makeBox(long - 16, 8, 13, V(8, -5, -6.5))])
    rod = rod.cut([y(6.6, -20, 40), y(5.1, -20, 40, long), Part.makeBox(long - 40, 2.5, 7, V(19, -6, -3.5)),
                   Part.makeBox(long - 40, 2.5, 7, V(19, 1.5, -3.5))])
    rod.rotate(V(), V(0, 1, 0), -slope)
    rod.translate(V(px, 0, pz))
    piston = up(bore - 0.1, top - 14, 32)
    for z in (8, 12.5):
        piston = piston.cut(up(bore + 1, top + z, 2).cut(up(bore - 1.6, top + z, 2)))
    piston = piston.cut([up(bore - 4, top - 15, 26), Part.makeBox(60, 60, 14, V(-30, -60 - bore + 10, top - 15))])
    piston = piston.fuse(y(5, -bore + 3, 2 * bore - 6, 0, top))
    shapes = {"Crankcase": case, "Crankshaft": turn(shaft), "Rod": rod, "Piston": piston}
    colours = {"Crankcase": (0.36, 0.58, 0.74), "Crankshaft": (0.76, 0.79, 0.82), "Rod": (0.88, 0.57, 0.23),
               "Piston": (0.82, 0.67, 0.35)}
    steel, parts = material(STEEL), {}
    for name, shape in shapes.items():
        o = asm.newObject("Part::Feature", name)
        o.Shape = shape.removeSplitter()
        o.ShapeMaterial = steel
        parts[name] = o
    doc.recompute()
    ground(asm, parts["Crankcase"])
    pin = lambda x, z: P(V(x, 0, z), R(V(0, 0, 1), V(0, 1, 0)))                                             # noqa: E731
    upright = P(V(0, 0, top), R())
    joints = {}
    for name, kind, one, two, frame in (("Main", "Revolute", "Crankcase", "Crankshaft", pin(0, 0)),
                                        ("BigEnd", "Revolute", "Crankshaft", "Rod", pin(px, pz)),
                                        ("SmallEnd", "Revolute", "Rod", "Piston", pin(0, top)),
                                        ("Cylinder", "Slider", "Crankcase", "Piston", upright)):
        joints[name] = joint(asm, name, kind, (parts[one], frame), (parts[two], frame))
    doc.recompute()
    for name, o in parts.items():
        _paint(o, colours[name])
    return asm, parts, joints


# --------------------------------------------------------------------------
# The robot arm: joint positions in mm with all joints at zero, the arm stretched forward and up
ARM = {"base": 150.0, "shoulder": 250.0, "upper": 450.0, "elbow": 80.0, "fore": 420.0, "wrist": 90.0, "tool": 60.0}
ARM_LIMITS = {"J1": (-170, 170), "J2": (-95, 130), "J3": (-150, 70), "J4": (-185, 185), "J5": (-120, 120),
              "J6": (-350, 350)}


def arm_axes(d=None):
    """[(name, point, direction)] of the six axes in the home pose, mm."""
    d = {**ARM, **(d or {})}
    z2 = d["base"] + d["shoulder"]
    z3 = z2 + d["upper"]
    z4 = z3 + d["elbow"]
    x5 = d["fore"]
    return [("J1", (0, 0, d["base"]), (0, 0, 1)), ("J2", (0, 0, z2), (0, 1, 0)), ("J3", (0, 0, z3), (0, 1, 0)),
            ("J4", (120.0, 0, z4), (1, 0, 0)), ("J5", (x5, 0, z4), (0, 1, 0)), ("J6", (x5 + d["wrist"], 0, z4), (1, 0, 0))]


def _cylinder(radius, length, at, axis):
    return Part.makeCylinder(radius, length, V(*at), V(*axis))


def arm(doc=None, dimensions=None):
    """A six-axis arm with a spherical wrist, in its home pose: upper arm up, forearm along X. Returns (assembly,
    parts by name, joints by name)."""
    doc = doc or App.newDocument("RobotArm")
    d = {**ARM, **(dimensions or {})}
    asm = new_assembly(doc, "Robot arm")
    axes = arm_axes(d)
    z2, z3, z4, x5 = axes[1][1][2], axes[2][1][2], axes[3][1][2], axes[4][1][0]
    x6 = axes[5][1][0]
    shapes = {
        "Pedestal": _cylinder(110, 20, (0, 0, 0), (0, 0, 1)).fuse(_cylinder(75, d["base"] - 20, (0, 0, 20), (0, 0, 1))),
        "Column": _cylinder(75, d["shoulder"] - 60, (0, 0, d["base"]), (0, 0, 1)).fuse(
            [_cylinder(60, 100, (0, -50, z2), (0, 1, 0))]),
        "UpperArm": _cylinder(60, 40, (0, 50, z2), (0, 1, 0)).fuse(
            [_cylinder(50, 40, (0, 50, z3), (0, 1, 0)), Part.makeBox(70, 40, d["upper"], V(-35, 50, z2))]),
        "Elbow": _cylinder(50, 100, (0, -50, z3), (0, 1, 0)).fuse(
            [_cylinder(45, 160, (-40, 0, z4), (1, 0, 0)), Part.makeBox(70, 70, d["elbow"], V(-35, -35, z3))]),
        "Forearm": _cylinder(40, x5 - 170, (120, 0, z4), (1, 0, 0)).fuse(
            [Part.makeBox(90, 15, 60, V(x5 - 60, -45, z4 - 30)), Part.makeBox(90, 15, 60, V(x5 - 60, 30, z4 - 30)),
             Part.makeBox(15, 90, 60, V(x5 - 65, -45, z4 - 30))]),
        "Wrist": _cylinder(25, 60, (x5, -30, z4), (0, 1, 0)).fuse(
            [_cylinder(20, d["wrist"], (x5, 0, z4), (1, 0, 0))]),
        "Flange": _cylinder(31.5, 15, (x6, 0, z4), (1, 0, 0)).fuse(
            [_cylinder(8, d["tool"] - 15, (x6 + 15, 0, z4), (1, 0, 0))])}
    colours = {"Pedestal": (0.35, 0.37, 0.40), "Column": (0.85, 0.50, 0.15), "UpperArm": (0.88, 0.88, 0.86),
               "Elbow": (0.85, 0.50, 0.15), "Forearm": (0.88, 0.88, 0.86), "Wrist": (0.35, 0.37, 0.40),
               "Flange": (0.62, 0.64, 0.67)}
    aluminium, parts = material(ALUMINIUM), {}
    for name, shape in shapes.items():
        o = asm.newObject("Part::Feature", name)
        o.Shape = shape.removeSplitter()
        o.ShapeMaterial = aluminium
        parts[name] = o
    doc.recompute()
    ground(asm, parts["Pedestal"])
    names, joints = list(shapes), {}
    for k, (name, at, axis) in enumerate(axes):
        frame = P(V(*at), R(V(0, 0, 1), V(*axis)))
        j = joint(asm, name, "Revolute", (parts[names[k]], frame), (parts[names[k + 1]], frame))
        low, high = ARM_LIMITS[name]
        j.EnableAngleMin = j.EnableAngleMax = True
        j.AngleMin, j.AngleMax = low, high
        joints[name] = j
    doc.recompute()
    for name, o in parts.items():
        _paint(o, colours[name])
    return asm, parts, joints
