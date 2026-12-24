# SPDX-License-Identifier: LGPL-2.1-or-later
"""A Mechanism as a Modelica model of Modelica.Mechanics.MultiBody components (no FreeCAD, no JModelica).

The model is meant to be read and edited: one Body for each link, one Revolute or Prismatic for each
motion of a joint, and between them FixedTranslations with the distances. All frames are parallel to
the assembly's coordinate system at the design pose, so every vector in the model is in assembly
coordinates (in metres) and every joint angle starts from the pose the assembly was drawn in. A link's
frame sits at the joint that connects it towards the ground.

A closed loop is closed by a LoopClosure, a small model written into the file. It holds only as many
constraints as are independent: a planar linkage of revolute joints needs two there, not five.

``generate`` also returns the names of the variables that hold the results and the values of all
parameters. Two mechanisms with the same ``structure`` differ in those values only, so one compiled
model serves both.
"""

from __future__ import annotations

import re

import numpy as np

from .motion_core import Joint, Link, Mechanism, MotionError, Path, number

MB = "Modelica.Mechanics.MultiBody"
KEYWORDS = set("""algorithm and annotation assert block break class connect connector constant constrainedby der
discrete each else elseif elsewhen encapsulated end enumeration equation expandable extends external false final flow
for function if import impure in initial inner input loop model not operator or outer output package parameter partial
protected public pure record redeclare replaceable return stream then true type when while within time world""".split())

LIBRARIES = {"modelica", "modelicaservices", "complex"}      # a model of that name would hide the library

LOOP_CLOSURE = f'''
  model LoopClosure "Closes a loop: the marked relative motions of the two frames are zero, the others carry no load"
    extends {MB}.Interfaces.PartialTwoFrames;
    parameter Boolean locked[6] "Along the joint frame's x, y and z, and about x, y and z";
    parameter Real ex[3], ey[3], ez[3] "Axes of the joint frame, the same in frame_a and frame_b";
    Modelica.SIunits.Force f[3] "Force that side 1 puts on side 2, along the joint frame's axes";
    Modelica.SIunits.Torque t[3] "Torque that side 1 puts on side 2, about the joint frame's axes";
  protected
    Modelica.SIunits.Position r[3] "From frame_a to frame_b, resolved in frame_a";
    {MB}.Frames.Orientation R "From frame_a to frame_b";
  equation
    r = {MB}.Frames.resolve2(frame_a.R, frame_b.r_0 - frame_a.r_0);
    R = {MB}.Frames.relativeRotation(frame_a.R, frame_b.R);
    if locked[1] then 0 = ex * r; else f[1] = 0; end if;
    if locked[2] then 0 = ey * r; else f[2] = 0; end if;
    if locked[3] then 0 = ez * r; else f[3] = 0; end if;
    if locked[4] then 0 = ey * {MB}.Frames.resolve1(R, ez); else t[1] = 0; end if;
    if locked[5] then 0 = ex * {MB}.Frames.resolve1(R, ez); else t[2] = 0; end if;
    if locked[6] then 0 = ey * {MB}.Frames.resolve1(R, ex); else t[3] = 0; end if;
    frame_a.f = f[1] * ex + f[2] * ey + f[3] * ez;
    frame_a.t = t[1] * ex + t[2] * ey + t[3] * ez + cross(r, frame_a.f);
    zeros(3) = frame_b.f + {MB}.Frames.resolve2(R, frame_a.f);
    zeros(3) = frame_b.t + {MB}.Frames.resolve2(R, t[1] * ex + t[2] * ey + t[3] * ez);
  end LoopClosure;
'''

