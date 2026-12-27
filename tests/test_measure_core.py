# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 9 Measure inference and mass-properties maths against analytic values.
Falsifies on the tranche 8 tree (measure_core/view_core absent)."""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import measure_core as m  # noqa: E402
from nxstyle import view_core as v  # noqa: E402


def box_tensor(a, b, c):
    """Inertia tensor about the centre of mass at unit density for an a×b×c box."""
    mass = a * b * c
    return ((mass * (b * b + c * c) / 12, 0, 0), (0, mass * (a * a + c * c) / 12, 0),
            (0, 0, mass * (a * a + b * b) / 12))


class Principal(unittest.TestCase):
    def test_box(self):
        pairs = m.principal(box_tensor(10, 20, 30))
        self.assertEqual([round(p[0]) for p in pairs], [250000, 500000, 650000])
        self.assertAlmostEqual(abs(pairs[0][1][2]), 1.0)      # smallest about z
        self.assertAlmostEqual(abs(pairs[2][1][0]), 1.0)

    def test_rotated_tensor_recovers_moments(self):
        # tensor with a product of inertia: eigenvalues of [[2,1,0],[1,2,0],[0,0,5]]
        pairs = m.principal(((2, 1, 0), (1, 2, 0), (0, 0, 5)))
        self.assertEqual([round(p[0], 9) for p in pairs], [1, 3, 5])
        for _moment, axis in pairs:
            self.assertAlmostEqual(math.sqrt(sum(c * c for c in axis)), 1.0)
        # axes orthonormal
        for i in range(3):
            for j in range(i + 1, 3):
                self.assertAlmostEqual(sum(a * b for a, b in zip(pairs[i][1], pairs[j][1])), 0.0)

    def test_parallel_axis_round_trip(self):
        tensor = box_tensor(10, 10, 10)
        shifted = m.shift_tensor(tensor, 1000, (30, 0, 0))
        self.assertAlmostEqual(shifted[1][1], tensor[1][1] + 1000 * 900)
        self.assertAlmostEqual(shifted[0][0], tensor[0][0])    # along x: Ix unchanged
        # back to the centre subtracts the same term (the theorem only adds away from it)
        self.assertAlmostEqual(shifted[1][1] - 1000 * 900, tensor[1][1])


class MassProperties(unittest.TestCase):
    def test_with_density(self):
        props = m.mass_properties(6000, (5, 10, 15), box_tensor(10, 20, 30), 7850)
        self.assertAlmostEqual(props["mass_kg"], 6000e-9 * 7850)
        self.assertEqual(props["inertia_unit"], "kg·mm²")
        # principal moments scale with density: 250000 mm^5 * 7850e-9 kg/mm^3
        self.assertAlmostEqual(props["principal_moments"][0], 250000 * 7850e-9)
        # radius of gyration about z: sqrt((a^2+b^2)/12)
        self.assertAlmostEqual(props["radii_of_gyration_mm"][0], math.sqrt(500 / 12))

    def test_without_density_mass_is_none_not_invented(self):
        props = m.mass_properties(6000, (5, 10, 15), box_tensor(10, 20, 30))
        self.assertIsNone(props["mass_kg"])
        self.assertIn("unit density", props["inertia_unit"])
        self.assertAlmostEqual(props["radii_of_gyration_mm"][0], math.sqrt(500 / 12))

    def test_roll_up_two_cubes(self):
        # two 10 mm cubes, centres x=5 and x=25, same density: centre x=15,
        # Iyy about the common centre = 2*(m*200/12 + m*100) with m = 1000*rho
        rho = 1000.0
        bodies = []
        for cx in (5, 25):
            props = m.mass_properties(1000, (cx, 5, 5), box_tensor(10, 10, 10), rho)
            props["area_mm2"] = 600
            bodies.append(props)
        roll = m.roll_up(bodies)
        self.assertAlmostEqual(roll["com"][0], 15.0)
        self.assertAlmostEqual(roll["mass_kg"], 2 * 1000e-9 * rho)
        mass = 1000e-9 * rho
        self.assertAlmostEqual(roll["inertia"][1][1], 2 * (mass * 200 / 12 + mass * 100))
        self.assertAlmostEqual(roll["inertia"][0][0], 2 * mass * 200 / 12)
        self.assertEqual(roll["without_density"], 0)

    def test_roll_up_names_bodies_without_density(self):
        with_rho = m.mass_properties(1000, (5, 5, 5), box_tensor(10, 10, 10), 1000)
        without = m.mass_properties(1000, (25, 5, 5), box_tensor(10, 10, 10))
        roll = m.roll_up([with_rho, without])
        self.assertEqual(roll["without_density"], 1)
        self.assertAlmostEqual(roll["com"][0], 5.0)            # only the weighed body
        unit = m.roll_up([without, m.mass_properties(1000, (5, 5, 5), box_tensor(10, 10, 10))])
        self.assertTrue(unit["unit_density"])
        self.assertIsNone(unit["mass_kg"])
        self.assertAlmostEqual(unit["com"][0], 15.0)


class Inference(unittest.TestCase):
    def test_two_points(self):
        rows = m.infer([{"kind": "vertex", "point": (0, 0, 0)},
                        {"kind": "vertex", "point": (3, 4, 0)}])
        self.assertEqual(rows[0], ("Distance", 5.0, "mm"))
        self.assertIn(("ΔX", 3.0, "mm"), rows)

    def test_point_to_plane_and_line(self):
        rows = m.infer([{"kind": "vertex", "point": (0, 0, 7)},
                        {"kind": "face", "surface": "plane", "area": 100,
                         "centre": (0, 0, 0), "normal": (0, 0, 1)}])
        self.assertEqual(rows[0][0], "Distance (point to plane)")
        self.assertAlmostEqual(rows[0][1], 7.0)
        rows = m.infer([{"kind": "vertex", "point": (5, 3, 4)},
                        {"kind": "edge", "curve": "line", "length": 10,
                         "direction": (1, 0, 0), "ends": ((0, 0, 0), (10, 0, 0))}])
        self.assertAlmostEqual(rows[0][1], 5.0)

    def test_skew_lines_and_plane_angle(self):
        rows = m.infer([{"kind": "edge", "curve": "line", "length": 10, "direction": (1, 0, 0),
                         "ends": ((0, 0, 0), (10, 0, 0))},
                        {"kind": "edge", "curve": "line", "length": 10, "direction": (0, 1, 0),
                         "ends": ((0, 3, 4), (0, 13, 4))}])
        self.assertAlmostEqual(rows[0][1], 4.0)
        self.assertAlmostEqual(rows[1][1], 90.0)
        rows = m.infer([{"kind": "face", "surface": "plane", "area": 1, "centre": (0, 0, 0),
                         "normal": (0, 0, 1)},
                        {"kind": "face", "surface": "plane", "area": 1, "centre": (0, 0, 9),
                         "normal": (0, 0, -1)}])
        self.assertAlmostEqual(rows[0][1], 0.0)
        self.assertAlmostEqual(rows[1][1], 9.0)

    def test_circle_face_solid(self):
        rows = m.infer([{"kind": "edge", "curve": "circle", "radius": 7,
                         "length": 2 * math.pi * 7, "centre": (0, 0, 0)}])
        self.assertEqual([r[0] for r in rows], ["Radius", "Diameter", "Length", "Circumference"])
        rows = m.infer([{"kind": "face", "surface": "cylinder", "area": 100, "radius": 5,
                         "centre": (0, 0, 0)}])
        self.assertEqual([r[0] for r in rows], ["Area", "Radius", "Diameter"])
        rows = m.infer([{"kind": "solid", "volume": 6000, "area": 2200, "centre": (5, 10, 15)}])
        self.assertEqual(rows, [("Volume", 6000, "mm³"), ("Surface area", 2200, "mm²")])
        self.assertEqual(m.infer([]), [])

    def test_units(self):
        self.assertEqual(m.format_value(25.4, "mm", "inch"), "1.000 in")
        self.assertEqual(m.format_value(645.16, "mm²", "inch"), "1.000 in²")
        self.assertEqual(m.format_value(90, "°", "inch"), "90.000 °")
        self.assertIn("mm", m.format_value((1, 2, 3), "point", "mm"))


class ViewCore(unittest.TestCase):
    def test_styles_map_and_name_differences(self):
        for style_id, _label, host, _diff in v.VIEW_STYLES:
            self.assertTrue(host.startswith("Std_DrawStyle"))
            self.assertEqual(v.view_style(style_id)["host"], host)
        self.assertIsNone(v.view_style("studio"))     # not offered, named in NOT_OFFERED
        self.assertTrue(any("Studio" in name for name, _why in v.VIEW_STYLES_NOT_OFFERED))

    def test_clip_plane_offset_flip_basis(self):
        point, normal = v.clip_plane((0, 0, 0), (0, 0, 2), offset=5)
        self.assertEqual((point, normal), ((0.0, 0.0, 5.0), (0.0, 0.0, 1.0)))
        point, normal = v.clip_plane((0, 0, 0), (0, 0, 1), offset=5, flip=True)
        self.assertEqual(normal, (0.0, 0.0, -1.0))
        # Flip keeps the other side of the same plane: the plane does not move
        self.assertEqual(point, (0.0, 0.0, 5.0))
        x, y = v.plane_basis((0, 0, 1))
        self.assertEqual((x, y), ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0)))
        with self.assertRaises(ValueError):
            v.clip_plane((0, 0, 0), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
