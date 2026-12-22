# SPDX-License-Identifier: LGPL-2.1-or-later
"""Optimization of a design whose every trial is expensive and may fail: a CAD model rebuilt and a motion simulated
(numpy and SciPy, no FreeCAD).

One goal is minimized or maximized, the others are limits. The search is sequential quadratic programming with
gradients from small changes, which moves along the limits; then trials to both sides of every variable show whether it
had stopped too early. Several starting points look for other valleys. Variables with a step end on a multiple of it."""

import itertools
import math

import numpy as np

FEASIBLE = 1e-6               # a limit exceeded by less than this, relative to its size, is kept
CHANGE = 1e-4                 # of a variable's range: the change that gives a gradient
GAIN = 1e-6                   # of the goal's value: what is worth going on for
PATIENCE = 3                  # trials in a row closer together than CHANGE
AIMS = ["Minimize", "Maximize", "At Most", "At Least"]


class OptimizeError(ValueError):
    pass


class Failure(Exception):
    """Raised by the evaluation when a design cannot be built or solved; the text says why."""


class Settled(Exception):
    """The search no longer gains anything."""


class Enough(Exception):
    """The largest number of designs is reached."""


class Variable:
    def __init__(self, name, low, high, start, step=0.0, unit=""):
        self.name, self.low, self.high, self.start, self.step, self.unit = name, low, high, start, step, unit
        if not all(math.isfinite(x) for x in (low, high, start, step)):
            raise OptimizeError(f"{name}: its limits must be numbers.")
        if not low < high:
            raise OptimizeError(f"{name}: the lower limit is not below the upper one.")
        if not low <= start <= high:
            raise OptimizeError(f"{name} is {start:g} now, which is not between its limits {low:g} and {high:g}.")
        if step < 0 or step and self.multiple(high, math.floor) < self.multiple(low, math.ceil):
            raise OptimizeError(f"{name}: no multiple of {step:g} lies between its limits.")

    def multiple(self, value, to=round):
        """The multiple of the step at ``value``, below or above it."""
        return to(value / self.step + (1e-9 if to is math.floor else -1e-9 if to is math.ceil else 0.0)) * self.step

    def rounded(self, value):
        low, high = self.multiple(self.low, math.ceil), self.multiple(self.high, math.floor)
        return min(max(self.multiple(value), low), high)


class Goal:
    def __init__(self, name, aim, limit=0.0, unit=""):
        if aim not in AIMS:
            raise OptimizeError(f"{name}: {aim} is not one of {', '.join(AIMS)}.")
        self.name, self.aim, self.limit, self.unit = name, aim, float(limit), unit

    @property
    def is_limit(self):
        return self.aim in ("At Most", "At Least")


class Design:
    """One trial: the variables' values, the goals' values, or why it failed."""

    def __init__(self, x, values=None, error=""):
        self.x, self.values, self.error = tuple(float(v) for v in x), values, error
        self.objective, self.excess = math.inf, math.inf     # both relative; excess: the most a limit is exceeded by

    @property
    def feasible(self):
        return self.values is not None and self.excess <= FEASIBLE

    def better_than(self, other, by=0.0):
        if other is None or self.feasible != other.feasible:
            return other is None or self.feasible
        if self.feasible:
            return self.objective < other.objective - by
        return self.excess < other.excess - by


class Result:
    def __init__(self, variables, goals, first, best, history, notes, complete):
        self.variables, self.goals, self.first, self.best = variables, goals, first, best
        self.history, self.notes, self.complete = history, notes, complete
        self.doubts = {}                                     # goal's name: why its value is not the whole truth


