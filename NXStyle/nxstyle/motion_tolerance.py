# SPDX-License-Identifier: LGPL-2.1-or-later
"""How accurate a mechanism is: from the tolerances of its parts and the play in its joints to the error of a point
or a joint (numpy, no FreeCAD). SI units and radians.

Every deviation is a small displacement of a joint's frame on one of the two parts it connects: a hole that is off
its place, a pin line that is tilted, a pin that lies at the side of its hole, a motor that stops at a slightly other
angle. The constraint equations of the joints, differentiated, give the displacement of every part for each of them,
with the independent joints held where they are. One-dimensional results are analysed as a tolerance stack-up
(stackup.py); a Monte Carlo simulation follows, and part of its samples is solved again with the exact equations, which
shows whether the linear sensitivities hold."""

import math

import numpy as np

from . import stackup
from .motion_core import MotionError, rotation

LINE, DISC = "line", "disc"


class Deviation:
    """A deviation of joint ``joint`` (index) on its ``side`` ("a" or "b"). ``twists`` (m, 6): the displacements of the
    frame (rotation vector, then translation, assembly axes at the design pose) per unit of its m values: one value
    within +-``size`` about ``mean`` (a line), or two within a circle of radius ``size`` (a disc)."""

    def __init__(self, name, joint, side, twists, size, mean=0.0, part="", source="", kind="dimension", uniform=False):
        self.name, self.joint, self.side = name, joint, side
        self.twists = np.atleast_2d(np.array(twists, float))
        self.size, self.mean, self.part, self.source, self.kind = float(size), float(mean), part, source, kind
        self.uniform = uniform
        if self.size < 0:
            raise MotionError(f"{name}: a tolerance cannot be negative.")

    @property
    def shape(self):
        return LINE if len(self.twists) == 1 else DISC

    @property
    def sigma(self):
        """The standard deviation of each value that ``draw`` gives."""
        return self.size / (3 if not self.uniform else math.sqrt(3) if self.shape == LINE else 2)

    def draw(self, rng, count):
        """(count, m) values. Uniform over the line or the disc, or normal with the size as three sigma."""
        m = len(self.twists)
        if not self.uniform:
            return self.mean * (m == 1) + rng.normal(0.0, self.size / 3, (count, m))
        if m == 1:
            return self.mean + rng.uniform(-self.size, self.size, (count, 1))
        radius, angle = self.size * np.sqrt(rng.random(count)), rng.uniform(0, 2 * math.pi, count)
        return np.column_stack([radius * np.cos(angle), radius * np.sin(angle)])


# ---------------------------------------------------------------- the usual ones
def _side(mechanism, joint, link):
    j = mechanism.joints[joint]
    if link not in (j.a, j.b):
        raise MotionError(f"{j.label} is not on {mechanism.links[link].label}.")
    return "a" if link == j.a else "b"


def length(mechanism, joint, other, plus, minus, uniform=False, name="", source=""):
    """The distance on one part between the axes of two of its joints: ``other`` moves away from ``joint``."""
    one, two = mechanism.joints[joint], mechanism.joints[other]
    shared = [k for k in (one.a, one.b) if k in (two.a, two.b)]
    if joint == other or not shared:
        raise MotionError(f"{one.label} and {two.label} are not two joints of the same part.")
    link = max(shared)                                       # when both parts are shared, the moving one
    start, end = (one.point_a if link == one.a else one.point_b), (two.point_a if link == two.a else two.point_b)
    along = end - start
    if abs(one.axis @ two.axis) > 1 - 1e-9:                  # parallel axes: the distance between them
        along = along - one.axis * (along @ one.axis)
    size = np.linalg.norm(along)
    if size < 1e-9:
        raise MotionError(f"{one.label} and {two.label} are at the same place, so there is no length between them.")
    label = mechanism.links[link].label
    return Deviation(name or f"{label}: {one.label} to {two.label}", other, _side(mechanism, other, link),
                     np.concatenate([np.zeros(3), along / size]), (plus + minus) / 2, (plus - minus) / 2, label, source,
                     uniform=uniform)


def _across(joint):
    """Two directions across the joint's axis."""
    return joint.axes_a[:, 0], joint.axes_a[:, 1]


def place(mechanism, joint, side, diameter, name="", source="", kind="position", uniform=False):
    """The joint's axis on one part lies within a cylinder of ``diameter`` about its place."""
    j = mechanism.joints[joint]
    label = mechanism.links[j.a if side == "a" else j.b].label
    return Deviation(name or f"{label}: place of {j.label}", joint, side,
                     [np.concatenate([np.zeros(3), u]) for u in _across(j)], diameter / 2, 0.0, label, source, kind, uniform)


