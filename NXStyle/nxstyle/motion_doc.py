# SPDX-License-Identifier: LGPL-2.1-or-later
"""A motion simulation in the document: what the assembly's joints do not say. A Solution (time, steps,
gravity) holds Links (mass of their own), Drivers, Joint Properties (initial speed, friction), Springs, Forces
and Torques. ``apply`` puts them on the mechanism read from the assembly.

Numbers are in the units shown: mm or degrees along a joint, N and N m, kg, s."""

import copy
import json
import math

import FreeCAD as App

from . import motion_fc
from .motion_core import Function, JointLoad, LineSpring, MotionError, PointLoad

PROFILES = ["Constant", "Harmonic", "Step", "Function"]
ALONG = ["Automatic", "Rotation", "Translation"]


class Field:
    """A property of an element and how its dialog shows it. ``unit``: a text, or a pair for turning and
    sliding joints, or "@..." for what the dialog finds out. ``when``: (other field, values) for which it has a meaning."""

    def __init__(self, name, label, kind, default=None, unit="", when=None, choices=None, tip=""):
        self.name, self.label, self.kind, self.default = name, label, kind, default
        self.unit, self.when, self.choices, self.tip = unit, when, choices, tip


TYPES = {"number": "App::PropertyFloat", "text": "App::PropertyString", "choice": "App::PropertyEnumeration",
         "any part": "App::PropertyLinkGlobal", "yes": "App::PropertyBool", "vector": "App::PropertyVector", "part": "App::PropertyLinkGlobal",
         "joint": "App::PropertyLinkGlobal", "parameter": "App::PropertyString", "result": "App::PropertyString"}
SPEED, ACCELERATION = ("deg/s", "mm/s"), ("deg/s²", "mm/s²")
FORMULA_TIP = ("A formula of time (s), such as 30*sin(2*pi*time), 90*time^2 or step(time, 0, 0, 1, 90): sin, cos, tan, "
               "asin, acos, atan, exp, log, sqrt, abs, pi, step and step5 (time, start, value, end, value)")

DISTRIBUTIONS = ["Normal", "Uniform"]
DISTRIBUTION_TIP = "Normal: the tolerance is three standard deviations. Uniform: every value within it is as likely"

