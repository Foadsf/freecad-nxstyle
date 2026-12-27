# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit tests for NX parity additions: Tube, multi-plane/box Clip Section, Hole clearance tables."""

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import hole_core, tube_core, view_core  # noqa: E402


class TestTubeCore(unittest.TestCase):
    def test_valid_solid_and_hollow_tubes(self):
        self.assertEqual(tube_core.validate({"outer_diameter": 12.0, "inner_diameter": 0.0}), [])
        self.assertEqual(tube_core.validate({"outer_diameter": 12.0, "inner_diameter": 8.0}), [])
        self.assertAlmostEqual(tube_core.wall_thickness(12.0, 8.0), 2.0)
        self.assertAlmostEqual(tube_core.section_area(12.0, 8.0), math.pi * (36.0 - 16.0))

    def test_invalid_tube_inputs_rejected(self):
        self.assertTrue(tube_core.validate({"outer_diameter": 0.0}))
        self.assertTrue(tube_core.validate({"outer_diameter": 10.0, "inner_diameter": 10.0}))
        self.assertTrue(tube_core.validate({"outer_diameter": 10.0, "inner_diameter": -1.0}))
        self.assertTrue(tube_core.validate({"outer_diameter": 10.0}, edge_count=0))
        self.assertTrue(tube_core.validate({"outer_diameter": 10.0, "boolean": "bogus"}))


class TestMultiPlaneAndBoxClipSection(unittest.TestCase):
    def test_two_plane_section_returns_opposing_planes(self):
        planes = view_core.two_plane_section((0, 0, 0), (0, 0, 1), offset=10.0, thickness=20.0)
        self.assertEqual(len(planes), 2)
        self.assertEqual(planes[0], ((0.0, 0.0, 20.0), (0.0, 0.0, 1.0)))
        self.assertEqual(planes[1], ((0.0, 0.0, 0.0), (0.0, 0.0, -1.0)))
        with self.assertRaises(ValueError):
            view_core.two_plane_section((0, 0, 0), (0, 0, 1), thickness=0.0)

    def test_box_section_returns_six_outward_planes(self):
        planes = view_core.box_section_planes((10.0, 20.0, 30.0), (40.0, 60.0, 80.0))
        self.assertEqual(len(planes), 6)
        self.assertEqual(planes[0], ((30.0, 20.0, 30.0), (1.0, 0.0, 0.0)))
        self.assertEqual(planes[1], ((-10.0, 20.0, 30.0), (-1.0, 0.0, 0.0)))
        with self.assertRaises(ValueError):
            view_core.box_section_planes((0, 0, 0), (10.0, 0.0, 10.0))


class TestHoleClearanceTables(unittest.TestCase):
    def test_iso_273_and_asme_lookup(self):
        self.assertAlmostEqual(hole_core.clearance_diameter("ISO 273 Fine", "M6"), 6.4)
        self.assertAlmostEqual(hole_core.clearance_diameter("ISO 273 Medium", "M6"), 6.6)
        self.assertAlmostEqual(hole_core.clearance_diameter("ISO 273 Coarse", "M6"), 7.0)
        self.assertAlmostEqual(hole_core.clearance_diameter("ASME B18.2.8 Normal", "1/4\""), 7.14)
        self.assertAlmostEqual(hole_core.clearance_diameter("ISO Metric Drill", "6.8 mm"), 6.8)
        self.assertIsNone(hole_core.clearance_diameter("NoSuch", "M6"))


if __name__ == "__main__":
    unittest.main()