def tilt(mechanism, joint, side, angle, name="", source="", kind="orientation", uniform=False):
    """The joint's axis on one part is tilted by up to ``angle`` in any direction."""
    j = mechanism.joints[joint]
    label = mechanism.links[j.a if side == "a" else j.b].label
    return Deviation(name or f"{label}: tilt of {j.label}", joint, side,
                     [np.concatenate([u, np.zeros(3)]) for u in _across(j)], angle, 0.0, label, source, kind, uniform)


def play(mechanism, joint, clearance, bearing=0.0, name="", source=""):
    """The pin lies anywhere in its hole, which is ``clearance`` larger in diameter; in a hole ``bearing`` long it can also
    be tilted. A list of one or two deviations."""
    j = mechanism.joints[joint]
    out = [place(mechanism, joint, "b", clearance, name or f"{j.label}: play", source, "assembly shift", True)]
    if bearing > 0:
        out.append(tilt(mechanism, joint, "b", clearance / bearing, f"{name or j.label + ': play'}, tilt", source,
                        "assembly shift", True))
    for d in out:
        d.part = "joint"
    return out


def setting(mechanism, joint, row, size, uniform=False, name="", source=""):
    """The joint stands up to ``size`` beside the position it should have."""
    j = mechanism.joints[joint]
    axis = j.axis
    twist = np.concatenate([axis, np.zeros(3)] if row == "rz" else [np.zeros(3), axis])
    # side 2 stands further when its frame is turned back
    return Deviation(name or f"{j.label}: position", joint, "b", -twist, size, 0.0, "joint", source, uniform=uniform)


# ---------------------------------------------------------------- requirements
class Point:
    """The displacement of a point of a link (design-pose coordinates), three components."""

    def __init__(self, link, point):
        self.link, self.point = link, np.array(point, float)

    def value(self, m, pose):
        return pose.point(self.link, self.point)

    def rows(self, m, pose):
        """(3, 6 n) for the twists of the links, and nothing of the joints' frames themselves."""
        out = np.zeros((3, 6 * len(m.links)))
        r = self.value(m, pose) - m.centre
        k = 6 * self.link
        out[:, k:k + 3] = np.array([[0, r[2], -r[1]], [-r[2], 0, r[0]], [r[1], -r[0], 0]])
        out[:, k + 3:k + 6] = np.eye(3) * m.size
        return out, None


class Coordinate:
    """The coordinate of a joint, one component."""

    def __init__(self, joint, row="rz"):
        self.joint, self.row = joint, row

    def value(self, m, pose):
        return np.array([m.coordinate(m.joints[self.joint], self.row, pose)])

    def rows(self, m, pose):
        scale = m.size if self.row[0] == "t" else 1.0
        return m.axis_rows(m.joints[self.joint], pose, (self.row,)) * scale, self.joint


