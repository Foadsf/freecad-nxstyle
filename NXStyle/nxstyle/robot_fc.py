# SPDX-License-Identifier: LGPL-2.1-or-later
"""Robot arms in a document: the tool and the moves of a Solution as a robot_core.Robot and drivers, the
reachable space as points, and URDF files with their meshes. Shown in mm and degrees, in the joints' own measure."""

import math
import os

import FreeCAD as App
import numpy as np

from . import motion_doc, motion_fc, robot_urdf
from .motion_core import MotionError, Path
from .robot_core import Robot

LINE_POINTS = 25                       # support points of a straight line: well below a micrometre on arms of a metre


def tool_axes(direction, side):
    """The tool's axes (columns) from its approach direction (z) and a side direction (x)."""
    z = np.array(direction, float)
    if np.linalg.norm(z) < 1e-9:
        raise MotionError("The tool's direction has no length.")
    z /= np.linalg.norm(z)
    x = np.array(side, float)
    x = x - z * (x @ z)
    if np.linalg.norm(x) < 1e-6:                             # along the tool itself: any other will do
        x = np.eye(3)[int(np.argmin(np.abs(z)))]
        x = x - z * (x @ z)
    x /= np.linalg.norm(x)
    return np.column_stack([x, np.cross(z, x), z])


def tool_of(sim):
    """The Robot Tool of a Solution."""
    found = [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == "Robot" and e.Active]
    if len(found) == 1:
        return found[0]
    raise MotionError(f"{sim.Label} has no Robot Tool. Say with Robotics > Robot Tool which point of the arm to position."
                      if not found else f"{sim.Label} has several Robot Tools: {', '.join(e.Label for e in found)}. "
                      "Keep one active.")


def robot(e, reading):
    """The Robot that the Robot Tool ``e`` describes on ``reading``."""
    link = motion_doc.part_link(e, "Part", reading)
    try:
        return Robot(reading.mechanism, link, motion_doc.vector(e.Point, 1e-3),
                     tool_axes(motion_doc.vector(e.Direction), motion_doc.vector(e.Side)))
    except MotionError as exc:
        raise MotionError(f"{e.Label}: {exc}") from None


def speeds(e, r):
    """The largest speed of each coordinate, SI; infinite where the Robot Tool has none."""
    if e.JointSpeed < 0 or e.SlideSpeed < 0:
        raise MotionError(f"{e.Label}: the largest speeds cannot be negative.")
    return np.where(r.slides, e.SlideSpeed / 1000 or np.inf, math.radians(e.JointSpeed) or np.inf)


def to_shown(r, q):
    """Coordinates (from the drawn pose, SI) as the joints' own degrees and mm."""
    return (np.asarray(q) + r.zero) * np.where(r.slides, 1000.0, 180 / math.pi)


def from_shown(r, values):
    return np.asarray(values, float) / np.where(r.slides, 1000.0, 180 / math.pi) - r.zero


def target(e, r):
    """The joint positions that a Robot Move goes to, SI from the drawn pose."""
    try:
        values = [float(x) for x in e.Target.replace(";", ",").split(",")]
    except ValueError:
        raise MotionError(f"{e.Label}: the joint positions must be {r.n} numbers with commas between them.") from None
    if len(values) != r.n:
        raise MotionError(f"{e.Label} gives {len(values)} joint position(s), but the arm has {r.n}: {', '.join(r.names)}.")
    return from_shown(r, values)


def plan(tool, moves, reading):
    """(Robot, [(Robot Move, its Motion)]): each move starts where the one before ended, the first one from the pose
    the assembly is drawn in."""
    r = robot(tool, reading)
    most = speeds(tool, r)
    out, now, end = [], np.zeros(r.n), None
    for e in sorted(moves, key=lambda e: e.Begin):
        if e.Begin < 0 or e.Duration < 0:
            raise MotionError(f"{e.Label}: its times cannot be negative.")
        if end is not None and e.Begin < end[1] - 1e-9:
            raise MotionError(f"{e.Label} begins at {e.Begin:g} s, before {end[0]} ends at {end[1]:g} s.")
        try:
            motion = _move(e, r, now, target(e, r), most)
        except MotionError as exc:
            raise MotionError(str(exc) if str(exc).startswith(e.Label) else f"{e.Label}: {exc}") from None
        out.append((e, motion))
        now, end = motion.q[-1], (e.Label, e.Begin + motion.time[-1])
    return r, out


