# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python unit tests for Tranche 3 superiority features (no FreeCAD required)."""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    face_finder_core as ff,
    model_health_core as mh,
    p21,
    surface_analysis_core as sa,
    sync_core,
    tolerance_nd as tnd,
)


class ModelHealthCoreTests(unittest.TestCase):
    def test_euler_poincare_box_and_through_hole_and_open_shell(self):
        # Simple cube: V=8, E=12, F=6, Loops=6, S=1 -> chi=2, genus=0
        box = mh.evaluate_euler_poincare(8, 12, 6, 6, 1, open_edges=0, non_manifold_edges=0, volume=1000.0)
        self.assertTrue(box.manifold_solid_ok)
        self.assertEqual(box.euler_characteristic, 2)
        self.assertAlmostEqual(box.genus, 0.0)

        # Box with 1 through-hole (1 seam-edge cylinder): V=10, E=15, F=7, Loops=9, S=1 -> chi=0, genus=1
        holed = mh.evaluate_euler_poincare(10, 15, 7, 9, 1, open_edges=0, non_manifold_edges=0, volume=800.0)
        self.assertTrue(holed.manifold_solid_ok)
        self.assertEqual(holed.euler_characteristic, 0)
        self.assertAlmostEqual(holed.genus, 1.0)

        # Open shell fails watertight check
        open_s = mh.evaluate_euler_poincare(8, 12, 5, 5, 1, open_edges=4, volume=None)
        self.assertFalse(open_s.manifold_solid_ok)
        self.assertTrue(any("open boundary" in n for n in open_s.notes))

    def test_edge_continuity_g0_near_g1_g1_g2(self):
        g2, ang, _ = mh.classify_edge_continuity((0, 0, 1), (0, 0, 1), k1=0.25, k2=0.251)
        self.assertEqual(g2, "G2")
        self.assertAlmostEqual(ang, 0.0, places=5)

        g1, _, _ = mh.classify_edge_continuity((0, 0, 1), (0, 0, 1), k1=0.0, k2=0.5)
        self.assertEqual(g1, "G1")

        # 3-degree unintended crease -> near-G1 warning
        ang3 = math.radians(3.0)
        ng1, deg, _ = mh.classify_edge_continuity((0, 0, 1), (math.sin(ang3), 0, math.cos(ang3)))
        self.assertEqual(ng1, "near-G1")
        self.assertAlmostEqual(deg, 3.0, places=3)

        g0, deg90, _ = mh.classify_edge_continuity((0, 0, 1), (1, 0, 0))
        self.assertEqual(g0, "G0")
        self.assertAlmostEqual(deg90, 90.0, places=3)

    def test_born_sliver_micro_and_health_score(self):
        self.assertEqual(mh.classify_born_attachment([("XY_Plane", "")])[0], "born_safe")
        self.assertEqual(mh.classify_born_attachment([("Pad", "Face6")])[0], "fragile_brep")
        geom = mh.detect_micro_and_sliver_issues(
            bbox_diag=100.0,
            edge_lengths=[20.0, 0.002, 50.0],
            face_metrics=[("Face1", 400.0, 80.0), ("Face2", 0.5, 40.0)],
        )
        self.assertEqual(len(geom["micro_edges"]), 1)
        self.assertEqual(len(geom["sliver_faces"]), 1)
        euler = mh.evaluate_euler_poincare(8, 12, 6, 6, 1, volume=1000.0)
        score, grade, findings = mh.score_model_health(
            euler, {"G2": 0, "G1": 2, "near-G1": 1, "G0": 10}, 1, 1,
            [{"name": "Sketch", "dof": 2}], [], [{"name": "Sketch001"}],
        )
        self.assertLess(score, 90)
        self.assertTrue(len(findings) >= 4)
        md = mh.format_health_markdown({
            "target": "Bracket", "score": score, "grade": grade,
            "euler": euler.as_dict(), "continuity": {"G2": 0, "G1": 2, "near-G1": 1, "G0": 10},
            "findings": findings, "rebuild_timings": [{"label": "Fillet", "type": "PartDesign::Fillet", "ms": 12.5, "share_pct": 80.0}],
        })
        self.assertIn("ISO 10303-42 Manifold", md)
        self.assertIn("Fillet", md)


class FaceFinderAndSyncRelationTests(unittest.TestCase):
    def test_face_finder_groups(self):
        faces = [
            ff.FaceDescriptor("Face1", "Plane", normal=(0, 0, 1), origin=(0, 0, 10)),
            ff.FaceDescriptor("Face2", "Plane", normal=(0, 0, 1), origin=(50, 0, 10)),
            ff.FaceDescriptor("Face3", "Plane", normal=(0, 0, -1), origin=(0, 0, 0)),
            ff.FaceDescriptor("Face4", "Cylinder", origin=(10, 10, 0), axis=(0, 0, 1), radius=3.0, is_concave=True, is_full_cylinder=True),
            ff.FaceDescriptor("Face5", "Cylinder", origin=(40, 10, 0), axis=(0, 0, 1), radius=3.0, is_concave=True, is_full_cylinder=True),
            ff.FaceDescriptor("Face6", "Cylinder", origin=(10, 10, 15), axis=(0, 0, 1), radius=5.0, is_concave=True, is_full_cylinder=True),
            ff.FaceDescriptor("Face7", "Cylinder", origin=(25, 25, 0), axis=(0, 0, 1), radius=3.0, is_concave=False, is_full_cylinder=False),
        ]
        self.assertEqual(ff.find_coplanar_faces(faces[0], faces), ["Face1", "Face2"])
        self.assertEqual(ff.find_parallel_faces(faces[0], faces), ["Face1", "Face2", "Face3"])
        self.assertEqual(ff.find_coaxial_faces(faces[3], faces), ["Face4", "Face6"])
        self.assertEqual(ff.find_equal_radius_faces(faces[3], faces, holes_only=True), ["Face4", "Face5"])
        self.assertEqual(ff.find_tangent_chain("Face1", {"Face1": {"Face2"}, "Face2": {"Face3"}}), ["Face1", "Face2", "Face3"])

    def test_coplanar_and_coaxial_math(self):
        is_par, dist = sync_core.coplanar_shift_distance((0, 0, 10), (0, 0, 1), (20, 0, 18), (0, 0, 1), offset=-2.0)
        self.assertTrue(is_par)
        self.assertAlmostEqual(dist, 6.0, places=6)

        shift = sync_core.coaxial_radial_shift((10, 20, 5), (0, 0, 1), (14, 17, 99), (0, 0, 1))
        self.assertAlmostEqual(shift[0], 4.0, places=6)
        self.assertAlmostEqual(shift[1], -3.0, places=6)
        self.assertAlmostEqual(shift[2], 0.0, places=6)


