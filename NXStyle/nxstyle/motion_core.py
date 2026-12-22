# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mechanisms: links, joints and loads as numbers, and their kinematics (numpy, no FreeCAD, no JModelica).

A Mechanism is what an assembly says about motion, in SI units (m, kg, rad, N) and in one
coordinate system: the assembly's, at the *design pose*, the pose the assembly has when it is
read. A link's pose is the displacement from there, x = Q X + d, so at the design pose every
link has Q = 1 and d = 0 and all geometry can be written in assembly coordinates.

A joint has a frame: a point and three axes (the columns of E; z is the axis of rotation or
sliding). Its kind says which of the six relative motions tx ty tz rx ry rz along those axes it
locks. Both sides of a joint coincide at the design pose; ``point_b`` and ``axes_b`` differ from
``point_a`` and ``axes_a`` only in a mechanism with manufacturing deviations.

From the constraint Jacobian come the degrees of freedom, the redundant constraints (a planar
four-bar with four revolute joints has three), a spanning tree with the joints that close loops,
the coordinates that can be chosen freely, and the pose for given joint values.
"""

from __future__ import annotations

import ast
import math

import numpy as np

ROWS = ("tx", "ty", "tz", "rx", "ry", "rz")
LOCKS = {
    "fixed": ROWS,
    "revolute": ("tx", "ty", "tz", "rx", "ry"),
    "slider": ("tx", "ty", "rx", "ry", "rz"),
    "cylindrical": ("tx", "ty", "rx", "ry"),
    "ball": ("tx", "ty", "tz"),
    "planar": ("tz", "rx", "ry"),
    "parallel": ("rx", "ry"),
    "free": (),
}
# the coordinates of a joint that drivers, springs, friction and limits can act on
COORDINATES = {"revolute": ("rz",), "slider": ("tz",), "cylindrical": ("tz", "rz")}
RANK_TOL = 1e-7
CLOSE_TOL = 1e-10


class MotionError(ValueError):
    """A mechanism that cannot be analysed, and why; the text names the part or joint."""


# --------------------------------------------------------------------------
# Rotations
# --------------------------------------------------------------------------
def skew(v):
    return np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])


def rotation(vector):
    """The rotation matrix of a rotation vector (axis times angle)."""
    vector = np.asarray(vector, float)
    angle = float(np.linalg.norm(vector))
    k = skew(vector)
    if angle < 1e-8:
        return np.eye(3) + k + 0.5 * k @ k
    return np.eye(3) + math.sin(angle) / angle * k + (1 - math.cos(angle)) / angle ** 2 * k @ k


def rotation_vector(matrix):
    """The inverse of ``rotation``, for angles up to pi."""
    m = np.asarray(matrix, float)
    cosine = max(-1.0, min(1.0, (np.trace(m) - 1) / 2))
    v = np.array([m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]]) / 2
    sine = float(np.linalg.norm(v))
    angle = math.atan2(sine, cosine)
    if sine > 1e-9:
        return v * (angle / sine)
    if cosine > 0:
        return v
    axis = np.sqrt(np.maximum((np.diag(m) + 1) / 2, 0))        # half a turn: the axis from m = 2 a a' - 1
    k = int(np.argmax(axis))
    axis = m[:, k] + np.eye(3)[:, k]
    return math.pi * axis / np.linalg.norm(axis)


def frame_from_z(z):
    """Three orthonormal axes (columns) whose third is along z."""
    z = np.asarray(z, float) / np.linalg.norm(z)
    x = np.cross(np.eye(3)[int(np.argmin(np.abs(z)))], z)
    x /= np.linalg.norm(x)
    return np.column_stack([x, np.cross(z, x), z])


def wrap(angle):
    return math.remainder(angle, 2 * math.pi)


# --------------------------------------------------------------------------
# Functions of time, for drivers and loads
# --------------------------------------------------------------------------
class Function:
    """A function of time in the notation of NX's function manager and FreeCAD's Motion objects.

    ``expression`` may use time (or t, x), pi, + - * / ^, the usual functions and
    step(x, x0, h0, x1, h1)   from h0 to h1, cubic, as NX's STEP
    step5(x, x0, h0, x1, h1)  the same with a quintic, so the acceleration has no jumps
    shf(x, x0, a, w, phase, b)  a sin(w (x - x0) - phase) + b, simple harmonic
    ``modelica(scale)`` is the Modelica expression, ``__call__`` evaluates it."""

    SAME = {"sin": "sin", "cos": "cos", "tan": "tan", "asin": "asin", "acos": "acos", "atan": "atan",
            "atan2": "atan2", "sinh": "sinh", "cosh": "cosh", "tanh": "tanh", "exp": "exp", "log": "log",
            "log10": "log10", "sqrt": "sqrt", "abs": "abs", "min": "min", "max": "max", "arcsin": "asin",
            "arccos": "acos", "arctan": "atan"}
    COUNT = {"atan2": 2, "min": 2, "max": 2, "step": 5, "step5": 5, "shf": 6}

    def __init__(self, expression):
        self.expression = str(expression).strip()
        if not self.expression:
            raise MotionError("The function of time is empty.")
        if len(self.expression) > 4000:
            raise MotionError("The function of time is too long.")
        try:
            self._tree = ast.parse(self.expression.replace("^", "**"), mode="eval").body
            self._text = self._modelica(self._tree)
        except (SyntaxError, RecursionError):
            raise MotionError(f"The function '{self.expression}' cannot be read.") from None

    def _bad(self, what):
        return MotionError(f"The function '{self.expression}' has {what}. Use time, numbers, + - * / ^ and "
                           f"{', '.join(sorted(set(self.SAME) | set(self.COUNT)))}.")

    def _modelica(self, n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float) and math.isfinite(n.value):
            return number(n.value)
        if isinstance(n, ast.Name):
            if n.id.lower() in ("time", "t", "x"):
                return "time"
            if n.id.lower() == "pi":
                return "Modelica.Constants.pi"
            raise self._bad(f"the unknown name {n.id}")
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            return f"(-{self._modelica(n.operand)})" if isinstance(n.op, ast.USub) else self._modelica(n.operand)
        if isinstance(n, ast.BinOp):
            op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "^"}.get(type(n.op))
            if op:
                return f"({self._modelica(n.left)} {op} {self._modelica(n.right)})"
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and not n.keywords:
            name = n.func.id.lower()
            if name in self.SAME or name in self.COUNT:
                if len(n.args) != self.COUNT.get(name, 1):
                    raise self._bad(f"{name} with {len(n.args)} arguments instead of {self.COUNT.get(name, 1)}")
                a = [self._modelica(x) for x in n.args]
                if name in ("step", "step5"):
                    x, x0, h0, x1, h1 = a
                    s = f"(({x} - {x0}) / ({x1} - {x0}))"
                    shape = f"{s}^2 * (3 - 2 * {s})" if name == "step" else f"{s}^3 * (10 - 15 * {s} + 6 * {s}^2)"
                    return (f"noEvent(if {x} <= {x0} then {h0} else if {x} >= {x1} then {h1} "
                            f"else {h0} + ({h1} - {h0}) * {shape})")
                if name == "shf":
                    x, x0, amp, w, phase, b = a
                    return f"({amp} * sin({w} * ({x} - {x0}) - {phase}) + {b})"
                return f"{self.SAME[name]}({', '.join(a)})"
            raise self._bad(f"the unknown function {n.func.id}")
        raise self._bad("something that is not a formula")

    def modelica(self, scale=1.0):
        return self._text if scale == 1.0 else f"{number(scale)} * {self._text}"

    def __call__(self, time):
        return float(self._value(self._tree, float(time)))

    def _value(self, n, t):
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.Name):
            return math.pi if n.id.lower() == "pi" else t
        if isinstance(n, ast.UnaryOp):
            v = self._value(n.operand, t)
            return -v if isinstance(n.op, ast.USub) else v
        try:
            if isinstance(n, ast.BinOp):
                a, b = self._value(n.left, t), self._value(n.right, t)
                return {ast.Add: lambda: a + b, ast.Sub: lambda: a - b, ast.Mult: lambda: a * b,
                        ast.Div: lambda: a / b, ast.Pow: lambda: math.pow(a, b)}[type(n.op)]()
            name, a = n.func.id.lower(), [self._value(x, t) for x in n.args]
            if name in ("step", "step5"):
                x, x0, h0, x1, h1 = a
                s = min(1.0, max(0.0, (x - x0) / (x1 - x0)))
                return h0 + (h1 - h0) * (s * s * (3 - 2 * s) if name == "step" else s ** 3 * (10 - 15 * s + 6 * s * s))
            if name == "shf":
                return a[2] * math.sin(a[3] * (a[0] - a[1]) - a[4]) + a[5]
            plain = {"abs": abs, "min": min, "max": max}
            return plain[name](*a) if name in plain else getattr(math, self.SAME[name])(*a)
        except (ZeroDivisionError, OverflowError, ValueError) as exc:
            raise MotionError(f"The function '{self.expression}' has no value at time {t:g}: {exc}.") from None


class Path:
    """A driver given by its value, rate and acceleration at some times (at least two), a polynomial of degree five
    between them, so position, velocity and acceleration have no jumps. Before and after it keeps the end values."""

    def __init__(self, times, values, rates, accelerations):
        self.times = np.array(times, float)
        self.data = np.column_stack([np.array(v, float) for v in (values, rates, accelerations)])
        if len(self.times) < 2 or len(self.data) != len(self.times):
            raise MotionError("A path needs at least two times, and three values for each.")
        if not (np.isfinite(self.data).all() and (np.diff(self.times) > 0).all()):
            raise MotionError("The times of a path must grow.")
        h = np.diff(self.times)
        (p, v, a), (p1, v1, a1) = (x.T for x in (self.data[:-1], self.data[1:]))
        d, e, f = p1 - p - v * h - a * h * h / 2, (v1 - v) * h - a * h * h, (a1 - a) * h * h
        # by powers of the fraction of the interval
        self._powers = np.stack([p, v * h, a * h * h / 2, 10 * d - 4 * e + f / 2, -15 * d + 7 * e - f,
                                 6 * d - 3 * e + f / 2])
        self._h = h

    def sample(self, times, order=0):
        """Values (order 0), rates (1) or accelerations (2) at an array of times."""
        times = np.asarray(times, float)
        k = np.clip(np.searchsorted(self.times, times, "right") - 1, 0, len(self._h) - 1)
        x = np.clip((times - self.times[k]) / self._h[k], 0.0, 1.0)
        out = np.zeros(times.shape)
        for n in range(5, order - 1, -1):
            out = out * x + self._powers[n][k] * math.perm(n, order)
        if order:
            out = np.where((times < self.times[0]) | (times > self.times[-1]), 0.0, out / self._h[k] ** order)
        return out

    def __call__(self, time):
        return float(self.sample(time))


def number(value):
    """A number as Modelica reads it, exact."""
    value = float(value)
    if not math.isfinite(value):
        raise MotionError(f"{value} is not a number a model can use.")
    text = repr(value + 0.0)
    return text[:-2] if text.endswith(".0") else text


# --------------------------------------------------------------------------
# The mechanism
# --------------------------------------------------------------------------
class Link:
    """A rigid body: one part, or several fixed to each other. ``com`` and ``inertia`` (about the centre of
    mass) are in assembly coordinates at the design pose."""

    def __init__(self, name, label="", mass=0.0, com=(0, 0, 0), inertia=None, parts=(), source=""):
        self.name, self.label = name, label or name
        self.mass, self.com = float(mass), np.array(com, float)
        self.inertia = np.zeros((3, 3)) if inertia is None else np.array(inertia, float)
        self.parts, self.source = list(parts), source

    def __repr__(self):
        return f"Link({self.name!r}, m={self.mass:g})"


class Joint:
    """A joint between links ``a`` and ``b`` (indices; 0 is the ground). Its coordinate is the motion of b
    relative to a, about or along z of the joint frame. ``zero`` holds the coordinate's value at the design
    pose, in the joint's own measure (FreeCAD's angle and distance)."""

    def __init__(self, name, kind, a, b, point, axes, label="", zero=None, limits=None):
        if kind not in LOCKS:
            raise MotionError(f"{label or name}: {kind} is not a kind of joint.")
        self.name, self.kind, self.a, self.b, self.label = name, kind, a, b, label or name
        self.point_a, self.point_b = np.array(point, float), np.array(point, float)
        axes = np.array(axes, float)
        self.axes_a, self.axes_b = axes.copy(), axes.copy()
        self.zero = {"tz": 0.0, "rz": 0.0, **(zero or {})}
        self.limits = dict(limits or {})                     # {"rz": (low or None, high or None)}, joint's measure
        self.driver = {}                                     # {"rz": Function}: displacement from the design pose, SI
        self.speed = {}                                      # {"rz": initial velocity, SI}
        self.loads = []                                      # JointLoad

    @property
    def locks(self):
        return LOCKS[self.kind]

    @property
    def free(self):
        return tuple(r for r in ROWS if r not in self.locks)

    @property
    def axis(self):
        return self.axes_a[:, 2]

    def __repr__(self):
        return f"Joint({self.name!r}, {self.kind}, {self.a}-{self.b})"


class JointLoad:
    """A load between the two sides of a joint, on its coordinate ``row`` ("rz" or "tz"), in SI units.

    kind "spring": stiffness, damping and the free position (joint's measure); "torque": a Function;
    "friction": ``coulomb`` torque or force, reached smoothly around zero speed (``transition``), plus
    ``damping``."""

    def __init__(self, name, kind, row="rz", stiffness=0.0, damping=0.0, free=0.0, function=None, coulomb=0.0,
                 transition=1e-2, label=""):
        self.name, self.kind, self.row, self.label = name, kind, row, label or name
        self.stiffness, self.damping, self.free = float(stiffness), float(damping), float(free)
        self.function, self.coulomb, self.transition = function, float(coulomb), float(transition)


class PointLoad:
    """A force or torque on ``link`` at ``point`` along ``direction`` (assembly coordinates at the design pose),
    of size ``function`` (N or N m). ``follows``: the direction turns with the link; else it stays in space."""

    def __init__(self, name, kind, link, point, direction, function, follows=False, label=""):
        self.name, self.kind, self.link, self.label = name, kind, link, label or name
        self.point = np.array(point, float)
        d = np.array(direction, float)
        if np.linalg.norm(d) < 1e-12:
            raise MotionError(f"{self.label}: the direction has no length.")
        self.direction, self.function, self.follows = d / np.linalg.norm(d), function, bool(follows)


class LineSpring:
    """A spring and damper along the line between a point on ``link_a`` and one on ``link_b``."""

    def __init__(self, name, link_a, link_b, point_a, point_b, stiffness, damping=0.0, free_length=None, label=""):
        self.name, self.label = name, label or name
        self.link_a, self.link_b = link_a, link_b
        self.point_a, self.point_b = np.array(point_a, float), np.array(point_b, float)
        self.stiffness, self.damping = float(stiffness), float(damping)
        length = float(np.linalg.norm(self.point_b - self.point_a))
        self.free_length = length if free_length is None else float(free_length)
        if length < 1e-9:
            raise MotionError(f"{self.label}: its two ends are at the same point, so it has no direction.")


class Pose:
    """The displacement of every link from the design pose: Q (n, 3, 3) and d (n, 3)."""

    __slots__ = ("Q", "d")

    def __init__(self, count=None, Q=None, d=None):
        self.Q = np.repeat(np.eye(3)[None], count, 0) if Q is None else np.array(Q, float)
        self.d = np.zeros((count, 3)) if d is None else np.array(d, float)

    def copy(self):
        return Pose(Q=self.Q, d=self.d)

    def point(self, link, x):
        return self.Q[link] @ x + self.d[link]


class Tree:
    """How the links hang together: for each joint of the spanning tree (joint, parent, child) from the ground
    outwards, the joints that close loops, and what of those is independent."""

    def __init__(self):
        self.steps = []                                      # (joint index, parent link, child link)
        self.loops = []                                      # joint indices
        self.closing = {}                                    # joint index -> the rows of it that count
        self.independent = []                                # (joint index, row): free to choose
        self.dof = 0
        self.redundant = 0


class Mechanism:
    def __init__(self, links, joints, gravity=(0, 0, -9.80665), name="Mechanism"):
        self.links, self.joints, self.name = list(links), list(joints), name
        self.gravity = np.array(gravity, float)
        self.point_loads, self.springs = [], []
        self.notes = []                                      # what the reader should know about the conversion
        points = [j.point_a for j in self.joints] + [k.com for k in self.links[1:]]
        points = np.array(points) if points else np.zeros((1, 3))
        self.centre = points.mean(0)
        self.size = max(float(np.linalg.norm(points - self.centre, axis=1).max()), 1e-3)

    # ---------------------------------------------------------------- geometry of a joint in a pose
    def frames(self, joint, pose):
        """(point on a, axes on a, point on b, axes on b) in assembly coordinates."""
        j = joint
        return (pose.point(j.a, j.point_a), pose.Q[j.a] @ j.axes_a, pose.point(j.b, j.point_b), pose.Q[j.b] @ j.axes_b)

    def residual(self, joint, pose, rows=None):
        """How far each locked motion (or each of ``rows``) is from zero: m and rad."""
        pa, ea, pb, eb = self.frames(joint, pose)
        t = ea.T @ (pb - pa)
        value = {"tx": t[0], "ty": t[1], "tz": t[2], "rx": -ea[:, 1] @ eb[:, 2], "ry": ea[:, 0] @ eb[:, 2],
                 "rz": ea[:, 1] @ eb[:, 0]}
        return np.array([value[r] for r in (joint.locks if rows is None else rows)])

    def coordinate(self, joint, row, pose):
        """The joint's displacement from the design pose along or about its axis (the angle within half a turn)."""
        pa, ea, pb, eb = self.frames(joint, pose)
        if row[0] == "t":
            return float(ea[:, "xyz".index(row[1])] @ (pb - pa))
        k = "xyz".index(row[1])
        i, j = (k + 1) % 3, (k + 2) % 3
        return math.atan2(ea[:, j] @ eb[:, i], ea[:, i] @ eb[:, i])

    def twist_rows(self, joint, pose, names):
        """(len(names), 6): the rate of each relative motion for a twist of side 2, the opposite of that of side 1."""
        _pa, ea, pb, eb = self.frames(joint, pose)
        x = (pb - self.centre) / self.size
        turn = {"rx": np.cross(ea[:, 1], eb[:, 2]), "ry": np.cross(eb[:, 2], ea[:, 0]),
                "rz": np.cross(eb[:, 0], ea[:, 1])}
        out = np.zeros((len(names), 6))
        for k, row in enumerate(names):
            if row[0] == "t":
                u = ea[:, "xyz".index(row[1])]
                out[k] = np.concatenate([np.cross(x, u), u])
            else:
                out[k, :3] = turn[row]
        return out

    def rows(self, joint, pose, names):
        """The constraint Jacobian's rows (len(names), 6 n): the rate of each relative motion for the twists
        (angular velocity, velocity of the point at ``centre``) of all links, lengths in units of ``size``."""
        out = np.zeros((len(names), 6 * len(self.links)))
        part = self.twist_rows(joint, pose, names)
        out[:, 6 * joint.b:6 * joint.b + 6] += part
        out[:, 6 * joint.a:6 * joint.a + 6] -= part
        out[:, :6] = 0                                       # the ground does not move
        return out

    def axis_rows(self, joint, pose, names):
        """Like ``rows``, for coordinates that may be far from zero: turning about the axis itself."""
        pa, ea, pb, _eb = self.frames(joint, pose)
        out = self.rows(joint, pose, names)
        for k, row in enumerate(names):
            if row[0] == "r":
                u = ea[:, "xyz".index(row[1])]
                out[k] = 0
                if joint.b:
                    out[k, 6 * joint.b:6 * joint.b + 3] = u
                if joint.a:
                    out[k, 6 * joint.a:6 * joint.a + 3] = -u
        return out

    def jacobian(self, pose, joints=None):
        joints = self.joints if joints is None else joints
        blocks = [self.rows(j, pose, j.locks) for j in joints if j.locks]
        return np.vstack(blocks) if blocks else np.zeros((0, 6 * len(self.links)))

    def move(self, pose, twist):
        """The pose after a small twist of every link (as the columns of ``jacobian``)."""
        new = pose.copy()
        for i in range(1, len(self.links)):
            w, v = twist[6 * i:6 * i + 3], twist[6 * i + 3:6 * i + 6] * self.size
            step = rotation(w)
            new.Q[i] = step @ pose.Q[i]
            new.d[i] = step @ (pose.d[i] - self.centre) + self.centre + v
            if i:
                u, _s, vt = np.linalg.svd(new.Q[i])          # keep it a rotation over many steps
                new.Q[i] = u @ vt
        return new

    # ---------------------------------------------------------------- solving for a pose
    def solve(self, targets=None, start=None, iterations=60, tolerance=CLOSE_TOL):
        """The pose that closes all joints and gives coordinates ``targets`` {(joint index, row): value from the
        design pose}, near ``start``. Returns (pose, error); converged when error <= tolerance (lengths
        relative to the mechanism's size, angles in rad)."""
        targets = targets or {}
        pose = start.copy() if start else Pose(len(self.links))
        error, best = math.inf, (math.inf, pose)
        for _ in range(iterations):
            rows, values = [], []
            for j in self.joints:
                if j.locks:
                    rows.append(self.rows(j, pose, j.locks))
                    values.append(self.residual(j, pose) / [self.size if r[0] == "t" else 1.0 for r in j.locks])
            for (index, row), wanted in targets.items():
                j = self.joints[index]
                gap = self.coordinate(j, row, pose) - wanted
                rows.append(self.axis_rows(j, pose, (row,)))
                values.append([gap / self.size if row[0] == "t" else wrap(gap)])
            if not rows:
                return pose, 0.0
            matrix, value = np.vstack(rows), np.concatenate(values)
            error = float(np.abs(value).max()) if len(value) else 0.0
            if error < best[0]:
                best = (error, pose)
            if error <= tolerance * 1e-3:
                break
            step = np.linalg.lstsq(matrix[:, 6:], -value, rcond=1e-9)[0]
            largest = float(np.abs(step).max())
            if largest < 1e-15:
                break
            if largest > 0.5:
                step *= 0.5 / largest
            pose = self.move(pose, np.concatenate([np.zeros(6), step]))
        return best[1], best[0]

    def closed(self, pose, tolerance=1e-7):
        return all(np.abs(self.residual(j, pose) / [self.size if r[0] == "t" else 1.0 for r in j.locks]).max()
                   <= tolerance for j in self.joints if j.locks)

    # ---------------------------------------------------------------- structure
    def generic_pose(self):
        """A pose near the design pose without its accidental singularities (a stretched linkage)."""
        pose = Pose(len(self.links))
        if len(self.links) < 2:
            return pose
        random = np.random.default_rng(20261222)
        best, best_rank = pose, _rank(self.jacobian(pose)[:, 6:])
        for scale in (0.03, 0.08, 0.03, 0.08):
            free = _null_space(self.jacobian(pose)[:, 6:])
            if not free.shape[1]:
                break
            step = free @ random.standard_normal(free.shape[1])
            moved, error = self.solve(start=self.move(pose, np.concatenate([np.zeros(6), scale * step
                                                                             / np.abs(step).max()])))
            if error > 1e-8:
                continue
            rank = _rank(self.jacobian(moved)[:, 6:])
            if rank > best_rank or best is pose:
                best, best_rank = moved, rank
        return best

    def check(self):
        """Refuse what cannot move or be computed, naming the link or joint."""
        reached, grew = {0}, True
        while grew:
            grew = False
            for j in self.joints:
                if j.kind != "free" and (j.a in reached) != (j.b in reached):
                    reached |= {j.a, j.b}
                    grew = True
        for j in self.joints:
            if j.a == j.b:
                raise MotionError(f"{j.label} connects {self.links[j.a].label} with itself.")
        return [i for i in range(len(self.links)) if i not in reached]

    def tree(self):
        """The spanning tree, the loops and the degrees of freedom."""
        out = Tree()
        loose = self.check()
        for i in loose:                                      # a link no joint holds: free in space
            if not any(j.kind == "free" and i in (j.a, j.b) for j in self.joints) and not any(
                    i in (j.a, j.b) for j in self.joints):
                self.joints.append(Joint(f"free_{self.links[i].name}", "free", 0, i, self.links[i].com, np.eye(3),
                                         f"Free motion of {self.links[i].label}"))
        loose = set(self.check()) - {i for j in self.joints if j.kind == "free" for i in (j.a, j.b)}
        while loose:                                         # a group of jointed links that nothing holds
            i = min(loose)
            self.joints.append(Joint(f"free_{self.links[i].name}", "free", 0, i, self.links[i].com, np.eye(3),
                                     f"Free motion of {self.links[i].label}"))
            group, grew = {i}, True
            while grew:
                grew = False
                for j in self.joints:
                    if (j.a in group) != (j.b in group) and j.kind != "free":
                        group |= {j.a, j.b}
                        grew = True
            loose -= group
        n = len(self.links)

        def worth(item):                                     # joints that must keep their coordinate go in first
            _i, j = item
            acts = bool(j.driver or j.loads or any(v != (None, None) for v in j.limits.values()) or j.speed)
            return (not acts, {"free": 0, "slider": 1, "revolute": 2, "cylindrical": 3, "planar": 4, "parallel": 5,
                               "ball": 6, "fixed": 7}[j.kind])

        parent = list(range(n))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        chosen = set()
        for i, j in sorted(enumerate(self.joints), key=worth):
            a, b = find(j.a), find(j.b)
            if a != b:
                parent[a] = b
                chosen.add(i)
        reached, left = {0}, sorted(chosen)
        while left:
            for i in left:
                j = self.joints[i]
                if (j.a in reached) != (j.b in reached):
                    p, c = (j.a, j.b) if j.a in reached else (j.b, j.a)
                    out.steps.append((i, p, c))
                    reached.add(c)
                    left.remove(i)
                    break
            else:  # pragma: no cover - the free joints above make the tree reach every link
                raise MotionError("The mechanism has links that nothing connects to the ground.")
        out.loops = [i for i in range(len(self.joints)) if i not in chosen]
        self._analyse(out)
        return out

    def _analyse(self, out):
        pose = self.generic_pose()
        full = self.jacobian(pose)[:, 6:]
        rank = _rank(full)
        out.dof = 6 * (len(self.links) - 1) - rank
        out.redundant = len(full) - rank
        columns = [(i, row) for i, _p, _c in out.steps for row in self.joints[i].free]
        if not columns:
            return
        # motions of the tree per unit rate of each of its coordinates: the inverse of [locks; coordinates]
        held = self.jacobian(pose, [self.joints[i] for i, _p, _c in out.steps])[:, 6:]
        free = np.vstack([self.axis_rows(self.joints[i], pose, (row,))[:, 6:] for i, row in columns])
        square = np.vstack([held, free])
        motion = np.linalg.solve(square, np.vstack([np.zeros((len(held), len(columns))), np.eye(len(columns))]))
        names, blocks = [], []
        for i in out.loops:
            names += [(i, r) for r in self.joints[i].locks]
            blocks.append(self.rows(self.joints[i], pose, self.joints[i].locks)[:, 6:] @ motion)
        loop = np.vstack(blocks) if blocks else np.zeros((0, len(columns)))
        keep = _independent(loop)
        for i in out.loops:
            out.closing[i] = tuple(names[k][1] for k in sorted(keep) if names[k][0] == i)
        # the coordinates that depend on the others: driven ones never, those with an initial speed only if they must
        given = {k for k, (i, row) in enumerate(columns) if row in self.joints[i].driver}
        moving = {k for k, (i, row) in enumerate(columns) if row in self.joints[i].speed} - given
        dependent = _dependent(loop[sorted(keep)], [[k for k in range(len(columns)) if k not in given | moving],
                                                    sorted(moving), sorted(given)])
        clash = given & dependent
        if clash:
            i, _row = columns[min(clash)]
            raise MotionError(f"The driver on {self.joints[i].label} prescribes a motion that the other drivers or the "
                              f"joints already fix. The mechanism has {out.dof} degree(s) of freedom.")
        out.independent = [columns[k] for k in range(len(columns)) if k not in dependent and k not in given]

    def determinate(self, pose=None):
        """{(joint index, row)}: the reaction forces and torques that equilibrium alone fixes. In a mechanism with
        redundant constraints the others depend on how stiff the parts are and rigid bodies cannot give them."""
        pose = pose or self.generic_pose()
        names = [(i, r) for i, j in enumerate(self.joints) for r in j.locks]
        if not names:
            return set()
        spare = _null_space(self.jacobian(pose)[:, 6:].T)
        return {name for k, name in enumerate(names) if not spare.shape[1] or np.abs(spare[k]).max() < 1e-6}

    def report(self):
        """A few lines on what the mechanism is."""
        tree = self.tree()
        driven = sum(len(j.driver) for j in self.joints)
        lines = [f"{len(self.links) - 1} moving link(s), {len(self.joints)} joint(s), {tree.dof} degree(s) of freedom, "
                 f"{driven} driver(s)"]
        if tree.loops:
            lines.append(f"{len(tree.loops)} closed loop(s), closed at "
                         + ", ".join(self.joints[i].label for i in tree.loops))
        if tree.redundant:
            lines.append(f"{tree.redundant} redundant constraint(s): the motion is well defined, but the reactions "
                         "marked as not determined depend on the parts' stiffness")
        return "\n".join(lines + self.notes)


# --------------------------------------------------------------------------
# Linear algebra
# --------------------------------------------------------------------------
def _rank(matrix):
    if not matrix.size:
        return 0
    s = np.linalg.svd(matrix, compute_uv=False)
    return int((s > RANK_TOL * max(1.0, s[0])).sum())


def _null_space(matrix):
    if not matrix.size:
        return np.eye(matrix.shape[1])
    _u, s, vt = np.linalg.svd(matrix)
    rank = int((s > RANK_TOL * max(1.0, s[0])).sum())
    return vt[rank:].T


def _independent(matrix):
    """The indices of a largest set of independent rows, the strongest first (Gram-Schmidt with pivoting)."""
    left, chosen = matrix.copy(), []
    scale = max(1.0, float(np.abs(matrix).max())) if matrix.size else 1.0
    while len(chosen) < min(matrix.shape):
        norms = np.linalg.norm(left, axis=1)
        k = int(np.argmax(norms > 0.999 * norms.max()))      # the first of equals, so the choice is stable
        if norms[k] < 1e-6 * scale:
            break
        chosen.append(k)
        q = left[k] / norms[k]
        left -= np.outer(left @ q, q)
    return set(chosen)


def _dependent(loop, groups):
    """The columns that the loop equations determine from the others, one per equation: taken from the first of
    ``groups`` (lists of columns) that has a usable one, the strongest first."""
    chosen, left = set(), loop.copy()
    for _ in range(len(loop)):
        sizes = {k: float(np.linalg.norm(left[:, k])) for group in groups for k in group if k not in chosen}
        pick = None
        for least in (1e-3, 1e-6):                           # a nearly singular choice only if nothing else is left
            for group in groups:
                k = max((k for k in group if k in sizes), key=sizes.get, default=None)
                if k is not None and sizes[k] > least:
                    pick = k
                    break
            if pick is not None:
                break
        if pick is None:
            break
        chosen.add(pick)
        q = left[:, pick] / sizes[pick]
        left = left - np.outer(q, q @ left)
    return chosen