def _move(e, r, start, goal, most):
    limited = np.isfinite(most).any()
    if e.Motion == "Straight Line":
        axes, point = r.tool(goal)
        over = r.beyond(goal)
        if over:
            k = min(over)
            raise MotionError(f"The end position is beyond the limit of {r.names[k]} by {r.show(k, over[k])}.")
        mode = "position" if e.Orientation == "Free" else "pose"

        def make(duration):
            motion = r.line(start, point, axes, duration, LINE_POINTS, mode)
            motion.note = motion.other_shape(goal) if mode == "pose" else ""       # Free: any joints will do
            return motion
        motion = make(e.Duration or 1.0)
    else:
        def make(duration):
            return r.point_to_point(start, goal, duration)
        if not np.abs(goal - start).max() > 1e-12:
            raise MotionError("The arm is already there.")
        motion = make(e.Duration or 1.0)
    t = np.linspace(0, motion.time[-1], 401)
    ratio = np.abs(motion.at(t, 1)).max(0) / most
    if e.Duration == 0:
        if not limited:
            raise MotionError("Give the move a duration, or the Robot Tool the joints' largest speeds.")
        return make(float(motion.time[-1] * ratio.max()) * (1 + 1e-9))      # the shape stays, the speed scales
    if ratio.max() > 1 + 1e-6:
        k = int(np.argmax(ratio))
        raise MotionError(f"{r.names[k]} would have to move at {r.show(k, most[k] * ratio[k])}/s, more than its "
                          f"{r.show(k, most[k])}/s. The move needs at least {motion.time[-1] * ratio[k]:.4g} s.")
    return motion


def drive(planned, r, reading, taken):
    """Put the moves on the mechanism's joints as drivers."""
    m = reading.mechanism
    times, data = [], []
    for e, motion in planned:
        skip = 1 if times and abs(e.Begin - times[-1]) < 1e-9 else 0
        times += list(motion.time[skip:] + e.Begin)
        data += list(np.stack([motion.q, motion.qd, motion.qdd], -1)[skip:])
    data = np.array(data)
    for k, (index, row) in enumerate(zip(r.joints, r.rows)):
        j = m.joints[index]
        if row in j.driver:
            raise MotionError(f"{taken.get((index, row), 'A driver')} and {planned[0][0].Label} both drive {j.label}.")
        j.driver[row] = Path(times, *data[:, k].T)


# --------------------------------------------------------------------------
# What a position means, in words
# --------------------------------------------------------------------------
def tool_text(r, q):
    """(x, y, z in mm, roll, pitch, yaw in degrees: about the assembly's X, then Y, then Z)."""
    axes, point = r.tool(q)
    yaw, pitch, roll = motion_fc._placement(axes, np.zeros(3)).Rotation.toEuler()
    return (*(point * 1000), roll, pitch, yaw)


def axes_from(roll, pitch, yaw):
    return motion_fc._matrix(App.Rotation(yaw, pitch, roll))


def describe(r, q, has_mass=True):
    """Everything about one position of the arm: tool, joints, Jacobian, singularity, loads."""
    unit = ["mm" if s else "deg" for s in r.slides]
    x, y, z, roll, pitch, yaw = tool_text(r, q)
    lines = [f"Tool at X {x:.4f}  Y {y:.4f}  Z {z:.4f} mm; roll {roll:.4f}  pitch {pitch:.4f}  yaw {yaw:.4f} degrees", "",
             f"{'Joint':<18} {'position':>12} {'limits':>22} " + ("holding load against gravity" if has_mass else "")]
    hold = r.torques(q) if has_mass else None
    low, high = to_shown(r, r.low), to_shown(r, r.high)
    for k, value in enumerate(to_shown(r, q)):
        ends = " to ".join("none" if not np.isfinite(v) else f"{v:.5g}" for v in (low[k], high[k]))
        lines.append(f"{r.names[k][:18]:<18} {value:>8.3f} {unit[k]:<3} {ends:>22} "
                     + (f"{hold[k]:>12.5g} {'N' if r.slides[k] else 'N m'}" if has_mass else ""))
    J = r.jacobian(q)
    lines += ["", "Jacobian: velocity of the tool's point (m/s) and its angular velocity (rad/s) per rad/s or m/s of each joint",
              " " * 6 + "".join(f"{n[:10]:>11}" for n in r.names)]
    lines += [f"{n:<6}" + "".join(f"{0.0 if abs(v) < 5e-13 else v:>11.5f}" for v in row)
              for n, row in zip(("vx", "vy", "vz", "wx", "wy", "wz"), J)]
    mode = "pose" if r.n >= 6 else "position"
    d = r.dexterity(q, mode)
    if mode == "position":
        lines += ["", "With fewer than six joints, what follows is about the tool's point only."]
    lines += ["", f"Manipulability (Yoshikawa) {d['manipulability']:.5g}; condition number {d['condition']:.4g} and smallest "
              f"singular value {d['smallest']:.4g}, with lengths divided by the arm's {r.size * 1000:.4g} mm"]
    warning = singular_text(r, q, d)
    if warning:
        lines.append(warning)
    if has_mass:
        lines += ["", "Mass matrix (kg m^2, kg m, kg)"]
        lines += [" " * 6 + "".join(f"{0.0 if abs(v) < 5e-13 else v:>11.5g}" for v in row) for row in r.mass_matrix(q)]
    if r.locked:
        lines += ["", f"Not between the ground and the tool, and taken as locked here: {', '.join(r.locked)}"]
    return "\n".join(lines)


