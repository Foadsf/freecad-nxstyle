# SPDX-License-Identifier: LGPL-2.1-or-later
"""The space a motion needs: the box around it, the volume that parts sweep, and whether the parts keep to the Volume
Claims (claims.py) at every position of a solved motion."""

import math

import numpy as np

from . import motion_clearance, motion_fc
from .motion_core import MotionError

VIOLATED = ("hard", "containment")


def bodies(reading, members=None):
    """[(link index, shape in assembly coordinates)] of all parts, or of the component objects ``members``."""
    out = []
    for c in reading.parts:
        if members is None or c.obj in members:
            for _obj, _label, shape in motion_fc.solids(c, reading.home):
                out.append((reading.link_of[c.obj.Name], shape))
    return out


def outline(shapes):
    """[(link index, points (n, 3) mm)]: points of each shape whose box is the shape's within 1e-4 of its size."""
    from scipy.spatial import ConvexHull, QhullError
    out = []
    for link, shape in shapes:
        points = np.array([tuple(p) for p in shape.tessellate(max(shape.BoundBox.DiagonalLength * 1e-4, 1e-3))[0]])
        try:
            points = points[ConvexHull(points).vertices]
        except QhullError:                                   # flat: keep them all
            pass
        out.append((link, points))
    return out


def box(points, poses):
    """(lowest corner, highest corner) in mm of the box, along the assembly's axes, that holds the whole motion."""
    Q, d = poses
    low, high = np.full(3, math.inf), np.full(3, -math.inf)
    for link, x in points:
        for k in range(0, len(Q), 256):
            moved = np.einsum("tij,pj->tpi", Q[k:k + 256, link], x) + d[k:k + 256, None, link] * 1000
            low, high = np.minimum(low, moved.min((0, 1))), np.maximum(high, moved.max((0, 1)))
    return low, high


# --------------------------------------------------------------------------
# Volume Claims
# --------------------------------------------------------------------------
class Check:
    """A part against a claim: it has to stay in (``inside``) or out of it. ``zone`` is where it may not be."""

    def __init__(self, claim, inside, part, zone):
        self.claim, self.inside, self.part, self.zone = claim, inside, part, zone
        self.pair = None

    @property
    def violated(self):
        return self.pair.kind in VIOLATED

    @property
    def room(self):
        """How far the part stays from where it may not be, mm; negative: how deep it is in there."""
        return -self.pair.penetration if self.violated else self.pair.distance


def claim_checks(reading):
    """[Check] of every part of the assembly against every Volume Claim of its document. Claims stand still."""
    import Part
    from FreeCAD import Vector
    from . import claims
    found = claims.claims(reading.document)
    if not found:
        raise MotionError("The document has no Volume Claim. Make one with Assemblies > Volume Claim.")
    back = reading.home.inverse()

    def margined(offset, c, margin):
        shape, applied = offset
        if margin and not applied:     # against the claim without its margin, "ok" would be a false pass
            raise MotionError(f"{c.Label}: the {margin:g} mm margin could not be applied (offsetting the claim failed).")
        return shape

    def body(o, shape, link=0):
        shape = shape.copy()
        shape.Placement = back.multiply(shape.Placement)
        return motion_clearance.Body(o, shape, link)
    parts = {}
    for level in {c.Level for c in found}:
        parts[level] = [(c.obj, body(o, claims.global_shape(o), reading.link_of[c.obj.Name]))
                        for c in reading.parts for o in claims.expand([c.obj], level) if claims.global_shape(o).Solids]
    out = []
    for c in found:
        shape, margin = claims.global_shape(c), float(c.Margin)
        if shape.isNull() or not shape.Solids:
            raise MotionError(f"{c.Label} has no solid.")
        members = set(c.Members) if c.ClaimType == "Keep-in" else set()
        zones = {}
        for obj, part in parts[c.Level]:
            own = obj in members or reading.asm in members
            if own and getattr(c.Source, "SweptBy", None) is not None:
                continue                                     # the claim is the space these parts sweep
            if own not in zones:
                if own:                                      # everything around the claim, further than any part gets
                    b = shape.BoundBox
                    far = 10 * (reading.mechanism.size * 1000 + b.DiagonalLength)
                    around = Part.makeBox(b.XLength + 2 * far, b.YLength + 2 * far, b.ZLength + 2 * far,
                                          Vector(b.XMin - far, b.YMin - far, b.ZMin - far))
                    zones[own] = body(c, around.cut(margined(claims._inner(shape, margin), c, margin)))
                else:
                    zones[own] = body(c, margined(claims._grown(shape, margin), c, margin))
            out.append(Check(c, own, part, zones[own]))
    if not out:
        raise MotionError("No part of the assembly is under a Volume Claim.")
    return out


def check_claims(checks, poses, cancelled=lambda: False, progress=lambda fraction, text: None):
    """Fill in the checks over the motion; the worst first."""
    for k, c in enumerate(checks):
        if cancelled():
            break
        progress(k / len(checks), f"{c.part.Label} and {c.claim.Label}")
        c.pair = motion_clearance.examine(c.part, c.zone, poses, 0.0, cancelled)
    return sorted((c for c in checks if c.pair is not None), key=lambda c: c.room)