class SurfaceDiagnosticsAndVectorLoopTests(unittest.TestCase):
    def test_zebra_and_curvature_comb(self):
        v0 = sa.zebra_stripe_intensity((0, 0, 1), (0, 0, 1), stripes=16)
        self.assertIn(v0, (0.0, 1.0))
        rgba = sa.generate_zebra_rgba(32, 32, stripes=8)
        self.assertEqual(len(rgba), 32 * 32 * 4)

        # S-curve comb with one inflection
        pts = [
            ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.2),
            ((5.0, 0.0, 0.0), (0.0, 1.0, 0.0), 0.1),
            ((10.0, 0.0, 0.0), (0.0, -1.0, 0.0), 0.25),
        ]
        comb = sa.curvature_comb_points(pts, scale=10.0)
        self.assertEqual(len(comb["needles"]), 3)
        self.assertAlmostEqual(comb["min_radius_mm"], 4.0, places=5)
        self.assertEqual(comb["inflections"], 1)

    def test_vector_loop_matrix_solver_and_non_normal_distributions(self):
        # Classic 2D slider-crank vector loop:
        #   r*cos(theta) + L*cos(phi) - s = 0
        #   r*sin(theta) - L*sin(phi) = 0
        # Independent X = [r=30 +/-0.1, L=100 +/-0.2, theta=0.5 +/-0.01 rad]
        # Dependent   U = [phi, s]
        vars_ = [
            tnd.Variable("r", 30.0, 0.1, 0.1, distribution="triangular", mode=30.05),
            tnd.Variable("L", 100.0, 0.2, 0.2, distribution="skewed", skew=0.35),
            tnd.Variable("theta", 0.5, 0.01, 0.01, distribution="normal", unit="rad"),
        ]

        def residual(x, u):
            r, L, th = x
            phi, s = u
            return [
                r * math.cos(th) + L * math.cos(phi) - s,
                r * math.sin(th) - L * math.sin(phi),
            ]

        res = tnd.solve_vector_loop(vars_, ["phi", "s"], [0.15, 125.0], residual, samples=8000, seed=7)
        self.assertTrue(res["converged"])
        # Verify against analytical closed-form at x_mean
        r_m, L_m, th_m = [v.mean for v in vars_]
        phi_exact = math.asin(r_m * math.sin(th_m) / L_m)
        s_exact = r_m * math.cos(th_m) + L_m * math.cos(phi_exact)
        self.assertAlmostEqual(res["dependent_means"][0], phi_exact, places=8)
        self.assertAlmostEqual(res["dependent_means"][1], s_exact, places=8)

        # Verify analytical Jacobian ds/dr = cos(th) + sin(th)*tan(phi)
        # Wait: r*sin(th) = L*sin(phi) -> dphi/dr = sin(th)/(L*cos(phi))
        # ds/dr = cos(th) - L*sin(phi)*dphi/dr = cos(th) - sin(th)*tan(phi)
        dphi_dr = math.sin(th_m) / (L_m * math.cos(phi_exact))
        ds_dr = math.cos(th_m) - L_m * math.sin(phi_exact) * dphi_dr
        self.assertAlmostEqual(res["S"][0][0], dphi_dr, places=5)
        self.assertAlmostEqual(res["S"][1][0], ds_dr, places=5)
        self.assertGreater(res["dependents"][1]["t_wc"], res["dependents"][1]["t_rss"])
        self.assertAlmostEqual(res["dependents"][1]["mc"]["mean"], s_exact, delta=0.05)

    def test_p21_fast_roundtrip(self):
        f = p21.File(name="fast.step", schemas=("AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF",))
        r1 = f.add("CARTESIAN_POINT", "Plain", [1.0, 2.5, -3.0])
        r2 = f.add("CARTESIAN_POINT", "O'Reilly \\ dir", [4.0, 5.0, 6.0])
        self.assertEqual(int(r1), 1)
        self.assertEqual(int(r2), 2)
        f2 = p21.loads(p21.dumps(f))
        self.assertEqual(len(f2), 2)
        self.assertEqual(f2[r1].params[0], "Plain")
        self.assertEqual(f2[r2].params[0], "O'Reilly \\ dir")
        # Adding to a loaded File must continue above max existing ID (#3, not #1)
        r3 = f2.add("CARTESIAN_POINT", "Appended", [7.0, 8.0, 9.0])
        self.assertEqual(int(r3), 3)


if __name__ == "__main__":
    unittest.main()
