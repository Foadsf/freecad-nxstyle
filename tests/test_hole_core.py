# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Hole decisions: forms, validation, and the PartDesign::Hole mapping (no FreeCAD needed).

Tranche 1 of the NX parity programme. These tests falsify on the pre-tranche tree (hole_core
did not exist); the mapping tests use a stand-in feature with the property/enum surface the
real PartDesign::Hole exposes, including a host that lacks properties or enum values.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import hole_core as hc  # noqa: E402


class Quantity:
    def __init__(self, value):
        self.Value = value


class FakeHole:
    """PartDesign::Hole stand-in: properties, enumerations, Quantity-valued lengths."""

    ENUMS = {
        "HoleCutType": ["None", "Counterbore", "Countersink", "Counterdrill"],
        "DepthType": ["Dimension", "ThroughAll"],
        "DrillPoint": ["Flat", "Angled"],
        "ThreadType": ["ISOMetricProfile", "ISOMetricFineProfile", "UNC"],
        "ThreadSize": ["M5", "M6", "M8"],
        "ThreadClass": ["6H", "6G"],
        "ThreadFit": ["Standard", "Close"],
    }

    def __init__(self, omit=(), enums=None):
        self.TypeId = "PartDesign::Hole"
        self.PropertiesList = [p for p in (
            "Threaded", "ThreadType", "ThreadSize", "ThreadClass", "ThreadFit", "ModelThread",
            "Tapered", "TaperedAngle", "HoleCutType", "HoleCutDiameter", "HoleCutDepth",
            "HoleCutCountersinkAngle", "Diameter", "DepthType", "Depth", "DrillPoint",
            "DrillPointAngle", "DrillForDepth", "Reversed", "Profile") if p not in omit]
        self._enums = dict(self.ENUMS)
        if enums:
            self._enums.update(enums)
        self.set_order = []

    def getEnumerationsOfProperty(self, name):
        return self._enums.get(name)

    def __setattr__(self, name, value):
        if name not in ("TypeId", "PropertiesList", "_enums", "set_order"):
            self.set_order.append(name)
        object.__setattr__(self, name, value)


