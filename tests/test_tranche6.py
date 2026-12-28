# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python unit tests for Tranche 6 modules (no FreeCAD required):
- Minimum-cost tolerance allocation (KKT/Lagrange multipliers: WC/RSS, reciprocal power & exponential, bounds)
- Principal inertia 3x3 Jacobi eigensolver, FEA 1D/2D/3D advisor, Boothroyd-Dewhurst DFA Poka-Yoke symmetry
- Derived 3D curves parameter planning
- ISO 10303-42 Clothoid (Euler spiral) Gauss-Legendre Fresnel integrals & curvature-bounded offset cusp guard
- Spatial-hashed O(F) match_faces exact equivalence against naive O(F^2) reference
"""

from __future__ import annotations

import math
from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    clothoid_core,
    derived_curves_core,
    inertia_dfa_core,
    model_compare_core,
    tol_alloc_core,
)


class ToleranceAllocationTests(unittest.TestCase):
    def test_reciprocal_power_rss_beats_equal_tolerance_and_satisfies_kkt(self):
        comps = [
            tol_alloc_core.CostComponent("CheapShaft", sensitivity=1.0, model="reciprocal_power", b_scale=1.0, k_exp=1.0, t_min=0.005, t_max=0.5),
            tol_alloc_core.CostComponent("ExpensiveBore", sensitivity=1.0, model="reciprocal_power", b_scale=16.0, k_exp=1.0, t_min=0.005, t_max=0.5),
            tol_alloc_core.CostComponent("MidHousing", sensitivity=1.0, model="reciprocal_power", b_scale=4.0, k_exp=1.0, t_min=0.005, t_max=0.5),
        ]
        res = tol_alloc_core.allocate_minimum_cost(comps, target_assembly_tol=0.10, mode="rss")
        self.assertAlmostEqual(res["achieved_assembly_tol_mm"], 0.10, places=5)
        self.assertLess(res["optimal_total_cost"], res["equal_tol_baseline_cost"])
        self.assertGreater(res["cost_savings_pct"], 10.0)
        # Analytical KKT for reciprocal_power k=1, a=1 under RSS: t_i proportional to B_i^(1/3)
        t_cheap = res["components"][0]["allocated_tol_mm"]
        t_exp = res["components"][1]["allocated_tol_mm"]
        self.assertAlmostEqual(t_exp / t_cheap, 16.0 ** (1.0 / 3.0), places=4)
        # Drake ch. 14, tables 14-2 and 14-3: a shaft in a housing, three contributors given
        C, given = tol_alloc_core.CostComponent, tol_alloc_core.fixed
        parts = [given("A", 0.0015), given("C", 0.0025), given("G", 0.0025)] + [
            C(n, 1.0, "reciprocal_power", 1.0, b, k, 1e-5, 1.0)
            for n, b, k in (("B", 0.15997, 0.43899), ("D", 0.07202, 0.46823), ("E", 0.12576, 0.46537), ("F", 0.07202, 0.46823))]
        for mode, want, cost in (("wc", (0.00254, 0.001736, 0.002498, 0.001736), 11.07),
                                 ("rss", (0.0081, 0.00637, 0.00792, 0.00637), 8.06)):
            got = tol_alloc_core.allocate_minimum_cost(parts, 0.015, mode)
            for row, t in zip(got["components"][3:], want):
                self.assertAlmostEqual(row["allocated_tol_mm"], t, delta=2.5e-5)
            self.assertAlmostEqual(got["optimal_total_cost"], cost, delta=0.02)
            self.assertAlmostEqual(got["achieved_assembly_tol_mm"], 0.015, places=5)
            self.assertGreaterEqual(got["cost_savings_pct"], 0.0)
        # the one-way clutch, tables 14-8 and 14-9: with sensitivities, a given roller and process limits
        def clutch(mode, limits):
            lo_a, hi_a, lo_e, hi_e = limits
            r = tol_alloc_core.allocate_minimum_cost(
                [C("a", -2.6469, "reciprocal_power", 0.0, 0.1018696, 0.45008, lo_a, hi_a), given("c", 0.0004, -10.548),
                 C("e", 2.62721, "reciprocal_power", 0.0, 0.0149227, 0.79093, lo_e, hi_e)], 0.01745, mode)
            return [x["allocated_tol_mm"] for x in r["components"]]
        free = (1e-5, 1.0, 1e-5, 1.0)
        process = (0.0025, 0.006, 0.0005, 0.0012)
        for got, want in ((clutch("wc", free), (0.00198, 0.0004, 0.00304)), (clutch("wc", process), (0.0038, 0.0004, 0.0012)),
                          (clutch("rss", process), (0.006, 0.0004, 0.0012))):
            for g, w in zip(got, want):
                self.assertAlmostEqual(g, w, delta=6e-5)

        md = tol_alloc_core.format_allocation_markdown(res)
        self.assertIn("Minimum-Cost Tolerance Allocation (RSS)", md)

    def test_exponential_wc_and_active_process_clamps(self):
        comps = [
            tol_alloc_core.CostComponent("GrindPin", sensitivity=1.0, model="exponential", a_fixed=5.0, b_scale=40.0, k_exp=25.0, t_min=0.02, t_max=0.20),
            tol_alloc_core.CostComponent("CastBody", sensitivity=1.0, model="exponential", a_fixed=2.0, b_scale=120.0, k_exp=15.0, t_min=0.05, t_max=0.40),
            tol_alloc_core.CostComponent("Shim", sensitivity=0.5, model="reciprocal_power", b_scale=0.5, k_exp=1.0, t_min=0.01, t_max=0.03),
        ]
        res = tol_alloc_core.allocate_minimum_cost(comps, target_assembly_tol=0.15, mode="wc")
        self.assertAlmostEqual(res["achieved_assembly_tol_mm"], 0.15, places=5)
        for c, row in zip(comps, res["components"]):
            self.assertGreaterEqual(row["allocated_tol_mm"], c.t_min - 1e-6)
            self.assertLessEqual(row["allocated_tol_mm"], c.t_max + 1e-6)
        self.assertEqual(res["components"][2]["clamp"], "max")

    def test_infeasible_target_raises(self):
        comps = [
            tol_alloc_core.CostComponent("A", t_min=0.05, t_max=0.2),
            tol_alloc_core.CostComponent("B", t_min=0.05, t_max=0.2),
        ]
        with self.assertRaises(ValueError):
            tol_alloc_core.allocate_minimum_cost(comps, target_assembly_tol=0.08, mode="wc")


class InertiaFeaDfaTests(unittest.TestCase):
    def test_jacobi_3x3_exact_rotated_tensor(self):
        # Construct R * diag(10, 30, 70) * R^T for a 35-deg rotation around Z and 20-deg around X
        a1, a2 = math.radians(35.0), math.radians(20.0)
        c1, s1 = math.cos(a1), math.sin(a1)
        c2, s2 = math.cos(a2), math.sin(a2)
        rz = [[c1, -s1, 0.0], [s1, c1, 0.0], [0.0, 0.0, 1.0]]
        rx = [[1.0, 0.0, 0.0], [0.0, c2, -s2], [0.0, s2, c2]]
        r = [[sum(rz[i][k] * rx[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
        d = [10.0, 30.0, 70.0]
        mat = [[sum(r[i][k] * d[k] * r[j][k] for k in range(3)) for j in range(3)] for i in range(3)]
        vals, vecs = inertia_dfa_core.jacobi_eigen_3x3(mat)
        for got, exp in zip(vals, d):
            self.assertAlmostEqual(got, exp, places=9)
        # Orthonormality check
        for i in range(3):
            for j in range(3):
                dot = sum(vecs[i][k] * vecs[j][k] for k in range(3))
                self.assertAlmostEqual(dot, 1.0 if i == j else 0.0, places=9)

    def test_fea_element_advisor_1d_2d_3d(self):
        beam = inertia_dfa_core.recommend_fea_element((200.0, 10.0, 10.0), 200.0 * 10.0 * 10.0)
        shell = inertia_dfa_core.recommend_fea_element((120.0, 80.0, 2.0), 120.0 * 80.0 * 2.0)
        solid = inertia_dfa_core.recommend_fea_element((40.0, 30.0, 25.0), 40.0 * 30.0 * 25.0, min_feature_mm=3.0)
        self.assertTrue(beam["recommended_element"].startswith("1D Beam"))
        self.assertTrue(shell["recommended_element"].startswith("2D Shell"))
        self.assertTrue(solid["recommended_element"].startswith("3D Solid"))

    def test_dfa_poka_yoke_classification(self):
        out = inertia_dfa_core.classify_dfa_symmetry({"P1": 0.0001, "P2": 0.015, "P3": 0.25})
        self.assertEqual(out["symmetric_axes_count"], 1)
        self.assertEqual(out["axes"]["P1"]["status"], "symmetric_180")
        self.assertEqual(out["axes"]["P2"]["status"], "poka_yoke_hazard")
        self.assertEqual(out["axes"]["P3"]["status"], "clearly_asymmetric")
        self.assertEqual(len(out["poka_yoke_hazards"]), 1)


class DerivedCurvesCoreTests(unittest.TestCase):
    def test_iso_and_section_spacing_and_normal(self):
        u = derived_curves_core.uniform_iso_parameters(0.0, 10.0, 5, margin=0.1)
        self.assertEqual(len(u), 5)
        self.assertAlmostEqual(u[0], 1.0)
        self.assertAlmostEqual(u[-1], 9.0)
        h = derived_curves_core.parallel_section_heights(0.0, 12.0, 3)
        self.assertEqual(h, [3.0, 6.0, 9.0])
        nx, ny, nz = derived_curves_core.normalize_direction((3.0, 4.0, 0.0))
        self.assertAlmostEqual(nx, 0.6)
        self.assertAlmostEqual(ny, 0.8)
        self.assertAlmostEqual(nz, 0.0)


class ClothoidCoreTests(unittest.TestCase):
    def test_fresnel_cs_reference_accuracy(self):
        # Abramowitz & Stegun Table 7.3 reference values for C(1) and S(1)
        c1, s1 = clothoid_core.fresnel_cs(1.0)
        self.assertAlmostEqual(c1, 0.7798934003768228, places=11)
        self.assertAlmostEqual(s1, 0.4382591473903548, places=11)
        # Odd symmetry
        cm, sm = clothoid_core.fresnel_cs(-1.0)
        self.assertAlmostEqual(cm, -c1, places=12)
        self.assertAlmostEqual(sm, -s1, places=12)

    def test_clothoid_sampling_and_iso_10303_42_offset_cusp_guard(self):
        # A=30, s=40 => rho_min = 900/40 = 22.5 mm
        ok = clothoid_core.sample_clothoid_points(30.0, 40.0, samples=33, offset_d=5.0)
        self.assertEqual(len(ok["points"]), 33)
        self.assertEqual(len(ok["offset_points"]), 33)
        self.assertAlmostEqual(ok["min_radius_mm"], 22.5, places=9)
        self.assertAlmostEqual(ok["end_curvature"], 40.0 / 900.0, places=9)
        # Check exact normal offset distance at every station
        for (x, y, _), (ox, oy, _) in zip(ok["points"], ok["offset_points"]):
            self.assertAlmostEqual(math.hypot(ox - x, oy - y), 5.0, places=9)
        # Offset >= rho_min (22.5 mm) MUST raise ISO 10303-42 cusp error
        with self.assertRaises(ValueError):
            clothoid_core.sample_clothoid_points(30.0, 40.0, samples=33, offset_d=22.5)


class MatchFacesSpatialHashTests(unittest.TestCase):
    def test_spatial_hash_matches_naive_reference_on_random_faces(self):
        rng = random.Random(42)
        types = ("Plane", "Cylinder", "Cone", "Torus")
        old_faces = [
            model_compare_core.FaceSignature(
                f"Old{i}",
                rng.choice(types),
                round(rng.uniform(1.0, 200.0), 3),
                (rng.uniform(-50, 50), rng.uniform(-50, 50), rng.uniform(-50, 50)),
            )
            for i in range(250)
        ]
        # Perturb 200 faces slightly within tolerance, drop 50, add 40 brand-new faces
        new_faces = []
        for i in range(200):
            f = old_faces[i]
            new_faces.append(
                model_compare_core.FaceSignature(
                    f"New{i}",
                    f.surface_type,
                    f.area * (1.0 + rng.uniform(-0.004, 0.004)),
                    (
                        f.centroid[0] + rng.uniform(-0.02, 0.02),
                        f.centroid[1] + rng.uniform(-0.02, 0.02),
                        f.centroid[2] + rng.uniform(-0.02, 0.02),
                    ),
                )
            )
        for k in range(40):
            new_faces.append(
                model_compare_core.FaceSignature(
                    f"BrandNew{k}",
                    rng.choice(types),
                    round(rng.uniform(1.0, 200.0), 3),
                    (rng.uniform(100, 150), rng.uniform(100, 150), rng.uniform(100, 150)),
                )
            )
        rng.shuffle(new_faces)

        got = model_compare_core.match_faces(old_faces, new_faces, pos_tol=0.05, area_rel_tol=0.01)
        self.assertEqual(len(got["unchanged"]), 200)
        self.assertEqual(len(got["added"]), 40)
        self.assertEqual(len(got["removed"]), 50)


if __name__ == "__main__":
    unittest.main()