ELEMENTS = {
    "Link": ("Link", "The mass of a part, in place of what its solids and material give", [
        Field("Part", "Part", "part"),
        Field("Source", "Mass from", "choice", choices=["Density", "Mass Properties"]),
        Field("Density", "Density", "number", 0.0, "kg/m³", ("Source", ("Density",))),
        Field("Mass", "Mass", "number", 0.0, "kg", ("Source", ("Mass Properties",))),
        Field("Center", "Centre of mass", "vector", None, "mm", ("Source", ("Mass Properties",)),
              tip="In the assembly's coordinates, as the assembly is drawn"),
        Field("Inertia", "Inertia Ixx, Iyy, Izz", "vector", None, "kg mm²", ("Source", ("Mass Properties",)),
              tip="About the centre of mass, along the assembly's axes"),
        Field("InertiaProducts", "Products Ixy, Ixz, Iyz", "vector", None, "kg mm²", ("Source", ("Mass Properties",)),
              tip="The off-diagonal elements of the inertia matrix (minus the integral of x y dm)")]),
    "Driver": ("Driver", "Move a joint in a prescribed way; the result gives the torque or force it needs", [
        Field("Joint", "Joint", "joint"),
        Field("Along", "Motion", "choice", choices=ALONG, tip="Only a cylindrical joint has a choice"),
        Field("Profile", "Profile", "choice", choices=PROFILES),
        Field("Displacement", "Initial displacement", "number", 0.0, ("deg", "mm"),
              ("Profile", ("Constant", "Harmonic", "Step")), tip="From the position the assembly is drawn in"),
        Field("Velocity", "Velocity", "number", 0.0, SPEED, ("Profile", ("Constant",))),
        Field("Acceleration", "Acceleration", "number", 0.0, ACCELERATION, ("Profile", ("Constant",))),
        Field("Amplitude", "Amplitude", "number", 0.0, ("deg", "mm"), ("Profile", ("Harmonic",))),
        Field("Frequency", "Frequency", "number", 1.0, "Hz", ("Profile", ("Harmonic",))),
        Field("Phase", "Phase", "number", 0.0, "deg", ("Profile", ("Harmonic",))),
        Field("Final", "Final displacement", "number", 0.0, ("deg", "mm"), ("Profile", ("Step",))),
        Field("Begin", "Begins at", "number", 0.0, "s", ("Profile", ("Step",))),
        Field("End", "Ends at", "number", 1.0, "s", ("Profile", ("Step",)),
              tip="A smooth step: velocity and acceleration are zero at both ends"),
        Field("Formula", "Displacement", "text", "", ("deg", "mm"), ("Profile", ("Function",)), tip=FORMULA_TIP)]),
    "JointProperties": ("Joint Properties", "How a joint starts, and what resists it", [
        Field("Joint", "Joint", "joint"),
        Field("Along", "Motion", "choice", choices=ALONG, tip="Only a cylindrical joint has a choice"),
        Field("InitialVelocity", "Initial velocity", "number", 0.0, SPEED),
        Field("Friction", "Friction", "number", 0.0, ("N m", "N"),
              tip="A constant torque or force against the motion, whatever load the joint carries"),
        Field("Transition", "Full friction above", "number", 1.0, SPEED,
              tip="Friction grows smoothly up to this speed; below it a joint creeps instead of sticking"),
        Field("Viscous", "Viscous friction", "number", 0.0, ("N m s/rad", "N s/m"))]),
    "Spring": ("Spring and Damper", "Between two parts, along a line or about a joint", [
        Field("Attach", "Attached to", "choice", choices=["Joint", "Two Points"]),
        Field("Joint", "Joint", "joint", when=("Attach", ("Joint",))),
        Field("Along", "Motion", "choice", choices=ALONG, when=("Attach", ("Joint",))),
        Field("Part", "Part 1", "part", when=("Attach", ("Two Points",))),
        Field("Point", "Point 1", "vector", None, "mm", ("Attach", ("Two Points",))),
        Field("Part2", "Part 2", "part", when=("Attach", ("Two Points",))),
        Field("Point2", "Point 2", "vector", None, "mm", ("Attach", ("Two Points",))),
        Field("Stiffness", "Stiffness", "number", 0.0, ("N m/rad", "N/mm")),
        Field("Damping", "Damping", "number", 0.0, ("N m s/rad", "N s/mm")),
        Field("FreeAsDrawn", "Relaxed as drawn", "yes", True),
        Field("Free", "Relaxed position", "number", 0.0, ("deg", "mm"), ("FreeAsDrawn", (False,)),
              tip="The joint's angle or displacement, or the length between the points, without load")]),
    "Force": ("Force", "A force on a part, at a point", [
        Field("Part", "Part", "part"),
        Field("Point", "Point", "vector", None, "mm", tip="Where the assembly is drawn; it moves with the part"),
        Field("Direction", "Direction", "vector", (0, 0, 1)),
        Field("Follows", "Turns with the part", "yes", False),
        Field("Formula", "Size", "text", "10", "N", tip=FORMULA_TIP)]),
    "Torque": ("Torque", "A torque on a part or in a joint", [
        Field("Attach", "Acts on", "choice", choices=["Joint", "Part"]),
        Field("Joint", "Joint", "joint", when=("Attach", ("Joint",))),
        Field("Along", "Motion", "choice", choices=ALONG, when=("Attach", ("Joint",)),
              tip="In a sliding joint it is a force"),
        Field("Part", "Part", "part", when=("Attach", ("Part",))),
        Field("Direction", "Axis", "vector", (0, 0, 1), when=("Attach", ("Part",))),
        Field("Follows", "Turns with the part", "yes", False, when=("Attach", ("Part",))),
        Field("Formula", "Size", "text", "1", ("N m", "N"), tip=FORMULA_TIP)]),
    "Robot": ("Robot Tool", "The point of an arm that is positioned, and which way it works", [
        Field("Part", "Part", "part", tip="The last part of the arm: a flange, gripper or tool"),
        Field("Point", "Tool point", "vector", None, "mm", tip="Where the assembly is drawn"),
        Field("Direction", "Tool direction", "vector", (0, 0, 1), tip="The way the tool approaches: its Z axis"),
        Field("Side", "Side direction", "vector", (1, 0, 0), tip="The tool's X axis; only its part across the tool counts"),
        Field("JointSpeed", "Largest turning speed", "number", 0.0, "deg/s", tip="Of every joint that turns; 0: no limit"),
        Field("SlideSpeed", "Largest sliding speed", "number", 0.0, "mm/s", tip="Of every joint that slides; 0: no limit")]),
    "RobotMove": ("Robot Move", "The arm goes to a position, from where the move before left it", [
        Field("Motion", "Motion", "choice", choices=["Point to Point", "Straight Line"],
              tip="Point to Point turns all joints together; Straight Line moves the tool's point along a line"),
        Field("Orientation", "Tool direction", "choice", choices=["Turns Evenly", "Free"],
              when=("Motion", ("Straight Line",)), tip="Free: for arms with fewer than six joints"),
        Field("Begin", "Begins at", "number", 0.0, "s"),
        Field("Duration", "Duration", "number", 1.0, "s", tip="0: the shortest that the Robot Tool's largest speeds allow"),
        Field("Target", "Joint positions", "text", "", "", tip="Degrees or mm, from the ground to the tool, with commas "
              "between them. Robot Position fills them in")]),
    "LengthTolerance": ("Length Tolerance", "How far the distance between two joints of a part may be from its size", [
        Field("Joint", "From joint", "joint"),
        Field("Joint2", "To joint", "joint"),
        Field("Plus", "Upper deviation", "number", 0.05, "mm"),
        Field("Minus", "Below nominal", "number", 0.05, "mm", tip="How far the lower limit lies below the size, as in a "
              "Tolerance Stackup"),
        Field("Distribution", "Distribution", "choice", choices=DISTRIBUTIONS, tip=DISTRIBUTION_TIP)]),
    "JointTolerance": ("Joint Tolerance", "The play in a joint, and how far its axis may be from its place on each part", [
        Field("Joint", "Joint", "joint"),
        Field("Clearance", "Largest play", "number", 0.0, "mm", tip="The largest hole's diameter less the smallest pin's. "
              "The pin can lie anywhere in the hole"),
        Field("BearingLength", "Bearing length", "number", 0.0, "mm", tip="The play then also lets the pin tilt; 0: it does "
              "not"),
        Field("Position1", "Place on part 1: zone Ø", "number", 0.0, "mm"),
        Field("Position2", "Place on part 2: zone Ø", "number", 0.0, "mm"),
        Field("Setting", "Error of its position ±", "number", 0.0, ("deg", "mm"), tip="Of a joint that is driven or held: "
              "the drive's or stop's own error"),
        Field("Distribution", "Distribution", "choice", choices=DISTRIBUTIONS, tip=DISTRIBUTION_TIP + ". Play is always "
              "uniform over the circle")]),
    "Accuracy": ("Accuracy Requirement", "How accurate a point of a part, or a joint, has to be", [
        Field("Quantity", "Accuracy of", "choice", choices=["Point", "Joint"]),
        Field("Part", "Part", "part", when=("Quantity", ("Point",))),
        Field("Point", "Point", "vector", None, "mm", ("Quantity", ("Point",)), tip="Where the assembly is drawn"),
        Field("Measured", "Measured", "choice", choices=["Any Direction", "Along Direction"], when=("Quantity", ("Point",))),
        Field("Direction", "Direction", "vector", (1, 0, 0), when=("Measured", ("Along Direction",))),
        Field("Joint", "Joint", "joint", when=("Quantity", ("Joint",))),
        Field("LargestError", "Largest error allowed", "number", 0.0, ("deg", "mm"), tip="0: none given"),
        Field("Position", "Position", "choice", choices=["As Drawn", "Over the Motion"],
              tip="Over the Motion looks for the worst position of the solved motion"),
        Field("UsePMI", "Use the parts' PMI", "yes", True, tip="Distances, positions, orientations and sizes at the joints"),
        Field("Samples", "Simulated assemblies", "number", 100000.0)]),
    "DesignVariable": ("Variable", "A dimension or setting that Optimize may change", [
        Field("Parameter", "Parameter", "parameter", "", tip="A spreadsheet's alias, a sketch's named dimension, a feature's "
              "length or angle, or a number of the Solution's drivers, springs and loads. Type to search"),
        Field("Lower", "Lower limit", "number", 0.0, "@parameter"),
        Field("Upper", "Upper limit", "number", 0.0, "@parameter"),
        Field("Step", "Multiples of", "number", 0.0, "@parameter", tip="The sizes there are, such as 5 mm; 0: any")]),
    "DesignGoal": ("Goal", "What Optimize aims at, or has to keep to", [
        Field("Aim", "Goal", "choice", choices=["Minimize", "Maximize", "At Most", "At Least"],
              tip="One goal is minimized or maximized; the others are limits"),
        Field("Quantity", "Of", "choice", choices=["Mass", "Volume", "Space of the Motion", "Motion Result",
                                                   "Clearance over Motion", "Volume Claims"],
              tip="Space of the Motion: the box around all parts over the whole motion. Volume Claims: the room the parts "
              "keep to where they may not be; negative: how deep they are in there"),
        Field("Part", "Part", "any part", when=("Quantity", ("Mass", "Volume"))),
        Field("Result", "Result", "result", "", when=("Quantity", ("Motion Result",))),
        Field("Measure", "Its", "choice", choices=["Largest Size", "Largest", "Smallest", "Range", "Final", "RMS", "Mean"],
              when=("Quantity", ("Motion Result",)), tip="Largest Size: whatever its sign; RMS: the root of the mean square"),
        Field("Limit", "Limit", "number", 0.0, "@goal", ("Aim", ("At Most", "At Least")))]),
}