PATH = '''
  function along "Value (order 0), rate (1) or acceleration (2) of a path: polynomials of degree five through its knots"
    input Real t, knots[:], q[size(knots, 1)], qd[size(knots, 1)], qdd[size(knots, 1)];
    input Integer order;
    output Real y;
  protected
    Integer k = 1;
    Real h, x, c[6], d, e, f;
  algorithm
    while k < size(knots, 1) - 1 and t >= knots[k + 1] loop
      k := k + 1;
    end while;
    h := knots[k + 1] - knots[k];
    x := min(1, max(0, (t - knots[k]) / h));
    d := q[k + 1] - q[k] - qd[k] * h - qdd[k] * h * h / 2;
    e := (qd[k + 1] - qd[k]) * h - qdd[k] * h * h;
    f := (qdd[k + 1] - qdd[k]) * h * h;
    c := {q[k], qd[k] * h, qdd[k] * h * h / 2, 10 * d - 4 * e + f / 2, -15 * d + 7 * e - f, 6 * d - 3 * e + f / 2};
    if order == 0 then
      y := c[1] + x * (c[2] + x * (c[3] + x * (c[4] + x * (c[5] + x * c[6]))));
    elseif t < knots[1] or t > knots[size(knots, 1)] then
      y := 0;
    elseif order == 1 then
      y := (c[2] + x * (2 * c[3] + x * (3 * c[4] + x * (4 * c[5] + x * 5 * c[6])))) / h;
    else
      y := (2 * c[3] + x * (6 * c[4] + x * (12 * c[5] + x * 20 * c[6]))) / (h * h);
    end if;
  end along;
'''

FRICTION = '''
  model {name} "Coulomb friction reached smoothly around zero speed, plus viscous friction"
    extends Modelica.Mechanics.{domain}.Interfaces.PartialCompliant;
    parameter Real coulomb = 0, viscous = 0, transition = 0.01 "Speed at which 76 % of the Coulomb friction acts";
    Real speed = der({rel});
  equation
    {effort} = coulomb * tanh(speed / transition) + viscous * speed;
  end {name};
'''

END_STOP = '''
  model {name} "End stops: a stiff spring beyond each limit, with damping that grows with the depth"
    extends Modelica.Mechanics.{domain}.Interfaces.PartialCompliant;
    parameter Real low, high, stiffness, damping = 0 "Damping as a fraction of the spring per unit of speed";
    Real speed = der({rel});
  equation
    {effort} = noEvent(if {rel} > high then max(0, stiffness * ({rel} - high) * (1 + damping * speed))
                  else if {rel} < low then min(0, stiffness * ({rel} - low) * (1 - damping * speed)) else 0);
  end {name};
'''

DOMAIN = {"rz": {"domain": "Rotational", "rel": "phi_rel", "effort": "tau"},
          "tz": {"domain": "Translational", "rel": "s_rel", "effort": "f"}}


def identifier(text, used):
    """A Modelica name like ``text`` that is not in ``used`` (and adds it)."""
    name = re.sub(r"[^A-Za-z0-9_]+", "_", str(text)).strip("_") or "x"
    if name[0].isdigit():
        name = "n" + name
    if name in KEYWORDS:
        name += "_"
    base, k = name, 2
    while name.lower() in used:
        name, k = f"{base}_{k}", k + 1
    used.add(name.lower())
    return name


def quoted(text):
    return '"' + re.sub(r"\s+", " ", str(text)).replace("\\", "\\\\").replace('"', '\\"') + '"'


class Model:
    """Modelica source and how to read its results. ``mechanism`` is the one it was made from, possibly with links
    added; ``tree`` its spanning tree."""

    def __init__(self):
        self.name = ""
        self.text = ""
        self.structure = ""                                  # the text with its parameter values left out
        self.parameters = {}                                 # name -> value, all that can be set before a run
        self.links = []                                      # per link: {"r": 3 names, "T": 9 names, ...}; None: ground
        self.joints = []                                     # per joint: {"rz": name, ...}
        self.reactions = []                                  # per joint: (force names, torque names, kind of frame)
        # (variable, sign) of the torque or force put on side 2 of the joint: a flange's own is the one put on the source
        self.drives = {}                                     # by (joint index, row)
        self.loads = {}                                      # by the load's name, with its unit
        self.inputs = {}                                     # live: input's name -> (drive, its variable), or None
        self.drive_names = {}                                # drive's name -> its component
        self.origins = []                                    # per link: its frame's origin at the design pose
        self.mechanism = None
        self.tree = None

    @property
    def outputs(self):
        """Every variable the results are read from, each once."""
        names = []
        for link in self.links:
            if link:
                names += [n for key in ("r", "T", "v", "w", "a", "z") for n in link[key]]
        for joint in self.joints:
            names += [joint[k] for k in sorted(joint)]
        for force, torque, _frame in self.reactions:
            names += list(force) + list(torque)
        names += [entry[0] for entry in (*self.drives.values(), *self.loads.values())]
        return list(dict.fromkeys(names))


