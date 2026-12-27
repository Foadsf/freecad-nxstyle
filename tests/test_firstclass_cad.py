# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless unit tests for first-class STEP & .prt feature recognition core (no FreeCAD)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import feature_rec_core as core  # noqa: E402


def _box_faces(L: float, W: float, H: float) -> list[core.FaceSummary]:
    return [
        core.FaceSummary(1, "Plane", W * H, (0, 0, 0, 0, W, H), (0, W / 2, H / 2), normal=(-1, 0, 0)),
        core.FaceSummary(2, "Plane", W * H, (L, 0, 0, L, W, H), (L, W / 2, H / 2), normal=(1, 0, 0)),
        core.FaceSummary(3, "Plane", L * H, (0, 0, 0, L, 0, H), (L / 2, 0, H / 2), normal=(0, -1, 0)),
        core.FaceSummary(4, "Plane", L * H, (0, W, 0, L, W, H), (L / 2, W, H / 2), normal=(0, 1, 0)),
        core.FaceSummary(5, "Plane", L * W, (0, 0, 0, L, W, 0), (L / 2, W / 2, 0), normal=(0, 0, -1)),
        core.FaceSummary(6, "Plane", L * W, (0, 0, H, L, W, H), (L / 2, W / 2, H), normal=(0, 0, 1)),
    ]


class FeatureRecognitionCoreTests(unittest.TestCase):
    def test_box_stock_with_through_blind_counterbore_and_pocket(self):
        faces = _box_faces(60.0, 40.0, 15.0)
        # Through hole D=8 at (15, 20)
        faces.append(core.FaceSummary(
            7, "Cylinder", 377.0, (11, 16, 0, 19, 24, 15), (15, 20, 7.5),
            axis=(0, 0, 1), axis_point=(15, 20, 0), radius=4.0, is_internal=True, angle_span_deg=360.0,
        ))
        # Blind hole D=6 depth=8 from +Z at (45, 20)
        faces.append(core.FaceSummary(
            8, "Cylinder", 150.8, (42, 17, 7, 48, 23, 15), (45, 20, 11),
            axis=(0, 0, 1), axis_point=(45, 20, 7), radius=3.0, is_internal=True, angle_span_deg=360.0,
        ))
        # Counterbore at (30, 10): CB D=14 depth=4 + through bore D=8
        faces.append(core.FaceSummary(
            9, "Cylinder", 175.9, (23, 3, 11, 37, 17, 15), (30, 10, 13),
            axis=(0, 0, 1), axis_point=(30, 10, 11), radius=7.0, is_internal=True, angle_span_deg=360.0,
        ))
        faces.append(core.FaceSummary(
            10, "Cylinder", 276.5, (26, 6, 0, 34, 14, 11), (30, 10, 5.5),
            axis=(0, 0, 1), axis_point=(30, 10, 0), radius=4.0, is_internal=True, angle_span_deg=360.0,
        ))
        # Rectangular pocket 16 x 10 depth 5 at (22, 26)
        faces.append(core.FaceSummary(
            11, "Plane", 160.0, (22, 26, 10, 38, 36, 10), (30, 31, 10), normal=(0, 0, 1),
        ))

        plan = core.recognize_faces(faces, (0.0, 0.0, 0.0, 60.0, 40.0, 15.0))
        self.assertTrue(plan.can_rebuild_parametric)
        self.assertEqual(plan.stock.kind, "box")
        self.assertEqual((plan.stock.length, plan.stock.width, plan.stock.height), (60.0, 40.0, 15.0))
        self.assertEqual(len(plan.holes), 3)
        by_kind = {h.kind: h for h in plan.holes}
        self.assertIn("through", by_kind)
        self.assertIn("blind", by_kind)
        self.assertIn("counterbore", by_kind)
        self.assertAlmostEqual(by_kind["blind"].depth, 8.0)
        self.assertAlmostEqual(by_kind["counterbore"].cb_diameter, 14.0)
        self.assertAlmostEqual(by_kind["counterbore"].cb_depth, 4.0)
        self.assertAlmostEqual(by_kind["counterbore"].diameter, 8.0)
        self.assertEqual(len(plan.pockets), 1)
        self.assertAlmostEqual(plan.pockets[0].depth, 5.0)
        self.assertIn("3 hole(s)", plan.summary_line())

    def test_cylindrical_stock_and_freeform_guard(self):
        cyl_faces = [
            core.FaceSummary(1, "Cylinder", 2513.0, (-20, -20, 0, 20, 20, 20), (0, 0, 10),
                             axis=(0, 0, 1), axis_point=(0, 0, 0), radius=20.0, is_internal=False),
            core.FaceSummary(2, "Plane", 1256.0, (-20, -20, 0, 20, 20, 0), (0, 0, 0), normal=(0, 0, -1)),
            core.FaceSummary(3, "Plane", 1256.0, (-20, -20, 20, 20, 20, 20), (0, 0, 20), normal=(0, 0, 1)),
            core.FaceSummary(4, "Cylinder", 754.0, (-6, -6, 0, 6, 6, 20), (0, 0, 10),
                             axis=(0, 0, 1), axis_point=(0, 0, 0), radius=6.0, is_internal=True),
        ]
        plan = core.recognize_faces(cyl_faces, (-20, -20, 0, 20, 20, 20))
        self.assertTrue(plan.can_rebuild_parametric)
        self.assertEqual(plan.stock.kind, "cylinder")
        self.assertAlmostEqual(plan.stock.diameter, 40.0)
        self.assertEqual(len(plan.holes), 1)
        self.assertEqual(plan.holes[0].kind, "through")

        # Freeform B-spline surface disables automatic prismatic rebuild cleanly
        ff = _box_faces(10, 10, 10) + [
            core.FaceSummary(9, "BSplineSurface", 50.0, (0, 0, 0, 10, 10, 10))
        ]
        ff_plan = core.recognize_faces(ff, (0, 0, 0, 10, 10, 10))
        self.assertFalse(ff_plan.can_rebuild_parametric)
        self.assertIn("freeform", ff_plan.summary_line())

    def test_init_registers_both_step_and_prt_handlers(self):
        init_text = (ROOT / "NXStyle" / "Init.py").read_text(encoding="utf-8")
        self.assertIn("nxstyle.step_import", init_text)
        self.assertIn("addExportType", init_text)
        self.assertIn("nxstyle.nx_prt_import", init_text)


if __name__ == "__main__":
    unittest.main()