ROBOT = ("Robot", "RobotMove")
ACCURACY = ("LengthTolerance", "JointTolerance", "Accuracy")
OPTIMIZE = ("DesignVariable", "DesignGoal")


def _prop(obj, kind, name, group, doc="", value=None):
    if name not in obj.PropertiesList:
        obj.addProperty(kind, name, group, doc)
        if value is not None:
            setattr(obj, name, value)


class ElementFeature:
    """A driver, load or mass in a Solution. Its kind is a key of ELEMENTS."""

    def __init__(self, obj, kind):
        self.kind = kind
        obj.Proxy = self
        self.setup(obj)

    def setup(self, obj):
        title, _tip, fields = ELEMENTS[self.kind]
        for f in fields:
            if f.name in obj.PropertiesList:
                continue
            unit = " or ".join(f.unit) if isinstance(f.unit, tuple) else f.unit
            obj.addProperty(TYPES[f.kind], f.name, title, f.label + (f" ({unit})" if unit and unit[0] != "@" else ""))
            if f.kind == "choice":
                setattr(obj, f.name, f.choices)
            elif f.default is not None:
                setattr(obj, f.name, App.Vector(*f.default) if f.kind == "vector" else f.default)
        _prop(obj, "App::PropertyBool", "Active", title, "Counts in the solution", True)

    def onDocumentRestored(self, obj):
        self.setup(obj)

    def execute(self, obj):
        pass

    def dumps(self):
        return {"kind": self.kind}

    def loads(self, state):
        self.kind = (state or {}).get("kind", "Link")