def _with_split_links(mechanism):
    """A joint that closes a loop has no coordinate in the model for a driver, load or limit to act on. Give it
    one: the joint goes to a massless copy of its link and the loop is closed by fixing the copy to the link."""
    while True:
        tree = mechanism.tree()
        acting = [i for i in tree.loops if _acts(mechanism.joints[i])]
        if not acting:
            return mechanism, tree
        joint = mechanism.joints[acting[0]]
        links = list(mechanism.links)
        old, half = joint.b, len(links)
        links.append(Link(f"{joint.name}_side", f"Side of {joint.label}", com=links[old].com))
        joints = [j for j in mechanism.joints if j.kind != "free"]
        where = joints.index(joint)
        moved = Joint(joint.name, joint.kind, joint.a, half, joint.point_a, joint.axes_a, joint.label, joint.zero,
                      joint.limits)
        moved.point_b, moved.axes_b = joint.point_b.copy(), joint.axes_b.copy()
        moved.driver, moved.speed, moved.loads = joint.driver, joint.speed, joint.loads
        joints[where] = moved
        joints.append(Joint(f"{joint.name}_closure", "fixed", half, old, joint.point_b, joint.axes_b,
                            f"Closure at {joint.label}"))
        new = Mechanism(links, joints, mechanism.gravity, mechanism.name)
        new.point_loads, new.springs, new.notes = mechanism.point_loads, mechanism.springs, mechanism.notes
        new.centre, new.size = mechanism.centre, mechanism.size
        mechanism = new


def _acts(joint):
    return bool(joint.driver or joint.loads or joint.speed or any(v != (None, None) for v in joint.limits.values()))


