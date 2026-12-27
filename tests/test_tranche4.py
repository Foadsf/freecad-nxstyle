# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pure-Python unit tests for Tranche 4 features (Divide Face, Emboss, Mirror Assembly,
Replace Component, 3D DOF, NURBS basis validation, Sweep-and-Prune broad phase)."""

from __future__ import annotations

from pathlib import Path
import random
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    assembly_ops_core as aops,
    clearance_core as cc,
    divide_emboss_core as dec,
    model_health_core as mh,
)


class DivideEmbossAndNurbsTests(unittest.TestCase):
    def test_emboss_and_divide_validation(self):
        self.assertEqual(dec.validate_emboss(3.0, 5.0), [])
        self.assertEqual(dec.validate_emboss(-2.5, 0.0), [])
        self.assertTrue(dec.validate_emboss(0.0, 0.0))
        self.assertTrue(dec.validate_emboss(2.0, 88.0))
        self.assertAlmostEqual(dec.emboss_taper_offset(10.0, 45.0), -10.0, places=6)
        self.assertEqual(dec.validate_divide_face(True, True), [])
        self.assertEqual(len(dec.validate_divide_face(False, False)), 2)

    def test_nurbs_basis_iso10303_42(self):
        # Valid clamped cubic B-spline with 5 poles: degree=3, poles=5 -> sum(m)=9 (4+1+4)
        self.assertEqual(mh.validate_nurbs_basis(3, 5, [0.0, 0.5, 1.0], [4, 1, 4], weights=[1.0] * 5), [])
        # Invalid knot sum
        self.assertTrue(mh.validate_nurbs_basis(3, 5, [0.0, 0.5, 1.0], [4, 2, 4]))
        # Non-positive weight fails ISO 10303-42
        self.assertTrue(mh.validate_nurbs_basis(3, 5, [0.0, 0.5, 1.0], [4, 1, 4], weights=[1.0, 0.0, 1.0, 1.0, 1.0]))
        # Non-increasing knots fail
        self.assertTrue(mh.validate_nurbs_basis(3, 5, [0.0, 0.5, 0.5], [4, 1, 4]))


class AssemblyOpsAndSweepPruneTests(unittest.TestCase):
    def test_mirror_reuse_placement_is_right_handed(self):
        eye = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        h = aops.householder_matrix((1.0, 0.0, 0.0))
        self.assertAlmostEqual(aops.mat3_det(h), -1.0, places=8)
        new_orig, new_rot = aops.mirror_reuse_placement((15.0, 20.0, 5.0), eye, (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), flip_axis=0)
        self.assertAlmostEqual(new_orig[0], -15.0, places=6)
        self.assertAlmostEqual(new_orig[1], 20.0, places=6)
        self.assertAlmostEqual(new_orig[2], 5.0, places=6)
        self.assertAlmostEqual(aops.mat3_det(new_rot), 1.0, places=8)

    def test_replace_rebind_and_dof_arrows(self):
        plan = aops.plan_replace_rebind("Bolt_Old", "Bolt_New", [("J1", "Bolt_Old", "Face1"), ("J2", "Plate", "Face2")])
        self.assertEqual(plan["rebound"], [("J1", "Bolt_New", "Face1")])
        self.assertEqual(plan["unchanged"], [("J2", "Plate", "Face2")])
        spec0 = aops.dof_arrow_spec(0, (0, 0, 0))
        self.assertEqual(spec0["trans_arrows"], [])
        spec6 = aops.dof_arrow_spec(6, (10, 20, 30), scale=12.0)
        self.assertEqual(len(spec6["trans_arrows"]), 3)
        self.assertEqual(len(spec6["rot_rings"]), 3)

    def test_sweep_and_prune_matches_exact_naive_pairs(self):
        rng = random.Random(123)
        boxes = []
        for i in range(120):
            x = rng.uniform(0, 120)
            y = rng.uniform(0, 120)
            z = rng.uniform(0, 120)
            boxes.append((f"B{i}", x, x + 15.0, y, y + 15.0, z, z + 15.0))
        margin = 2.0
        fast = {tuple(sorted(p)) for p in cc.sweep_and_prune_pairs(boxes, margin=margin)}
        naive = set()
        for i in range(len(boxes)):
            k1, ax0, ax1, ay0, ay1, az0, az1 = boxes[i]
            for j in range(i + 1, len(boxes)):
                k2, bx0, bx1, by0, by1, bz0, bz1 = boxes[j]
                if ax1 + margin >= bx0 and bx1 + margin >= ax0 and ay1 + margin >= by0 and by1 + margin >= ay0 and az1 + margin >= bz0 and bz1 + margin >= az0:
                    naive.add(tuple(sorted((k1, k2))))
        self.assertEqual(fast, naive)
        self.assertGreater(len(fast), 5)


if __name__ == "__main__":
    unittest.main()