class SimulationFeature:
    """A motion Solution: a group of elements with the time to simulate."""

    def __init__(self, obj):
        obj.Proxy = self
        self.setup(obj)

    def setup(self, obj):
        g = "Solution"
        _prop(obj, "App::PropertyLinkGlobal", "Assembly", g, "The assembly that moves")
        _prop(obj, "App::PropertyFloat", "Duration", g, "Simulated time in s", 1.0)
        _prop(obj, "App::PropertyInteger", "Steps", g, "Results are stored this many times", 100)
        _prop(obj, "App::PropertyVector", "Gravity", g, "In m/s², in the assembly's coordinates",
              App.Vector(0, 0, -9.80665))
        _prop(obj, "App::PropertyFloat", "Tolerance", g, "Relative tolerance of the integration", 1e-8)
        _prop(obj, "App::PropertyFile", "ModelFile", g, "An edited copy of the exported Modelica model, solved in place "
              "of the generated one; empty: the generated one")
        _prop(obj, "App::PropertyString", "Status", g, "The last solution")
        _prop(obj, "App::PropertyStringList", "DesignPosition", g, "Where the parts were before a result was shown")
        obj.setEditorMode("Status", 1)
        obj.setEditorMode("DesignPosition", 2)

    def onDocumentRestored(self, obj):
        self.setup(obj)

    def execute(self, obj):
        pass

    def dumps(self):
        return None

    def loads(self, state):
        return None