class _Search:
    def __init__(self, evaluate, variables, goals, limit, cancelled, progress):
        self.evaluate, self.variables, self.goals = evaluate, variables, goals
        self.limit, self.cancelled, self.progress = limit, cancelled, progress
        self.low = np.array([v.low for v in variables])
        self.span = np.array([v.high - v.low for v in variables])
        self.known, self.history, self.best, self.scale = {}, [], None, None
        self.free = None                                     # the best design before the steps counted
        self.placed = False                                  # whether the sizes around it have been looked at

    def look(self, x):
        """The Design at ``x`` (the variables' own units); each is evaluated once, but counts for the best one every
        time."""
        x = np.clip(np.asarray(x, float), self.low, self.low + self.span)
        key = tuple(np.round((x - self.low) / self.span, 12))
        if key in self.known:
            out = self.known[key]
            if out.values is not None and out.better_than(self.best):
                self.best = out
            return out
        if self.cancelled():
            raise Enough
        if len(self.history) >= self.limit:
            raise Enough
        self.progress(len(self.history), self.best)
        try:
            values = [float(v) for v in self.evaluate(tuple(float(v) for v in x))]
            if not all(math.isfinite(v) for v in values):
                raise Failure("a goal has no value")
            out = Design(x, values)
        except Failure as e:
            out = Design(x, None, str(e))
        self.known[key] = out
        self.history.append(out)
        if out.values is not None:
            if self.scale is None:                           # relative to the limit, or to the value the design has now
                self.scale = [abs(g.limit) if g.is_limit and g.limit else abs(v) or 1.0
                              for g, v in zip(self.goals, out.values)]
            out.objective, out.excess = self.measure(out.values)
            if out.better_than(self.best):
                self.best = out
        return out

    def measure(self, values):
        objective, excess = 0.0, 0.0
        for g, v, s in zip(self.goals, values, self.scale):
            if g.aim == "Minimize":
                objective = v / s
            elif g.aim == "Maximize":
                objective = -v / s
            else:
                excess = max(excess, (v - g.limit) / s if g.aim == "At Most" else (g.limit - v) / s)
        return objective, excess

    def vector(self, design):
        """[objective, room under each limit...], or None for a design that failed."""
        if design.values is None:
            return None
        room = [(g.limit - v) / s if g.aim == "At Most" else (v - g.limit) / s
                for g, v, s in zip(self.goals, design.values, self.scale) if g.is_limit]
        return np.array([design.objective, *room])

    def slide(self, x, free):
        """Sequential quadratic programming from ``x`` over the variables ``free``."""
        from scipy.optimize import minimize
        x = np.array(x, float)
        base = (x - self.low) / self.span
        good = {"u": base[free].copy(), "v": self.vector(self.look(x)), "last": base[free], "idle": 0}
        if good["v"] is None:
            return

        def at(u):
            full = base.copy()
            full[free] = np.clip(u, 0, 1)
            return self.vector(self.look(self.low + full * self.span))

        def value(u):
            count = len(self.history)
            v = at(u)
            if len(self.history) > count:                    # not asked for before
                near = np.abs(u - good["last"]).max() < CHANGE
                good["last"], good["idle"] = np.array(u, float), good["idle"] + 1 if near else 0
                if good["idle"] >= PATIENCE:
                    raise Settled
            if v is None:                                    # worse the further it is from where it still worked
                far = float(np.linalg.norm(u - good["u"]))
                v = good["v"] + np.concatenate(([1.0 + 10 * far], np.full(len(good["v"]) - 1, -1.0 - 10 * far)))
            else:
                good["u"], good["v"] = np.array(u, float), v
            return v
        slopes = {}

        def slope(u):
            key = tuple(u)
            if key not in slopes:
                here, out = at(u), np.zeros((len(good["v"]), len(u)))
                if here is None:
                    return out
                for k in range(len(u)):
                    for h in ((CHANGE, -CHANGE) if u[k] + CHANGE <= 1 else (-CHANGE, CHANGE)):
                        moved = np.array(u, float)
                        moved[k] += h
                        there = at(moved) if 0 <= moved[k] <= 1 else None
                        if there is not None:
                            out[:, k] = (there - here) / h
                            break
                slopes[key] = out
            return slopes[key]
        limits = [{"type": "ineq", "fun": lambda u: value(u)[1:], "jac": lambda u: slope(u)[1:]}] if len(good["v"]) > 1 else ()
        try:
            minimize(lambda u: value(u)[0], base[free], jac=lambda u: slope(u)[0], bounds=[(0, 1)] * len(free),
                     constraints=limits, method="SLSQP", options={"maxiter": 60, "ftol": 1e-9})
        except Settled:
            pass

    def probe(self, design, free):
        """The best design a little to either side in one variable."""
        best = design
        for size in (0.02, 0.002):
            for k in free:
                for sign in (1, -1):
                    x = np.array(design.x)
                    x[k] += sign * size * self.span[k]
                    trial = self.look(x)
                    if trial.better_than(best, 10 * GAIN):
                        best = trial
        return best

    def descend(self, x, free):
        """The local optimum from ``x``."""
        start = self.look(x)
        if start.values is None:
            return None
        before, outer = self.best, start
        self.best = start                                    # the best of this descent
        try:
            for _round in range(8):                          # begun again until that gains nothing more
                before_round = self.best
                self.slide(self.best.x, free)
                self.probe(self.best, free)
                if not self.best.better_than(before_round, 10 * GAIN):
                    break
            outer = self.best
        finally:
            if before is not None and before is not start and not self.best.better_than(before):
                self.best = before
        return outer

    def on_steps(self, design):
        return all(not v.step or abs(v.rounded(x) - x) <= 1e-9 * v.step for v, x in zip(self.variables, design.x))

    def steps(self, notes):
        """The best design with every stepped variable on a multiple of its step."""
        stepped = [k for k, v in enumerate(self.variables) if v.step]
        rest = [k for k, v in enumerate(self.variables) if not v.step]
        target, self.free, self.best = np.array(self.best.x), self.best, None
        for d in self.history:                               # the present design may be on its steps, and others
            if d.values is not None and self.on_steps(d) and d.better_than(self.best):
                self.best = d

        def on_steps(x):
            x = np.array(x, float)
            for k in stepped:
                x[k] = self.variables[k].rounded(x[k])
            return x

        def follow(x):
            """Look at ``x``, the variables without steps following. Whether a design there keeps the limits."""
            trial = self.look(on_steps(x))
            found = trial
            if rest and trial.values is not None:
                before, self.best = self.best, trial
                try:
                    self.slide(trial.x, rest)
                finally:                                     # also when the largest number of designs is reached
                    found = self.best
                    if before is not None and not self.best.better_than(before):
                        self.best = before
            return found.feasible

        def around(k, reach):
            v = self.variables[k]
            base = v.multiple(target[k], math.floor)
            return sorted({v.rounded(base + n * v.step) for n in range(-reach, reach + 2)}, key=lambda s: abs(s - target[k]))
        for reach in (0, 1, 2):
            choices = [around(k, reach) for k in stepped]
            if reach and np.prod([len(c) for c in choices]) > 300:
                break
            if np.prod([len(c) for c in choices]) > 300:     # too many neighbours: one after the other
                follow(target)
                break
            works = False
            for values in itertools.product(*choices):
                x = target.copy()
                x[stepped] = values
                works = follow(x) or works
            if works:
                break
        self.placed = True
        if self.best is None:
            raise Failure("no design near the optimum can be built with its variables on their steps")
        while True:
            here = self.best
            for k in stepped:
                for sign in (1, -1):
                    x = np.array(here.x)
                    x[k] = self.variables[k].rounded(x[k] + sign * self.variables[k].step)
                    if x[k] != here.x[k]:
                        follow(x)
            if self.best is here or not self.best.better_than(here, GAIN):
                break
        notes.append("No design one step away in a single variable is better.")


