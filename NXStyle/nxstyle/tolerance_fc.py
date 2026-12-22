# SPDX-License-Identifier: LGPL-2.1-or-later
"""The accuracy of a mechanism in a document: deviations from the parts' PMI and from the Length and Joint Tolerances of
a Solution, and the analysis of its Accuracy Requirements (motion_tolerance)."""

import numpy as np

from . import motion_doc, motion_fc, motion_tolerance as mt
from .motion_core import MotionError, Pose

SAME_MM, SAME_RAD = 0.01, 1e-4         # a PMI's hole is a joint's when their axes agree this well
OVER_POSES = 60                        # of a solved motion, for the sensitivities over time
LOCATES = ("position", "concentricity", "symmetry")
ORIENTS = ("perpendicularity", "parallelism", "angularity")


def elements(sim, kind):
    return [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == kind and e.Active]


# --------------------------------------------------------------------------
# From the Solution's own elements
# --------------------------------------------------------------------------
def typed(e, reading):
    """The deviations of a Length Tolerance or a Joint Tolerance."""
    m = reading.mechanism
    uniform = e.Distribution == "Uniform"
    index, j = motion_doc.joint_of(e, reading)
    if motion_doc.kind_of(e) == "LengthTolerance":
        other, _j = motion_doc.joint_of(e, reading, "Joint2")
        if e.Plus + e.Minus <= 0:
            raise MotionError(f"{e.Label} gives no tolerance.")
        return [mt.length(m, index, other, e.Plus / 1000, e.Minus / 1000, uniform, source=e.Label)]
    if min(e.Clearance, e.BearingLength, e.Position1, e.Position2, e.Setting) < 0:
        raise MotionError(f"{e.Label}: tolerances cannot be negative.")
    out = []
    if e.Clearance:
        out += mt.play(m, index, e.Clearance / 1000, e.BearingLength / 1000, source=e.Label)
    for side, zone in (("a", e.Position1), ("b", e.Position2)):
        if zone:
            out.append(mt.place(m, index, side, zone / 1000, source=e.Label, uniform=uniform))
    if e.Setting:
        row = motion_doc.row_of(j.kind, "Automatic")
        if row is None:
            raise MotionError(f"{e.Label}: a {motion_fc.NATIVE[j.kind]} joint has no single position to set.")
        out.append(mt.setting(m, index, row, e.Setting * motion_doc.TO_SI[row], uniform, source=e.Label))
    if not out:
        raise MotionError(f"{e.Label} gives no tolerance.")
    return out


# --------------------------------------------------------------------------
# From the parts' PMI
# --------------------------------------------------------------------------
class _Feature:
    """A cylindrical feature a PMI is attached to, in assembly coordinates (m)."""

    def __init__(self, shape, to_assembly):
        from . import refs
        point, direction = refs.cylinder_axis(shape)
        self.point = np.array(to_assembly.multVec(point)) / 1000
        self.axis = np.array(to_assembly.Rotation.multVec(direction))
        self.axis /= np.linalg.norm(self.axis)
        ends = [(v.Point - point).dot(direction) for v in shape.Vertexes] or [0.0]
        self.length = (max(ends) - min(ends)) / 1000

    def joints(self, m, link):
        """The joints of ``link`` whose axis this feature carries: [(index, side)]."""
        out = []
        for i, j in enumerate(m.joints):
            if j.kind not in ("revolute", "cylindrical", "slider"):
                continue
            for side, on, point in (("a", j.a, j.point_a), ("b", j.b, j.point_b)):
                away = point - self.point
                if on == link and np.linalg.norm(np.cross(j.axis, self.axis)) < SAME_RAD and np.linalg.norm(
                        away - self.axis * (away @ self.axis)) * 1000 < SAME_MM:
                    out.append((i, side))
        return out


def _annotations(reading):
    """[(link, part label, PMI object, its dict, [_Feature])] of every part of the assembly."""
    from . import pmi_ui, refs
    out = []
    for c in reading.parts:
        link = reading.link_of[c.obj.Name]
        for obj, label, shape in motion_fc.solids(c, reading.home):
            source = obj.getLinkedObject(True) or obj
            own = {source.Name, *(o.Name for o in source.OutListRecursive)}
            to_assembly = shape.Placement.multiply(source.Shape.Placement.inverse())
            for o in pmi_ui.all_pmi(source.Document):
                picks = [(p, s) for p, subs in o.References for s in (subs or [""])]
                if not picks or not pmi_ui.valid(o) or any(p.Name not in own for p, _s in picks):
                    continue
                features = []
                for p, s in picks:
                    found = refs.resolve(p, s)
                    if refs.surface_kind(found) in ("cylinder", "circle"):
                        features.append(_Feature(found, to_assembly))
                out.append((link, label, o, pmi_ui.semantic(o), features))
    return out