def is_simulation(o):
    return isinstance(getattr(o, "Proxy", None), SimulationFeature)


def kind_of(o):
    proxy = getattr(o, "Proxy", None)
    return proxy.kind if isinstance(proxy, ElementFeature) else None


def simulations(doc):
    return [o for o in doc.Objects if is_simulation(o)] if doc else []


def simulation_of(element):
    return next((o for o in element.InList if is_simulation(o)), None)


def elements(sim):
    return [o for o in sim.Group if kind_of(o)]


def create_simulation(asm, duration=1.0, steps=100, label="Solution"):
    doc = asm.Document
    sim = doc.addObject("App::DocumentObjectGroupPython", "MotionSolution")
    SimulationFeature(sim)
    sim.Label = label
    sim.Assembly, sim.Duration, sim.Steps = asm, duration, steps
    if App.GuiUp:
        from . import motion_panels
        motion_panels.SimulationView(sim.ViewObject)
    return sim


def create_element(sim, kind, label="", **values):
    o = sim.Document.addObject("App::FeaturePython", f"Motion{kind}")
    ElementFeature(o, kind)
    for name, value in values.items():
        setattr(o, name, value)
    target = values.get("Joint") or values.get("Part")
    o.Label = label or (own_title(values) if kind in OPTIMIZE else
                        ELEMENTS[kind][0] + (f" {target.Label}" if target is not None else ""))
    if App.GuiUp:
        from . import motion_panels
        motion_panels.ElementView(o.ViewObject)
    sim.addObject(o)
    return o


def own_title(values):
    """What a Variable or a Goal is called: what it is about."""
    if "Parameter" in values:
        return f"Variable {values['Parameter']}"
    what = values.get("Quantity", "Mass")
    if what == "Motion Result":
        return f"{values.get('Result', '')}, {values.get('Measure', 'Largest Size').lower()}"
    part = values.get("Part")
    return what + (f" of {part.Label}" if part is not None and what in ("Mass", "Volume") else "")


# --------------------------------------------------------------------------
# From the document to the mechanism
# --------------------------------------------------------------------------
def vector(v, scale=1.0):
    return [v.x * scale, v.y * scale, v.z * scale]


def overrides(links):
    """{component object's Name: its own density or mass properties} from the Links, for motion_fc.read."""
    out = {}
    for e in links:
        if kind_of(e) != "Link" or not e.Active:
            continue
        if e.Part is None:
            raise MotionError(f"{e.Label} names no part.")
        if e.Part.Name in out:
            raise MotionError(f"{e.Label} is a second Link of {e.Part.Label}.")
        if e.Source == "Density":
            if e.Density <= 0:
                raise MotionError(f"{e.Label} gives {e.Part.Label} no density.")
            out[e.Part.Name] = {"density": e.Density}
        else:
            if e.Mass <= 0:
                raise MotionError(f"{e.Label} gives {e.Part.Label} no mass.")
            (a, b, c), (p, q, r) = vector(e.Inertia, 1e-6), vector(e.InertiaProducts, 1e-6)
            tensor = [[a, p, q], [p, b, r], [q, r, c]]
            _check_inertia(e.Label, tensor)
            out[e.Part.Name] = {"mass": e.Mass, "com": vector(e.Center, 1e-3), "inertia": tensor}
    return out


