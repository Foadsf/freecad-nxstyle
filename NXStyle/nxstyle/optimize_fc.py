# SPDX-License-Identifier: LGPL-2.1-or-later
"""Optimization of a mechanism's dimensions and settings: the Variables and Goals of a Solution, the document rebuilt for
every trial, and the motion solved again with the one compiled model (optimize_core searches).

``build`` works on the document and runs in FreeCAD's thread; ``values`` simulates and measures and may run in another."""

import math
import re

import FreeCAD as App
import numpy as np

from . import clearance_core as cc
from . import motion_clearance, motion_doc, motion_fc, motion_run, motion_space
from .motion_core import MotionError
from .optimize_core import Failure, Goal, OptimizeError, Variable, optimize

NUMBER = re.compile(r"^\s*=?\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*([^\d\s+\-*/^(.][^\s+\-*/^()]*)?\s*$")
DIMENSIONS = ("App::PropertyLength", "App::PropertyDistance", "App::PropertyAngle", "App::PropertyQuantityConstraint",
              "App::PropertyFloat")
ELEMENTS = ("DesignVariable", "DesignGoal")
LOOSE = "Not fully constrained, so other dimensions than the Variables can change with them: "
MEASURES = {
    "Largest Size": lambda v: np.abs(v).max(), "Largest": np.max, "Smallest": np.min, "Range": lambda v: v.max() - v.min(),
    "Final": lambda v: v[-1], "RMS": lambda v: math.sqrt(np.mean(v * v)), "Mean": np.mean}
MOTION = ("Motion Result", "Space of the Motion", "Clearance over Motion", "Volume Claims")


# --------------------------------------------------------------------------
# Parameters: the numbers of a document that can be changed
# --------------------------------------------------------------------------
def _expression(o, path):
    """The expression that sets a property, or None."""
    return next((e for p, e in getattr(o, "ExpressionEngine", None) or [] if p.lstrip(".") == path), None)


def _slides(e):
    """Whether an element of a Solution acts along a slide (N/mm, mm) rather than about an axis."""
    if getattr(e, "Attach", "Joint") != "Joint":
        return motion_doc.kind_of(e) == "Spring"
    kind = getattr(getattr(e, "Joint", None), "JointType", "")
    return kind == "Slider" or kind == "Cylindrical" and getattr(e, "Along", "") == "Translation"


class Parameter:
    """A number at ``path``, such as "Lengths.crank" (a spreadsheet's alias), "BarSketch.Length" (a sketch's named
    constraint), "Pad.Length" (a feature's property) or "MotionSpring.Damping" (a setting of the Solution)."""

    def __init__(self, doc, path):
        self.path = path.strip()
        name, _dot, self.key = self.path.partition(".")
        self.obj = o = doc.getObject(name)
        if o is None or not self.key:
            raise MotionError(f"The document has no parameter {self.path or '(none given)'}.")
        self.label = f"{o.Label}.{self.key}"
        self.unit = ""
        if o.TypeId == "Spreadsheet::Sheet":
            self.kind, self.cell = "cell", o.getCellFromAlias(self.key)
            found = self.cell and NUMBER.match(o.getContents(self.cell).lstrip("'"))
            if not found:
                raise MotionError(f"{self.label} " + ("is calculated from others, so it cannot be a Variable. Take those."
                                                      if self.cell else "is no alias of the spreadsheet."))
            self.unit = found.group(2) or ""
        elif o.isDerivedFrom("Sketcher::SketchObject") and self._constraint() is not None:
            self.kind = "constraint"
            c = self._constraint()
            if not c.Driving or _expression(o, f"Constraints.{self.key}"):
                raise MotionError(f"{self.label} is set by something else, so it cannot be a Variable.")
            self.unit = "deg" if c.Type == "Angle" else "" if c.Type in ("SnellsLaw", "Weight") else "mm"
        else:
            self.kind = "property"
            if self.key not in o.PropertiesList or o.getTypeIdOfProperty(self.key) not in DIMENSIONS:
                raise MotionError(f"{self.label} is not a number that can be changed.")
            if _expression(o, self.key):
                raise MotionError(f"{self.label} is calculated from others, so it cannot be a Variable. Take those.")
            value, element = getattr(o, self.key), motion_doc.kind_of(o)
            if element:
                unit = next(f.unit for f in motion_doc.ELEMENTS[element][2] if f.name == self.key)
                self.unit = unit[1 if _slides(o) else 0] if isinstance(unit, tuple) else unit
            elif hasattr(value, "Unit"):
                self.unit = {"Length": "mm", "Angle": "deg"}.get(value.Unit.Type, "")

    def _constraint(self):
        return next((c for c in self.obj.Constraints if c.Name == self.key), None)


    @property
    def value(self):
        if self.kind == "cell":
            return float(NUMBER.match(self.obj.getContents(self.cell).lstrip("'")).group(1))
        if self.kind == "constraint":
            return float(self.obj.getDatum(self.key).Value)
        value = getattr(self.obj, self.key)
        return float(getattr(value, "Value", value))

    def put(self, value):
        if self.kind == "cell":
            self.obj.set(self.cell, f"={float(value)!r} {self.unit}".rstrip())
        elif self.kind == "constraint":
            self.obj.setDatum(self.key, App.Units.Quantity(f"{float(value)!r} {self.unit}".strip()))
        else:
            setattr(self.obj, self.key, float(value))