class Study:
    """The mechanism with its deviations. ``held``: what stays where it is: every driven and independent joint."""

    def __init__(self, mechanism, deviations):
        if not deviations:
            raise MotionError("There is no tolerance and no clearance to analyse.")
        self.m, self.deviations = mechanism, list(deviations)
        self.tree = t = mechanism.tree()
        self.held = [(i, row) for i, _p, _c in t.steps for row in mechanism.joints[i].free
                     if row in mechanism.joints[i].driver or (i, row) in t.independent]
        # what closes the joints: in a mechanism with redundant constraints only as many as are needed. The others
        # then stay open by about the size of the tolerances, as in real parts, which give way or have play.
        self.closed = [(i, mechanism.joints[i].locks) for i, _p, _c in t.steps] + [(i, t.closing.get(i, ())) for i in t.loops]

    def _matrix(self, pose):
        m = self.m
        rows = [m.rows(m.joints[i], pose, names) for i, names in self.closed if names]
        rows += [m.axis_rows(m.joints[i], pose, (row,)) for i, row in self.held]
        a = np.vstack(rows)[:, 6:]
        if a.shape[0] != a.shape[1]:  # pragma: no cover - the tree and the loops fix every link
            raise MotionError("The mechanism's constraints do not fix its position.")
        return a

    def _frame(self, d, pose):
        """The deviation's unit twists (6, m) in this pose, for ``twist_rows``."""
        m, j = self.m, self.m.joints[d.joint]
        link, point = (j.a, j.point_a) if d.side == "a" else (j.b, j.point_b)
        Q, at = pose.Q[link], pose.point(link, point)
        turn, shift = Q @ d.twists[:, :3].T, Q @ d.twists[:, 3:].T
        return np.vstack([turn, (shift + np.cross(turn.T, m.centre - at).T) / m.size]) * (1 if d.side == "b" else -1)

    def _effect(self, d, pose, twists):
        """What the deviation does to every closed and held row."""
        m, out = self.m, []
        j = m.joints[d.joint]
        for i, names in self.closed:
            if names:
                out.append(m.twist_rows(j, pose, names) @ twists if i == d.joint else np.zeros((len(names), twists.shape[1])))
        for i, row in self.held:
            out.append(_axis_row(m, j, pose, row) @ twists if i == d.joint else np.zeros((1, twists.shape[1])))
        return np.vstack(out)

    def sensitivity(self, requirement, pose):
        """[(components, m) per deviation]: the change of the requirement per unit of each value."""
        a = self._matrix(pose)
        if np.linalg.cond(a) > 1e9:
            raise MotionError("In this position the mechanism is at a dead centre: the joints that are held do not fix it, "
                              "and the smallest deviation moves it without limit.")
        rows, joint = requirement.rows(self.m, pose)
        inverse = np.linalg.solve(a.T, rows[:, 6:].T).T
        out = []
        for d in self.deviations:
            twists = self._frame(d, pose)
            s = -inverse @ self._effect(d, pose, twists)
            if joint == d.joint:                             # the joint's angle is measured between its frames
                scale = self.m.size if requirement.row[0] == "t" else 1.0
                s = s + scale * _axis_row(self.m, self.m.joints[joint], pose, requirement.row) @ twists
            out.append(s)
        return out

    def exact(self, requirement, pose, values):
        """The requirement's change for given values of all deviations, by solving the displaced mechanism."""
        m = self.m
        old = [(j.point_a, j.axes_a, j.point_b, j.axes_b) for j in m.joints]
        target = {(i, row): m.coordinate(m.joints[i], row, pose) for i, row in self.held}
        before = requirement.value(m, pose)
        try:
            for d, v in zip(self.deviations, values):
                j = m.joints[d.joint]
                twist = np.asarray(v) @ d.twists
                turn = rotation(twist[:3])
                if d.side == "a":
                    j.point_a, j.axes_a = j.point_a + twist[3:], turn @ j.axes_a
                else:
                    j.point_b, j.axes_b = j.point_b + twist[3:], turn @ j.axes_b
            now = pose
            for _ in range(20):
                r = [m.residual(m.joints[i], now, names) / [m.size if n[0] == "t" else 1.0 for n in names]
                     for i, names in self.closed if names]
                for i, row in self.held:
                    gap = m.coordinate(m.joints[i], row, now) - target[i, row]
                    r.append(np.array([gap / m.size if row[0] == "t" else math.remainder(gap, 2 * math.pi)]))
                r = np.concatenate(r)
                if np.abs(r).max() < 1e-13:
                    break
                step = np.linalg.solve(self._matrix(now), -r)
                now = m.move(now, np.concatenate([np.zeros(6), step]))
            else:
                raise MotionError("The mechanism cannot be put together with these deviations.")
            change = requirement.value(m, now) - before
            if isinstance(requirement, Coordinate) and requirement.row[0] == "r":
                change = np.array([math.remainder(change[0], 2 * math.pi)])
            return change
        finally:
            for j, (pa, ea, pb, eb) in zip(m.joints, old):
                j.point_a, j.axes_a, j.point_b, j.axes_b = pa, ea, pb, eb


def _axis_row(m, j, pose, row):
    """Like Mechanism.twist_rows for one coordinate: turning counts about the axis itself."""
    if row[0] == "t":
        return m.twist_rows(j, pose, (row,))
    axis = (pose.Q[j.a] @ j.axes_a)[:, "xyz".index(row[1])]
    return np.concatenate([axis, np.zeros(3)])[None]