def generate(mechanism, name="", stop_stiffness=None, stop_damping=1.0, source="", start=None, adjustable=False,
             live=False):
    """The Model of ``mechanism``. ``stop_stiffness`` {"rz": N m/rad, "tz": N/m} for the joint limits;
    ``start`` is the pose at time 0 (default: the one the drivers ask for). ``adjustable``: distances are
    parameters too, for runs with other dimensions; the compiler then cannot simplify the zeros among them.
    ``live``: the drives are commanded by inputs of the model and not by their functions of time."""
    mechanism, tree = _with_split_links(mechanism)
    links, joints = mechanism.links, mechanism.joints
    for i, link in enumerate(links[1:], 1):
        if link.mass <= 0 and not link.name.endswith("_side"):
            raise MotionError(f"{link.label} has no mass. A moving link needs one.")
    model = Model()
    model.mechanism, model.tree = mechanism, tree
    used = set(KEYWORDS) | LIBRARIES | {"loopclosure", "arm", "along", "friction", "slidefriction",
                                          "endstop", "slideendstop", "dcmotor", "dcmotorslide", "stepper", "stepperslide",
                                          "servo", "servoslide", "drives_on"}
    model.name = identifier(name or mechanism.name, used)
    values = model.parameters
    declare, connect, extra = [], [], {}

    def p(parameter, value):                                 # a value that can be set without compiling again
        values[parameter] = float(value)
        return f"\x01{parameter}\x02"

    def vector(parameter, v, scale=0.0):
        v = np.where(np.abs(v) <= 1e-14 * max(scale, 1e-3), 0.0, v)
        return "{" + ", ".join(p(f"{parameter}[{k + 1}]", x) for k, x in enumerate(v)) + "}"

    def fixed(v):                                            # a direction: part of the model's structure
        digits = 10 if adjustable else 15                    # a rebuilt assembly's directions differ in the last ones
        v = np.where(np.abs(np.asarray(v, float)) < 10.0 ** -digits, 0.0, np.round(v, digits))
        return "{" + ", ".join(number(x) for x in v) + "}"

    g = float(np.linalg.norm(mechanism.gravity))
    down = mechanism.gravity / g if g else np.array([0.0, 0.0, -1.0])
    declare.append(f"  inner {MB}.World world(enableAnimation = false, g = {p('world.g', g)}, n = {fixed(down)}) "
                   '"Assembly coordinates and gravity";\n')

    # ---- where each link's frame is, and the frame connector others attach to
    names = [None] + [identifier(k.name, used) for k in links[1:]]
    label = {i: identifier(j.name, used) for i, j in enumerate(joints)}
    origin, port = [np.zeros(3)] + [None] * (len(links) - 1), ["world.frame_b"] + [""] * (len(links) - 1)
    size = mechanism.size
    model.joints = [{} for _ in joints]
    model.reactions = [([], [], "")] * len(joints)
    independent = set(tree.independent)
    dependent = {(i, row) for i, _a, _b in tree.steps for row in joints[i].free} - independent
    if start is None:
        start = driven_start(mechanism)

    def attach(link, at, what):
        """The connector at point ``at`` of a link: its frame itself, or a FixedTranslation to there."""
        offset = np.asarray(at, float) - origin[link]
        if np.abs(offset).max() <= 1e-12 * max(size, 1e-3):
            return port[link]
        arm = identifier(f"{names[link] or 'ground'}_to_{what}", used)
        declare.append(f"  Arm {arm}(r = {vector(arm + '.r', offset, size) if adjustable else fixed(offset)});")
        connect.append(f"  connect({port[link]}, {arm}.frame_a);")
        return f"{arm}.frame_b"

    def axis_joint(component, row, axes, coordinate, joint, text):
        """One Revolute or Prismatic with what acts on it. Returns its name."""
        slide, k = row[0] == "t", "xyz".index(row[1])
        var, speed, unit = ("s", "v", "Position") if slide else ("phi", "w", "Angle")
        kind = "Prismatic" if slide else "Revolute"
        key = "tz" if slide else "rz"
        acting = joint is not None and row in ("rz", "tz") and (
            row in joint.driver or any(o.row == row for o in joint.loads) or
            joint.limits.get(row, (None, None)) != (None, None))
        free_start = coordinate in independent
        at = mechanism.coordinate(joints[coordinate[0]], row, start)
        rate = joints[coordinate[0]].speed.get(row, 0.0)
        hold = "true" if free_start else "false"
        begin = number(round(at, 12))
        if adjustable:
            begin = identifier(f"{component}_start", used)
            declare.append(f"  parameter Real {begin} = {p(begin, at)};")
        declare.append(
            f"  {MB}.Joints.{kind} {component}(n = {fixed(axes[:, k])}, "
            + ("useAxisFlange = true, " if acting else "")
            + f"{var}(start = {begin}, fixed = {hold}), "
              f"{speed}(start = {number(rate)}, fixed = {hold}), animation = false) {quoted(text)};")
        if not acting:
            return component
        domain, support = DOMAIN[key]["domain"], f"{component}.support"
        if row in joint.driver:
            motor, function = identifier(f"{component}_motion", used), joint.driver[row]
            if isinstance(function, Path):
                extra["Path"] = PATH
                count = len(function.times)
                for n, column in enumerate((function.times, *function.data.T)):
                    name = f"{motor}_{('t', 'q', 'qd', 'qdd')[n]}"
                    declare.append(f"  parameter Real {name}[{count}] = {vector(name, column)};")
                declare.append(f"  Modelica.Mechanics.{domain}.Sources.Move {motor}(useSupport = true) "
                               f"{quoted('Driver of ' + joint.label)};")
                data = ", ".join(f"{motor}_{n}" for n in ("t", "q", "qd", "qdd"))
                connect.append(f"  {motor}.u = {{along(time, {data}, 0), along(time, {data}, 1), along(time, {data}, 2)}};")
            else:
                declare.append(f"  Modelica.Mechanics.{domain}.Sources.Position {motor}(exact = true, useSupport = true) "
                               f"{quoted('Driver of ' + joint.label)};")
                connect.append(f"  {motor}.{var}_ref = {function.modelica()};")
            connect.append(f"  connect({motor}.support, {support});")
            connect.append(f"  connect({motor}.flange, {component}.axis);")
            model.drives[coordinate] = (f"{motor}.flange.{'f' if slide else 'tau'}", -1)
        zero = joint.zero.get(row, 0.0)
        items = [(o.name, o.kind, o) for o in joint.loads if o.row == row]
        low, high = joint.limits.get(row, (None, None))
        if (low is not None or high is not None) and row not in joint.driver:
            items.append((f"{component}_stop", "stop", None))
        for title, what, load in items:
            c = identifier(title, used)
            if what == "spring":
                rel = "s" if slide else "phi"
                declare.append(f"  Modelica.Mechanics.{domain}.Components.SpringDamper {c}(c = "
                               f"{p(c + '.c', load.stiffness)}, d = {p(c + '.d', load.damping)}, {rel}_rel0 = "
                               f"{p(f'{c}.{rel}_rel0', load.free - zero)}, stateSelect = StateSelect.default) "
                               f"{quoted(load.label)};")
                ends = (f"{c}.flange_a", f"{c}.flange_b")
                effort = (f"{c}.flange_b.{'f' if slide else 'tau'}", -1)
            elif what == "torque":
                source_kind, value = ("Force", "f") if slide else ("Torque", "tau")
                declare.append(f"  Modelica.Mechanics.{domain}.Sources.{source_kind} {c}(useSupport = true) "
                               f"{quoted(load.label)};")
                connect.append(f"  {c}.{value} = {load.function.modelica()};")
                ends = (f"{c}.support", f"{c}.flange")
                effort = (f"{c}.{value}", 1)
            elif what == "friction":
                extra["Friction" + key] = FRICTION.format(name="Friction" if key == "rz" else "SlideFriction",
                                                          **DOMAIN[key])
                declare.append(f"  {'Friction' if key == 'rz' else 'SlideFriction'} {c}(coulomb = "
                               f"{p(c + '.coulomb', load.coulomb)}, viscous = {p(c + '.viscous', load.damping)}, "
                               f"transition = {p(c + '.transition', load.transition)}) {quoted(load.label)};")
                ends = (f"{c}.flange_a", f"{c}.flange_b")
                effort = (f"{c}.flange_b.{'f' if slide else 'tau'}", -1)
            elif what == "drive":
                definition, source_text, declaration, equations, inputs = load.write(
                    c, DOMAIN[key], p, live, lambda wanted: identifier(wanted, used))
                extra[definition] = source_text
                if not model.drive_names:
                    declare.append(f"  {'input Real drives_on(start = 0)' if live else 'parameter Real drives_on = 1'} "
                                   '"1: the drives have power";')
                    model.inputs.update({"drives_on": None} if live else {})
                declare.extend(f"  input Real {name}(start = 0);" for name in inputs)
                declare.append(f"  {declaration} {quoted(load.label)};")
                connect.extend(equations)
                model.inputs.update({name: (load, variable) for name, variable in inputs.items()})
                model.drive_names[load.name] = c
                ends, effort = (f"{c}.flange_a", f"{c}.flange_b"), (f"{c}.load", 1)
            else:
                extra["Stop" + key] = END_STOP.format(name="EndStop" if key == "rz" else "SlideEndStop", **DOMAIN[key])
                stiffness = (stop_stiffness or default_stiffness(mechanism))[key]
                strongest = max([o.strongest for _t, k, o in items if k == "drive"], default=0.0)
                if strongest and not stop_stiffness:         # a motor pushes much harder than the weight: 0.05 degrees
                    stiffness = max(stiffness, strongest / (1e-4 * mechanism.size if slide else 8.7e-4))
                declare.append(f"  {'EndStop' if key == 'rz' else 'SlideEndStop'} {c}(low = "
                               f"{p(c + '.low', (-1e6 if low is None else low) - (0 if low is None else zero))}, high = "
                               f"{p(c + '.high', (1e6 if high is None else high) - (0 if high is None else zero))}, "
                               f"stiffness = {p(c + '.stiffness', stiffness)}, damping = "
                               f"{p(c + '.damping', stop_damping)}) {quoted('Limits of ' + joint.label)};")
                ends = (f"{c}.flange_a", f"{c}.flange_b")
                effort = (f"{c}.flange_b.{'f' if slide else 'tau'}", -1)
            connect.append(f"  connect({support}, {ends[0]});")
            connect.append(f"  connect({ends[1]}, {component}.axis);")
            model.loads[load.name if load else c] = (*effort, "N" if slide else "N m")
        return component

    # ---- links and joints, from the ground outwards
    for i, parent, child in tree.steps:
        joint, me = joints[i], label[i]
        # walked from side 2 to side 1: along and about the opposite axes, in the opposite order, so that every
        # coordinate still is the motion of side 2 relative to side 1
        flip = parent != joint.a
        axes = -joint.axes_b if flip else joint.axes_a
        here, there = (joint.point_b, joint.point_a) if flip else (joint.point_a, joint.point_b)
        side = "b" if flip else "a"
        declare.append("")
        inlet = attach(parent, here, me)
        origin[child] = np.array(there, float)
        text = f"{joint.label}: {links[joint.a].label} to {links[joint.b].label}"
        if joint.kind == "fixed":
            port[child] = inlet
            force, torque = [], []
        elif joint.kind == "free":
            begin = [mechanism.coordinate(joint, r, start) for r in ("tx", "ty", "tz")]
            v = [joint.speed.get(r, 0.0) * (-1 if flip else 1) for r in ("tx", "ty", "tz", "rx", "ry", "rz")]
            hold = {(i, r) for r in joint.free} <= independent
            word = "true" if hold else "false"
            declare.append(f"  {MB}.Joints.FreeMotion {me}(r_rel_a(start = {fixed(begin)}, each fixed = {word}), "
                           f"v_rel_a(start = {fixed(v[:3])}, each fixed = {word}), angles_fixed = {word}, "
                           f"w_rel_a_fixed = {word}, w_rel_a_start = {fixed(v[3:])}, animation = false) "
                           f"{quoted(text)};")
            connect.append(f"  connect({inlet}, {me}.frame_a);")
            port[child] = f"{me}.frame_b"
            model.joints[i] = {f"t{c}": f"{me}.r_rel_a[{k + 1}]" for k, c in enumerate("xyz")}
            force = torque = []
        elif joint.kind == "ball" and not any((i, r) in dependent for r in joint.free):
            declare.append(f"  {MB}.Joints.Spherical {me}(angles_fixed = true, w_rel_a_fixed = true, "
                           f"enforceStates = true, animation = false) {quoted(text)};")
            connect.append(f"  connect({inlet}, {me}.frame_a);")
            port[child] = f"{me}.frame_b"
            force, torque = _cut(f"{me}.frame_a")
        else:
            order = joint.free if not flip else tuple(reversed(joint.free))
            first = inlet
            for row in order:
                single = len(order) == 1
                part = me if single else identifier(f"{me}_{ {'t': 'slide', 'r': 'turn'}[row[0]]}"
                                                    f"{'' if joint.kind == 'cylindrical' else '_' + row[1]}", used)
                axis_joint(part, row, axes, (i, row), joint, text)
                connect.append(f"  connect({first}, {part}.frame_a);")
                if first is inlet:
                    force, torque = _cut(f"{part}.frame_a")
                first = f"{part}.frame_b"
                model.joints[i][row] = f"{part}.{'s' if row[0] == 't' else 'phi'}"
                model.joints[i][row + "_v"] = f"{part}.{'v' if row[0] == 't' else 'w'}"
                model.joints[i][row + "_a"] = f"{part}.a"
            port[child] = first
        model.reactions[i] = (force, torque, side)
        link = links[child]
        if link.mass > 0:
            body, me = names[child], links[child]
            inertia = 0.5 * (me.inertia + me.inertia.T)
            detail = f"{me.label}: {', '.join(me.parts)}" if me.parts and me.parts != [me.label] else me.label
            terms = [("I_11", 0, 0), ("I_22", 1, 1), ("I_33", 2, 2), ("I_21", 1, 0), ("I_31", 2, 0), ("I_32", 2, 1)]
            top = max(float(np.abs(inertia).max()), 1e-300)
            declare.append(
                f"  {MB}.Parts.Body {body}(m = {p(body + '.m', me.mass)}, r_CM = "
                f"{vector(body + '.r_CM', me.com - origin[child], size)},\n    "
                + ", ".join(f"{t} = {p(f'{body}.{t}', 0.0 if abs(inertia[a, b]) < 1e-13 * top else inertia[a, b])}"
                            for t, a, b in terms)
                + f",\n    animation = false) {quoted(detail + ('; ' + me.source if me.source else ''))};")
            connect.append(f"  connect({port[child]}, {body}.frame_a);")

    # ---- loops
    for i in tree.loops:
        joint, me = joints[i], label[i]
        rows = tree.closing.get(i, ())
        extra["LoopClosure"] = LOOP_CLOSURE
        locked = ", ".join("true" if r in rows else "false" for r in ("tx", "ty", "tz", "rx", "ry", "rz"))
        declare.append("")
        a, b = attach(joint.a, joint.point_a, me), attach(joint.b, joint.point_b, me)
        ex, ey, ez = (vector(f"{me}.{n}", joint.axes_a[:, k]) if adjustable else fixed(joint.axes_a[:, k])
                      for k, n in enumerate(("ex", "ey", "ez")))
        declare.append(f"  LoopClosure {me}(locked = {{{locked}}}, ex = {ex}, ey = {ey}, ez = {ez}) "
                       + quoted(f"{joint.label}: {links[joint.a].label} to {links[joint.b].label}, closes the loop") + ";")
        connect.append(f"  connect({a}, {me}.frame_a);")
        connect.append(f"  connect({me}.frame_b, {b});")
        model.reactions[i] = ([f"{me}.f[{k}]" for k in (1, 2, 3)], [f"{me}.t[{k}]" for k in (1, 2, 3)], "joint")

    # ---- loads on links
    if mechanism.point_loads or mechanism.springs:
        declare.append("")
    for load in mechanism.point_loads:
        c = identifier(load.name, used)
        if load.link == 0:
            raise MotionError(f"{load.label} acts on the ground, which does not move.")
        frame = "frame_b" if load.follows else "world"
        kind, what = ("WorldForce", "force") if load.kind == "force" else ("WorldTorque", "torque")
        declare.append(f"  {MB}.Forces.{kind} {c}(resolveInFrame = {MB}.Types.ResolveInFrameB.{frame}, "
                       f"animation = false) {quoted(load.label)};")
        declare.append(f"  Real {c}_size = {load.function.modelica()};")
        connect.append(f"  {c}.{what} = {c}_size * {fixed(load.direction)};")
        connect.append(f"  connect({c}.frame_b, {attach(load.link, load.point, c)});")
        model.loads[load.name] = (f"{c}_size", 1, "N" if load.kind == "force" else "N m")
    for spring in mechanism.springs:
        c = identifier(spring.name, used)
        declare.append(f"  {MB}.Forces.SpringDamperParallel {c}(c = {p(c + '.c', spring.stiffness)}, d = "
                       f"{p(c + '.d', spring.damping)}, s_unstretched = {p(c + '.s_unstretched', spring.free_length)}, "
                       f"animation = false) {quoted(spring.label)};")
        connect.append(f"  connect({attach(spring.link_a, spring.point_a, c)}, {c}.frame_a);")
        connect.append(f"  connect({c}.frame_b, {attach(spring.link_b, spring.point_b, c)});")
        model.loads[spring.name] = (f"{c}.f", 1, "N")      # tension is positive

    for i, link in enumerate(links):
        if i == 0 or link.mass <= 0:
            model.links.append(None)
            continue
        body = names[i]
        model.links.append({
            "r": [f"{body}.frame_a.r_0[{k}]" for k in (1, 2, 3)],
            "T": [f"{body}.frame_a.R.T[{a},{b}]" for a in (1, 2, 3) for b in (1, 2, 3)],
            "v": [f"{body}.v_0[{k}]" for k in (1, 2, 3)], "w": [f"{body}.w_a[{k}]" for k in (1, 2, 3)],
            "a": [f"{body}.a_0[{k}]" for k in (1, 2, 3)], "z": [f"{body}.z_a[{k}]" for k in (1, 2, 3)]})
    model.origins = origin
    for joint in joints:                                     # a massless side moves with the link it is closed to
        if joint.kind == "fixed" and joint.name.endswith("_closure") and links[joint.a].name.endswith("_side"):
            model.links[joint.a], origin[joint.a] = model.links[joint.b], origin[joint.b]
    head = [f"model {model.name} {quoted(source or 'Mechanism ' + mechanism.name)}",
            "  // Written by NX-Style's Motion application. SI units, assembly coordinates; joints are at zero in the",
            "  // pose the assembly was drawn in. It needs only the Modelica Standard Library 3.2; edit it freely."]
    arm = [f"  model Arm = {MB}.Parts.FixedTranslation(animation = false, lengthDirection = {{1, 0, 0}})",
           '    "From one joint of a link to the next, without a drawing direction, which would fix r when compiling";']
    text = "\n".join(head + [part.rstrip() for part in extra.values()] + [""] + arm + declare
                     + ["", "equation"] + connect + [f"end {model.name};", ""])
    # what a compiled program depends on: neither the parameters' values nor the descriptions
    model.structure = re.sub(r'"(?:[^"\\]|\\.)*"', '""', re.sub("\x01[^\x02]*\x02", "#", text))
    model.text = re.sub("\x01([^\x02]*)\x02", lambda m: number(values[m.group(1)]), text)
    return model


