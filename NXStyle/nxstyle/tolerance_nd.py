# SPDX-License-Identifier: LGPL-2.1-or-later
"""2D/3D nonlinear vector-loop tolerance sensitivity, robust design & fastener joint engine.

Grounded in Drake (Dimensioning and Tolerancing Handbook, ch. 9-12), Fischer (Mechanical
Tolerance Stackup and Analysis, 2e), Cogorno (GD&T for Mechanical Design, 3e ch. 8), and
Ullman (The Mechanical Design Process, robust-design variance sensitivity).

Capabilities beyond base Siemens NX (which requires paid tolerance add-ons):
- Arbitrary 2D/3D nonlinear assembly response functions ``y = f(x_1, ..., x_n)`` with
  automatic central-difference Jacobian sensitivity factors ``a_i = df/dx_i``.
- Worst-case (linearized), RSS, MRSS, and vectorized Monte Carlo (with NumPy when
  present, deterministic pure-Python fallback otherwise) + Cp/Cpk/ppm.
- Robust-design variance contribution ranking (Ullman) showing which component
  tolerance dominates assembly variance.
- Cogorno floating and fixed fastener joint solver with ISO 273 clearance cross-check,
  Virtual Condition, Resultant Condition, and Zero-at-MMC bonus analysis.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
from typing import Callable

from . import hole_core, stackup

try:
    import numpy as _np
except Exception:  # pragma: no cover - optional speedup
    _np = None


@dataclass(frozen=True)
class Variable:
    """One uncertain input dimension or angle in a 2D/3D tolerance model."""

    name: str
    nominal: float
    plus: float
    minus: float | None = None
    distribution: str = "normal"  # "normal" or "uniform"
    unit: str = "mm"

    @property
    def minus_val(self) -> float:
        return abs(self.plus) if self.minus is None else float(self.minus)

    @property
    def mean(self) -> float:
        return self.nominal + 0.5 * (self.plus - self.minus_val)

    @property
    def tolerance(self) -> float:
        return 0.5 * (self.plus + self.minus_val)

    @property
    def upper(self) -> float:
        return self.nominal + self.plus

    @property
    def lower(self) -> float:
        return self.nominal - self.minus_val


def analyse_nonlinear(
    variables: list[Variable],
    response_fn: Callable[[list[float]], float],
    lsl: float | None = None,
    usl: float | None = None,
    samples: int = 20000,
    seed: int = 1,
    sigma: float = 3.0,
    step: float = 1e-6,
    response_vec: Callable | None = None,
) -> dict:
    """Evaluate a 2D/3D nonlinear tolerance function with Jacobian sensitivity + Monte Carlo."""
    if not variables:
        raise ValueError("At least one Variable is required")
    if sigma <= 0:
        raise ValueError("sigma must be positive")

    means = [v.mean for v in variables]
    y_mean = float(response_fn(means))
    y_nom = float(response_fn([v.nominal for v in variables]))

    # Central-difference sensitivity factors a_i = df/dx_i at the mean
    sensitivities: list[float] = []
    for i, var in enumerate(variables):
        h = max(step, abs(var.tolerance) * 1e-3, 1e-7)
        x_hi = list(means)
        x_lo = list(means)
        x_hi[i] += h
        x_lo[i] -= h
        df = (float(response_fn(x_hi)) - float(response_fn(x_lo))) / (2.0 * h)
        sensitivities.append(df)

    # Linearized WC, RSS, MRSS, variance share
    wc_terms = [abs(a) * v.tolerance for a, v in zip(sensitivities, variables)]
    t_wc = sum(wc_terms)
    var_terms = [
        (a * v.tolerance) ** 2 / 3.0 if v.distribution == "uniform" else (a * v.tolerance / sigma) ** 2
        for a, v in zip(sensitivities, variables)
    ]
    total_var = sum(var_terms)
    sd_lin = math.sqrt(total_var)
    t_rss = math.sqrt(sum(w * w for w in wc_terms))
    active = sum(1 for w in wc_terms if w > 0)
    cf = stackup.mrss_factor(t_wc, t_rss, active)
    t_mrss = cf * t_rss

    variance_share = [vt / total_var if total_var > 0 else 0.0 for vt in var_terms]
    ranked = sorted(
        [
            {
                "name": v.name,
                "sensitivity": a,
                "tolerance": v.tolerance,
                "wc_effect": w,
                "variance_pct": 100.0 * vs,
            }
            for v, a, w, vs in zip(variables, sensitivities, wc_terms, variance_share)
        ],
        key=lambda item: item["variance_pct"],
        reverse=True,
    )

    stat: dict[str, float] = {"mean": y_mean, "sd": sd_lin}
    if sd_lin > 0:
        p_lo = stackup.normal_cdf((lsl - y_mean) / sd_lin) if lsl is not None else 0.0
        p_hi = 1.0 - stackup.normal_cdf((usl - y_mean) / sd_lin) if usl is not None else 0.0
        stat["ppm"] = (p_lo + p_hi) * 1e6
        if lsl is not None and usl is not None:
            stat["cp"] = (usl - lsl) / (6.0 * sd_lin)
        ks = []
        if usl is not None:
            ks.append((usl - y_mean) / (3.0 * sd_lin))
        if lsl is not None:
            ks.append((y_mean - lsl) / (3.0 * sd_lin))
        if ks:
            stat["cpk"] = min(ks)

    mc = None
    if samples > 0:
        n = int(samples)
        if _np is not None:
            rng = _np.random.default_rng(int(seed))
            cols = []
            for v in variables:
                if v.tolerance == 0.0:
                    cols.append(_np.full(n, v.mean, dtype=_np.float64))
                elif v.distribution == "uniform":
                    cols.append(rng.uniform(v.lower, v.upper, size=n))
                else:
                    cols.append(rng.normal(v.mean, v.tolerance / sigma, size=n))
            if response_vec is not None:
                arr = _np.asarray(response_vec(cols), dtype=_np.float64)
            else:
                py_cols = [c.tolist() for c in cols]
                arr = _np.fromiter((float(response_fn(row)) for row in zip(*py_cols)), dtype=_np.float64, count=n)
            m_mc = float(arr.mean())
            sd_mc = float(arr.std())
            below = int(_np.count_nonzero(arr < lsl)) if lsl is not None else 0
            above = int(_np.count_nonzero(arr > usl)) if usl is not None else 0
            mc = {
                "samples": n,
                "seed": seed,
                "mean": m_mc,
                "sd": sd_mc,
                "min": float(arr.min()),
                "max": float(arr.max()),
                "below": below,
                "above": above,
                "ppm": (below + above) / n * 1e6,
            }
        else:
            rng = random.Random(seed)
            ys: list[float] = []
            below = above = 0
            for _ in range(n):
                xs = []
                for v in variables:
                    if v.tolerance == 0:
                        xs.append(v.mean)
                    elif v.distribution == "uniform":
                        xs.append(rng.uniform(v.lower, v.upper))
                    else:
                        xs.append(rng.gauss(v.mean, v.tolerance / sigma))
                val = float(response_fn(xs))
                ys.append(val)
                if lsl is not None and val < lsl:
                    below += 1
                if usl is not None and val > usl:
                    above += 1
            m_mc = sum(ys) / len(ys)
            sd_mc = math.sqrt(max(sum((y - m_mc) ** 2 for y in ys) / len(ys), 0.0))
            mc = {
                "samples": n,
                "seed": seed,
                "mean": m_mc,
                "sd": sd_mc,
                "min": min(ys),
                "max": max(ys),
                "below": below,
                "above": above,
                "ppm": (below + above) / len(ys) * 1e6,
            }

    return {
        "nominal": y_nom,
        "mean": y_mean,
        "sensitivities": sensitivities,
        "t_wc": t_wc,
        "t_rss": t_rss,
        "t_mrss": t_mrss,
        "mrss_cf": cf,
        "ranked_contributors": ranked,
        "stat": stat,
        "mc": mc,
    }


def solve_fastener_joint(
    joint_type: str,
    fastener_mmc: float,
    hole_mmc: float,
    hole_lmc: float,
    position_tol: float | None = None,
    tapped_tol: float | None = None,
    iso_size: str | None = None,
) -> dict:
    """Cogorno ch. 8 floating/fixed fastener joint calculator with VC/RC and ISO 273 check.

    - Floating: ``H = F + T`` (both mating parts have clearance holes).
    - Fixed:    ``H = F + t1 + t2`` (t1 = threaded/fixed hole, t2 = clearance hole).
    """
    if joint_type not in ("floating", "fixed"):
        raise ValueError("joint_type must be 'floating' or 'fixed'")
    if fastener_mmc <= 0 or hole_mmc <= 0 or hole_lmc < hole_mmc:
        raise ValueError("Require 0 < fastener_mmc, 0 < hole_mmc <= hole_lmc")

    clearance_mmc = hole_mmc - fastener_mmc
    if clearance_mmc < 0:
        raise ValueError(f"Interference at MMC: hole {hole_mmc} < fastener {fastener_mmc}")

    if joint_type == "floating":
        t_allow = clearance_mmc if position_tol is None else float(position_tol)
        margin = clearance_mmc - t_allow
        t_clear = t_allow
        t_fixed = 0.0
    else:
        if tapped_tol is None and position_tol is None:
            t_fixed = 0.5 * clearance_mmc
            t_clear = 0.5 * clearance_mmc
        elif tapped_tol is not None and position_tol is None:
            t_fixed = float(tapped_tol)
            t_clear = clearance_mmc - t_fixed
        elif position_tol is not None and tapped_tol is None:
            t_clear = float(position_tol)
            t_fixed = clearance_mmc - t_clear
        else:
            t_fixed = float(tapped_tol)
            t_clear = float(position_tol)
        margin = clearance_mmc - (t_fixed + t_clear)

    bonus_max = hole_lmc - hole_mmc
    vc_hole = stackup.virtual_condition(hole_mmc, t_clear, internal=True)
    rc_hole = stackup.resultant_condition(hole_mmc, hole_lmc, t_clear, internal=True)
    iso_ref = {}
    if iso_size:
        for std in ("ISO 273 Fine", "ISO 273 Medium", "ISO 273 Coarse"):
            d = hole_core.clearance_diameter(std, iso_size)
            if d is not None:
                iso_ref[std] = d

    return {
        "joint_type": joint_type,
        "fastener_mmc": float(fastener_mmc),
        "hole_mmc": float(hole_mmc),
        "hole_lmc": float(hole_lmc),
        "clearance_at_mmc": clearance_mmc,
        "clearance_hole_position_tol": t_clear,
        "fixed_hole_position_tol": t_fixed,
        "assembly_margin": margin,
        "assembles_worst_case": margin >= -1e-12,
        "max_bonus_tolerance": bonus_max,
        "zero_at_mmc_max_position": bonus_max,
        "hole_virtual_condition": vc_hole,
        "hole_resultant_condition": rc_hole,
        "iso_273_reference": iso_ref,
    }