def parameters(doc):
    """[Parameter] of all numbers in ``doc`` that a Variable can change."""
    paths = []
    for o in doc.Objects:
        element = motion_doc.kind_of(o)
        if o.TypeId == "Spreadsheet::Sheet":
            paths += [f"{o.Name}.{a}" for a in (o.getAlias(c) for c in o.getUsedCells()) if a]
        elif o.isDerivedFrom("Sketcher::SketchObject"):
            paths += [f"{o.Name}.{c.Name}" for c in o.Constraints if c.Name and c.Driving]
        elif element in ELEMENTS:
            continue
        elif element:
            shown = [f for f in motion_doc.ELEMENTS[element][2] if f.kind == "number" and counts(o, f)]
            paths += [f"{o.Name}.{f.name}" for f in shown]
        elif o.TypeId == "App::VarSet":
            paths += [f"{o.Name}.{p}" for p in o.PropertiesList if o.getTypeIdOfProperty(p) in DIMENSIONS]
        elif o.isDerivedFrom("Part::Feature"):
            paths += [f"{o.Name}.{p}" for p in o.PropertiesList if o.getTypeIdOfProperty(p) in DIMENSIONS[:-1]
                      and not {"Hidden", "ReadOnly"} & {str(s) for s in o.getEditorMode(p)}]
    out = []
    for path in paths:
        try:
            out.append(Parameter(doc, path))
        except MotionError:                                  # calculated from others
            continue
    return out


def counts(o, f):
    """Whether the field ``f`` of an element has a meaning with its present choices."""
    if f.when is None:
        return True
    other = next(x for x in motion_doc.ELEMENTS[motion_doc.kind_of(o)][2] if x.name == f.when[0])
    return counts(o, other) and getattr(o, other.name) in f.when[1]


# --------------------------------------------------------------------------
# The study
# --------------------------------------------------------------------------
def elements(sim, kind):
    return [e for e in motion_doc.elements(sim) if motion_doc.kind_of(e) == kind and e.Active]


def quantities(reading):
    """[(title, unit)] of a solved motion's results, without solving it."""
    return motion_run.quantities(motion_run.generate(reading.mechanism, reading.asm.Label))


def goal_unit(e, reading):
    if e.Quantity == "Motion Result":
        found = dict(quantities(reading))
        if e.Result not in found:
            raise MotionError(f"{e.Label}: the motion has no result {e.Result or '(none given)'}.")
        return found[e.Result]
    return {"Mass": "kg", "Volume": "mm³", "Space of the Motion": "mm³"}.get(e.Quantity, "mm")