def _cut(frame):
    return [f"{frame}.f[{k}]" for k in (1, 2, 3)], [f"{frame}.t[{k}]" for k in (1, 2, 3)]


def driven_start(mechanism):
    """The pose at time 0: the design pose, moved to where the drivers begin."""
    targets = {(i, row): function(0.0) for i, j in enumerate(mechanism.joints) for row, function in j.driver.items()}
    if not any(abs(v) > 0 for v in targets.values()) and mechanism.closed(_design(mechanism)):
        return _design(mechanism)
    pose, error = mechanism.solve(targets)
    if error > 1e-7:
        far = max(((j, float(np.abs(mechanism.residual(j, pose)).max())) for j in mechanism.joints if j.locks),
                  key=lambda item: item[1], default=(None, 0))
        raise MotionError("The mechanism cannot be put together at time 0 with the drivers' starting values"
                          + (f": {far[0].label} stays open." if far[0] else "."))
    return pose


def _design(mechanism):
    from .motion_core import Pose
    return Pose(len(mechanism.links))


def default_stiffness(mechanism):
    """A stiffness for end stops that is hard against the mechanism's own weight: the weight of everything at
    the mechanism's size deflects a stop by a quarter of a degree, or by 0.1 % of the size."""
    mass = sum(k.mass for k in mechanism.links) or 1.0
    force = mass * max(float(np.linalg.norm(mechanism.gravity)), 1.0)
    return {"rz": force * mechanism.size / 0.004, "tz": force / (0.001 * mechanism.size)}