def _check_inertia(label, tensor):
    import numpy as np
    i1, i2, i3 = np.linalg.eigvalsh(np.array(tensor))
    if i1 < -1e-12 * max(abs(i3), 1e-30) or i1 + i2 < i3 * (1 - 1e-9):
        raise MotionError(f"{label}: no body has these moments of inertia (each principal moment is at most the sum of "
                          "the other two).")


def joint_of(e, reading, name="Joint"):
    """(index, Joint) of the joint an element names."""
    joint = getattr(e, name)
    if joint is None:
        raise MotionError(f"{e.Label} names no joint.")
    if joint.Name not in reading.joint_of:
        raise MotionError(f"{e.Label} is on {joint.Label}, which is not a moving joint of {reading.asm.Label}.")
    index = reading.joint_of[joint.Name]
    return index, reading.mechanism.joints[index]


def row_of(kind, along):
    """"rz" or "tz" for a joint kind of the core and the element's choice, or None when it cannot."""
    options = {"revolute": ("rz",), "slider": ("tz",), "cylindrical": ("rz", "tz"), "planar": ("rz",)}.get(kind, ())
    wanted = {"Automatic": options[0] if options else None, "Rotation": "rz", "Translation": "tz"}[along]
    return wanted if wanted in options else None


def _row(e, joint):
    row = row_of(joint.kind, e.Along)
    if row is None:
        raise MotionError(f"{e.Label}: {joint.label} is a {motion_fc.NATIVE[joint.kind]} joint, which has no "
                          f"{'single axis to act on' if e.Along == 'Automatic' else e.Along.lower() + ' to act on'}.")
    return row


def _formula(e, text, scale=""):
    try:
        Function(text)                                       # so that a refusal quotes what was typed
        return Function(f"({text}){scale}")
    except MotionError as exc:
        raise MotionError(f"{e.Label}: {exc}") from None


def driver_text(e):
    """The displacement of a Driver as a formula, in degrees or mm."""
    n = lambda x: repr(float(x))
    if e.Profile == "Constant":
        return f"{n(e.Displacement)} + {n(e.Velocity)}*time + {n(e.Acceleration / 2)}*time^2"
    if e.Profile == "Harmonic":
        return (f"{n(e.Displacement)} + {n(e.Amplitude)}*sin({n(2 * math.pi * e.Frequency)}*time + "
                f"{n(math.radians(e.Phase))})")
    if e.Profile == "Step":
        if e.End <= e.Begin:
            raise MotionError(f"{e.Label}: the step ends before it begins.")
        return f"step5(time, {n(e.Begin)}, {n(e.Displacement)}, {n(e.End)}, {n(e.Final)})"
    if not e.Formula.strip():
        raise MotionError(f"{e.Label} has no formula.")
    return e.Formula


def part_link(e, name, reading, ground=False):
    obj = getattr(e, name)
    if obj is None:
        raise MotionError(f"{e.Label} names no part.")
    link = reading.link_containing(obj)
    if link is None:
        raise MotionError(f"{e.Label} is on {obj.Label}, which is not a part of {reading.asm.Label}.")
    if link == 0 and not ground:
        raise MotionError(f"{e.Label} acts on {obj.Label}, which is fixed to the ground.")
    return link


SI = {"rz": "*pi/180", "tz": "*0.001"}
TO_SI = {"rz": math.pi / 180, "tz": 0.001}