def check(e, reading):
    """Raise a MotionError when a Variable or Goal by itself cannot be used."""
    try:
        if motion_doc.kind_of(e) == "DesignVariable":
            p = Parameter(e.Document, e.Parameter)
            Variable(p.label, e.Lower, e.Upper, p.value, e.Step, p.unit)
        else:
            if e.Part is not None:
                motion_doc.part_link(e, "Part", reading, ground=True)
            if e.Quantity == "Motion Result":                # a dialog's reading has no masses
                reading = motion_doc.read(motion_doc.simulation_of(e))
            goal_unit(e, reading)
            if e.Quantity == "Volume Claims":
                motion_space.claim_checks(reading)
    except OptimizeError as exc:
        raise MotionError(str(exc)) from None


class Job:
    """One trial after ``build``: what is left to simulate and measure, with nothing of the document in it that has to
    be read again: that may only be done in FreeCAD's thread, and the trial has been taken back by then."""

    def __init__(self, reading, given, sim, elements):
        self.reading, self.given = reading, given            # given: {goal index: value} that needs no motion
        self.duration, self.steps, self.tolerance = sim.Duration, sim.Steps, sim.Tolerance
        self.wanted = [(e.Quantity, e.Measure, e.Result) for e in elements]
        self.model = self.pairs = self.checks = self.points = None
        self.contacts = []                                   # pairs that the clearance goal leaves out


