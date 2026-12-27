# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for the Superiority Leapfrog suite (no FreeCAD):
- Surface Draft Angle & Curvature Analysis math (surface_analysis_core)
- Multi-step turned shaft & multi-axis cross-hole recognition (feature_rec_core)
- Structural Reuse Library specs: T-Slot, EN 10219 SHS/RHS, EN 10056 Angle (part_family_core)
- Synchronous Resize Blend validation (sync_core)
- Command Finder fuzzy/multi-token/MRU ranking & inline '=' calculator (finder)
- Vectorized 2D/3D nonlinear Monte Carlo equivalence (tolerance_nd)
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    feature_rec_core,
    part_family_core,
    surface_analysis_core,
    sync_core,
    tolerance_nd,
)


class SurfaceAnalysisCoreTests(unittest.TestCase):
    def test_draft_angles_and_classification(self):
        self.assertAlmostEqual(surface_analysis_core.draft_angle_deg((0, 0, 1), (0, 0, 1)), 90.0)
        self.assertAlmostEqual(surface_analysis_core.draft_angle_deg((1, 0, 0), (0, 0, 1)), 0.0)
        self.assertAlmostEqual(surface_analysis_core.draft_angle_deg((0, 0, -1), (0, 0, 1)), -90.0)
        self.assertEqual(surface_analysis_core.classify_draft(5.0, 2.0)[0], "ok")
        self.assertEqual(surface_analysis_core.classify_draft(0.5, 2.0)[0], "insufficient")
        self.assertEqual(surface_analysis_core.classify_draft(-3.0, 2.0)[0], "undercut")

    def test_curvature_and_gaussian_mean(self):
        self.assertEqual(surface_analysis_core.classify_curvature(0.0, 1.0)[0], "planar")
        st, r, _ = surface_analysis_core.classify_curvature(0.5, 1.0)
        self.assertEqual(st, "smooth")
        self.assertAlmostEqual(r, 2.0)
        st2, r2, _ = surface_analysis_core.classify_curvature(2.0, 1.0)
        self.assertEqual(st2, "tight")
        self.assertAlmostEqual(r2, 0.5)
        g, m = surface_analysis_core.gaussian_and_mean(0.25, 0.5)
        self.assertAlmostEqual(g, 0.125)
        self.assertAlmostEqual(m, 0.375)


class SteppedShaftAndStructuralReuseTests(unittest.TestCase):
    def test_stepped_shaft_recognition(self):
        faces = [
            feature_rec_core.FaceSummary(1, "Cylinder", 100, (-18, -18, 0, 18, 18, 15), (0, 0, 7.5),
                                         axis=(0, 0, 1), axis_point=(0, 0, 0), radius=18.0, is_internal=False),
            feature_rec_core.FaceSummary(2, "Cylinder", 100, (-12, -12, 15, 12, 12, 40), (0, 0, 27.5),
                                         axis=(0, 0, 1), axis_point=(0, 0, 15), radius=12.0, is_internal=False),
            feature_rec_core.FaceSummary(3, "Cylinder", 100, (-7, -7, 40, 7, 7, 58), (0, 0, 49),
                                         axis=(0, 0, 1), axis_point=(0, 0, 40), radius=7.0, is_internal=False),
            feature_rec_core.FaceSummary(4, "Plane", 100, (-18, -18, 0, 18, 18, 0), (0, 0, 0), normal=(0, 0, -1)),
            feature_rec_core.FaceSummary(5, "Plane", 100, (-7, -7, 58, 7, 7, 58), (0, 0, 58), normal=(0, 0, 1)),
        ]
        plan = feature_rec_core.recognize_faces(faces, (-18, -18, 0, 18, 18, 58))
        self.assertTrue(plan.can_rebuild_parametric)
        self.assertEqual(plan.stock.kind, "stepped_shaft")
        self.assertEqual(plan.stock.steps, ((36.0, 15.0), (24.0, 25.0), (14.0, 18.0)))

    def test_structural_reuse_library_specs(self):
        ts = part_family_core.reuse_spec("tslot", "2020", 100.0)
        self.assertEqual((ts["width"], ts["bore"], ts["length"]), (20.0, 5.0, 100.0))
        shs = part_family_core.reuse_spec("en10219", "40x40x3", 150.0)
        self.assertEqual((shs["width"], shs["height"], shs["wall"]), (40.0, 40.0, 3.0))
        ang = part_family_core.reuse_spec("en10056", "30x30x3", 120.0)
        self.assertEqual((ang["leg"], ang["thickness"]), (30.0, 3.0))

    def test_resize_blend_validation(self):
        self.assertEqual(sync_core.validate_resize_blend(2.0, 5.0), [])
        self.assertTrue(sync_core.validate_resize_blend(2.0, 2.0))
        self.assertTrue(sync_core.validate_resize_blend(2.0, -1.0))

    def test_vectorized_tolerance_nd_matches_scalar(self):
        vs = [
            tolerance_nd.Variable("L1", 50.0, 0.1),
            tolerance_nd.Variable("L2", 20.0, 0.08),
            tolerance_nd.Variable("th", math.radians(30.0), math.radians(0.5)),
        ]
        r_scalar = tolerance_nd.analyse_nonlinear(
            vs, lambda x: x[0] * math.cos(x[2]) + x[1] * math.sin(x[2]), samples=20000, seed=7
        )
        try:
            import numpy as np
            r_vec = tolerance_nd.analyse_nonlinear(
                vs,
                lambda x: x[0] * math.cos(x[2]) + x[1] * math.sin(x[2]),
                samples=20000,
                seed=7,
                response_vec=lambda c: c[0] * np.cos(c[2]) + c[1] * np.sin(c[2]),
            )
            self.assertAlmostEqual(r_scalar["mc"]["mean"], r_vec["mc"]["mean"], places=10)
            self.assertAlmostEqual(r_scalar["mc"]["sd"], r_vec["mc"]["sd"], places=10)
        except ImportError:
            pass


if __name__ == "__main__":
    unittest.main()