class Validation(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(hc.validate({}), [])

    def test_bad_diameter_and_depth_refused(self):
        for params in ({"diameter": 0}, {"diameter": -2}, {"diameter": float("nan")},
                       {"depth": 0}, {"depth": -1}):
            with self.subTest(params=params):
                self.assertTrue(hc.validate(params))

    def test_through_all_needs_no_depth(self):
        self.assertEqual(hc.validate({"depth_type": "through_all", "depth": 0}), [])

    def test_counterbore_must_be_wider_and_shallower(self):
        self.assertTrue(any("larger" in p for p in hc.validate(
            {"form": "counterbore", "diameter": 6, "cut_diameter": 6})))
        self.assertTrue(any("less than Depth" in p for p in hc.validate(
            {"form": "counterbore", "depth": 10, "cut_depth": 10})))
        self.assertEqual(hc.validate({"form": "counterbore", "diameter": 6, "cut_diameter": 10,
                                      "depth": 20, "cut_depth": 5}), [])

    def test_angles_bounded(self):
        self.assertTrue(hc.validate({"tip_angle": 180}))
        self.assertTrue(hc.validate({"form": "countersink", "countersink_angle": 0}))
        self.assertTrue(hc.validate({"form": "tapered", "tapered_angle": 45}))
        self.assertEqual(hc.validate({"form": "tapered", "tapered_angle": 2}), [])

    def test_threaded_needs_a_size(self):
        self.assertTrue(any("thread size" in p for p in hc.validate({"threaded": True})))
        self.assertEqual(hc.validate({"threaded": True, "thread_size": "M6"}), [])

    def test_unknown_form_refused_not_guessed(self):
        self.assertTrue(hc.validate({"form": "hole_series"}))


class Mapping(unittest.TestCase):
    def test_simple_hole_writes_the_feature(self):
        f = FakeHole()
        skipped = hc.apply_to_feature(f, {"diameter": 8, "depth": 25, "tip_angle": 118})
        self.assertEqual(skipped, [])
        self.assertEqual((f.HoleCutType, f.Diameter, f.DepthType, f.Depth), ("None", 8.0, "Dimension", 25.0))
        self.assertEqual((f.DrillPoint, f.DrillPointAngle, f.Threaded, f.Reversed),
                         ("Angled", 118.0, False, False))

    def test_counterbore_and_countersink(self):
        f = FakeHole()
        self.assertEqual(hc.apply_to_feature(f, {"form": "counterbore", "cut_diameter": 11,
                                                 "cut_depth": 6}), [])
        self.assertEqual((f.HoleCutType, f.HoleCutDiameter, f.HoleCutDepth), ("Counterbore", 11.0, 6.0))
        f = FakeHole()
        self.assertEqual(hc.apply_to_feature(f, {"form": "countersink", "cut_diameter": 12,
                                                 "countersink_angle": 82}), [])
        self.assertEqual((f.HoleCutType, f.HoleCutCountersinkAngle), ("Countersink", 82.0))

    def test_through_all_and_flat_and_reversed(self):
        f = FakeHole()
        hc.apply_to_feature(f, {"depth_type": "through_all", "drill_point": "flat", "reversed": True})
        self.assertEqual((f.DepthType, f.DrillPoint, f.Reversed), ("ThroughAll", "Flat", True))
        self.assertNotIn("Depth", f.set_order)      # a through hole's Depth is not written

    def test_thread_written_before_diameter(self):
        f = FakeHole()
        skipped = hc.apply_to_feature(f, {"threaded": True, "thread_type": "ISOMetricProfile",
                                          "thread_size": "M6", "thread_class": "6H",
                                          "model_thread": True, "diameter": 5})
        self.assertEqual(skipped, [])
        self.assertLess(f.set_order.index("ThreadSize"), f.set_order.index("Diameter"))
        self.assertTrue(f.ModelThread)

    def test_missing_property_and_enum_reported_not_dropped(self):
        f = FakeHole(enums={"HoleCutType": ["None", "Counterbore", "Countersink"]})
        skipped = hc.apply_to_feature(f, {"form": "counterdrill", "cut_diameter": 10, "cut_depth": 4})
        self.assertEqual([name for name, _why in skipped], ["HoleCutType"])
        f = FakeHole(omit=("Tapered", "TaperedAngle"))
        skipped = hc.apply_to_feature(f, {"form": "tapered", "tapered_angle": 3})
        self.assertEqual({name for name, _why in skipped}, {"Tapered", "TaperedAngle"})

    def test_round_trip_through_a_feature(self):
        params = {"form": "counterbore", "diameter": 6.5, "depth": 20.0, "tip_angle": 118.0,
                  "cut_diameter": 11.0, "cut_depth": 6.0, "reversed": True}
        f = FakeHole()
        hc.apply_to_feature(f, params)
        # the host hands lengths back as Quantities
        for prop in ("Diameter", "Depth", "DrillPointAngle", "HoleCutDiameter", "HoleCutDepth"):
            setattr(f, prop, Quantity(getattr(f, prop)))
        back = hc.params_from_feature(f)
        for key, value in params.items():
            self.assertEqual(back[key], value, key)

    def test_unknown_cut_type_survives_edit_parameters(self):
        for tapered in (False, True):
            f = FakeHole(enums={"HoleCutType": ["None", "Counterbore", "ISO 4762"]})
            f.HoleCutType, f.Tapered, f.TaperedAngle = "ISO 4762", tapered, 2.0
            params = hc.params_from_feature(f)
            self.assertEqual(params["form"], "tapered" if tapered else "standard")
            self.assertEqual(hc.validate(params), [])
            self.assertEqual(hc.apply_to_feature(f, params), [])
            self.assertEqual(f.HoleCutType, "ISO 4762")
            # choosing another form still replaces it
            hc.apply_to_feature(f, dict(params, form="simple"))
            self.assertEqual(f.HoleCutType, "None")

    def test_unchanged_values_are_not_written_again(self):
        f = FakeHole()
        hc.apply_to_feature(f, {"form": "counterbore"})
        del f.set_order[:]
        hc.apply_to_feature(f, {"form": "counterbore"})
        self.assertEqual(f.set_order, [])

    def test_editable_only_holes(self):
        self.assertIsNotNone(hc.editable(FakeHole()))
        other = FakeHole()
        other.TypeId = "PartDesign::Pad"
        self.assertIsNone(hc.editable(other))
        self.assertIsNone(hc.editable(None))

    def test_not_offered_is_explicit(self):
        note = hc.not_offered_note()
        for name, _why in hc.NOT_OFFERED:
            self.assertIn(name, note)


if __name__ == "__main__":
    unittest.main()
