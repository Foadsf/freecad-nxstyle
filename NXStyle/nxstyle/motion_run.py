# SPDX-License-Identifier: LGPL-2.1-or-later
"""Solve a Mechanism with JModelica and read the motion back (numpy, no FreeCAD).

A Solution holds, for every output time, each link's pose, velocity and acceleration, each joint's
coordinate and reaction, and the drivers' torques. Every solve is checked before it is returned: the
joints must stay closed over the whole motion, those constraints included that the model left out
because they are redundant at the start.
"""

from __future__ import annotations

import csv
import math

import numpy as np

from . import jmodelica
from .motion_core import MotionError, Pose
from .motion_modelica import generate

CLOSURE_LIMIT = 1e-4          # of the mechanism's size, or rad: a joint further apart than this is an error


class Solution:
    def __init__(self, model, time, columns):
        self.model, self.time, self._columns = model, time, columns
        m = self.mechanism = model.mechanism
        n, k = len(m.links), len(time)
        self.Q = np.repeat(np.repeat(np.eye(3)[None, None], k, 0), n, 1)          # (time, link, 3, 3)
        self.d = np.zeros((k, n, 3))
        self.velocity, self.acceleration = np.zeros((k, n, 3)), np.zeros((k, n, 3))   # of the centre of mass
        self.omega, self.alpha = np.zeros((k, n, 3)), np.zeros((k, n, 3))             # in assembly coordinates
        for i, names in enumerate(model.links):
            if names is None:
                continue
            get = lambda key, i=i, names=names: np.column_stack([columns[x] for x in names[key]])
            R = np.swapaxes(get("T").reshape(-1, 3, 3), 1, 2)
            self.Q[:, i] = R
            self.d[:, i] = get("r") - R @ model.origins[i]
            arm = R @ (m.links[i].com - model.origins[i])
            w, z = np.einsum("kij,kj->ki", R, get("w")), np.einsum("kij,kj->ki", R, get("z"))
            self.omega[:, i], self.alpha[:, i] = w, z
            self.velocity[:, i] = get("v") + np.cross(w, arm)
            # a_0 is resolved in assembly coordinates and is the acceleration of the frame's origin
            self.acceleration[:, i] = get("a") + np.cross(z, arm) + np.cross(w, np.cross(w, arm))

    def __len__(self):
        return len(self.time)

    def pose(self, k):
        return Pose(Q=self.Q[k], d=self.d[k])

    def point(self, link, x):
        """The path of a point given in assembly coordinates at the design pose, (time, 3)."""
        return self.Q[:, link] @ np.asarray(x, float) + self.d[:, link]

    def coordinate(self, joint, row="rz", order=""):
        """A joint's displacement from the design pose, or with order "_v", "_a" its rate or acceleration (SI)."""
        names = self.model.joints[joint]
        if row + order in names:
            return self._columns[names[row + order]]
        j = self.mechanism.joints[joint]
        if row not in j.free:
            raise MotionError(f"{j.label} does not move that way.")
        if order:
            return self._rate(j, "xyz".index(row[1]), row[0] == "t", order == "_a")
        values = np.array([self.mechanism.coordinate(j, row, self.pose(k)) for k in range(len(self))])
        return np.unwrap(values) if row[0] == "r" else values

    def _rate(self, j, axis, slides, second):
        """The rate (or its rate) of a coordinate the model does not have, a loop's closing joint: from the motion of
        its two links."""
        dot = lambda x, y: (x * y).sum(1)
        a, b = j.a, j.b
        e = self.Q[:, a] @ j.axes_a[:, axis]
        wa, za = self.omega[:, a], self.alpha[:, a]
        if not slides:
            w = self.omega[:, b] - wa
            return dot(self.alpha[:, b] - za, e) + dot(w, np.cross(wa, e)) if second else dot(w, e)
        ends = []
        for i, x in ((a, j.point_a), (b, j.point_b)):
            arm = self.Q[:, i] @ (np.asarray(x) - self.mechanism.links[i].com)
            w, z = self.omega[:, i], self.alpha[:, i]
            ends.append((self.point(i, x), self.velocity[:, i] + np.cross(w, arm),
                         self.acceleration[:, i] + np.cross(z, arm) + np.cross(w, np.cross(w, arm))))
        r, v, c = (q - p for p, q in zip(*ends))
        de = np.cross(wa, e)
        if not second:
            return dot(e, v) + dot(de, r)
        return dot(e, c) + 2 * dot(de, v) + dot(np.cross(za, e) + np.cross(wa, de), r)

    def reaction(self, joint):
        """(force, torque) that side 1 of a joint puts on side 2 at the joint, along the joint frame's axes of side
        1, each (time, 3). The part about or along a free axis is what drivers, springs and friction put in."""
        force, torque, frame = self.model.reactions[joint]
        j = self.mechanism.joints[joint]
        if not force:
            raise MotionError(f"The reactions of {j.label} are not computed.")
        f, t = (np.column_stack([self._columns[x] for x in names]) for names in (force, torque))
        if frame == "a":
            return f @ j.axes_a, t @ j.axes_a
        if frame == "b":                                     # on side 1 by side 2, in side 2's coordinates
            turn = np.einsum("kji,kjl->kil", self.Q[:, j.a] @ j.axes_a, self.Q[:, j.b])
            return -np.einsum("kij,kj->ki", turn, f), -np.einsum("kij,kj->ki", turn, t)
        return f, t

    def drive(self, joint, row="rz"):
        """The torque (N m) or force (N) the driver of a joint needs."""
        name, sign = self.model.drives[(joint, row)]
        return sign * self._columns[name]

    def load(self, name):
        """The torque or force a load puts on side 2 of its joint, the size of a point load, or the pull of a spring
        between two points."""
        variable, sign, _unit = self.model.loads[name]
        return sign * self._columns[variable]

    def energy(self):
        """(kinetic, potential in the gravity field) over time, in J."""
        m = self.mechanism
        kinetic, potential = np.zeros(len(self)), np.zeros(len(self))
        for i, link in enumerate(m.links):
            if link.mass <= 0:
                continue
            inertia = self.Q[:, i] @ link.inertia @ np.swapaxes(self.Q[:, i], 1, 2)
            kinetic += 0.5 * link.mass * (self.velocity[:, i] ** 2).sum(1)
            kinetic += 0.5 * np.einsum("ki,kij,kj->k", self.omega[:, i], inertia, self.omega[:, i])
            potential -= link.mass * self.point(i, link.com) @ m.gravity
        return kinetic, potential

    def closure(self):
        """The largest opening of each joint over the motion, relative to the size (lengths) or in rad."""
        m, worst = self.mechanism, []
        for j in m.joints:
            if not j.locks:
                worst.append(0.0)
                continue
            scale = np.array([m.size if r[0] == "t" else 1.0 for r in j.locks])
            worst.append(max(float(np.abs(m.residual(j, self.pose(k)) / scale).max()) for k in range(len(self))))
        return worst

    def check(self):
        for name, column in self._columns.items():
            if not np.isfinite(column).all():
                raise MotionError(f"The solver gave no number for {name}.")
        worst = self.closure()
        if worst and max(worst) > CLOSURE_LIMIT:
            k = int(np.argmax(worst))
            raise MotionError(f"{self.mechanism.joints[k].label} opens by {worst[k]:.2g} (of the mechanism's size, or "
                              "rad) during the motion: the result is not valid. The linkage probably passes a "
                              "position where its parts line up and it can go on in two ways.")
        return self

    def table(self):
        """[(title, unit, values)] in mm, degrees and N, for plots and the CSV file."""
        m, deg = self.mechanism, 180 / math.pi
        out = [("Time", "s", self.time)]
        determinate = m.determinate()
        for i, j in enumerate(m.joints):
            for row in j.free if j.kind != "free" else ():
                if row not in ("rz", "tz"):
                    continue
                scale, unit = (deg, "deg") if row == "rz" else (1000.0, "mm")
                what = {"rz": "angle", "tz": "displacement"}[row]
                zero = j.zero.get(row, 0.0)
                out.append((f"{j.label} {what}", unit, (self.coordinate(i, row) + zero) * scale))
                out.append((f"{j.label} velocity" + (" (angular)" if row == "rz" else ""), unit + "/s",
                            self.coordinate(i, row, "_v") * scale))
                out.append((f"{j.label} acceleration" + (" (angular)" if row == "rz" else ""), unit + "/s^2",
                            self.coordinate(i, row, "_a") * scale))
                if row in j.driver:
                    out.append((f"{j.label} driver " + ("torque" if row == "rz" else "force"),
                                "N m" if row == "rz" else "N", self.drive(i, row)))
            if self.model.reactions[i][0]:
                force, torque = self.reaction(i)
                for k, axis in enumerate("xyz"):
                    if f"t{axis}" not in j.locks or (i, f"t{axis}") in determinate:
                        out.append((f"{j.label} force {axis.upper()}", "N", force[:, k]))
                    if f"r{axis}" not in j.locks or (i, f"r{axis}") in determinate:
                        out.append((f"{j.label} torque {axis.upper()}", "N m", torque[:, k]))
        for i, link in enumerate(m.links):
            if self.model.links[i] is None or link.mass <= 0:
                continue
            place, speed, change = self.point(i, link.com), self.velocity[:, i], self.acceleration[:, i]
            for k, axis in enumerate("XYZ"):
                out.append((f"{link.label} centre {axis}", "mm", place[:, k] * 1000))
            for k, axis in enumerate("XYZ"):
                out.append((f"{link.label} velocity {axis}", "mm/s", speed[:, k] * 1000))
            for k, axis in enumerate("XYZ"):
                out.append((f"{link.label} acceleration {axis}", "mm/s^2", change[:, k] * 1000))
        for name, (_variable, _sign, unit) in self.model.loads.items():
            out.append((f"{name} load", unit, self.load(name)))
        kinetic, potential = self.energy()
        out += [("Kinetic energy", "J", kinetic), ("Potential energy", "J", potential)]
        return out

    def summary(self):
        """What the solution says in a few lines: the largest driver torques, reactions and loads, and when."""
        m, t = self.mechanism, self.time

        def peak(values):
            k = int(np.argmax(np.abs(values)))
            return values[k], t[k]
        lines, known = [], m.determinate()
        for (i, row), _name in self.model.drives.items():
            value, when = peak(self.drive(i, row))
            power, _w = peak(self.drive(i, row) * self.coordinate(i, row, "_v"))
            lines.append(f"{m.joints[i].label:<20} driver: up to {value:.4g} {'N m' if row == 'rz' else 'N'} (at "
                         f"{when:.4g} s), {power:.4g} W")
        for i, j in enumerate(m.joints):
            if self.model.reactions[i][0] and all((i, r) in known for r in j.locks if r[0] == "t"):
                value, when = peak(np.linalg.norm(self.reaction(i)[0], axis=1))
                lines.append(f"{j.label:<20} reaction force: up to {value:.4g} N (at {when:.4g} s)")
            elif self.model.reactions[i][0]:
                axes = [k for k in range(3) if f"t{'xyz'[k]}" in j.locks and (i, f"t{'xyz'[k]}") in known]
                if axes:
                    value, when = peak(np.linalg.norm(self.reaction(i)[0][:, axes], axis=1))
                    lines.append(f"{j.label:<20} reaction force in {''.join('XYZ'[k] for k in axes)}: up to {value:.4g} N "
                                 f"(at {when:.4g} s)")
        for name, (_v, _s, unit) in self.model.loads.items():
            value, when = peak(self.load(name))
            lines.append(f"{name:<20} load: up to {value:.4g} {unit} (at {when:.4g} s)")
        lost = self.not_determined()
        if lost:
            lines += ["", "Not determined, because rigid bodies cannot say how redundant joints share it:"]
            lines += [f"  {x}" for x in lost]
        lines += ["", f"The joints stayed closed within {max(self.closure(), default=0.0):.1e} (of the mechanism's size, or "
                  "rad)."]
        return "\n".join(lines)

    def not_determined(self):
        """The reactions left out of the table, in words."""
        m = self.mechanism
        known = m.determinate()
        names = {"t": "force", "r": "torque"}
        out = []
        for i, j in enumerate(m.joints):
            lost = [f"{names[r[0]]} {r[1].upper()}" for r in j.locks if (i, r) not in known]
            if lost and self.model.reactions[i][0]:
                out.append(f"{j.label}: {', '.join(lost)}")
        return out

    def write_csv(self, path):
        table = self.table()
        with open(path, "w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow([f"{title} [{unit}]" for title, unit, _v in table])
            for row in zip(*[v for _t, _u, v in table]):
                writer.writerow([f"{x:.10g}" for x in row])


def solve(mechanism, stop, steps, tolerance=1e-8, installation=None, name="", cancelled=lambda: False,
          progress=lambda fraction, text: None, parameters=None, model=None, text=None, check=True, **options):
    """Compile and simulate; returns a checked Solution. ``text`` replaces the generated source (an edited model with
    the same component names); ``parameters`` are set before the run."""
    model = model or generate(mechanism, name, **options)
    installation = installation or jmodelica.require()
    progress(0.0, "Compiling the model")
    fmu, values = program(model, installation, cancelled, text)
    progress(0.4, "Simulating")
    outputs = model.outputs
    _failed, rows = jmodelica.simulate(fmu, stop, steps, outputs, [{**values, **(parameters or {})}], tolerance,
                                       cancelled=cancelled,
                                       progress=lambda f: progress(0.4 + 0.6 * f, "Simulating"))
    solution = solution_from(model, rows[0], outputs)
    return solution.check() if check else solution


def quantities(model):
    """[(title, unit)] of the results that a solution of ``model`` will have."""
    from collections import defaultdict
    with np.errstate(all="ignore"):
        empty = Solution(model, np.array([0.0, 1.0]), defaultdict(lambda: np.zeros(2)))
        return [(title, unit) for title, unit, _values in empty.table()[1:]]


def program(model, installation, cancelled=lambda: False, text=None):
    """(the compiled FMU, the parameters to set) for ``model``. Models that differ only in numbers that are parameters
    (masses, loads' constants, a path's points) share one, so only the first is compiled."""
    if text is None or text == model.text:
        fmu = jmodelica.compile_model(model.text, model.name, installation, cancelled, same_as=model.structure)
        if set(model.parameters) <= set(jmodelica.parameters(fmu)):
            return fmu, dict(model.parameters)
    return jmodelica.compile_model(text or model.text, model.name, installation, cancelled), {}


def solution_from(model, rows, outputs):
    data = np.frombuffer(rows, dtype=float).reshape(-1, len(outputs) + 1)
    return Solution(model, data[:, 0].copy(), {n: data[:, k + 1] for k, n in enumerate(outputs)})