def optimize(evaluate, variables, goals, starts=1, limit=300, cancelled=lambda: False, progress=lambda count, best: None):
    """``evaluate(x)`` gives the goals' values or raises Failure. Returns a Result, also when the largest number of
    designs is reached; None after a cancel."""
    if not variables:
        raise OptimizeError("There is no Variable to change.")
    aims = [g for g in goals if not g.is_limit]
    if len(aims) != 1:
        raise OptimizeError("One goal has to be minimized or maximized" + (
            "; the others can only be limits: " + ", ".join(g.name for g in aims) if aims else ", within the limits."))
    search = _Search(evaluate, variables, goals, limit, cancelled, progress)
    begin = np.array([v.start for v in variables])
    everything, notes, found = list(range(len(variables))), [], []
    first = None
    try:
        first = search.look(begin)
        if first.values is None:
            raise OptimizeError(f"The design as it is now cannot be evaluated: {first.error}")
        found.append(search.descend(begin, everything))
        random = np.random.default_rng(1)                    # always the same points
        for _ in range(starts - 1):
            found.append(search.descend(search.low + random.random(len(variables)) * search.span, everything))
        reached = [d for d in found if d is not None and d.feasible]
        if starts > 1 and reached:
            top = min(d.objective for d in reached)
            same = sum(d.objective <= top + 1e-3 * max(abs(top), 1e-3) for d in reached)
            notes.append(f"{same} of {starts} starting points led to the best design.")
        elif starts > 1:
            notes.append(f"None of {starts} starting points led to a design that keeps every limit.")
        if any(v.step for v in variables):
            search.steps(notes)
        complete = True
    except Enough:
        if cancelled():
            return None
        complete = False
        notes.append(f"Stopped after {limit} designs, before the search had ended; allow more of them.")
        if search.free is not None and not search.placed and search.free.better_than(search.best):
            search.best = search.free
        if search.best is not None and not search.on_steps(search.best):
            notes.append("The variables are not on their steps yet.")
    except Failure as e:
        raise OptimizeError(str(e)) from None
    if cancelled():
        return None
    if search.best is not None and search.on_steps(search.best):         # to the last digit
        search.best.x = tuple(float(v.rounded(x)) if v.step else x for v, x in zip(variables, search.best.x))
    return Result(variables, goals, first, search.best, search.history, notes, complete)
