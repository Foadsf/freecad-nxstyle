# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Pattern Feature / Mirror decisions: validation and host mapping (no FreeCAD needed).

Tranche 2 slice B. These tests falsify on the pre-slice tree (pattern_core did not exist);
the mapping tests use stand-in features with the property/enum surface the real
LinearPattern/PolarPattern/Mirrored/Part::Mirroring expose, including hosts with no Mode
property (older FreeCAD: Length/Angle overall only) and hosts whose Mode enum accepts none
of the probed candidates (the refusal must be reported, not dropped).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import pattern_core as pc  # noqa: E402


class Quantity:
    def __init__(self, value):
        self.Value = value


class FakeFeature:
    """A pattern/mirror host stand-in: properties, enumerations, Quantity lengths."""

    SURFACES = {
        "PartDesign::LinearPattern": (
            ["Originals", "Direction", "Reversed", "Length", "Offset", "Occurrences", "Mode",
             "Direction2", "Reversed2", "Length2", "Offset2", "Occurrences2", "Mode2"],
            {"Mode": ["Overall length", "Offset"], "Mode2": ["Extent", "Spacing"]}),
        "PartDesign::PolarPattern": (
            ["Originals", "Axis", "Reversed", "Angle", "Offset", "Occurrences", "Mode"],
            {"Mode": ["Overall angle", "Offset angle"]}),
        "PartDesign::Mirrored": (["Originals", "MirrorPlane", "TransformMode"],
                                 {"TransformMode": ["Features", "Whole shape"]}),
        "Part::Mirroring": (["Source", "Normal", "Base"], {}),
    }

    def __init__(self, type_id, omit=(), enums=None, name="Feature"):
        self.TypeId, self.Name, self.Label = type_id, name, name
        props, self._enums = self.SURFACES[type_id]
        self.PropertiesList = [p for p in props if p not in omit]
        self._enums = dict(self._enums)
        if enums:
            self._enums.update(enums)

    def getEnumerationsOfProperty(self, name):
        return self._enums.get(name)