def from_pmi(reading, own_play=()):
    """(deviations, notes) from the PMI on the parts: distances between the axes of two joints, positions and
    orientations of a joint's hole or pin, and the play that the sizes of hole and pin leave. ``own_play``: joints
    whose play a Joint Tolerance gives."""
    from . import pmi, pmi_ui
    m, out, notes, sizes = reading.mechanism, [], [], {}
    for link, label, o, a, features in _annotations(reading):
        general = pmi_ui.settings(o.Document)[1]
        where = [f.joints(m, link) for f in features]
        text = f"PMI {pmi.text(a)}"
        if a["kind"] == "dimension" and a["dim_type"] == "distance" and len(where) == 2 and where[0] and where[1]:
            plus, minus, _source = pmi.deviations(a, general)
            if plus + minus > 0:
                refusal = None
                for one, two in ((x, y) for x, _s in where[0] for y, _t in where[1]):
                    if one == two:
                        refusal = refusal or f"both its features are on the axis of {m.joints[one].label}."
                        continue
                    try:
                        found = mt.length(m, one, two, plus / 1000, minus / 1000, source=text,
                                          name=f"{label}: {m.joints[one].label} to {m.joints[two].label}")
                    except MotionError as e:                 # two joints on one axis, say
                        refusal = refusal or e
                        continue
                    found.part = label
                    out.append(found)
                    break
                else:
                    notes.append(f"{text} on {label} does not count: {refusal}")
        elif a["kind"] == "dimension" and a["dim_type"] in ("diameter", "radius") and not a.get("basic"):
            scale = 2 if a["dim_type"] == "radius" else 1
            low, high = (scale * v for v in pmi.size_limits(a, general))
            for found in where:
                for i, side in found:
                    sizes.setdefault(i, {}).setdefault(side, []).append((pmi.internal(a), low, high, f"{label} {pmi.text(a)}"))
        elif a["kind"] == "fcf" and a["characteristic"] in LOCATES + ORIENTS:
            bonus = pmi_ui.stack_values(o, "bonus")[1] * 2 if a.get("modifier") else 0.0
            zone = (a["tolerance"] + bonus) / 1000
            for f, found in zip(features, where):
                for i, side in found:
                    if a["characteristic"] in LOCATES:
                        out.append(mt.place(m, i, side, zone, f"{label}: place of {m.joints[i].label}",
                                            text + (" with bonus" if bonus else ""), "position"))
                    elif f.length > 0:
                        out.append(mt.tilt(m, i, side, zone / f.length, f"{label}: tilt of {m.joints[i].label}", text))
                    else:
                        continue
                    out[-1].part = label
    for i, sides in sorted(sizes.items()):
        if i in own_play:
            continue
        fits = [(abs(x[1] - y[1]), x, y) for x in sides.get("a", ()) for y in sides.get("b", ()) if x[0] != y[0]]
        if not fits:
            if sides.get("a") and sides.get("b"):
                notes.append(f"{m.joints[i].label}: both parts have a hole there, so the play depends on a pin that is not in "
                             "the assembly. Give it with a Joint Tolerance.")
            continue
        _gap, x, y = min(fits, key=lambda f: f[0])
        hole, pin = (x, y) if x[0] else (y, x)
        largest = hole[2] - pin[1]
        if largest <= 0:
            notes.append(f"{m.joints[i].label}: {hole[3]} on {pin[3]} is an interference fit, without play.")
        else:
            out += mt.play(m, i, largest / 1000, source=f"{hole[3]}, {pin[3]}")
    return out, notes


def deviations(sim, reading, use_pmi=True):
    """(all deviations, notes) of a Solution."""
    out, own_play = [], set()
    for e in elements(sim, "LengthTolerance") + elements(sim, "JointTolerance"):
        out += typed(e, reading)
        if motion_doc.kind_of(e) == "JointTolerance" and e.Clearance:
            own_play.add(motion_doc.joint_of(e, reading)[0])
    notes = []
    if use_pmi:
        more, notes = from_pmi(reading, own_play)
        out += more
    if not out:
        raise MotionError(f"{sim.Label} has no Length Tolerance and no Joint Tolerance"
                          + (", and the parts have no PMI at their joints." if use_pmi else ".")
                          + (" " + " ".join(notes) if notes else ""))
    return out, notes


