# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python Principal Inertia Tensor, FEA Element-Type Advisor & DFA Poka-Yoke Symmetry Auditor.

Grounded in Leake & Borgerson (FEA element dimensionality 1D/2D/3D, live mass/inertia) and
Ullman / Boothroyd-Dewhurst (Design for Assembly rotational symmetry & error-proofing Poka-Yoke).
"""

from __future__ import annotations

import json
import math

MATERIAL_DENSITIES_KG_M3 = {
    "Steel (AISI 1045 / 304)": 7850.0,
    "Aluminum 6061-T6": 2700.0,
    "Titanium Ti-6Al-4V": 4430.0,
    "Brass C360": 8500.0,
    "Copper C110": 8960.0,
    "PEEK": 1320.0,
    "ABS": 1040.0,
}


def jacobi_eigen_3x3(sym_mat: list[list[float]], max_iter: int = 50, tol: float = 1e-12) -> tuple[list[float], list[tuple[float, float, float]]]:
    """Exact symmetric 3x3 Jacobi eigensolver returning sorted eigenvalues & orthonormal eigenvectors."""
    a = [list(map(float, row)) for row in sym_mat]
    v = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for _ in range(max_iter):
        # Find largest off-diagonal element
        pairs = ((0, 1), (0, 2), (1, 2))
        p, q = max(pairs, key=lambda ij: abs(a[ij[0]][ij[1]]))
        apq = a[p][q]
        if abs(apq) <= tol:
            break
        app, aqq = a[p][p], a[q][q]
        tau = (aqq - app) / (2.0 * apq)
        t = math.copysign(1.0 / (abs(tau) + math.sqrt(1.0 + tau * tau)), tau) if tau != 0.0 else 1.0
        c = 1.0 / math.sqrt(1.0 + t * t)
        s = t * c
        # Rotate matrix A
        a[p][p] = app - t * apq
        a[q][q] = aqq + t * apq
        a[p][q] = a[q][p] = 0.0
        r = 3 - p - q
        arp, arq = a[r][p], a[r][q]
        a[r][p] = a[p][r] = c * arp - s * arq
        a[r][q] = a[q][r] = s * arp + c * arq
        # Accumulate eigenvectors
        for i in range(3):
            vip, viq = v[i][p], v[i][q]
            v[i][p] = c * vip - s * viq
            v[i][q] = s * vip + c * viq

    pairs_sorted = sorted(
        [(a[k][k], (v[0][k], v[1][k], v[2][k])) for k in range(3)],
        key=lambda item: item[0],
    )
    vals = [p[0] for p in pairs_sorted]
    vecs = [p[1] for p in pairs_sorted]
    return vals, vecs


def inertia_summary(
    volume_mm3: float,
    inertia_mm5: list[list[float]],
    cog_mm: tuple[float, float, float],
    density_kg_m3: float = 7850.0,
) -> dict:
    """Compute mass (kg), principal moments of inertia (kg*mm^2), principal axes, and radii of gyration (mm).

    OCCT ``Shape.MatrixOfInertia`` assumes unit density in mm^5; multiplying by
    ``density_kg_m3 * 1e-9`` (kg/mm^3) converts directly to ``kg*mm^2``.
    """
    rho = float(density_kg_m3) * 1e-9  # kg / mm^3
    mass_kg = max(float(volume_mm3), 0.0) * rho
    scaled = [[float(inertia_mm5[i][j]) * rho for j in range(3)] for i in range(3)]
    vals, vecs = jacobi_eigen_3x3(scaled)
    gyr = [math.sqrt(max(iv, 0.0) / mass_kg) if mass_kg > 1e-15 else 0.0 for iv in vals]
    return {
        "density_kg_m3": float(density_kg_m3),
        "volume_mm3": round(float(volume_mm3), 3),
        "mass_kg": round(mass_kg, 6),
        "mass_g": round(mass_kg * 1000.0, 3),
        "cog_mm": tuple(round(c, 4) for c in cog_mm),
        "principal_moments_kg_mm2": [round(x, 6) for x in vals],
        "principal_axes": [tuple(round(c, 6) for c in ax) for ax in vecs],
        "radii_of_gyration_mm": [round(r, 4) for r in gyr],
    }


def recommend_fea_element(bbox_dims_mm: tuple[float, float, float], volume_mm3: float, min_feature_mm: float | None = None) -> dict:
    """Geometry-aware FEA element dimensionality advisor (Leake & Borgerson: 1D Beam / 2D Shell / 3D Solid)."""
    dims = sorted(max(float(d), 1e-6) for d in bbox_dims_mm)
    d_min, d_mid, d_max = dims
    aspect_beam = d_max / d_mid
    aspect_shell = d_mid / d_min
    fill_ratio = float(volume_mm3) / (d_min * d_mid * d_max)

    if aspect_beam >= 8.0 and (d_max / d_min) >= 10.0:
        elem = "1D Beam (Timoshenko/Euler-Bernoulli)"
        reason = f"High slenderness L/W={aspect_beam:.1f} >= 8 (rod, shaft, or frame member)"
        mesh_size = round(max(d_min * 0.5, d_max / 40.0), 3)
    elif aspect_shell >= 10.0 or (fill_ratio < 0.25 and d_min <= 0.1 * d_max):
        elem = "2D Shell (Mid-Surface Quad/Tri)"
        reason = f"Thin-walled geometry W/t={aspect_shell:.1f} (fill={fill_ratio:.2f}); shells avoid shear locking"
        mesh_size = round(max(d_min * 1.5, d_max / 50.0), 3)
    else:
        elem = "3D Solid (Quadratic Tet10 / Hex20)"
        reason = f"Bulky 3D aspect ({d_max:.1f} x {d_mid:.1f} x {d_min:.1f} mm); use 3D continuum elements"
        base_h = min(d_min / 3.0, d_max / 20.0)
        if min_feature_mm is not None and min_feature_mm > 0.0:
            base_h = min(base_h, max(min_feature_mm * 0.5, 0.2))
        mesh_size = round(max(base_h, 0.2), 3)

    return {
        "recommended_element": elem,
        "reason": reason,
        "target_mesh_size_mm": mesh_size,
        "sorted_extents_mm": [round(d_min, 3), round(d_mid, 3), round(d_max, 3)],
        "fill_ratio": round(fill_ratio, 3),
    }


def classify_dfa_symmetry(axis_asymmetries: dict[str, float], sym_tol: float = 0.002, poka_yoke_hi: float = 0.10) -> dict:
    """Classify Boothroyd-Dewhurst / Ullman 180-deg rotational symmetry & Poka-Yoke assembly risk.

    ``axis_asymmetries`` maps axis label -> normalized symmetric-difference ratio ``[0, 1]``.
    - ``< sym_tol``: true 180-deg symmetry (ideal for automated feeding & easy orientation)
    - ``sym_tol <= ratio <= poka_yoke_hi``: NEARLY SYMMETRIC Poka-Yoke hazard (easy to install backwards!)
    - ``> poka_yoke_hi``: unmistakably asymmetric (self-keying)
    """
    axes_out = {}
    hazards = []
    sym_count = 0
    for ax, ratio in axis_asymmetries.items():
        r = max(0.0, min(1.0, float(ratio)))
        if r < sym_tol:
            st = "symmetric_180"
            sym_count += 1
        elif r <= poka_yoke_hi:
            st = "poka_yoke_hazard"
            hazards.append(f"Axis {ax}: {100.0 * r:.2f}% asymmetry (nearly symmetric: risk of reversed assembly; add keying feature or make truly symmetric)")
        else:
            st = "clearly_asymmetric"
        axes_out[ax] = {"asymmetry_pct": round(100.0 * r, 3), "status": st}
    return {
        "axes": axes_out,
        "symmetric_axes_count": sym_count,
        "poka_yoke_hazards": hazards,
    }


def format_inertia_dfa_markdown(report: dict) -> str:
    m = report["inertia"]
    fea = report["fea_advisor"]
    dfa = report["dfa_symmetry"]
    lines = [
        f"# Mass, Principal Inertia, FEA & DFA Symmetry Report: {report.get('target', 'Part')}",
        "",
        "## Mass & Principal Inertia",
        f"- **Mass**: `{m['mass_g']:.3f} g` (`{m['mass_kg']:.6f} kg`) at `{m['density_kg_m3']:g} kg/m^3`",
        f"- **Volume**: `{m['volume_mm3']:.3f} mm^3` | **CoG**: `{m['cog_mm']}` mm",
        f"- **Principal Moments (I1, I2, I3)**: `{m['principal_moments_kg_mm2']}` kg*mm^2",
        f"- **Radii of Gyration (k1, k2, k3)**: `{m['radii_of_gyration_mm']}` mm",
        "",
        "## FEA Element-Type Advisor",
        f"- **Recommended**: `{fea['recommended_element']}` (target mesh size `{fea['target_mesh_size_mm']} mm`)",
        f"- **Rationale**: {fea['reason']}",
        "",
        "## Boothroyd-Dewhurst / Ullman DFA Symmetry & Poka-Yoke",
        f"- **180-deg symmetric principal axes**: `{dfa['symmetric_axes_count']}/3`",
    ]
    for ax, info in dfa["axes"].items():
        lines.append(f"  - `{ax}`: `{info['asymmetry_pct']:.3f}%` asymmetry -> `{info['status']}`")
    if dfa["poka_yoke_hazards"]:
        lines.append("- **POKA-YOKE WARNINGS**:")
        for h in dfa["poka_yoke_hazards"]:
            lines.append(f"  - {h}")
    return "\n".join(lines) + "\n"


def format_inertia_dfa_json(report: dict) -> str:
    return json.dumps(report, indent=2)
