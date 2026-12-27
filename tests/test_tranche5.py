# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python unit tests for Tranche 5 features (Model Compare, DFM Check, Variable Blend, Law Extension)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    dfm_check_core as dfm,
    model_compare_core as mc,
    surface_ops_core as sops,
    var_blend_core as vbc,
)


class ModelCompareAndDfmTests(unittest.TestCase):
    def test_face_matching_and_volume_summary(self):
        old_f = [
            mc.FaceSignature("Face1", "Plane", 400.0, (10.0, 10.0, 0.0)),
            mc.FaceSignature("Face2", "Plane", 400.0, (10.0, 10.0, 20.0)),
        ]
        new_f = [
            mc.FaceSignature("Face1", "Plane", 400.0, (10.0, 10.0, 0.0)),
            mc.FaceSignature("Face2", "Plane", 380.0, (10.0, 10.0, 20.0)),
            mc.FaceSignature("Face3", "Cylinder", 125.0, (10.0, 10.0, 10.0)),
        ]
        res = mc.match_faces(old_f, new_f)
        self.assertEqual(res["unchanged"], [("Face1", "Face1")])
        self.assertEqual(res["removed"], ["Face2"])
        self.assertEqual(res["added"], ["Face2", "Face3"])

        vs = mc.summarize_volume_diff(1000.0, 900.0, 50.0, 150.0, 850.0, (0, 0, 0), (1, 0, 0), 0.5)
        self.assertFalse(vs["identical"])
        self.assertAlmostEqual(vs["symmetric_diff_mm3"], 200.0, places=4)
        self.assertAlmostEqual(vs["iou_overlap_pct"], 80.952, places=2)
        md = mc.format_compare_markdown({"old_label": "RevA", "new_label": "RevB", "volume": vs, "faces": res})
        self.assertIn("CHANGED", md)

    def test_dfm_buy_to_fly_holes_corners_and_walls(self):
        btf = dfm.buy_to_fly_metrics(2000.0, 100.0, 20.0, 10.0)
        self.assertAlmostEqual(btf["buy_to_fly_ratio"], 10.0, places=2)
        self.assertEqual(btf["severity"], "critical")

        h = dfm.audit_hole_dfm("Face5", diameter_mm=4.73, depth_mm=32.0)
        self.assertGreater(h["ld_ratio"], 6.0)
        self.assertFalse(h["standard_drill"])
        self.assertTrue(len(h["flags"]) == 2)

        c = dfm.audit_pocket_corner_dfm("Face8", corner_radius_mm=1.0, depth_mm=12.0)
        self.assertAlmostEqual(c["flute_ld"], 6.0, places=2)
        self.assertTrue(c["flags"])

        wt = dfm.audit_wall_thickness_dfm([("Face1", 0.6), ("Face2", 3.5)], min_wall_mm=1.0)
        self.assertEqual(len(wt["thin_faces"]), 1)
        self.assertAlmostEqual(wt["measured_min_mm"], 0.6, places=3)


class VarBlendAndLawExtensionTests(unittest.TestCase):
    def test_variable_blend_and_law_extension_math(self):
        self.assertEqual(vbc.validate_variable_blend(1.0, 4.0, 2), [])
        self.assertTrue(vbc.validate_variable_blend(-1.0, 4.0, 1))
        self.assertTrue(vbc.validate_variable_blend(1.0, 2.0, 0))

        self.assertEqual(sops.validate_law_extension(10.0, 20.0, 30.0, 2.0), [])
        self.assertTrue(sops.validate_law_extension(0.0, 10.0, 0.0, 0.0))
        self.assertAlmostEqual(sops.linear_law_length(0.5, 10.0, 20.0), 15.0, places=6)
        d45 = sops.rotated_extension_direction((1.0, 0.0, 0.0), (0.0, 0.0, 1.0), 45.0)
        self.assertAlmostEqual(d45[0], d45[2], places=6)


if __name__ == "__main__":
    unittest.main()
