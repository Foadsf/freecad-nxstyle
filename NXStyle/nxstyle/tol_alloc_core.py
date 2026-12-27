# SPDX-License-Identifier: LGPL-2.1-or-later
"""Minimum-Cost Tolerance Allocation Engine via KKT / Lagrange Multipliers (no FreeCAD).

Follows Drake (Dimensioning and Tolerancing Handbook, ch. 14), whose shaft-and-housing and clutch examples it
reproduces (tests/test_tranche6.py).
Solves the strictly convex constrained optimization problem:

    minimize    sum_i C_i(t_i)
    subject to  sum_i |a_i| * t_i <= T_asm          (mode="wc")
            or  sqrt(sum_i (a_i * t_i)^2) <= T_asm  (mode="rss")
            and t_min_i <= t_i <= t_max_i

Supported strictly convex, decreasing cost-vs-tolerance models:
- ``"reciprocal_power"``: ``C_i(t) = A_i + B_i / t^k_i``  (B_i > 0, k_i > 0)
- ``"exponential"``:      ``C_i(t) = A_i + B_i * exp(-k_i * t)``  (B_i > 0, k_i > 0)

``"fixed"`` is a contributor whose tolerance is given, such as a bought bearing: it takes its share of the budget
and costs ``A_i`` whatever the rest are.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import math


@dataclass(frozen=True)
class CostComponent:
    """One component dimension in a minimum-cost tolerance allocation problem."""

    name: str
    sensitivity: float = 1.0
    model: str = "reciprocal_power"  # "reciprocal_power" or "exponential"
    a_fixed: float = 0.0
    b_scale: float = 1.0
    k_exp: float = 1.0
    t_min: float = 0.005
    t_max: float = 1.0

    def cost(self, tol: float) -> float:
        t = max(float(tol), 1e-12)
        if self.model == "fixed":
            return self.a_fixed
        if self.model == "exponential":
            return self.a_fixed + self.b_scale * math.exp(-self.k_exp * t)
        return self.a_fixed + self.b_scale * (t ** (-self.k_exp))


def fixed(name: str, tolerance: float, sensitivity: float = 1.0, cost: float = 0.0) -> CostComponent:
    """A contributor with a given tolerance."""
    return CostComponent(name, sensitivity, "fixed", cost, 1.0, 1.0, tolerance, tolerance)


def _solve_component_t(c: CostComponent, lam: float, mode: str) -> float:
    """Compute optimal ``t_i(lam)`` clamped to ``[t_min, t_max]`` from KKT stationarity."""
    if c.model == "fixed":
        return c.t_min
    a = abs(float(c.sensitivity))
    if a < 1e-12 or lam <= 0.0:
        return c.t_max
    if c.model == "reciprocal_power":
        if mode == "wc":
            # k * B * t^(-(k+1)) = lam * |a|
            t_star = (c.k_exp * c.b_scale / (lam * a)) ** (1.0 / (c.k_exp + 1.0))
        else:
            # k * B * t^(-(k+1)) = 2 * lam * a^2 * t  => t^(k+2) = k*B / (2*lam*a^2)
            t_star = (c.k_exp * c.b_scale / (2.0 * lam * a * a)) ** (1.0 / (c.k_exp + 2.0))
        return max(c.t_min, min(c.t_max, t_star))

    # Exponential model: -C'(t) = k * B * exp(-k * t)
    if mode == "wc":
        # k * B * exp(-k*t) = lam * |a| => t = (1/k) * ln(k*B / (lam * |a|))
        ratio = (c.k_exp * c.b_scale) / (lam * a)
        if ratio <= 0.0:
            return c.t_max
        t_star = math.log(ratio) / c.k_exp
        return max(c.t_min, min(c.t_max, t_star))

    # RSS + exponential: solve f(t) = k*B*exp(-k*t) - 2*lam*a^2*t = 0 (strictly decreasing)
    def g(t: float) -> float:
        return c.k_exp * c.b_scale * math.exp(-c.k_exp * t) - 2.0 * lam * a * a * t

    lo, hi = c.t_min, c.t_max
    if g(lo) <= 0.0:
        return lo
    if g(hi) >= 0.0:
        return hi
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if g(mid) > 0.0:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _assembly_tol(components: list[CostComponent], tols: list[float], mode: str) -> float:
    if mode == "wc":
        return sum(abs(c.sensitivity) * t for c, t in zip(components, tols))
    return math.sqrt(sum((c.sensitivity * t) ** 2 for c, t in zip(components, tols)))


def allocate_minimum_cost(
    components: list[CostComponent],
    target_assembly_tol: float,
    mode: str = "rss",
) -> dict:
    """Solve the global minimum-cost tolerance allocation problem via Lagrange dual bisection."""
    if not components:
        raise ValueError("At least one CostComponent is required")
    if mode not in ("wc", "rss"):
        raise ValueError("mode must be 'wc' or 'rss'")
    t_asm = float(target_assembly_tol)
    if not math.isfinite(t_asm) or t_asm <= 0.0:
        raise ValueError("target_assembly_tol must be finite and positive")

    for c in components:
        if c.model not in ("reciprocal_power", "exponential", "fixed"):
            raise ValueError(f"Unknown cost model {c.model!r} on {c.name}")
        if c.b_scale <= 0.0 or c.k_exp <= 0.0:
            raise ValueError(f"Component {c.name} requires b_scale > 0 and k_exp > 0")
        if c.t_min <= 0.0 or c.t_max < c.t_min:
            raise ValueError(f"Component {c.name} requires 0 < t_min <= t_max")

    min_possible = _assembly_tol(components, [c.t_min for c in components], mode)
    max_possible = _assembly_tol(components, [c.t_max for c in components], mode)
    if min_possible > t_asm + 1e-12:
        raise ValueError(
            f"Infeasible assembly target {t_asm:.4f} mm: minimum achievable from process bounds is {min_possible:.4f} mm"
        )

    if max_possible <= t_asm + 1e-12:
        tols = [c.t_max for c in components]
        lam_star = 0.0
    else:
        # Bracket log(lam) so eval(lo) > t_asm and eval(hi) <= t_asm
        lo_log = -40.0
        hi_log = 40.0
        while _assembly_tol(components, [_solve_component_t(c, math.exp(lo_log), mode) for c in components], mode) <= t_asm:
            lo_log -= 20.0
            if lo_log < -200.0:
                break
        while _assembly_tol(components, [_solve_component_t(c, math.exp(hi_log), mode) for c in components], mode) > t_asm:
            hi_log += 20.0
            if hi_log > 200.0:
                break
        for _ in range(100):
            mid = 0.5 * (lo_log + hi_log)
            lam = math.exp(mid)
            cand = [_solve_component_t(c, lam, mode) for c in components]
            if _assembly_tol(components, cand, mode) > t_asm:
                lo_log = mid
            else:
                hi_log = mid
        lam_star = math.exp(0.5 * (lo_log + hi_log))
        tols = [_solve_component_t(c, lam_star, mode) for c in components]

    # The baseline: one tolerance for all that are free, as large as the budget allows with each within its limits.
    # Without the limits in it the baseline could break the budget and look cheaper than it can be.
    def equal(t):
        return [c.t_min if c.model == "fixed" else max(c.t_min, min(c.t_max, t)) for c in components]
    lo, hi = min(c.t_min for c in components), max(c.t_max for c in components)
    if _assembly_tol(components, equal(hi), mode) > t_asm:
        for _ in range(100):
            mid = 0.5 * (lo + hi)
            if _assembly_tol(components, equal(mid), mode) > t_asm:
                hi = mid
            else:
                lo = mid
        hi = lo
    eq_tols = equal(hi)
    eq_cost = sum(c.cost(t) for c, t in zip(components, eq_tols))

    opt_cost = sum(c.cost(t) for c, t in zip(components, tols))
    achieved = _assembly_tol(components, tols, mode)
    savings_pct = (100.0 * (eq_cost - opt_cost) / eq_cost) if eq_cost > 1e-12 else 0.0

    rows = []
    for c, t in zip(components, tols):
        clamp = "fixed" if c.model == "fixed" else "min" if abs(t - c.t_min) <= 1e-9 else "max" if abs(t - c.t_max) <= 1e-9 else "free"
        rows.append({
            "name": c.name,
            "model": c.model,
            "sensitivity": float(c.sensitivity),
            "allocated_tol_mm": round(t, 6),
            "cost": round(c.cost(t), 4),
            "clamp": clamp,
            "bounds": (c.t_min, c.t_max),
        })

    return {
        "mode": mode,
        "target_assembly_tol_mm": t_asm,
        "achieved_assembly_tol_mm": round(achieved, 6),
        "lambda": lam_star,
        "optimal_total_cost": round(opt_cost, 4),
        "equal_tol_baseline_cost": round(eq_cost, 4),
        "cost_savings_pct": round(savings_pct, 2),
        "components": rows,
    }


def format_allocation_markdown(result: dict) -> str:
    lines = [
        f"# Minimum-Cost Tolerance Allocation ({result['mode'].upper()})",
        "",
        f"- **Target assembly tolerance**: `{result['target_assembly_tol_mm']:.4f} mm` "
        f"(achieved `{result['achieved_assembly_tol_mm']:.4f} mm`)",
        f"- **Optimal total cost**: `{result['optimal_total_cost']:.2f}` vs equal-tolerance baseline "
        f"`{result['equal_tol_baseline_cost']:.2f}` (**{result['cost_savings_pct']:.1f}% savings**)",
        "",
        "| Component | Sensitivity | Model | Allocated Tol (mm) | Cost | Bound Status |",
        "|---|---:|---|---:|---:|---|",
    ]
    for r in result["components"]:
        lines.append(
            f"| {r['name']} | {r['sensitivity']:.3g} | {r['model']} | {r['allocated_tol_mm']:.5f} | {r['cost']:.2f} | {r['clamp']} |"
        )
    return "\n".join(lines) + "\n"


def format_allocation_json(result: dict) -> str:
    return json.dumps(result, indent=2)