def claims_report(checks, times, label):
    bad = [c for c in checks if c.violated]
    w = min(max([14] + [len(c.part.Label) for c in checks]), 40)
    v = min(max([14] + [len(c.claim.Label) for c in checks]), 40)
    lines = [f"Volume Claims over the motion of {label}: {len(times)} positions to {times[-1]:.4g} s", "",
             f"{'Part':<{w}} {'Claim':<{v}} {'Has to stay':<11} {'Worst':<9} {'Room mm':>9} {'Volume mm³':>11} {'at s':>8}"]
    for c in checks:
        lines.append(f"{c.part.Label[:w]:<{w}} {c.claim.Label[:v]:<{v}} {'inside' if c.inside else 'outside':<11} "
                     f"{('OUTSIDE' if c.inside else 'INTRUSION') if c.violated else 'ok':<9} {c.room:>9.3f} "
                     f"{c.pair.volume:>11.1f} {times[c.pair.at]:>8.4g}")
    lines += ["", f"{len(bad)} part(s) leave their claim or enter another during the motion." if bad else
              "Every part keeps to the claims during the whole motion.",
              "Room: the distance to where the part may not be, the claim's margin included; negative: how deep it is in there.",
              f"Between two stored positions, a part near its worst one moves up to {max(c.pair.step for c in checks):.3g} mm."]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# The swept volume
# --------------------------------------------------------------------------
class Sweep:
    """``shape`` is the union in assembly coordinates; ``gap`` the most that a part can stick out of it at the motion's
    positions other than its ``count``, mm."""

    def __init__(self, shape, count, gap):
        self.shape, self.count, self.gap = shape, count, gap


def stations(shapes, poses, count):
    """(indices of at most ``count`` positions, the most that any point of the shapes is away from where it is at the
    nearest of them, mm). Between two poses no point moves further than the corner of the box that moves most."""
    Q, d = poses
    corners = []
    for link, shape in shapes:
        b = shape.BoundBox
        x = np.array([[x, y, z] for x in (b.XMin, b.XMax) for y in (b.YMin, b.YMax) for z in (b.ZMin, b.ZMax)])
        corners.append(np.einsum("tij,pj->tpi", Q[:, link], x) + d[:, None, link] * 1000)
    corners = np.concatenate(corners, axis=1)
    away = lambda k: np.linalg.norm(corners - corners[k], axis=2).max(1)

    def cover(chosen):
        nearest = np.full(len(Q), math.inf)
        for k in chosen:
            nearest = np.minimum(nearest, away(k))
        return float(nearest.max())
    # always the position furthest from those there are: for motions that go back and forth or turn several times
    spread, nearest = [0], away(0)
    while len(spread) < count and nearest.max() > 1e-6:
        spread.append(int(np.argmax(nearest)))
        nearest = np.minimum(nearest, away(spread[-1]))
    # the same way between all of them: better for a single pass
    way = np.concatenate(([0.0], np.cumsum(np.linalg.norm(np.diff(corners, axis=0), axis=2).max(1))))
    even = {int(np.argmin(np.abs(way - w))) for w in np.linspace(0, way[-1], count)}
    gap = float(nearest.max())
    return (sorted(even), cover(even)) if cover(even) < gap else (sorted(spread), gap)

def sweep(shapes, poses, count, cancelled=lambda: False, progress=lambda fraction, text: None):
    """The Sweep of ``shapes`` [(link, shape)] over the motion; None after a cancel. Unions are made two by two: one
    union of everything takes twenty times as long."""
    Q, d = poses
    chosen, gap = stations(shapes, poses, count)
    pieces, places = [], []
    for k in chosen:
        if any(max(np.abs(Q[k, i] - Q[j, i]).max() + np.abs(d[k, i] - d[j, i]).max() for i, _s in shapes) < 1e-7
               for j in places):
            continue                                         # a full turn ends where it began
        places.append(k)
        here = []
        for link, shape in shapes:
            moved = shape.copy()
            moved.Placement = motion_fc._placement(Q[k, link], d[k, link] * 1000).multiply(shape.Placement)
            here.append(moved)
        pieces.append(here[0] if len(here) == 1 else here[0].fuse(here[1:]))
    total, made = max(len(pieces) - 1, 1), 0
    while len(pieces) > 1:
        merged = []
        for a, b in zip(pieces[::2], pieces[1::2]):
            if cancelled():
                return None
            progress(made / total, f"Joining {len(places)} positions")
            merged.append(a.fuse(b))
            made += 1
        pieces = merged + pieces[len(merged) * 2:]
    shape = pieces[0]
    largest = max(s.Volume for _link, s in shapes)
    if shape.isNull() or not shape.isValid() or shape.Volume < largest * (1 - 1e-6):
        raise MotionError("FreeCAD could not join the positions into one solid. Try another number of positions, or fewer "
                          "parts.")
    return Sweep(shape, len(places), gap)
