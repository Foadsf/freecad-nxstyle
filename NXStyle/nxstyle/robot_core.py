# SPDX-License-Identifier: LGPL-2.1-or-later
"""Robot arms: a Mechanism without loops seen from its tool (numpy, no FreeCAD). SI units and radians.

The arm is described by the axes of its joints and the pose of its tool as the assembly is drawn (the
product of exponentials), so no Denavit-Hartenberg table is needed. Coordinates q are displacements from
the drawn pose; ``zero`` turns them into the joints' own angles and lengths.

Forward and inverse kinematics, the Jacobian and what follows from it, inverse and forward dynamics
(recursive Newton-Euler), the reachable space, and paths of the tool.
"""

import math

import numpy as np

from .motion_core import MotionError, Path, Pose, rotation, rotation_vector

NEAR = 1e-9                    # m and rad: a pose is reached
SAME = 1e-5                    # rad, or m: two solutions are one


def _turn(axis, angle):
    """Rotation matrices about one unit axis for an array of angles, (..., 3, 3)."""
    angle = np.asarray(angle, float)[..., None, None]
    k = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + np.sin(angle) * k + (1 - np.cos(angle)) * (k @ k)


def _angle(axis, start, end):
    """The angle about ``axis`` that turns ``start`` towards ``end``."""
    a, b = start - axis * (axis @ start), end - axis * (axis @ end)
    return math.atan2(axis @ np.cross(a, b), a @ b)


def _wrap(q):
    return (q + math.pi) % (2 * math.pi) - math.pi


class Solutions:
    """What inverse kinematics found. ``inside``: coordinates within the joint limits, the nearest to the reference
    first. ``outside``: [(q, {joint: how far beyond its limit})]. ``complete``: every solution is among them.
    ``infinite``: the arm can still move with its tool there, so they are examples."""

    def __init__(self):
        self.inside, self.outside = [], []
        self.complete = self.infinite = False
        self.distance = self.angle = 0.0                     # of the nearest pose when there is none
        self.nearest = None

    def __bool__(self):
        return bool(self.inside)

    def text(self, robot):
        if self.inside:
            count = f"{len(self.inside)} solution(s) within the joint limits"
            if self.outside:
                count += f", {len(self.outside)} more beyond them"
            if self.infinite:
                return count + "; the arm can move with its tool there, so these are examples of infinitely many"
            return count + ("" if self.complete else "; found by searching, there may be others")
        if self.outside:
            _q, beyond = min(self.outside, key=lambda s: sum(s[1].values()))
            far = ", ".join(f"{robot.names[i]} by {robot.show(i, v)}" for i, v in beyond.items())
            return f"Out of reach within the joint limits: the nearest solution exceeds {far}"
        return (f"Out of reach: the nearest pose is {self.distance * 1000:.4g} mm and {math.degrees(self.angle):.4g} "
                "degrees away")


