# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clearance and interference between parts over a whole motion, with Assembly Clearance's own classification
(clearance, clearance_core).

Each pair is looked at in the frame of its first part. From one stored position to another no point of the second part
moves further than the corner of its bounding box that moves most, so a pair that is far apart needs no new measurement
until that could have closed the gap. This leaves nothing out: the smallest distance is that of all stored positions."""

import math

import FreeCAD as App
import numpy as np

from . import clearance_core as cc
from . import motion_fc
from .motion_core import MotionError


class Body:
    """A solid with the link it moves with; ``shape`` is in the assembly's coordinates at the design pose, mm."""

    def __init__(self, o, shape, link):
        self.obj, self.Name, self.Label, self.shape, self.link = o, o.Name, o.Label, shape, link
        b = shape.BoundBox
        self.corners = np.array([[x, y, z] for x in (b.XMin, b.XMax) for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)])
        solid = shape.Solids[0]
        self.inside = np.array(solid.Vertexes[0].Point) if solid.Vertexes else np.array(solid.CenterOfMass)


class Pair:
    """What was found: ``kind`` and ``time index`` of the worst position; ``distance`` the smallest; ``drawn`` its kind
    as the assembly is drawn; ``first`` the index where it first is worse than drawn, or None; ``step``: the most the
    two move relative to each other between the stored positions next to the worst one."""

    def __init__(self, a, b, zone):
        self.a, self.b, self.zone = a, b, zone
        self.kind = self.drawn = self.first = None
        self.distance, self.volume, self.penetration, self.at, self.step = math.inf, 0.0, 0.0, 0, 0.0

    @property
    def worse(self):
        """Whether the motion makes it worse than the assembly as it is drawn."""
        return rank(self.kind) < rank(self.drawn)


def rank(kind):
    return cc.KINDS.index("hard" if kind == "containment" else kind) if kind else len(cc.KINDS)


def gather(reading, cset=None):
    """([(Body, Body, zone)], notes): the pairs of a Clearance Set, or all parts of the assembly that move relative to
    each other, without a clearance zone. Objects outside the assembly stand still."""
    from . import claims, clearance
    back = reading.home.inverse()

    def body(o):
        shape = claims.global_shape(o)
        if shape.isNull() or not shape.Solids:
            return None
        shape = shape.copy()
        shape.Placement = back.multiply(shape.Placement)
        top = getattr(o, "top", o)
        link = reading.link_containing(top)
        return Body(o, shape, 0 if link is None else link)
    notes = []
    if cset is None:
        first, second, rules, zone = claims.expand([c.obj for c in reading.parts], "Components"), [], {}, 0.0
    else:
        level = getattr(cset, "Level", "Top level")
        first, second = (claims.expand(_moving(reading, objects), level) for objects in (
            list(cset.Objects) or clearance.candidates(cset.Document), cset.SecondObjects))
        rules, notes = clearance.resolve_rules(cc.parse_rules(cset.PairRules), first + second)
        zone = float(cset.ClearanceZone)
    made = {o.Name: body(o) for o in first + second}
    pairs = [(a, b) for a in first for b in second if a.Name != b.Name] if second else [
        (a, b) for i, a in enumerate(first) for b in first[i + 1:]]
    out = []
    for a, b in pairs:
        one, two, rule = made[a.Name], made[b.Name], rules.get(cc.pair_key(a.Name, b.Name))
        if one is None or two is None or one.link == two.link or rule == "exclude":
            continue
        out.append((one, two, float(rule) if isinstance(rule, float) else zone))
    if not out:
        raise MotionError("No two parts of the assembly move relative to each other"
                          + (" among those of the Clearance Set." if cset is not None else "."))
    return out, notes


def _moving(reading, objects):
    """``objects`` with the parts of the assembly in place of the assembly itself, or of a group that it is in: as one
    object it would stand still."""
    out = {}

    def add(o):
        if o == reading.asm:
            for c in reading.parts:
                out.setdefault(c.obj.Name, c.obj)
        elif o.hasExtension("App::GroupExtension") and reading.asm in o.OutListRecursive:
            for member in o.Group:
                add(member)
        else:
            out.setdefault(o.Name, o)
    for o in objects:
        add(o)
    return list(out.values())


def boxes_apart(a, b, poses):
    """b seen from a at every position: (rotations, displacements in mm, its box's corners, the distance between the two
    boxes, which is never more than the true one, and whether the boxes share a face at most, so that the parts cannot
    overlap)."""
    Q, d = poses
    # a point x of b (design pose) is at R x + t in a's frame
    R = np.swapaxes(Q[:, a.link], 1, 2) @ Q[:, b.link]
    t = np.einsum("kji,kj->ki", Q[:, a.link], d[:, b.link] - d[:, a.link]) * 1000
    corners = np.einsum("kij,cj->kci", R, b.corners) + t[:, None]
    low, high = corners.min(1), corners.max(1)
    gap = np.maximum(np.maximum(low - a.corners.max(0), a.corners.min(0) - high), 0)
    shared = np.minimum(high, a.corners.max(0)) - np.maximum(low, a.corners.min(0))
    return R, t, corners, np.linalg.norm(gap, axis=1), shared.min(1) <= 1e-7


def room(pair):
    """How far the two stay apart, mm; negative: how deep one is in the other."""
    return -pair.penetration if pair.volume else pair.distance