class Accuracy:
    """The error of a requirement at one pose. ``direction``: its component along it; None: its magnitude."""

    def __init__(self, study, requirement, pose, direction=None, limit=None, samples=100000, seed=1, checks=200):
        self.study, self.limit = study, limit
        self.matrices = study.sensitivity(requirement, pose)
        self.unit = np.array([1.0]) if isinstance(requirement, Coordinate) else None if direction is None else (
            np.array(direction, float) / np.linalg.norm(direction))
        ds = study.deviations
        if self.unit is not None:
            self.effects = np.array([np.linalg.norm(self.unit @ s) * d.size for s, d in zip(self.matrices, ds)])
            self.means = np.array([float((self.unit @ s)[0]) * d.mean if d.shape == LINE else 0.0
                                   for s, d in zip(self.matrices, ds)])
        else:                                                # the largest it can do in any direction
            self.effects = np.array([np.linalg.norm(s, 2) * d.size for s, d in zip(self.matrices, ds)])
            self.means = np.array([np.linalg.norm(s @ [d.mean]) if d.shape == LINE else 0.0
                                   for s, d in zip(self.matrices, ds)])
        # three standard deviations of each effect: a tolerance that is normal, but more for play and uniform ones
        self.spreads = np.array([e * 3 * d.sigma / d.size if d.size else 0.0 for e, d in zip(self.effects, ds)])
        rng = np.random.default_rng(seed)
        values = [d.draw(rng, samples) for d in ds]
        error = sum(v @ s.T for v, s in zip(values, self.matrices))
        self.samples = self._measure(error)
        self.worst = float(self.effects.sum() + (abs(self.means.sum()) if self.unit is not None else self.means.sum()))
        self.seed = seed
        # the first samples again, exactly
        n = min(checks, samples)
        solved = np.array([study.exact(requirement, pose, [v[k] for v in values]) for k in range(n)])
        self.checked, self.linear_error = n, float(np.linalg.norm(solved - error[:n], axis=1).max()) if n else 0.0
        self.scale = float(np.linalg.norm(error[:n], axis=1).max()) if n else 0.0

    def _measure(self, error):
        return error @ self.unit if self.unit is not None else np.linalg.norm(error, axis=1)

    @property
    def rss(self):
        """Three standard deviations (stackup's RSS when every tolerance is three of its own), but never more than all
        tolerances allow together."""
        return float(min(np.sqrt((self.spreads ** 2).sum()), self.effects.sum()))

    @property
    def outside(self):
        """The share of the samples beyond the limit."""
        return float((np.abs(self.samples) > self.limit).mean()) if self.limit else None

    def quantile(self, share):
        """Not exceeded in size by this share of the samples."""
        return float(np.quantile(np.abs(self.samples), share))

    def contributors(self, scale):
        """The deviations as lines of a stack-up of the error along the direction."""
        return [stackup.Contributor(d.name, mean * scale, effect * scale, part=d.part, kind=d.kind, source=d.source)
                for d, effect, mean in zip(self.study.deviations, self.effects, self.means)]

    def report(self, title, scale=1000.0, unit="mm", digits=4):
        """In words and tables. A component is laid out by stackup.report."""
        limit = None if not self.limit else self.limit * scale
        s = self.samples * scale
        lines = []
        if self.unit is not None:
            lines_of = self.contributors(scale)
            r = stackup.analyse(lines_of, None if limit is None else -limit, limit, spreads=list(self.spreads * scale))
            r.mc = {"samples": len(s), "seed": self.seed, "mean": s.mean(), "sd": s.std(), "min": s.min(), "max": s.max(),
                    "below": int((s < -limit).sum()) if limit else 0, "above": int((s > limit).sum()) if limit else 0,
                    "ppm": (self.outside or 0.0) * 1e6}
            lines.append(stackup.report(lines_of, r, title, unit, digits, "deviation from nominal"))
        else:
            order = np.argsort(-self.effects)
            total = max(float((self.spreads ** 2).sum()), 1e-300)
            lines += [title, f"Units: {unit}   Any direction   Contributors: {len(order)}", "",
                      f"{'Description':<40} {'Part':<14} {'at most':>10} {'% RSS':>6}  Source"]
            for k in order:
                d = self.study.deviations[k]
                lines.append(f"{d.name[:40]:<40} {d.part[:14]:<14} {(self.effects[k] + abs(self.means[k])) * scale:>10.{digits}f} "
                             f"{100 * self.spreads[k] ** 2 / total:>6.1f}  {d.source}")
            lines += ["", f"Never more than {self.worst * scale:.{digits}f} (all at their worst, in the same direction)",
                      f"Monte Carlo: {len(s)} assemblies (seed {self.seed}), largest {s.max():.{digits}f}"]
            if limit:
                lines.append(f"  beyond {limit:g} {unit}: {int((s > limit).sum())} ({self.outside * 1e6:.1f} ppm)")
        lines += [f"  95 % within {self.quantile(0.95) * scale:.{digits}f}, 99.73 % within "
                  f"{self.quantile(0.9973) * scale:.{digits}f} {unit}"]
        if self.checked:
            lines.append(f"The first {self.checked} assemblies solved exactly: at most {self.linear_error * scale:.2g} {unit} from "
                         "the linear sensitivities" + (
                             "" if self.linear_error <= 0.02 * max(self.scale, 1e-300) else
                             ". That is much of the error itself: the mechanism is close to a dead centre, so read the "
                             "numbers above as estimates") + ".")
        return "\n".join(lines)