class Study:
    """The Variables and Goals of a Solution as a problem for optimize_core."""

    def __init__(self, sim, installation=None):
        self.sim, self.asm, self.document, self.installation = sim, sim.Assembly, sim.Document, installation
        reading = motion_doc.read(sim)
        self.variables, self.parameters = [], []
        for e in elements(sim, "DesignVariable"):
            p = Parameter(self.document, e.Parameter)
            if any(p.path == other.path for other in self.parameters):
                raise MotionError(f"{e.Label} is a second Variable for {p.label}.")
            try:
                self.variables.append(Variable(p.label, e.Lower, e.Upper, p.value, e.Step, p.unit))
            except OptimizeError as exc:
                raise MotionError(str(exc)) from None
            self.parameters.append(p)
        self.elements = elements(sim, "DesignGoal")
        self.goals = [Goal(e.Label, e.Aim, e.Limit, goal_unit(e, reading)) for e in self.elements]
        if not self.variables or not self.goals:
            raise MotionError(f"{sim.Label} has no {'Variable' if not self.variables else 'Goal'}. Add one with "
                              f"Optimization > {'Variable' if not self.variables else 'Goal'}.")
        self.quantities = [e.Quantity for e in self.elements]
        self.kinds = set(self.quantities)
        self.moves = bool(self.kinds & set(MOTION))
        if self.moves and sim.ModelFile:
            raise MotionError(f"{sim.Label} uses an edited model, which would not follow the dimensions. Clear Edited model "
                              "in the Solution first.")
        self.broken = self._broken()
        self.loose = [o.Label for o in dict.fromkeys(self._behind(self.asm)) if o.isDerivedFrom("Sketcher::SketchObject")
                      and not getattr(o, "FullyConstrained", True)]
        # the joints that say where the mechanism stands are held at the values it is drawn with
        m = reading.mechanism
        free = set(m.tree().independent) | {(i, row) for i, j in enumerate(m.joints) for row in j.driver}
        self.held = {(name, row): m.joints[i].zero[row] for name, i in reading.joint_of.items() for row in ("rz", "tz")
                     if (i, row) in free}
        self.clearance_set = None
        # pairs that touch or overlap as drawn, such as the two sides of a hinge: no dimension gives them room, so they
        # do not count. {(Name, Name): (label, label, how deep they overlap)}
        self.known_contacts = {}
        if "Clearance over Motion" in self.kinds:
            from . import clearance
            self.clearance_set = (clearance.sets(self.document)[-1:] or [None])[0]
            for a, b, _zone in motion_clearance.gather(reading, self.clearance_set)[0]:
                if clearance.distance(a.shape, b.shape) <= 1e-4:
                    common = a.shape.common(b.shape)
                    deep = clearance.penetration(common) if not common.isNull() and common.Volume > cc.VOLUME_TOL else 0.0
                    self.known_contacts[a.Name, b.Name] = a.Label, b.Label, deep

    def _behind(self, o):
        """What the assembly's parts are made from, in this document."""
        seen, todo = [], [o]
        while todo:
            for x in todo.pop().OutList:
                if x.Document is self.document and x not in seen:
                    seen.append(x)
                    todo.append(x)
        return seen

    def _broken(self):
        return {o.Name for o in self.document.Objects if not o.isValid()}

    # ---- in FreeCAD's thread
    def _shape(self, x):
        """The document with other parameter values, its assembly solved from where it is drawn."""
        for p, value in zip(self.parameters, x):
            try:
                p.put(value)
            except Exception as e:
                raise Failure(f"{p.label}: {str(e).strip() or 'refused'}") from None
        self.document.recompute()
        broken = sorted(self._broken() - self.broken)
        if broken:
            o = self.document.getObject(broken[0])
            raise Failure(f"{o.Label} cannot be rebuilt: {o.getStatusString()}")
        self.asm.solve()
        try:
            here = motion_fc.read(self.asm, masses=False)
            targets = {}
            for (name, row), value in self.held.items():
                i = here.joint_of[name]
                off = value - here.mechanism.joints[i].zero[row]
                targets[i, row] = math.remainder(off, 2 * math.pi) if row == "rz" else off
            if any(abs(v) > 1e-9 for v in targets.values()):
                pose, error = here.mechanism.solve(targets)
                if error > 1e-7:
                    raise Failure("the mechanism cannot be put together with its drives where they are drawn")
                here.show(pose)
        except MotionError as e:
            raise Failure(str(e)) from None

    def build(self, x):
        """The Job of a trial. The document is as it was afterwards, to the last digit, so that no design depends on those
        tried before."""
        undo, self.document.UndoMode = self.document.UndoMode, 1
        self.document.openTransaction("Trial")
        try:
            self._shape(x)
            return self._job()
        finally:
            self.document.abortTransaction()
            self.document.UndoMode = undo

    def _job(self):
        try:
            reading = motion_doc.read(self.sim)
            given = {}
            for k, e in enumerate(self.elements):
                if e.Quantity in ("Mass", "Volume"):
                    given[k] = self._amount(e, reading)
            job = Job(reading, given, self.sim, self.elements)
            if self.moves:
                job.model = motion_run.generate(reading.mechanism, self.asm.Label, adjustable=True)
            if "Space of the Motion" in self.kinds:
                job.points = motion_space.outline(motion_space.bodies(reading))
            if "Clearance over Motion" in self.kinds:
                pairs = motion_clearance.gather(reading, self.clearance_set)[0]
                job.pairs = [p for p in pairs if (p[0].Name, p[1].Name) not in self.known_contacts]
                job.contacts = [p for p in pairs if (p[0].Name, p[1].Name) in self.known_contacts]
            if "Volume Claims" in self.kinds:
                job.checks = motion_space.claim_checks(reading)
        except MotionError as e:
            raise Failure(str(e)) from None
        return job

    def _amount(self, e, reading):
        if e.Part is not None:
            chosen = [c for c in reading.parts if c.obj == e.Part]
        else:                                                # all parts that move
            chosen = [c for c in reading.parts if reading.link_of[c.obj.Name]]
        if e.Quantity == "Volume":
            return sum(s.Volume for c in chosen for _o, _l, s in motion_fc.solids(c, reading.home))
        if e.Part is None:
            return sum(link.mass for link in reading.mechanism.links[1:])
        solids = []
        for obj, label, shape in motion_fc.solids(chosen[0], reading.home):
            rho = motion_fc.density(obj)
            if not rho:
                raise MotionError(motion_fc.NO_MATERIAL.format(label))
            solids.append((rho, shape))
        return motion_fc.mass_properties(solids)[0]


    def apply(self, x):
        """Take a design over, as one step that Undo takes back."""
        self.document.openTransaction("Optimize")
        try:
            self._shape(x)
        except Failure as e:
            self.document.abortTransaction()
            raise MotionError(f"The design cannot be rebuilt: {e}") from None
        self.document.commitTransaction()

    # ---- in any thread
    def _solve(self, job, cancelled):
        from . import jmodelica
        try:
            return motion_run.solve(job.model.mechanism, job.duration, job.steps, job.tolerance, self.installation,
                                    cancelled=cancelled, model=job.model)
        except (MotionError, jmodelica.JModelicaError) as e:
            raise Failure(str(e)) from None

    def values(self, job, cancelled=lambda: False):
        """The goals' values of a trial."""
        solution = None
        if self.moves:
            solution = self._solve(job, cancelled)
            poses, table = (solution.Q, solution.d), None
        out = []
        for k, ((quantity, measure, name), g) in enumerate(zip(job.wanted, self.goals)):
            if k in job.given:
                out.append(job.given[k])
            elif quantity == "Motion Result":
                table = table or {title: v for title, _unit, v in solution.table()}
                out.append(float(MEASURES[measure](table[name])))
            elif quantity == "Space of the Motion":
                low, high = motion_space.box(job.points, poses)
                out.append(float(np.prod(high - low)))
            elif quantity == "Clearance over Motion":
                if not job.pairs:
                    raise Failure(f"{g.name}: no two parts are left to check")
                out.append(self._room([p[:2] for p in job.pairs], poses, cancelled))
            else:
                out.append(self._room([(c.part, c.zone) for c in job.checks], poses, cancelled))
        return out

    @staticmethod
    def _room(pairs, poses, cancelled):
        found = motion_clearance.closest(pairs, poses, cancelled)
        if found is None or cancelled():
            raise Failure("cancelled")
        return motion_clearance.room(found)

    def run(self, starts=1, limit=300, cancelled=lambda: False, progress=lambda fraction, text: None,
            in_freecad=lambda action: action()):
        """The optimize_core.Result, or None after a cancel. ``in_freecad`` runs an action in FreeCAD's thread."""
        def evaluate(x):
            return self.values(in_freecad(lambda: self.build(x)), cancelled)

        def say(count, best):
            text = f"Design {count + 1}"
            if best is not None:
                k = next(k for k, g in enumerate(self.goals) if not g.is_limit)
                text += f"; best: {self.goals[k].name} {best.values[k]:.5g} {self.goals[k].unit}" + (
                    "" if best.feasible else ", but not within the limits")
            progress(None if count == 0 else count / limit, text)
        try:
            found = optimize(evaluate, self.variables, self.goals, starts, limit, cancelled, say)
        except OptimizeError as e:
            raise MotionError(str(e)) from None
        if found and self.loose:
            found.notes.append(LOOSE + ", ".join(self.loose) + ".")
        if found and self.known_contacts:
            try:
                self._left_out(found, in_freecad, cancelled, progress)
            except Failure as e:
                found.notes.append(f"The pairs that were left out could not be checked in the best design: {e}")
            if cancelled():
                return None
        return found

    def _left_out(self, found, in_freecad, cancelled, progress):
        """Name the pairs that did not count, and look whether they collide in the best design."""
        goals = [g.name for g, e in zip(self.goals, self.quantities) if e == "Clearance over Motion"]
        for how, chosen in (("touch", [c for c in self.known_contacts.values() if not c[2]]),
                            ("overlap", [c for c in self.known_contacts.values() if c[2]])):
            if chosen:
                names = [f"{a} and {b}" + (f" ({deep:.3g} mm)" if deep else "") for a, b, deep in chosen]
                more = f", and {len(names) - 12} more" if len(names) > 12 else ""
                found.notes.append(f"Not counted in {', '.join(goals)}, because they {how} as drawn: "
                                   f"{', '.join(names[:12])}{more}.")
        progress(None, "Checking the pairs that were left out")
        job = in_freecad(lambda: self.build(found.best.x))
        solution = self._solve(job, cancelled)
        for a, b, _zone in job.contacts:
            if cancelled():
                return
            p = motion_clearance.examine(a, b, (solution.Q, solution.d), 0.0, cancelled)
            if p.volume > cc.VOLUME_TOL and p.penetration > self.known_contacts[a.Name, b.Name][2] + 1e-3:
                found.notes.append(f"But in this design {a.Label} and {b.Label} go {p.penetration:.3g} mm into each other at "
                                   f"{solution.time[p.at]:.4g} s. Clearance over Motion shows it.")
                found.doubts.update(dict.fromkeys(goals, "but see the pairs not counted"))


