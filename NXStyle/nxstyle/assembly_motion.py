# SPDX-License-Identifier: LGPL-2.1-or-later
"""How the parts of an assembly can still move, from its joints: numpy only, no FreeCAD.

Each part has six velocities (three of its centre, three of its rotation). A joint makes some combinations of the
velocities of its two parts zero, at the place it is now. What is left over (the null space of all those rows) is the
free motion: its dimension is the assembly's degrees of freedom, and each part's share of it says along which
directions that part can move and about which axes it can turn.

Counting joints instead gets loops wrong, and cannot say which way anything moves.
"""

import math

import numpy as np

TOL = 1e-7


def _cross(a):
    return np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]], float)


def _unit(a):
    a = np.asarray(a, float)
    n = np.linalg.norm(a)
    return a / n if n > 1e-12 else a


def null_space(m, columns):
    if not len(m):
        return np.eye(columns)
    m = np.asarray(m, float)
    lengths = np.linalg.norm(m, axis=1)
    m = m[lengths > 1e-12] / lengths[lengths > 1e-12][:, None]
    if not len(m):
        return np.eye(columns)
    _u, s, vt = np.linalg.svd(m, full_matrices=True)
    rank = int((s > TOL * max(m.shape)).sum())
    return vt[rank:].T


def _column_space(m):
    if m.size == 0:
        return np.zeros((m.shape[0], 0))
    u, s, _vt = np.linalg.svd(m, full_matrices=False)
    return u[:, s > TOL * max(m.shape)]


class _Rows:
    """Rows on the velocities of two parts, each about its own centre."""

    def __init__(self, count, index, centres, a, b):
        self.count, self.centres, self.a, self.b, self.index, self.rows = count, centres, a, b, index, []

    def _add(self, name, sign, row, v, w, point):
        """v . velocity of the part at point + w . its rotation"""
        i = self.index.get(name)
        if i is None:                                       # held
            return
        arm = np.asarray(point, float) - self.centres[name]
        row[6 * i:6 * i + 3] += sign * v
        row[6 * i + 3:6 * i + 6] += sign * (v @ -_cross(arm) + w)

    def relative(self, point, v=(0, 0, 0), w=(0, 0, 0)):
        """v . (relative velocity at point) + w . (relative rotation) = 0"""
        row = np.zeros(self.count)
        for name, sign in ((self.b, 1), (self.a, -1)):
            self._add(name, sign, row, np.asarray(v, float), np.asarray(w, float), point)
        self.rows.append(row)

    def coupled(self, va, wa, pa, vb, wb, pb):
        """A gear pair: what one part does fixes what the other does."""
        row = np.zeros(self.count)
        self._add(self.a, 1, row, np.asarray(va, float), np.asarray(wa, float), pa)
        self._add(self.b, 1, row, np.asarray(vb, float), np.asarray(wb, float), pb)
        self.rows.append(row)


def _joint_rows(r, joint):
    """False when this joint's freedom is not known here."""
    kind, p = joint["type"], np.asarray(joint["point"], float)
    x, y, z = (np.asarray(joint["frame"], float)[k] for k in range(3))
    zero = np.zeros(3)
    if kind in ("Fixed", "Revolute", "Ball"):
        for v in (x, y, z):
            r.relative(p, v=v)
    if kind in ("Cylindrical", "Slider"):
        for v in (x, y):
            r.relative(p, v=v)
    if kind in ("Revolute", "Cylindrical", "Parallel"):
        for w in (x, y):
            r.relative(p, w=w)
    if kind in ("Fixed", "Slider"):
        for w in (x, y, z):
            r.relative(p, w=w)
    if kind in ("Fixed", "Revolute", "Ball", "Cylindrical", "Slider", "Parallel"):
        return True
    z2 = _unit(joint.get("other_z", z))
    if kind in ("Perpendicular", "Angle"):
        between = np.cross(z, z2)
        if np.linalg.norm(between) > 1e-6:
            r.relative(p, w=_unit(between))
        else:
            for w in (x, y):
                r.relative(p, w=w)
        return True
    q = np.asarray(joint.get("other_point", p), float)
    if kind == "Distance":
        return _distance_rows(r, joint, p, q, x, y, z, z2)
    k = float(joint.get("ratio", 1.0) or 1.0)
    if kind == "Screw":
        r.relative(p, v=z, w=-z * k / (2 * math.pi))
        return True
    if kind in ("Gears", "Belt"):
        r2 = float(joint.get("ratio2", 1.0) or 1.0)
        r.coupled(zero, z * k, p, zero, z2 * r2 * (1 if kind == "Gears" else -1), q)
        return True
    if kind == "RackPinion":
        r.coupled(z, zero, p, zero, z2 * k, q)
        return True
    return False