def validate(element, reading):
    """Raise a MotionError when ``element`` by itself cannot be used."""
    trial = copy.copy(reading)
    trial.mechanism = copy.deepcopy(reading.mechanism)
    if kind_of(element) in ACCURACY:
        from . import tolerance_fc
        return tolerance_fc.check(element, trial)
    if kind_of(element) in OPTIMIZE:
        from . import optimize_fc
        return optimize_fc.check(element, trial)
    overrides([element])
    sim = simulation_of(element)
    together = kind_of(element) in ROBOT and sim is not None     # the moves depend on the tool and on each other
    apply([e for e in elements(sim) if kind_of(e) in ROBOT] if together else [element], trial)


def apply(elements, reading):
    """Put the elements of a Solution on ``reading.mechanism``."""
    m = reading.mechanism
    taken, names, moves = {}, set(), []
    for e in elements:
        if not e.Active:
            continue
        kind = kind_of(e)
        name = e.Label
        if name in names and kind != "Link":
            name = f"{e.Label} ({e.Name})"
        names.add(name)
        if kind == "Driver":
            index, j = joint_of(e, reading)
            row = _row(e, j)
            if row in j.driver:
                raise MotionError(f"{taken[index, row]} and {e.Label} both drive {j.label}.")
            taken[index, row] = e.Label
            j.driver[row] = _formula(e, driver_text(e), SI[row])
        elif kind == "JointProperties":
            _index, j = joint_of(e, reading)
            row = _row(e, j)
            if e.InitialVelocity:
                j.speed[row] = e.InitialVelocity * TO_SI[row]
            if e.Friction < 0 or e.Viscous < 0 or e.Transition <= 0:
                raise MotionError(f"{e.Label}: friction cannot be negative, and the speed of full friction must be positive.")
            if e.Friction or e.Viscous:
                j.loads.append(JointLoad(name, "friction", row, coulomb=e.Friction, damping=e.Viscous,
                                         transition=e.Transition * TO_SI[row]))
        elif kind == "Spring":
            if e.Stiffness < 0 or e.Damping < 0:
                raise MotionError(f"{e.Label}: stiffness and damping cannot be negative.")
            if e.Attach == "Joint":
                _index, j = joint_of(e, reading)
                row = _row(e, j)
                scale = 1000.0 if row == "tz" else 1.0       # N/mm and N s/mm
                free = j.zero[row] if e.FreeAsDrawn else e.Free * TO_SI[row]
                j.loads.append(JointLoad(name, "spring", row, e.Stiffness * scale, e.Damping * scale, free))
            else:
                ends = [part_link(e, n, reading, ground=True) for n in ("Part", "Part2")]
                if ends[0] == ends[1]:
                    raise MotionError(f"{e.Label} connects two points of the same rigid body.")
                m.springs.append(LineSpring(name, *ends, vector(e.Point, 1e-3), vector(e.Point2, 1e-3),
                                            e.Stiffness * 1000, e.Damping * 1000,
                                            None if e.FreeAsDrawn else e.Free * 1e-3))
        elif kind == "Force":
            m.point_loads.append(PointLoad(name, "force", part_link(e, "Part", reading), vector(e.Point, 1e-3),
                                           vector(e.Direction), _formula(e, e.Formula), e.Follows))
        elif kind == "Torque":
            if e.Attach == "Joint":
                _index, j = joint_of(e, reading)
                j.loads.append(JointLoad(name, "torque", _row(e, j), function=_formula(e, e.Formula)))
            else:
                link = part_link(e, "Part", reading)
                m.point_loads.append(PointLoad(name, "torque", link, m.links[link].com, vector(e.Direction),
                                               _formula(e, e.Formula), e.Follows))
        elif kind in twin_doc.KINDS:
            twin_doc.apply(e, reading, name)
        elif kind == "RobotMove":
            moves.append(e)
        elif kind == "Robot":
            from . import robot_fc
            robot_fc.speeds(e, robot_fc.robot(e, reading))   # what it refuses, it refuses here
    if moves:
        from . import robot_fc
        robot, planned = robot_fc.plan(robot_fc.tool_of(simulation_of(moves[0])), moves, reading)
        robot_fc.drive(planned, robot, reading, taken)
        reading.moves = planned
    for e in elements:
        if e.Active and kind_of(e) == "JointProperties" and e.InitialVelocity:
            _index, j = joint_of(e, reading)
            if _row(e, j) in j.driver:
                raise MotionError(f"{e.Label}: {j.label} is driven, so its driver sets its initial velocity.")
    twin_doc.check(reading)
    return reading