# --------------------------------------------------------------------------
# In words
# --------------------------------------------------------------------------
def rows(result):
    """([(variable, before, after, unit, remark)], [(goal, aim, before, after, unit, remark)])."""
    first, best = result.first, result.best
    changed, reached = [], []
    for v, a, b in zip(result.variables, first.x, best.x):
        slack = 1e-3 * (v.high - v.low)
        remark = "at its lower limit" if b <= v.low + slack else "at its upper limit" if b >= v.high - slack else ""
        changed.append((v.name, a, b, v.unit, remark))
    for g, a, b in zip(result.goals, first.values, best.values):
        remark = ""
        if g.is_limit:
            size = abs(g.limit) or abs(a) or 1.0
            over = (b - g.limit if g.aim == "At Most" else g.limit - b) / size
            remark = "NOT KEPT" if over > 1e-5 else "just kept" if over > -1e-3 else "kept"
        if g.name in result.doubts:
            remark = ", ".join(x for x in (remark, result.doubts[g.name]) if x)
        reached.append((g.name, g.aim + (f" {g.limit:g}" if g.is_limit else ""), a, b, g.unit, remark))
    return changed, reached


def report(result, label):
    best = result.best
    failed = [d for d in result.history if d.error]
    changed, reached = rows(result)
    lines = [f"Optimization of {label}: {len(result.history)} designs" + (f", {len(failed)} of them not possible" if failed
                                                                          else ""), ""]
    if best is result.first:
        lines.append("No better design was found than the present one.")
    elif not best.feasible:
        lines.append("No design was found that keeps every limit. This one comes closest.")
    else:
        lines.append("The best design found:" if result.complete else "The best design so far:")
    w = max([14] + [len(r[0]) for r in changed + reached])
    lines += ["", f"{'Variable':<{w}} {'Now':>12} {'Best':>12}"]
    lines += [f"{n:<{w}} {a:>12.6g} {b:>12.6g} {unit:<8} {remark}".rstrip() for n, a, b, unit, remark in changed]
    lines += ["", f"{'Goal':<{w}} {'':<20} {'Now':>12} {'Best':>12}"]
    lines += [f"{n:<{w}} {aim[:20]:<20} {a:>12.6g} {b:>12.6g} {unit:<8} {remark}".rstrip()
              for n, aim, a, b, unit, remark in reached]
    lines += [""] + result.notes
    lines.append("The search follows the slope from its starting points: a better design in another region is possible.")
    if failed:
        reasons = {}
        for d in failed:
            reasons.setdefault(d.error.splitlines()[0][:160], []).append(d)
        lines += ["", "Not possible:"] + [f"  {len(ds)} design(s): {text}" for text, ds in
                                          sorted(reasons.items(), key=lambda i: -len(i[1]))[:5]]
    return "\n".join(lines)