class PatternValidation(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(pc.validate({}), [])
        self.assertEqual(pc.validate({"layout": "circular"}), [])

    def test_count_must_be_whole_and_at_least_two(self):
        for bad in (1, 0, -3, 2.5, "3", True, None):
            self.assertTrue(any("Count" in p for p in pc.validate({"count": bad})), bad)
        self.assertEqual(pc.validate({"count": 2}), [])

    def test_linear_extents_positive(self):
        self.assertTrue(pc.validate({"length": 0}))
        self.assertTrue(pc.validate({"length": -5}))
        self.assertTrue(pc.validate({"spacing_mode": "pitch", "pitch": 0}))
        self.assertEqual(pc.validate({"spacing_mode": "pitch", "pitch": 10}), [])

    def test_circular_total_angle_bounded_by_360(self):
        self.assertEqual(pc.validate({"layout": "circular", "angle": 360}), [])
        self.assertTrue(pc.validate({"layout": "circular", "angle": 361}))
        self.assertTrue(pc.validate({"layout": "circular", "angle": 0}))

    def test_circular_pitch_must_not_land_on_original(self):
        ok = {"layout": "circular", "angle_mode": "pitch", "angle_pitch": 90, "count": 4}
        self.assertEqual(pc.validate(ok), [])
        bad = dict(ok, count=5)          # 90 x 4 = 360: last instance on the original
        self.assertTrue(any("Pitch Angle" in p for p in pc.validate(bad)))

    def test_unknown_layout_and_modes_refused_not_guessed(self):
        self.assertTrue(pc.validate({"layout": "polygon"}))
        self.assertTrue(pc.validate({"spacing_mode": "span"}))
        self.assertTrue(pc.validate({"layout": "circular", "angle_mode": "span"}))


class PatternMapping(unittest.TestCase):
    def test_linear_overall_writes_feature(self):
        f = FakeFeature("PartDesign::LinearPattern")
        orig, axis = object(), object()
        skipped = pc.apply_pattern(f, {"count": 4, "length": 60, "reversed": True},
                                   originals=[orig], direction_link=(axis, [""]))
        self.assertEqual(skipped, [])
        self.assertEqual(f.Originals, [orig])
        self.assertEqual(f.Direction, (axis, [""]))
        self.assertEqual((f.Occurrences, f.Length, f.Mode, f.Reversed),
                         (4, 60.0, "Overall length", True))

    def test_linear_pitch_uses_offset_mode(self):
        f = FakeFeature("PartDesign::LinearPattern")
        skipped = pc.apply_pattern(f, {"count": 4, "spacing_mode": "pitch", "pitch": 15})
        self.assertEqual(skipped, [])
        self.assertEqual((f.Mode, f.Offset), ("Offset", 15.0))

    def test_circular_total_and_pitch(self):
        f = FakeFeature("PartDesign::PolarPattern")
        self.assertEqual(pc.apply_pattern(f, {"layout": "circular", "count": 6,
                                              "angle": 360}), [])
        self.assertEqual((f.Mode, f.Angle, f.Occurrences), ("Overall angle", 360.0, 6))
        g = FakeFeature("PartDesign::PolarPattern")
        self.assertEqual(pc.apply_pattern(g, {"layout": "circular", "count": 4,
                                              "angle_mode": "pitch", "angle_pitch": 45}), [])
        self.assertEqual((g.Mode, g.Offset), ("Offset angle", 45.0))

    def test_circular_direction_is_right_hand_rule(self):
        # NX: positive pitch angle copies counter-clockwise about the axis
        # (right-hand rule). Host PolarPattern with Reversed=False does the
        # same about the Body Z axis (measured on FreeCAD 1.1.4), so Reverse
        # Direction maps directly in both directions of the round trip.
        f = FakeFeature("PartDesign::PolarPattern")
        pc.apply_pattern(f, {"layout": "circular", "count": 4, "angle": 270,
                             "reversed": False})
        self.assertFalse(f.Reversed)
        self.assertFalse(pc.params_from_feature(f)["reversed"])
        g = FakeFeature("PartDesign::PolarPattern")
        pc.apply_pattern(g, {"layout": "circular", "count": 4, "angle": 270,
                             "reversed": True})
        self.assertTrue(g.Reversed)
        self.assertTrue(pc.params_from_feature(g)["reversed"])

    def test_second_direction_is_written_as_an_overall_length(self):
        f, y = FakeFeature("PartDesign::LinearPattern"), object()
        grid = {"count": 3, "length": 40, "second": True, "count2": 4, "spacing_mode2": "pitch", "pitch2": 20,
                "reversed2": True}
        self.assertEqual(pc.validate(grid), [])
        self.assertEqual(pc.apply_pattern(f, grid, direction2_link=(y, [""])), [])
        # Mode2 "Spacing" builds the wrong count in FreeCAD 1.1.4, so 3 steps of 20 are 60 overall
        self.assertEqual((f.Direction2, f.Occurrences2, f.Mode2, f.Length2, f.Reversed2),
                         ((y, [""]), 4, "Extent", 60.0, True))
        back = pc.params_from_feature(f)
        self.assertEqual((back["second"], back["count2"], back["length2"], back["pitch2"], back["reversed2"]),
                         (True, 4, 60.0, 20.0, True))
        pc.apply_pattern(f, dict(grid, second=False))
        self.assertEqual((f.Direction2, f.Occurrences2), (None, 1))
        self.assertFalse(pc.params_from_feature(f)["second"])

    def test_second_direction_is_checked_only_when_used(self):
        self.assertEqual(pc.validate({"count2": 1, "length2": 0}), [])
        self.assertEqual(pc.validate({"layout": "circular", "second": True, "count2": 1}), [])
        self.assertTrue(any("Direction 2 Count" in p for p in pc.validate({"second": True, "count2": 1})))
        self.assertTrue(any("Direction 2 Overall" in p for p in pc.validate({"second": True, "length2": 0})))

    def test_host_with_one_direction_says_so_only_when_two_are_asked_for(self):
        old = ("Direction2", "Reversed2", "Length2", "Offset2", "Occurrences2", "Mode2")
        f = FakeFeature("PartDesign::LinearPattern", omit=old)
        self.assertEqual(pc.apply_pattern(f, {"count": 3, "length": 40}), [])
        skipped = pc.apply_pattern(f, {"count": 3, "length": 40, "second": True}, direction2_link=(object(), [""]))
        self.assertIn("Direction2", [name for name, _why in skipped])

    def test_host_without_mode_converts_pitch_to_overall_exactly(self):
        f = FakeFeature("PartDesign::LinearPattern", omit=("Mode", "Offset"))
        skipped = pc.apply_pattern(f, {"count": 4, "spacing_mode": "pitch", "pitch": 15})
        self.assertEqual(skipped, [])
        self.assertEqual(f.Length, 45.0)           # 15 x (4 - 1)
        g = FakeFeature("PartDesign::PolarPattern", omit=("Mode", "Offset"))
        skipped = pc.apply_pattern(g, {"layout": "circular", "count": 4,
                                       "angle_mode": "pitch", "angle_pitch": 45})
        self.assertEqual(skipped, [])
        self.assertEqual(g.Angle, 135.0)

    def test_unknown_mode_enum_reported_not_dropped(self):
        f = FakeFeature("PartDesign::LinearPattern", enums={"Mode": ["Span", "Step"]})
        skipped = pc.apply_pattern(f, {"count": 3, "length": 50})
        self.assertEqual([name for name, _why in skipped], ["Mode"])
        self.assertIn("Span", skipped[0][1])
        self.assertEqual(f.Length, 50.0)           # best approximation still written

    def test_missing_property_reported(self):
        f = FakeFeature("PartDesign::LinearPattern", omit=("Occurrences",))
        skipped = pc.apply_pattern(f, {})
        self.assertEqual([name for name, _why in skipped], ["Occurrences"])

    def test_round_trip_linear_pitch_and_circular_total(self):
        f = FakeFeature("PartDesign::LinearPattern")
        pc.apply_pattern(f, {"count": 5, "spacing_mode": "pitch", "pitch": 12,
                             "reversed": True})
        p = pc.params_from_feature(f)
        self.assertEqual((p["layout"], p["count"], p["spacing_mode"], p["pitch"],
                          p["reversed"]), ("linear", 5, "pitch", 12.0, True))
        g = FakeFeature("PartDesign::PolarPattern")
        g.Angle, g.Occurrences, g.Mode = Quantity(360), 6, "Overall angle"
        p = pc.params_from_feature(g)
        self.assertEqual((p["layout"], p["angle_mode"], p["angle_pitch"]),
                         ("circular", "total", 60.0))   # full circle divides by count

    def test_editable_only_patterns(self):
        self.assertIsNotNone(pc.editable_pattern(FakeFeature("PartDesign::LinearPattern")))
        self.assertIsNotNone(pc.editable_pattern(FakeFeature("PartDesign::PolarPattern")))
        self.assertIsNone(pc.editable_pattern(FakeFeature("PartDesign::Mirrored")))
        self.assertIsNone(pc.editable_pattern(None))


class MirrorMapping(unittest.TestCase):
    def test_feature_mode_writes_mirrored(self):
        f = FakeFeature("PartDesign::Mirrored")
        orig, plane = object(), object()
        skipped = pc.apply_mirror(f, {"mode": "feature"}, originals=[orig],
                                  plane_link=(plane, ["Face1"]))
        self.assertEqual(skipped, [])
        self.assertEqual((f.Originals, f.MirrorPlane), ([orig], (plane, ["Face1"])))

    def test_body_mode_writes_part_mirroring(self):
        f = FakeFeature("Part::Mirroring")
        source = object()
        skipped = pc.apply_mirror(f, {"mode": "body", "normal": (1, 0, 0),
                                      "base": (5, 0, 0)}, source=source)
        self.assertEqual(skipped, [])
        self.assertEqual((f.Source, f.Normal, f.Base), (source, (1.0, 0.0, 0.0), (5.0, 0.0, 0.0)))

    def test_body_mode_host_vectors_pass_through(self):
        f = FakeFeature("Part::Mirroring")
        normal, base = object(), object()
        pc.apply_mirror(f, {"mode": "body"}, source=object(), normal=normal, base=base)
        self.assertIs(f.Normal, normal)
        self.assertIs(f.Base, base)

    def test_mirror_validation(self):
        self.assertEqual(pc.validate_mirror({}), [])
        self.assertEqual(pc.validate_mirror({"mode": "body"}), [])
        self.assertTrue(pc.validate_mirror({"mode": "geometry"}))
        self.assertTrue(pc.validate_mirror({"mode": "body", "normal": (0, 0, 0)}))

    def test_mirror_round_trip_and_editable(self):
        f = FakeFeature("Part::Mirroring")
        f.Normal, f.Base = Quantity(0), None
        f.Normal = type("V", (), {"x": 0.0, "y": 1.0, "z": 0.0})()
        f.Base = type("V", (), {"x": 0.0, "y": 2.0, "z": 0.0})()
        p = pc.params_from_mirror_feature(f)
        self.assertEqual((p["mode"], p["normal"], p["base"]),
                         ("body", (0.0, 1.0, 0.0), (0.0, 2.0, 0.0)))
        self.assertIsNotNone(pc.editable_mirror(f))
        self.assertIsNotNone(pc.editable_mirror(FakeFeature("PartDesign::Mirrored")))
        self.assertIsNone(pc.editable_mirror(FakeFeature("PartDesign::LinearPattern")))
        self.assertIsNotNone(pc.editable(f))

    def test_not_offered_is_explicit(self):
        names = " ".join(name for name, _why in pc.NOT_OFFERED)
        for word in ("Polygon", "suppression", "clocking"):
            self.assertIn(word, names)
        names = " ".join(name for name, _why in pc.MIRROR_NOT_OFFERED)
        self.assertIn("outside the Body timeline",
                      " ".join(why for _n, why in pc.MIRROR_NOT_OFFERED))
        self.assertIn("geometry", names)


if __name__ == "__main__":
    unittest.main()