def _distance_rows(r, joint, p, q, x, y, z, z2):
    kinds, d = tuple(joint.get("kinds", ())), abs(float(joint.get("distance", 0.0) or 0.0))
    if kinds == ("plane", "plane"):
        r.relative(p, v=z)
        for w in (x, y):
            r.relative(p, w=w)
        return True
    if set(kinds) == {"plane", "line"}:
        n, a = (z, z2) if kinds[0] == "plane" else (z2, z)
        on = q if kinds[0] == "plane" else p
        r.relative(on, v=n)
        r.relative(on, w=_unit(np.cross(a, n)))
        return True
    if set(kinds) == {"plane", "point"}:
        r.relative(q if kinds[0] == "plane" else p, v=z if kinds[0] == "plane" else z2)
        return True
    if kinds == ("point", "point"):
        if d > 1e-9:
            r.relative(q, v=_unit(q - p))
        else:
            for v in (x, y, z):
                r.relative(p, v=v)
        return True
    if kinds == ("line", "line"):
        for w in (x, y):
            r.relative(p, w=w)
        across = (q - p) - z * np.dot(q - p, z)
        if np.linalg.norm(across) > 1e-9:
            r.relative(p, v=_unit(across))
        else:
            for v in (x, y):
                r.relative(p, v=v)
        return True
    return False


def _straightened(space):
    """An orthonormal basis of a space of directions, along the world's axes as far as they lie in it."""
    n = space.shape[1]
    if n == 0:
        return []
    out, left = [], space @ space.T
    for _ in range(n):
        shadows = [left @ e for e in np.eye(3)]
        best = max(shadows, key=lambda s: round(float(np.linalg.norm(s)), 9))
        d = _unit(best)
        if d[int(np.argmax(np.abs(d)))] < 0:
            d = -d
        out.append(d)
        left = left - np.outer(d, d)
    return out


def free_motion(centres, joints, grounded=(), size=100.0):
    """centres: {part: (x, y, z)}; joints: dicts with name, a, b, type, point, frame (three unit axes), and for some
    types other_point, other_z, kinds, distance, ratio. grounded: the parts held in place.

    {"total": degrees of freedom of the assembly,
     "parts": {part: {"dof": n, "slides": [direction], "turns": [(point on the axis, direction)]}},
     "unknown": [names of joints whose effect is not known], "redundant": [names of joints that take nothing away]}"""
    size = max(float(size), 1e-6)
    centre = {n: np.asarray(c, float) / size for n, c in centres.items()}      # millimetres and radians alike near 1
    loose = [n for n in centres if n not in set(grounded)]
    index = {n: i for i, n in enumerate(loose)}
    columns = 6 * len(loose)
    rows, unknown, redundant = [], [], []
    for joint in joints:
        r = _Rows(columns, index, centre, joint["a"], joint["b"])
        scaled = dict(joint)
        for key in ("point", "other_point"):
            if key in joint:
                scaled[key] = np.asarray(joint[key], float) / size
        for key in ("distance", "ratio", "ratio2"):
            if joint.get(key) is not None:
                scaled[key] = float(joint[key]) / size
        if not _joint_rows(r, scaled):
            unknown.append(joint["name"])
            continue
        before = null_space(rows, columns).shape[1]
        rows += r.rows
        if columns and null_space(rows, columns).shape[1] == before:
            redundant.append(joint["name"])
    free = null_space(rows, columns)
    parts = {}
    for name in centres:
        if name not in index:
            parts[name] = {"dof": 0, "slides": [], "turns": []}
            continue
        i = index[name]
        mine = _column_space(free[6 * i:6 * i + 6])
        still = null_space(mine[3:], mine.shape[1]) if mine.shape[1] else np.zeros((0, 0))
        slide = _column_space(mine[:3] @ still) if mine.shape[1] else np.zeros((3, 0))
        turn = _column_space(mine[3:]) if mine.shape[1] else np.zeros((3, 0))
        turns = []
        for d in _straightened(turn):
            mix = np.linalg.lstsq(mine[3:], d, rcond=None)[0]
            v = mine[:3] @ mix
            v = v - slide @ (slide.T @ v)
            turns.append((tuple((centre[name] + np.cross(d, v)) * size), tuple(d)))
        parts[name] = {"dof": int(mine.shape[1]), "slides": [tuple(d) for d in _straightened(slide)], "turns": turns}
    return {"total": int(free.shape[1]) if columns else 0, "parts": parts, "unknown": unknown, "redundant": redundant}