def closest(pairs, poses, cancelled=lambda: False):
    """The Pair [(Body, Body)] with the least room. Of the others it is only known that they have more."""
    best = None
    for a, b in sorted(pairs, key=lambda p: boxes_apart(*p, poses)[3].min()):
        if cancelled():
            break
        found = examine(a, b, poses, 0.0, cancelled, math.inf if best is None else max(room(best), 0.0))
        if best is None or room(found) < room(best):
            best = found
    return best


def examine(a, b, poses, zone, cancelled=lambda: False, below=math.inf):
    """The Pair over ``poses``: [(rotation matrices (n, 3, 3), displacements (n, 3) in m)]. With ``below``, the smallest
    distance is only looked for as far as it is less than that."""
    from . import clearance
    out = Pair(a, b, zone)
    n = len(poses[0])
    R, t, corners, boxes, flat = boxes_apart(a, b, poses)
    before = b.shape.Placement
    moved = b.shape.copy()
    known = {}

    def measure(k):
        """(distance, kind, volume, penetration) at position k."""
        if k in known:
            return known[k]
        moved.Placement = motion_fc._placement(R[k], t[k]).multiply(before)
        distance, volume, depth = clearance.distance(a.shape, moved), 0.0, 0.0
        contained = distance > cc.DISTANCE_TOL and (
            a.shape.isInside(App.Vector(*(R[k] @ b.inside + t[k])), 1e-6, False)
            or b.shape.isInside(App.Vector(*(R[k].T @ (a.inside - t[k]))), 1e-6, False))
        if contained or distance <= cc.DISTANCE_TOL and not flat[k]:
            common = a.shape.common(moved)
            volume = common.Volume if not common.isNull() else 0.0
            if volume > cc.VOLUME_TOL:
                distance, depth = 0.0, clearance.penetration(common)
        kind = cc.classify(distance, volume, a.shape.Volume, moved.Volume, zone)
        known[k] = distance, kind, volume, depth
        return known[k]

    def note(k):
        distance, kind, volume, depth = measure(k)
        if out.kind is None and out.distance == math.inf or (rank(kind), distance, -volume) < (
                rank(out.kind), out.distance, -out.volume):
            out.kind, out.distance, out.volume, out.penetration, out.at = kind, distance, volume, depth, k
        return distance

    # where the boxes come nearest the distance is probably smallest: knowing it early saves most of the rest
    note(int(np.argmin(boxes)))
    k = 0
    while k < n:
        if cancelled():
            return out
        floor = max(min(out.distance, below), zone)
        if boxes[k] > floor or flat[k] and out.kind and rank(out.kind) <= rank("touching"):
            k += 1                                           # too far, or cannot get worse than touching
            continue
        distance = note(k)
        step = np.linalg.norm(corners[k + 1:] - corners[k], axis=2).max(1)
        reach = np.nonzero(step >= distance - max(min(out.distance, below), zone) - 1e-9)[0]
        k = k + 1 + int(reach[0]) if len(reach) else n
    here = Pair(a, b, zone)
    distance = clearance.analyse_pair(a, b, a.shape, b.shape, zone)
    out.drawn = here.drawn = distance[0]["kind"] if distance else None
    worse = sorted(k for k, m in known.items() if rank(m[1]) < rank(out.drawn))
    out.first = worse[0] if worse else None
    near = [j for j in (out.at - 1, out.at + 1) if 0 <= j < n]
    out.step = max((float(np.linalg.norm(corners[j] - corners[out.at], axis=1).max()) for j in near), default=0.0)
    return out


def check(pairs, poses, cancelled=lambda: False, progress=lambda fraction, text: None):
    """[Pair], the worst first."""
    out = []
    for k, (a, b, zone) in enumerate(pairs):
        if cancelled():
            break
        progress(k / len(pairs), f"{a.Label} and {b.Label}")
        out.append(examine(a, b, poses, zone, cancelled))
    return sorted(out, key=lambda p: (not p.worse, rank(p.kind), p.distance, -p.volume))


def report(found, times, label, notes=()):
    """The pairs as a table."""
    w = min(max([14] + [len(x.Label) for p in found for x in (p.a, p.b)]), 40)
    worse = [p for p in found if p.worse]
    lines = [f"Clearance over the motion of {label}: {len(found)} pair(s), {len(times)} positions to {times[-1]:.4g} s", "",
             f"{'Object 1':<{w}} {'Object 2':<{w}} {'As drawn':<11} {'Worst':<11} {'Distance':>9} {'Penetration':>11} "
             f"{'Volume mm³':>11} {'at s':>8} {'from s':>8}"]
    for p in found:
        lines.append(f"{p.a.Label[:w]:<{w}} {p.b.Label[:w]:<{w}} {p.drawn or 'clear':<11} {p.kind or 'clear':<11} "
                     f"{p.distance:>9.3f} {p.penetration:>11.3f} {p.volume:>11.1f} {times[p.at]:>8.4g} "
                     f"{'' if p.first is None else format(times[p.first], '.4g'):>8}")
    lines += ["", f"{len(worse)} pair(s) get worse than they are drawn." if worse else
              "No pair gets worse than it is drawn.",
              f"Between two stored positions, parts near their worst one move up to {max(p.step for p in found):.3g} mm "
              "relative to each other; a Solution with more steps looks closer."]
    return "\n".join(lines + [f"pair rule not applied: {n}" for n in notes])