# --------------------------------------------------------------------------
# The requirement
# --------------------------------------------------------------------------
def requirement(e, reading):
    """(requirement, direction or None, scale from SI, unit) of an Accuracy Requirement."""
    if e.LargestError < 0 or e.Samples < 1:
        raise MotionError(f"{e.Label}: the largest error cannot be negative, and at least one sample is needed.")
    if e.Quantity == "Joint":
        index, j = motion_doc.joint_of(e, reading)
        row = motion_doc.row_of(j.kind, "Automatic")
        if row is None:
            raise MotionError(f"{e.Label}: a {motion_fc.NATIVE[j.kind]} joint has no single position.")
        return mt.Coordinate(index, row), None, 1 / motion_doc.TO_SI[row], "deg" if row == "rz" else "mm"
    link = motion_doc.part_link(e, "Part", reading)
    direction = None
    if e.Measured == "Along Direction":
        direction = np.array(motion_doc.vector(e.Direction))
        if np.linalg.norm(direction) < 1e-9:
            raise MotionError(f"{e.Label}: the direction has no length.")
    return mt.Point(link, motion_doc.vector(e.Point, 1e-3)), direction, 1000.0, "mm"


class Outcome:
    """What the analysis of a requirement found: ``accuracy`` in the worst position, and ``series``: (times, largest
    error, 3 sigma) over the motion, or None."""

    def __init__(self, e, accuracy, scale, unit, time, series, notes):
        self.label, self.accuracy, self.scale, self.unit = e.Label, accuracy, scale, unit
        self.time, self.series, self.notes = time, series, notes

    @property
    def text(self):
        where = "as drawn" if self.time is None else f"at {self.time:.4g} s, where the error can be largest"
        lines = [self.accuracy.report(f"{self.label}: accuracy {where}", self.scale, self.unit)]
        if self.accuracy.limit:
            ok = self.accuracy.worst <= self.accuracy.limit * (1 + 1e-9)
            share = self.accuracy.outside * 100
            lines += ["", f"Largest error allowed: {self.accuracy.limit * self.scale:g} {self.unit}. "
                      + ("Every assembly meets it." if ok else f"{share:.3g} % of the simulated assemblies exceed it."
                         if share else "None of the simulated assemblies exceeds it, but the worst case would.")]
        if self.series:
            t, worst, _rss = self.series
            lines += ["", f"Over the motion the largest possible error is between {worst.min() * self.scale:.4f} and "
                      f"{worst.max() * self.scale:.4f} {self.unit} ({len(t)} positions)."]
        return "\n".join(lines + ([""] + [f"Note: {n}" for n in self.notes] if self.notes else []))


def analyse(e, sim, reading, solution=None):
    """The Outcome of an Accuracy Requirement. ``solution``: needed for "Over the Motion"."""
    found, notes = deviations(sim, reading, e.UsePMI)
    study = mt.Study(reading.mechanism, found)
    what, direction, scale, unit = requirement(e, reading)
    limit = e.LargestError / scale or None
    time = series = None
    pose = Pose(len(reading.mechanism.links))
    if e.Position == "Over the Motion":
        if solution is None:
            raise MotionError(f"{e.Label} is about the whole motion. Solve {sim.Label} first.")
        ks = np.unique(np.linspace(0, len(solution) - 1, min(OVER_POSES, len(solution))).astype(int))
        rough = []
        for k in ks:
            try:
                rough.append(mt.Accuracy(study, what, solution.pose(k), direction, None, samples=1, checks=0))
            except MotionError as exc:
                raise MotionError(f"{e.Label}, at {solution.time[k]:.4g} s: {exc}") from None
        worst = np.array([a.worst for a in rough])
        series = solution.time[ks], worst, np.array([a.rss for a in rough])
        k = ks[int(np.argmax(worst))]
        pose, time = solution.pose(k), float(solution.time[k])
    return Outcome(e, mt.Accuracy(study, what, pose, direction, limit, int(e.Samples)), scale, unit, time, series, notes)


def check(e, reading):
    """Raise a MotionError when the element cannot be used."""
    if motion_doc.kind_of(e) == "Accuracy":
        requirement(e, reading)
    else:
        typed(e, reading)