def read(sim):
    """The Reading of a simulation's assembly with its elements on it."""
    if sim.Assembly is None:
        raise MotionError(f"{sim.Label} has no assembly.")
    to_design(sim)
    if sim.Duration <= 0 or sim.Steps < 1 or not 1e-14 <= sim.Tolerance <= 1e-2:
        raise MotionError(f"{sim.Label}: the duration and the number of steps must be positive, and the tolerance between "
                          "1e-14 and 0.01.")
    own = elements(sim)
    return apply(own, motion_fc.read(sim.Assembly, vector(sim.Gravity), overrides(own)))


def source_text(sim, model):
    """An edited model in place of the generated one, or None."""
    if not sim.ModelFile:
        return None
    try:
        with open(sim.ModelFile, encoding="utf-8-sig") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as exc:
        raise MotionError(f"{sim.Label}: the edited model cannot be read: {exc}") from None
    import re
    if not re.search(rf"^\s*model\s+{re.escape(model.name)}\b", text, re.M):
        raise MotionError(f"{sim.ModelFile} has no model {model.name}. Export the model again and edit that copy.")
    return text


# --------------------------------------------------------------------------
# The design position, kept in the document while a result is shown
# --------------------------------------------------------------------------
def alive(sim):
    """Whether the Solution still exists: it can be deleted, or its document closed, while a dialog shows it."""
    try:
        return sim.Document.getObject(sim.Name) is not None
    except (ReferenceError, AttributeError, TypeError):
        return False


def remember(sim, reading):
    """Note where the parts are drawn, so that a document saved while it shows a result can still go back. Without a
    note they are there now."""
    if not sim.DesignPosition:
        sim.DesignPosition = [json.dumps([c.obj.Name, list(c.obj.Placement.Base), list(c.obj.Placement.Rotation.Q)])
                              for c in reading.parts]


def show(sim, reading, pose, settle=False):
    """Put the parts where ``pose`` has them, noting first where they are drawn: another command may have put them
    back since the last time. False when the Solution or its parts are gone."""
    try:
        if not alive(sim):
            return False
        remember(sim, reading)
        reading.show(pose, settle=settle)
        return True
    except ReferenceError:
        return False


def leave(sim, reading):
    """The end of showing a result: every part that still exists back where it is drawn."""
    try:
        if alive(sim):
            restore(sim)
        else:
            reading.restore()
    except ReferenceError:                                   # the document was closed
        pass


def to_design(sim):
    """The parts of a Solution's assembly back where they are drawn, whichever Solution moved them."""
    for other in simulations(sim.Document):
        if other.Assembly is not None and other.Assembly == sim.Assembly:
            restore(other)


def restore(sim):
    """Every part back where it was drawn; True when something moved."""
    if not sim.DesignPosition:
        return False
    names = {c.obj.Name: c.obj for c in motion_fc.components(sim.Assembly)} if sim.Assembly else {}
    places = {}
    for line in sim.DesignPosition:
        name, base, turn = json.loads(line)
        places[name] = App.Placement(App.Vector(*base), App.Rotation(*turn))

    def put():
        for name, place in places.items():
            if name in names and not names[name].Placement.isSame(place, 0.0):
                names[name].Placement = place
    put()
    sim.Document.recompute()
    put()                                                    # the assembly may solve itself as it recomputes
    sim.DesignPosition = []
    return True


from . import twin_doc  # noqa: E402  (motors and sensors: they need what is above)

ELEMENTS.update(twin_doc.ELEMENTS)