def singular_text(r, q, d=None):
    """A warning when the arm is at or near a singular position, or an empty text."""
    d = d or r.dexterity(q, "pose" if r.n >= 6 else "position")
    if r.n < 3 or d["smallest"] > 0.02:
        return ""
    lost = d["lost"]
    word = ["X", "Y", "Z"]
    move, turn = lost[:3], lost[3:]
    if len(turn) == 0 or np.linalg.norm(move) >= np.linalg.norm(turn):
        what = f"move along {_axis_text(move, word)}"
    else:
        what = f"turn about {_axis_text(turn, word)}"
    return ("Singular position: " if d["smallest"] < 1e-6 else "Close to a singular position: ") + (
        f"the tool can{'not' if d['smallest'] < 1e-6 else ' hardly'} {what}.")


def _axis_text(v, word):
    v = v / np.linalg.norm(v)
    k = int(np.argmax(np.abs(v)))
    if abs(v[k]) > 0.999:
        return f"the assembly's {word[k]}"
    v = v * np.sign(v[k])
    return f"({v[0]:.3f}, {v[1]:.3f}, {v[2]:.3f})"


# --------------------------------------------------------------------------
# The reachable space
# --------------------------------------------------------------------------
def workspace(sim, count=20000):
    """A cloud of the tool's positions in the document, and a text about it. Returns (object, text)."""
    import Points
    tool = tool_of(sim)
    reading = motion_fc.read(sim.Assembly, masses=False)
    r = robot(tool, reading)
    points = r.workspace(count) * 1000
    doc = sim.Document
    name = f"Workspace of {tool.Label}"
    o = next((x for x in doc.Objects if x.isDerivedFrom("Points::Feature") and x.Label == name), None)
    if o is None:
        o = doc.addObject("Points::Feature", "Workspace")
        o.Label = name
        if App.GuiUp:
            o.ViewObject.PointSize = 2
            o.ViewObject.ShapeColor = (0.10, 0.45, 0.70)
    cloud = Points.Points()
    cloud.addPoints([App.Vector(*p) for p in points])
    o.Points = cloud
    o.Placement = reading.home
    first = r.c[0] * 1000
    axis = r.w[0]
    if r.slides[0]:
        far = ""
    else:
        away = points - first
        radius = np.linalg.norm(away - np.outer(away @ axis, axis), axis=1)
        far = f"\nDistance from the axis of {r.names[0]}: {radius.min():.4g} to {radius.max():.4g} mm"
    ends = "\n".join(f"{n}: {a:.5g} to {b:.5g} mm" for n, a, b in zip("XYZ", points.min(0), points.max(0)))
    free = [r.names[k] for k in range(r.n) if not r.slides[k] and not (np.isfinite(r.low[k]) and np.isfinite(r.high[k]))]
    text = (f"{count} positions of the tool, spread evenly over the ranges of {r.n} joints\n\n{ends}{far}\n\n"
            "The edges are those of the sample: the arm reaches slightly further. Collisions between parts are not "
            "considered." + (f"\nWithout limits, so taken as a full turn: {', '.join(free)}" if free else ""))
    return o, text


# --------------------------------------------------------------------------
# URDF
# --------------------------------------------------------------------------
def export_urdf(reading, path, tool=None, tolerance=0.1):
    """Write the assembly as URDF with an STL mesh per link next to it. Returns a text."""
    import MeshPart
    m = reading.mechanism
    folder = os.path.splitext(os.path.basename(path))[0] + "_meshes"
    top = {}
    if tool is not None:
        r = robot(tool, reading)
        top = {(i, row): v for i, row, v in zip(r.joints, r.rows, speeds(tool, r)) if np.isfinite(v)}
    title = reading.asm.Label
    _text, origins = robot_urdf.write(m, title)
    files, shapes = {}, {}
    for i, name in enumerate(robot_urdf.names(k.name for k in m.links)):
        found = [s for c in reading.members(i) for _o, _label, s in motion_fc.solids(c, reading.home)]
        if found:
            files[i], shapes[i] = f"{folder}/{name}.stl", found
    text, origins = robot_urdf.write(m, title, files, top)
    os.makedirs(os.path.join(os.path.dirname(path), folder), exist_ok=True)
    for i, found in shapes.items():
        import Mesh
        mesh = Mesh.Mesh()
        for s in found:
            s = s.copy()
            s.translate(App.Vector(*(-origins[i] * 1000)))
            mesh.addMesh(MeshPart.meshFromShape(Shape=s, LinearDeflection=tolerance, AngularDeflection=0.3))
        mesh.write(os.path.join(os.path.dirname(path), files[i].replace("/", os.sep)))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return (f"Wrote {path}\n\n{len(m.links) - 1} moving link(s) with mass and inertia, {len(m.joints)} joint(s), and "
            f"{len(files)} mesh(es) in {folder}. All joints are at zero as the assembly is drawn"
            + (", which is not the joints' own zero" if any(abs(j.zero[r_]) > 1e-9 for j in m.joints for r_ in j.free
                                                             if r_ in j.zero) else "") + ".")
