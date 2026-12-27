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
    clearance_core as cc,
    model_health_core as mh,
)


class NurbsTests(unittest.TestCase):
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