class Robot:
    """The chain of joints from the ground to ``tool_link``. ``point`` and ``axes`` (columns) are the tool frame as
    the assembly is drawn."""

    def __init__(self, mechanism, tool_link, point, axes=None):
        self.mechanism = m = mechanism
        if tool_link == 0:
            raise MotionError("The tool is on a part that is fixed to the ground.")
        tree = m.tree()
        up = {child: (i, parent) for i, parent, child in tree.steps}
        chain, link = [], tool_link
        while link:
            i, parent = up[link]
            chain.append((i, parent, link))
            link = parent
        chain.reverse()
        for i in tree.loops:
            raise MotionError(f"The mechanism has a closed loop (at {m.joints[i].label}). The robot commands need an arm "
                              "without loops; Solve handles loops.")
        self.joints, self.rows, self.links = [], [], []      # per coordinate: joint index, row, link it moves
        w, c, slides = [], [], []
        for i, parent, child in chain:
            j = m.joints[i]
            if j.kind == "fixed":
                continue
            if j.kind not in ("revolute", "slider", "cylindrical"):
                raise MotionError(f"{j.label} is a {j.kind} joint. An arm is made of Revolute, Slider and Cylindrical joints.")
            forward = parent == j.a
            for row in j.free if forward else tuple(reversed(j.free)):
                self.joints.append(i)
                self.rows.append(row)
                self.links.append(child)
                w.append(j.axes_a[:, 2] * (1 if forward else -1))
                c.append(j.point_a)
                slides.append(row == "tz")
        self.n = len(self.joints)
        if not self.n:
            raise MotionError("No joint moves the tool.")
        self.w, self.c, self.slides = np.array(w), np.array(c), np.array(slides)
        self.point = np.array(point, float)
        self.axes = np.eye(3) if axes is None else np.array(axes, float)
        self.names = [m.joints[i].label + (" (slide)" if r == "tz" and m.joints[i].kind == "cylindrical" else "")
                      for i, r in zip(self.joints, self.rows)]
        self.zero = np.array([m.joints[i].zero[r] for i, r in zip(self.joints, self.rows)])
        limits = [m.joints[i].limits.get(r, (None, None)) for i, r in zip(self.joints, self.rows)]
        self.low = np.array([-np.inf if a is None else a for a, _b in limits]) - self.zero
        self.high = np.array([np.inf if b is None else b for _a, b in limits]) - self.zero
        self.gravity = m.gravity
        # which coordinate carries each link of the mechanism: side branches move with where they hang, as if locked
        self.carrier = {0: -1}
        self.locked = []
        on_way = {c for _i, _p, c in chain}
        for i, parent, child in tree.steps:
            moved = [k for k, link in enumerate(self.links) if link == child]
            self.carrier[child] = moved[-1] if moved else self.carrier[parent]
            if child not in on_way and m.joints[i].kind != "fixed":
                self.locked.append(m.joints[i].label)
        self._bodies()
        reach = np.linalg.norm(np.diff(np.vstack([self.c, self.point]), axis=0), axis=1).sum()
        self.size = max(float(reach), 1e-3)

    def _bodies(self):
        """Mass, centre and inertia of what each coordinate carries before the next one."""
        self.mass, self.com, self.inertia = np.zeros(self.n), np.zeros((self.n, 3)), np.zeros((self.n, 3, 3))
        for k in range(self.n):
            mine = [self.mechanism.links[i] for i, c in self.carrier.items() if c == k]
            total = sum(x.mass for x in mine)
            if total <= 0:
                continue
            self.mass[k] = total
            self.com[k] = sum(x.mass * x.com for x in mine) / total
            for x in mine:
                r = x.com - self.com[k]
                self.inertia[k] += x.inertia + x.mass * (r @ r * np.eye(3) - np.outer(r, r))

    def show(self, k, value):
        return f"{value * 1000:.4g} mm" if self.slides[k] else f"{math.degrees(value):.4g} degrees"

    # ---------------------------------------------------------------- kinematics
    def frames(self, q):
        """(R, p) of the displacement of each coordinate's link, for q of shape (..., n): R (..., n, 3, 3), p (..., n, 3)."""
        q = np.asarray(q, float)
        shape = q.shape[:-1]
        R, p = np.broadcast_to(np.eye(3), (*shape, 3, 3)), np.zeros((*shape, 3))
        Rs, ps = np.empty((*q.shape, 3, 3)), np.empty((*q.shape, 3))
        for k in range(self.n):
            if self.slides[k]:
                p = p + np.einsum("...ij,...j->...i", R, q[..., k, None] * self.w[k])
            else:
                turn = _turn(self.w[k], q[..., k])
                p = p + np.einsum("...ij,...j->...i", R, self.c[k] - np.einsum("...ij,j->...i", turn, self.c[k]))
                R = R @ turn
            Rs[..., k, :, :], ps[..., k, :] = R, p
        return Rs, ps

    def tool(self, q):
        """The tool's (axes, point) at q, also for many q at once."""
        R, p = self.frames(q)
        R, p = R[..., -1, :, :], p[..., -1, :]
        return R @ self.axes, np.einsum("...ij,j->...i", R, self.point) + p

    def pose(self, q):
        """The Pose of the whole mechanism, to show."""
        R, p = self.frames(np.asarray(q, float))
        out = Pose(len(self.mechanism.links))
        for link, k in self.carrier.items():
            if k >= 0:
                out.Q[link], out.d[link] = R[k], p[k]
        return out

    def axes_at(self, q):
        """(directions, points) of the joints' axes at q."""
        R, p = self.frames(q)
        w, c = np.empty((*np.shape(q), 3)), np.empty((*np.shape(q), 3))
        w[..., 0, :], c[..., 0, :] = self.w[0], self.c[0]
        for k in range(1, self.n):
            w[..., k, :] = np.einsum("...ij,j->...i", R[..., k - 1, :, :], self.w[k])
            c[..., k, :] = np.einsum("...ij,j->...i", R[..., k - 1, :, :], self.c[k]) + p[..., k - 1, :]
        return w, c

    def jacobian(self, q):
        """(..., 6, n): velocity of the tool's point, then its angular velocity, per unit rate of each coordinate."""
        w, c = self.axes_at(q)
        tip = self.tool(q)[1][..., None, :]
        slide = self.slides[:, None]
        linear = np.where(slide, w, np.cross(w, tip - c))
        return np.concatenate([np.swapaxes(linear, -1, -2), np.swapaxes(np.where(slide, 0.0, w), -1, -2)], -2)

    def scaled(self, q, mode="pose"):
        """The Jacobian with lengths in units of the arm's length, its rows those that ``mode`` asks for."""
        J = self.jacobian(q).copy()
        J[..., :3, :] /= self.size
        J[..., :, self.slides] *= self.size
        return J[..., :3, :] if mode == "position" else J

    def dexterity(self, q, mode="pose"):
        """{"manipulability": Yoshikawa's measure in SI units, "smallest", "condition", "lost": direction} at q. The last
        three are of the scaled Jacobian: ``smallest`` is 0 where the arm is singular, and ``lost`` is the motion
        of the tool (3 for the point, 3 for turning) it then cannot make."""
        J = self.jacobian(q)[:3 if mode == "position" else 6]
        gram = np.linalg.det(J @ J.T) if J.shape[0] <= self.n else np.linalg.det(J.T @ J)
        u, s, _vt = np.linalg.svd(self.scaled(q, mode))
        smallest = float(s[-1])
        return {"manipulability": math.sqrt(max(gram, 0.0)), "smallest": smallest,
                "condition": float(s[0] / s[-1]) if s[-1] > 1e-12 * s[0] else math.inf, "lost": u[:, len(s) - 1]}

    def beyond(self, q, slack=1e-7):
        """{coordinate: how far it is beyond its limit}."""
        over = np.maximum(self.low - q, q - self.high)
        return {k: float(over[k]) for k in range(self.n) if over[k] > slack}

    # ---------------------------------------------------------------- dynamics
    def torques(self, q, qd=None, qdd=None, gravity=None, force=None, torque=None):
        """Inverse dynamics: the torque or force of each coordinate for q, its rate and acceleration, (..., n).
        ``force`` and ``torque`` are what the tool puts on its surroundings, at its point, in assembly axes."""
        q = np.asarray(q, float)
        qd = np.zeros_like(q) if qd is None else np.asarray(qd, float)
        qdd = np.zeros_like(q) if qdd is None else np.asarray(qdd, float)
        g = self.gravity if gravity is None else np.asarray(gravity, float)
        R, p = self.frames(q)
        w, c = self.axes_at(q)
        shape = q.shape[:-1]
        spin, alpha = np.zeros((*shape, 3)), np.zeros((*shape, 3))
        # motion of the material point at the origin of space, dragged along with each link
        speed, rise = np.zeros((*shape, 3)), np.broadcast_to(-g, (*shape, 3))
        forces, moments = [], []
        for k in range(self.n):
            a, at, rate, change = w[..., k, :], c[..., k, :], qd[..., k, None], qdd[..., k, None]
            v_at = speed + np.cross(spin, at)
            a_at = rise + np.cross(alpha, at) + np.cross(spin, np.cross(spin, at))
            if self.slides[k]:
                a_at = a_at + 2 * rate * np.cross(spin, a) + change * a
                v_at = v_at + rate * a
            else:
                alpha = alpha + change * a + rate * np.cross(spin, a)
                spin = spin + rate * a
            speed = v_at - np.cross(spin, at)
            rise = a_at - np.cross(alpha, at) - np.cross(spin, np.cross(spin, at))
            com = np.einsum("...ij,j->...i", R[..., k, :, :], self.com[k]) + p[..., k, :]
            push = self.mass[k] * (rise + np.cross(alpha, com) + np.cross(spin, np.cross(spin, com)))
            inertia = R[..., k, :, :] @ self.inertia[k] @ np.swapaxes(R[..., k, :, :], -1, -2)
            momentum = np.einsum("...ij,...j->...i", inertia, spin)
            moments.append(np.einsum("...ij,...j->...i", inertia, alpha) + np.cross(spin, momentum) + np.cross(com, push))
            forces.append(push)
        f, t = np.zeros((*shape, 3)), np.zeros((*shape, 3))
        if force is not None or torque is not None:
            f = np.broadcast_to(np.zeros(3) if force is None else np.asarray(force, float), (*shape, 3))
            t = np.cross(self.tool(q)[1], f) + (0 if torque is None else np.asarray(torque, float))
        out = np.empty_like(q)
        for k in reversed(range(self.n)):
            f, t = f + forces[k], t + moments[k]
            a, at = w[..., k, :], c[..., k, :]
            out[..., k] = (a * f).sum(-1) if self.slides[k] else (a * (t - np.cross(at, f))).sum(-1)
        return out

    def mass_matrix(self, q):
        q = np.asarray(q, float)
        units = np.eye(self.n)
        return np.swapaxes(self.torques(np.repeat(q[None], self.n, 0), None, units, np.zeros(3)), 0, 1)

    def accelerations(self, q, qd, torques, force=None, torque=None):
        """Forward dynamics: the accelerations that joint torques (and a load on the tool) give."""
        return np.linalg.solve(self.mass_matrix(q), np.asarray(torques, float)
                               - self.torques(q, qd, None, None, force, torque))

    # ---------------------------------------------------------------- inverse kinematics
    def error(self, q, point, axes=None, mode="pose"):
        """(..., 6): how far the tool is from the target: a displacement (m) and a rotation vector (rad)."""
        E, p = self.tool(q)
        out = np.zeros((*np.shape(q)[:-1], 6))
        out[..., :3] = np.asarray(point) - p
        if mode == "pose":
            out[..., 3:] = _rotation_vectors(np.asarray(axes) @ np.swapaxes(E, -1, -2))
        return out

    def inverse(self, point, axes=None, reference=None, mode="pose", seeds=192):
        """Every q that puts the tool at ``point`` with ``axes`` (mode "pose"), or its point only there (mode
        "position"). ``reference``: solutions near it come first (default: the drawn pose)."""
        point = np.asarray(point, float)
        reference = np.zeros(self.n) if reference is None else np.asarray(reference, float)
        out = Solutions()
        found = None
        if mode == "pose":
            if axes is None:
                raise MotionError("The target needs a direction.")
            axes = np.asarray(axes, float)
            found = self._closed_form(point, axes, reference)
            out.complete = found is not None
        if found is None:
            found, nearest = self._search(point, axes, reference, mode, seeds)
            if not found:
                out.nearest = nearest
        rows = 3 if mode == "position" else 6
        good = []
        for q in found:
            q, ok = self._polish(q, point, axes, mode)
            if ok:
                good.append(q)
        for q in good:
            s = np.linalg.svd(self.scaled(q, mode), compute_uv=False)
            if self.n > int((s > 1e-7).sum()):
                out.infinite = True
        self._sort(good, reference, out)
        if (self.n > rows or out.infinite) and good and not out.inside:      # room to move: one inside the limits?
            inside, _near = self._search(point, axes, np.clip(reference, self.low, self.high), mode, seeds, clip=True)
            extra = [q for q, ok in (self._polish(q, point, axes, mode) for q in inside) if ok]
            self._sort([q for q in extra if not self.beyond(q)], reference, out)
        if not out.inside and not out.outside:
            if out.nearest is None:
                _none, out.nearest = self._search(point, axes, reference, mode, seeds)
            miss = self.error(out.nearest, point, axes, mode)
            out.distance, out.angle = float(np.linalg.norm(miss[:3])), float(np.linalg.norm(miss[3:]))
        return out

    def _sort(self, found, reference, out):
        """Put solutions, each in the turn nearest to the reference that the limits allow, into ``out``."""
        for q in found:
            q = self._turned(q, reference)
            over = self.beyond(q)
            group = out.outside if over else out.inside
            old = [x[0] for x in out.outside] if over else out.inside
            gap = lambda x, q=q: np.abs(np.where(self.slides, x - q, _wrap(x - q))).max()
            if not any(gap(x) < SAME for x in old):
                group.append((q, over) if over else q)
        out.inside.sort(key=lambda q: float(np.abs(q - reference).sum()))
        out.outside.sort(key=lambda s: sum(s[1].values()))

    def _turned(self, q, reference):
        """q with each angle in the turn nearest to the reference that the limits allow."""
        q = np.array(q, float)
        for k in range(self.n):
            if self.slides[k]:
                continue
            turns = q[k] + 2 * math.pi * np.arange(-3, 4)
            inside = turns[(turns >= self.low[k] - 1e-7) & (turns <= self.high[k] + 1e-7)]
            if len(inside):
                q[k] = inside[np.argmin(np.abs(inside - reference[k]))]
            else:
                q[k] = turns[np.argmin(np.maximum(self.low[k] - turns, turns - self.high[k]))]
        return q

    def _polish(self, q, point, axes, mode):
        """Newton's method to the last digits; (q, whether the target is reached)."""
        q = np.array(q, float)
        rows = 3 if mode == "position" else 6
        for _ in range(30):
            miss = self.error(q, point, axes, mode)
            if np.abs(miss).max() < 1e-13:
                break
            step = np.linalg.lstsq(self.jacobian(q)[:rows], miss[:rows], rcond=1e-8)[0]
            if np.abs(step).max() < 1e-15:
                break
            q += step * min(1.0, 0.3 / max(np.abs(step).max(), 1e-12))
        miss = self.error(q, point, axes, mode)
        return q, bool(np.linalg.norm(miss[:3]) < NEAR * max(1.0, self.size) and np.linalg.norm(miss[3:]) < 10 * NEAR)

    # ---- six joints, the last three through one point: every solution, from geometry
    def _wrist(self):
        """The point where the last three axes meet, or None."""
        if self.n != 6 or self.slides.any():
            return None
        w, c = self.w[3:], self.c[3:]
        a = sum(np.eye(3) - np.outer(x, x) for x in w)
        if np.linalg.cond(a) > 1e8:
            return None
        at = np.linalg.solve(a, sum((np.eye(3) - np.outer(x, x)) @ y for x, y in zip(w, c)))
        off = max(np.linalg.norm(np.cross(x, at - y)) for x, y in zip(w, c))
        bends = min(np.linalg.norm(np.cross(w[0], w[1])), np.linalg.norm(np.cross(w[1], w[2])))
        return at if off < 1e-9 * max(1.0, self.size) and bends > 1e-3 else None

    def _closed_form(self, point, axes, reference):
        wrist = self._wrist()
        if wrist is None:
            return None
        R = axes @ self.axes.T
        goal = R @ (wrist - self.point) + point
        out = []
        arms = self._first_three(wrist, goal)
        if arms is None:
            return None

        def whole(first, second, third):
            back = (rotation(self.w[0] * first) @ rotation(self.w[1] * second) @ rotation(self.w[2] * third)).T @ R
            return [np.array([first, second, third, *t]) for t in self._last_three(back, reference)]
        if np.linalg.norm(np.cross(self.w[0], goal - self.c[0])) > 1e-7 * self.size:
            for q in arms:
                out += whole(*q)
            return out
        # The wrist is on axis 1, so joint 1 is free, and the last three depend on it: of each shape of the arm the one
        # nearest to the reference that the limits allow.
        low, high = max(self.low[0], reference[0] - math.pi), min(self.high[0], reference[0] + math.pi)
        if low > high:                                       # the reference is more than half a turn outside
            low, high = self.low[0], min(self.high[0], self.low[0] + 2 * math.pi)
        tries = np.append(np.linspace(low, high, 181), np.clip(reference[0], low, high))
        tries = tries[np.argsort(np.abs(tries - reference[0]), kind="stable")]
        for second, third in {(round(q[1], 9), round(q[2], 9)): q[1:] for q in arms}.values():
            best = {}
            for first in tries:
                for k, q in enumerate(whole(first, second, third)):
                    if k not in best or best[k][1]:
                        over = bool(self.beyond(self._turned(q, reference)))
                        if k not in best or not over:
                            best[k] = q, over
                if best and not any(over for _q, over in best.values()):
                    break
            out += [q for q, _over in best.values()]
        return out

    def _last_three(self, R, reference):
        """(q4, q5, q6) with exp(w4 q4) exp(w5 q5) exp(w6 q6) = R."""
        w4, w5, w6 = self.w[3:]
        u = R @ w6
        d = w4 @ w5
        a = (d * (w5 @ w6) - w4 @ u) / (d * d - 1)
        b = (d * (w4 @ u) - w5 @ w6) / (d * d - 1)
        cross = np.cross(w4, w5)
        square = (1 - a * a - b * b - 2 * a * b * d) / (cross @ cross)
        if square < -1e-9:
            return []
        out = []
        for g in ((math.sqrt(square), -math.sqrt(square)) if square > 1e-14 else (0.0,)):
            z = a * w4 + b * w5 + g * cross
            q5 = _angle(w5, w6, z)
            straight = np.linalg.norm(z - w4 * (w4 @ z)) < 1e-7      # axes 4 and 6 in line: only their sum counts
            q4 = reference[3] if straight else _angle(w4, z, u)
            rest = (rotation(w4 * q4) @ rotation(w5 * q5)).T @ R
            side = np.cross(w6, [1.0, 0, 0] if abs(w6[0]) < 0.9 else [0, 1.0, 0])
            q6 = _angle(w6, side, rest @ side)
            if straight:
                q4, q6 = self._shared(q4, q6, 1 if z @ w4 > 0 else -1)
            out.append((q4, q5, q6))
        return out

    def _shared(self, q4, q6, sign):
        """Joints 4 and 6 in line: turning 4 by an angle and 6 back by ``sign`` times that changes nothing. The split
        nearest to the given one that keeps both within their limits, if there is one."""
        best = None
        for turn in 2 * math.pi * np.array([0, 1, -1, 2, -2, 3, -3, 4, -4]):
            ends = sorted((q4 + sign * (q6 + turn - self.high[5]), q4 + sign * (q6 + turn - self.low[5])))
            low, high = max(self.low[3], ends[0]), min(self.high[3], ends[1])
            if low <= high:
                four = min(max(q4, low), high)
                if best is None or abs(four - q4) < abs(best[0] - q4):
                    best = four, q6 + turn - sign * (four - q4)
        return best or (q4, q6)

    def _first_three(self, x, goal):
        """All (q1, q2, q3) that carry the point x to ``goal``; None when the axes make them a continuum."""
        (w1, w2, w3), (c1, c2, c3) = self.w[:3], self.c[:3]

        def equations(q3):
            """Seen from axis 1, height and distance of the point must be those of the goal: two equations that
            are linear in cos q2 and sin q2, (N, 2, 2) and (N, 2)."""
            a = (_turn(w3, q3) @ (x - c3)) + c3 - c2
            along = a @ w2
            A = a - along[:, None] * w2
            B = np.cross(w2, A)
            C = c2 + along[:, None] * w2
            m = np.stack([np.stack([A @ w1, B @ w1], -1),
                          np.stack([2 * ((C - c1) * A).sum(-1), 2 * ((C - c1) * B).sum(-1)], -1) / self.size], 1)
            rhs = np.stack([(goal - C) @ w1,
                            ((goal - c1) @ (goal - c1) - ((C - c1) ** 2).sum(-1) - (A ** 2).sum(-1)) / self.size], -1)
            return m, rhs

        def value(q3, kind):
            m, rhs = equations(np.atleast_1d(np.asarray(q3, float)))
            if kind < 2:
                return rhs[:, kind]
            det = m[:, 0, 0] * m[:, 1, 1] - m[:, 0, 1] * m[:, 1, 0]
            c = rhs[:, 0] * m[:, 1, 1] - rhs[:, 1] * m[:, 0, 1]
            s = rhs[:, 1] * m[:, 0, 0] - rhs[:, 0] * m[:, 1, 0]
            return (c * c + s * s - det * det) / self.size ** 4

        grid = np.linspace(-math.pi, math.pi, 2881)
        m, rhs = equations(grid)
        # an equation without q2 in it (axes 1 and 2 meet: the distance; parallel: the height) gives q3 by itself
        empty = [np.abs(m[:, k]).max() < 1e-9 * self.size for k in (0, 1)]
        if all(empty):
            return None
        kind = 0 if empty[0] else 1 if empty[1] else 2
        f = value(grid, kind)
        if np.abs(f).max() < 1e-12:
            return None
        roots = []
        for k in range(len(grid) - 1):
            if f[k] == 0 or f[k] * f[k + 1] < 0:
                roots.append(_bisect(lambda t: value(t, kind)[0], grid[k], grid[k + 1]))
        size = np.abs(f)
        for k in range(len(grid) - 1):                       # touching zero: the edge of the reach
            before, after = size[k - 1] if k else size[-2], size[k + 1]
            if size[k] <= before and size[k] <= after and size[k] < 1e-3 * size.max():
                t = _lowest(lambda t: abs(value(t, kind)[0]), grid[k] - 0.0022, grid[k] + 0.0022)
                if abs(value(t, kind)[0]) < 1e-10 * max(size.max(), 1e-3):
                    roots.append(t)
        out = []
        for q3 in roots:
            m, rhs = (x[0] for x in equations(np.array([q3])))
            for q2 in self._second(m, rhs, kind):
                point = self._carry(1, self._carry(2, x, q3), q2)
                q = (_angle(w1, point - c1, goal - c1), q2, q3)
                if np.linalg.norm(self._carry(0, point, q[0]) - goal) < 1e-5 * self.size and not any(
                        max(abs(_wrap(a - b)) for a, b in zip(q, old)) < SAME for old in out):
                    out.append(q)
        return out

    @staticmethod
    def _second(m, rhs, kind):
        if kind == 2 and abs(np.linalg.det(m)) > 1e-6 * np.linalg.norm(m[0]) * np.linalg.norm(m[1]):
            c, s = np.linalg.solve(m, rhs)
            return [math.atan2(s, c)]
        row = 1 - kind if kind < 2 else int(np.linalg.norm(m[1]) > np.linalg.norm(m[0]))
        length = np.linalg.norm(m[row])
        if length < 1e-12:
            return []
        ratio = rhs[row] / length
        if abs(ratio) > 1 + 1e-9:
            return []
        middle, half = math.atan2(m[row, 1], m[row, 0]), math.acos(max(-1.0, min(1.0, ratio)))
        return [middle + half, middle - half]

    def _carry(self, k, x, angle):
        return rotation(self.w[k] * angle) @ (x - self.c[k]) + self.c[k]

    # ---- any arm: damped least squares from many starting points at once
    def _search(self, point, axes, reference, mode, seeds, clip=False):
        """([q that reach the target], the q that came nearest)."""
        low = np.where(np.isfinite(self.low), self.low, np.where(self.slides, -self.size, -math.pi))
        high = np.where(np.isfinite(self.high), self.high, np.where(self.slides, self.size, math.pi))
        q = low + (high - low) * _spread(seeds, self.n)
        q[0] = np.clip(reference, low, high) if clip else reference
        rows = 3 if mode == "position" else 6
        weight = np.array([1 / self.size] * 3 + [1.0] * 3)[:rows]
        scale = np.where(self.slides, self.size, 1.0)
        damping = np.full(seeds, 1e-2)
        miss = self.error(q, point, axes, mode)[:, :rows] * weight
        cost = (miss ** 2).sum(1)
        for _ in range(120):
            J = self.jacobian(q)[:, :rows] * weight[:, None] * scale
            gram = np.swapaxes(J, 1, 2) @ J + damping[:, None, None] * np.eye(self.n)
            step = np.linalg.solve(gram, np.swapaxes(J, 1, 2) @ miss[..., None])[..., 0]
            step *= np.minimum(1.0, 0.6 / np.maximum(np.abs(step).max(1), 1e-12))[:, None]
            trial = q + step * scale
            if clip:
                trial = np.clip(trial, low, high)
            fresh = self.error(trial, point, axes, mode)[:, :rows] * weight
            value = (fresh ** 2).sum(1)
            better = value < cost
            q[better], miss[better], cost[better] = trial[better], fresh[better], value[better]
            damping = np.clip(np.where(better, damping * 0.2, damping * 5), 1e-12, 1e3)
            if (cost < 1e-20).all():
                break
        nearest = q[np.argmin(cost)]
        return [x for x, value in zip(q, cost) if value < 1e-12], nearest

    # ---------------------------------------------------------------- the reachable space
    def workspace(self, count=20000, seed=1):
        """(count, 3) points of the tool for coordinates spread evenly over the joints' ranges; a joint without limits
        counts as one full turn (a slider must have limits)."""
        for k in range(self.n):
            if self.slides[k] and not (np.isfinite(self.low[k]) and np.isfinite(self.high[k])):
                raise MotionError(f"{self.names[k]} slides without limits, so the reachable space has no end. Give the joint "
                                  "limits.")
        low = np.where(np.isfinite(self.low), self.low, -math.pi)
        high = np.where(np.isfinite(self.high), self.high, math.pi)
        q = low + (high - low) * _spread(count, self.n, seed)
        return np.concatenate([self.tool(part)[1] for part in np.array_split(q, max(1, count // 5000))])

    # ---------------------------------------------------------------- paths
    def point_to_point(self, start, end, duration=None, speed=None, acceleration=None, count=2):
        """Every joint from start to end together, without jumps in acceleration. The duration, or the shortest one
        for the joints' ``speed`` and ``acceleration`` limits (arrays, rad/s or m/s)."""
        start, end = np.asarray(start, float), np.asarray(end, float)
        way = np.abs(end - start)
        if duration is None:
            if speed is None and acceleration is None:
                raise MotionError("Give a duration, or the joints' largest speed or acceleration.")
            times = [0.0]
            if speed is not None:
                times.append(float((way * 1.875 / np.asarray(speed, float)).max()))
            if acceleration is not None:
                times.append(float(np.sqrt(way * (10 / math.sqrt(3)) / np.asarray(acceleration, float)).max()))
            duration = max(times)
        if duration <= 0:
            raise MotionError("The two positions are the same, or the duration is not positive.")
        for name, q in (("start", start), ("end", end)):
            over = self.beyond(q)
            if over:
                k = min(over)
                raise MotionError(f"The {name} position is beyond the limit of {self.names[k]} by {self.show(k, over[k])}.")
        t = np.linspace(0, duration, max(2, count))
        s, sd, sdd = _smooth(t / duration)
        return Motion(self, t, start + s[:, None] * (end - start), sd[:, None] * (end - start) / duration,
                      sdd[:, None] * (end - start) / duration ** 2)

    def line(self, start, point, axes=None, duration=1.0, count=61, mode="pose", most_step=0.6):
        """The tool in a straight line from where ``start`` puts it to ``point``, turning evenly to ``axes`` (None:
        keeps its direction). Refused with the place where it leaves the reach or a joint limit, or meets a
        singular position."""
        if duration <= 0:
            raise MotionError("The duration must be positive.")
        start = np.asarray(start, float)
        E0, p0 = self.tool(start)
        point = np.asarray(point, float)
        rows = 3 if mode == "position" else 6
        turn = np.zeros(3) if axes is None or mode == "position" else rotation_vector(np.asarray(axes) @ E0.T)
        way = np.concatenate([point - p0, turn])[:rows]
        if np.abs(way).max() < 1e-12:
            raise MotionError("The tool is already there.")
        t = np.linspace(0, duration, count)
        s, sd, sdd = _smooth(t / duration)
        q = np.empty((count, self.n))
        qd, qdd = np.zeros_like(q), np.zeros_like(q)
        now = start.copy()
        length = f"{np.linalg.norm(way[:3]) * 1000:.4g} mm"
        for k in range(count):
            where = p0 + s[k] * way[:3]
            E = rotation(s[k] * turn) @ E0 if mode == "pose" else None
            before = now
            now, ok = self._polish(now, where, E, mode)
            place = f"after {100 * s[k]:.0f} % of the line ({length})" if k else f"at the start of the line ({length})"
            if not ok:
                raise MotionError(f"The straight line leaves the arm's reach {place}.")
            if k and np.abs(np.where(self.slides, (now - before) / self.size, now - before)).max() > most_step:
                j = int(np.abs(now - before).argmax())
                raise MotionError(f"The straight line meets a singular position {place}: {self.names[j]} would have to jump "
                                  f"by {self.show(j, now[j] - before[j])}. Start from another arm position, or move joint by "
                                  "joint.")
            over = self.beyond(now)
            if over:
                j = max(over, key=over.get)
                raise MotionError(f"The straight line takes {self.names[j]} beyond its limit {place}.")
            q[k] = now
            J = self.jacobian(now)[:rows]
            weak = np.linalg.svd(self.scaled(now, mode), compute_uv=False)[min(rows, self.n) - 1]
            if weak < 1e-4:
                raise MotionError(f"The straight line passes through a singular position {place}. Start from another arm "
                                  "position, or move joint by joint.")
            qd[k] = np.linalg.lstsq(J, way * sd[k] / duration, rcond=None)[0]
            drift = self._drift(now, qd[k])[:rows]
            qdd[k] = np.linalg.lstsq(J, way * sdd[k] / duration ** 2 - drift, rcond=None)[0]
        motion = Motion(self, t, q, qd, qdd)
        fine = np.linspace(0, duration, 7 * (count - 1) + 1)
        place = self.tool(motion.at(fine))[1]
        along = _smooth(fine / duration)[0]
        motion.deviation = float(np.linalg.norm(place - p0 - along[:, None] * way[:3], axis=1).max())
        return motion

    def _drift(self, q, qd):
        """The tool's acceleration when the joints move at constant rates (the rate of the Jacobian times qd)."""
        h = 1e-5 / max(1.0, float(np.abs(qd).max()))
        return (self.jacobian(q + h * qd) - self.jacobian(q - h * qd)) @ qd / (2 * h)


class Motion:
    """The coordinates over time: positions, rates and accelerations at ``time``, smooth in between."""

    def __init__(self, robot, time, q, qd, qdd):
        self.robot, self.time, self.q, self.qd, self.qdd = robot, time, q, qd, qdd
        self.paths = [Path(time, q[:, k], qd[:, k], qdd[:, k]) for k in range(robot.n)]
        self.deviation = 0.0                                 # of the tool from its line, m
        self.note = ""                                       # what the reader of a report should know

    def at(self, times, order=0):
        return np.stack([p.sample(times, order) for p in self.paths], -1)

    def other_shape(self, goal):
        """What to say when a line brought the tool to its goal with the joints elsewhere than in ``goal``, or ''."""
        r, end = self.robot, self.q[-1]
        away = np.abs(end - goal) / np.where(r.slides, r.size, 1.0)
        far = [k for k in range(r.n) if away[k] > 1e-3]
        if not far:
            return ""
        lead = max(far, key=lambda k: away[k])
        others = f" ({len(far) - 1} other joint(s) differ too)" if len(far) > 1 else ""
        return (f"The line ends in another arm position than the taught one: {r.names[lead]} ends at "
                f"{r.show(lead, end[lead] + r.zero[lead])}, not {r.show(lead, goal[lead] + r.zero[lead])}{others}. The tool is "
                "where it should be, and the next move starts from there. Use Point to Point to get the taught joints.")

    def report(self):
        """Largest speeds and torques, and how near the motion comes to a singular position."""
        r = self.robot
        t = np.linspace(self.time[0], self.time[-1], 201)
        q, qd, qdd = (self.at(t, k) for k in range(3))
        torque = r.torques(q, qd, qdd)
        lines = [f"{'Joint':<20} {'from':>10} {'to':>10} {'speed':>12} {'torque':>12}"]
        for k in range(r.n):
            scale, unit, load = (1000, "mm", "N") if r.slides[k] else (180 / math.pi, "deg", "N m")
            ends = [(q[i, k] + r.zero[k]) * scale for i in (0, -1)]
            lines.append(f"{r.names[k][:20]:<20} {ends[0]:>10.3f} {ends[1]:>10.3f} "
                         f"{np.abs(qd[:, k]).max() * scale:>8.4g} {unit}/s {np.abs(torque[:, k]).max():>8.4g} {load}")
        weak = [r.dexterity(x)["smallest"] for x in q[::10]] if r.n >= 6 else []
        if weak:
            k = int(np.argmin(weak))
            lines.append(f"Smallest singular value of the scaled Jacobian: {weak[k]:.3g} at {t[::10][k]:.3g} s (0 is singular)")
        if self.note:
            lines.append(self.note)
        return "\n".join(lines)


def _smooth(x):
    """From 0 to 1 with zero rate and acceleration at both ends: value, rate and its rate."""
    return x ** 3 * (10 - 15 * x + 6 * x * x), 30 * x * x * (1 - x) ** 2, 60 * x * (1 - x) * (1 - 2 * x)


def _spread(count, n, seed=0):
    """Points evenly spread over the unit cube (additive recurrence of the generalised golden ratio)."""
    g = 2.0
    for _ in range(40):
        g = (1 + g) ** (1 / (n + 1))
    steps = g ** -np.arange(1, n + 1)
    return (0.5 + seed * 0.137 + np.outer(np.arange(1, count + 1), steps)) % 1.0


def _rotation_vectors(R):
    """The rotation vectors of matrices (..., 3, 3), also near half a turn."""
    v = np.stack([R[..., 2, 1] - R[..., 1, 2], R[..., 0, 2] - R[..., 2, 0], R[..., 1, 0] - R[..., 0, 1]], -1)
    s = np.linalg.norm(v, axis=-1)
    trace = np.trace(R, axis1=-2, axis2=-1)
    angle = np.arctan2(s, trace - 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        out = v * np.where(s > 1e-9, angle / s, 0.5)[..., None]
    half = (s <= 1e-6) & (trace < 0)
    if np.any(half):
        out = np.array(out)
        for index in np.argwhere(half):
            index = tuple(index)
            out[index] = rotation_vector(R[index])
    return out


def _bisect(f, a, b):
    fa = f(a)
    for _ in range(80):
        m = 0.5 * (a + b)
        fm = f(m)
        if fm == 0 or b - a < 1e-15:
            return m
        if fa * fm < 0:
            b = m
        else:
            a, fa = m, fm
    return 0.5 * (a + b)


def _lowest(f, a, b):
    ratio = (math.sqrt(5) - 1) / 2
    for _ in range(60):
        c, d = b - ratio * (b - a), a + ratio * (b - a)
        if f(c) < f(d):
            b = d
        else:
            a = c
    return 0.5 * (a + b)
