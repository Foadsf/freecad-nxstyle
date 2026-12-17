# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Edge Blend/Chamfer/Draft/Shell decisions: validation and the PartDesign mapping
(no FreeCAD needed).

Tranche 2 slice A of the NX parity programme. These tests fail on the base tree
(dressup_core did not exist there); the mapping tests use stand-in features with the
property/enum surface the real PartDesign dressup features expose, including hosts
that lack properties (UseAllEdges, variable-radius) or enum values.
"""

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import dressup_core as dc  # noqa: E402


class Quantity:
    def __init__(self, value):
        self.Value = value


PROPS = {
    "PartDesign::Fillet": ["Base", "Radius", "UseAllEdges"],
    "PartDesign::Chamfer": ["Base", "ChamferType", "Size", "Size2", "Angle",
                            "FlipDirection", "UseAllEdges"],
    "PartDesign::Draft": ["Base", "NeutralPlane", "PullDirection", "Angle", "Reversed"],
    "PartDesign::Thickness": ["Base", "Value", "Reversed", "Join", "Mode", "Intersection"],
}
ENUMS = {
    "ChamferType": ["Equal distance", "Two distances", "Distance and Angle"],
    "Join": ["Arc", "Intersection"],
    "Mode": ["Skin", "Pipe", "RectoVerso"],
}


class FakeFeature:
    """A PartDesign dressup stand-in: properties, enumerations, Quantity lengths."""

    def __init__(self, type_id, omit=(), enums=None, extra=()):
        self.TypeId = type_id
        self.PropertiesList = [p for p in PROPS[type_id] if p not in omit] + list(extra)
        self._enums = dict(ENUMS)
        if enums:
            self._enums.update(enums)

    def getEnumerationsOfProperty(self, name):
        return self._enums.get(name)


def pick(leaf, element):
    return types.SimpleNamespace(leaf=leaf, element=element)


TIP = types.SimpleNamespace(Name="Pad", Label="Pad")


class Validation(unittest.TestCase):
    def test_defaults_are_valid_for_every_command(self):
        for command in dc.COMMAND_INFO:
            with self.subTest(command=command):
                self.assertEqual(dc.validate(command, {}), [])
                self.assertEqual(dc.CORES[command].validate({}), [])

    def test_blend_radius_must_be_positive(self):
        for params in ({"radius": 0}, {"radius": -1}, {"radius": float("nan")},
                       {"radius_type": "variable", "end_radius": 0},
                       {"radius_type": "law"}):
            with self.subTest(params=params):
                self.assertTrue(dc.validate("blend", params))

    def test_chamfer_fields_follow_the_type(self):
        self.assertTrue(dc.validate("chamfer", {"distance": 0}))
        self.assertTrue(dc.validate("chamfer", {"chamfer_type": "asymmetric",
                                                "distance2": -1}))
        self.assertEqual(dc.validate("chamfer", {"chamfer_type": "symmetric",
                                                 "distance2": -1}), [])
        self.assertTrue(dc.validate("chamfer", {"chamfer_type": "offset_angle",
                                                "angle": 90}))
        self.assertTrue(dc.validate("chamfer", {"chamfer_type": "offset_angle",
                                                "angle": 0}))
        self.assertEqual(dc.validate("chamfer", {"chamfer_type": "offset_angle",
                                                 "angle": 30}), [])

    def test_draft_angle_bounded_and_nonzero(self):
        for angle in (0, 90, -90, 180):
            with self.subTest(angle=angle):
                self.assertTrue(dc.validate("draft", {"angle": angle}))
        self.assertEqual(dc.validate("draft", {"angle": -2.5}), [])

    def test_shell_thickness_and_direction(self):
        self.assertTrue(dc.validate("shell", {"thickness": 0}))
        self.assertTrue(dc.validate("shell", {"direction": "sideways"}))
        self.assertTrue(dc.validate("shell", {"join": 3}))
        self.assertEqual(dc.validate("shell", {"join": "Arc", "mode": None}), [])

    def test_merged_remembered_then_params_known_keys_only(self):
        p = dc.merged("blend", params={"radius": 7, "bogus": 1},
                      remembered={"radius": 5, "use_all_edges": True})
        self.assertEqual((p["radius"], p["use_all_edges"]), (7, True))
        self.assertNotIn("bogus", p)


class BlendMapping(unittest.TestCase):
    def test_constant_radius_and_base_link(self):
        f = FakeFeature("PartDesign::Fillet")
        skipped = dc.apply_to_feature("blend", f, {"radius": 4},
                                      {"edges": [pick(TIP, "Edge1"), pick(TIP, "Edge2")]})
        self.assertEqual(skipped, [])
        self.assertEqual(f.Base, (TIP, ["Edge1", "Edge2"]))
        self.assertEqual(f.Radius, 4.0)
        self.assertFalse(hasattr(f, "UseAllEdges"))   # untouched toggle, no host warning

    def test_use_all_edges_reported_when_host_lacks_it(self):
        f = FakeFeature("PartDesign::Fillet", omit=("UseAllEdges",))
        skipped = dc.apply_to_feature("blend", f, {"use_all_edges": True},
                                      {"edges": [pick(TIP, "Edge1")]})
        self.assertEqual([name for name, _ in skipped], ["UseAllEdges"])
        self.assertEqual(f.Base, (TIP, ["Edge1"]))    # collected edges still blend

    def test_variable_radius_unsupported_is_named_not_faked(self):
        f = FakeFeature("PartDesign::Fillet")
        skipped = dc.apply_to_feature(
            "blend", f, {"radius_type": "variable", "start_radius": 5, "end_radius": 2},
            {"edges": [pick(TIP, "Edge1")]})
        self.assertEqual([name for name, _ in skipped], ["Variable radius"])
        self.assertIn("no start/end radius", skipped[0][1])
        self.assertEqual(f.Radius, 5.0)               # constant fallback, disclosed

    def test_variable_radius_probed_when_host_has_the_properties(self):
        f = FakeFeature("PartDesign::Fillet", extra=("StartRadius", "EndRadius"))
        skipped = dc.apply_to_feature(
            "blend", f, {"radius_type": "variable", "start_radius": 5, "end_radius": 2},
            {"edges": [pick(TIP, "Edge1")]})
        self.assertEqual(skipped, [])
        self.assertEqual((f.StartRadius, f.EndRadius), (5.0, 2.0))
        p = dc.params_from_feature("blend", f)
        self.assertEqual((p["radius_type"], p["start_radius"], p["end_radius"]),
                         ("variable", 5.0, 2.0))

    def test_picks_spanning_features_form_no_base(self):
        other = types.SimpleNamespace(Name="Pocket", Label="Pocket")
        f = FakeFeature("PartDesign::Fillet")
        skipped = dc.apply_to_feature("blend", f, {},
                                      {"edges": [pick(TIP, "Edge1"), pick(other, "Edge1")]})
        self.assertEqual([name for name, _ in skipped], ["Base"])
        self.assertFalse(hasattr(f, "Base"))

    def test_round_trip(self):
        f = FakeFeature("PartDesign::Fillet")
        f.Radius, f.UseAllEdges = Quantity(6.5), True
        p = dc.params_from_feature("blend", f)
        self.assertEqual((p["radius"], p["use_all_edges"], p["radius_type"]),
                         (6.5, True, "constant"))


class ChamferMapping(unittest.TestCase):
    def test_each_type_maps_to_the_host_enum_and_fields(self):
        cases = [
            ({"chamfer_type": "symmetric", "distance": 2}, "Equal distance", {}),
            ({"chamfer_type": "asymmetric", "distance": 3, "distance2": 1, "flip": True},
             "Two distances", {"Size2": 1.0, "FlipDirection": True}),
            ({"chamfer_type": "offset_angle", "distance": 2, "angle": 30, "flip": True},
             "Distance and Angle", {"Angle": 30.0, "FlipDirection": True}),
        ]
        for params, host_type, extra in cases:
            with self.subTest(params=params):
                f = FakeFeature("PartDesign::Chamfer")
                skipped = dc.apply_to_feature("chamfer", f, params,
                                              {"edges": [pick(TIP, "Edge3")]})
                self.assertEqual(skipped, [])
                self.assertEqual(f.ChamferType, host_type)
                self.assertEqual(f.Size, float(params["distance"]))
                for prop, value in extra.items():
                    self.assertEqual(getattr(f, prop), value)

    def test_symmetric_clears_a_stale_flip(self):
        f = FakeFeature("PartDesign::Chamfer")
        f.FlipDirection = True
        dc.apply_to_feature("chamfer", f, {"chamfer_type": "symmetric", "flip": True},
                            {"edges": [pick(TIP, "Edge1")]})
        self.assertFalse(f.FlipDirection)
        self.assertFalse(hasattr(f, "Size2"))

    def test_enum_value_the_host_refuses_is_reported(self):
        f = FakeFeature("PartDesign::Chamfer",
                        enums={"ChamferType": ["Equal distance"]})
        skipped = dc.apply_to_feature("chamfer", f, {"chamfer_type": "asymmetric"},
                                      {"edges": [pick(TIP, "Edge1")]})
        self.assertEqual([name for name, _ in skipped], ["ChamferType"])
        self.assertIn("Two distances", skipped[0][1])

    def test_round_trip(self):
        f = FakeFeature("PartDesign::Chamfer")
        dc.apply_to_feature("chamfer", f,
                            {"chamfer_type": "offset_angle", "distance": 2.5,
                             "angle": 35, "flip": True, "use_all_edges": True},
                            {"edges": [pick(TIP, "Edge1")]})
        p = dc.params_from_feature("chamfer", f)
        self.assertEqual((p["chamfer_type"], p["distance"], p["angle"], p["flip"],
                          p["use_all_edges"]),
                         ("offset_angle", 2.5, 35.0, True, True))


class DraftMapping(unittest.TestCase):
    def test_faces_neutral_pull_angle(self):
        datum = types.SimpleNamespace(Name="XY_Plane", Label="XY_Plane")
        f = FakeFeature("PartDesign::Draft")
        skipped = dc.apply_to_feature(
            "draft", f, {"angle": 3, "reversed": True},
            {"faces": [pick(TIP, "Face2")], "neutral": [pick(datum, "")],
             "pull": [pick(TIP, "Edge5")]})
        self.assertEqual(skipped, [])
        self.assertEqual(f.Base, (TIP, ["Face2"]))
        self.assertEqual(f.NeutralPlane, (datum, [""]))
        self.assertEqual(f.PullDirection, (TIP, ["Edge5"]))
        self.assertEqual((f.Angle, f.Reversed), (3.0, True))

    def test_empty_pull_clears_the_link_missing_neutral_is_named(self):
        f = FakeFeature("PartDesign::Draft")
        f.PullDirection = (TIP, ["Edge5"])
        skipped = dc.apply_to_feature("draft", f, {}, {"faces": [pick(TIP, "Face1")]})
        self.assertEqual([name for name, _ in skipped], ["NeutralPlane"])
        self.assertIsNone(f.PullDirection)

    def test_round_trip(self):
        f = FakeFeature("PartDesign::Draft")
        f.Angle, f.Reversed = Quantity(-1.5), True
        p = dc.params_from_feature("draft", f)
        self.assertEqual((p["angle"], p["reversed"]), (-1.5, True))


class ShellMapping(unittest.TestCase):
    def test_inside_outside_and_faces(self):
        for direction, reversed_ in (("inside", True), ("outside", False)):  # host Reversed = interior
            with self.subTest(direction=direction):
                f = FakeFeature("PartDesign::Thickness")
                skipped = dc.apply_to_feature(
                    "shell", f, {"thickness": 1.5, "direction": direction},
                    {"faces": [pick(TIP, "Face6")]})
                self.assertEqual(skipped, [])
                self.assertEqual((f.Base, f.Value, f.Reversed),
                                 ((TIP, ["Face6"]), 1.5, reversed_))
                self.assertFalse(hasattr(f, "Join"))   # host default stands

    def test_join_mode_only_when_chosen_and_enum_checked(self):
        f = FakeFeature("PartDesign::Thickness")
        skipped = dc.apply_to_feature("shell", f, {"join": "Arc", "mode": "Pipe"},
                                      {"faces": [pick(TIP, "Face1")]})
        self.assertEqual(skipped, [])
        self.assertEqual((f.Join, f.Mode), ("Arc", "Pipe"))
        f2 = FakeFeature("PartDesign::Thickness", enums={"Join": ["Arc"]})
        skipped = dc.apply_to_feature("shell", f2, {"join": "Intersection"},
                                      {"faces": [pick(TIP, "Face1")]})
        self.assertEqual([name for name, _ in skipped], ["Join"])

    def test_missing_intersection_property_reported_only_when_asked(self):
        f = FakeFeature("PartDesign::Thickness", omit=("Intersection",))
        self.assertEqual(dc.apply_to_feature("shell", f, {},
                                             {"faces": [pick(TIP, "Face1")]}), [])
        skipped = dc.apply_to_feature("shell", f, {"intersection": True},
                                      {"faces": [pick(TIP, "Face1")]})
        self.assertEqual([name for name, _ in skipped], ["Intersection"])

    def test_round_trip(self):
        f = FakeFeature("PartDesign::Thickness")
        dc.apply_to_feature("shell", f,
                            {"thickness": 2.5, "direction": "outside", "join": "Arc",
                             "mode": "Skin", "intersection": True},
                            {"faces": [pick(TIP, "Face1")]})
        p = dc.params_from_feature("shell", f)
        self.assertEqual((p["thickness"], p["direction"], p["join"], p["mode"],
                          p["intersection"]),
                         (2.5, "outside", "Arc", "Skin", True))


class EditableAndNotes(unittest.TestCase):
    def test_editable_routes_each_type_and_refuses_others(self):
        for command, (_name, type_id, _obj, _stock) in dc.COMMAND_INFO.items():
            f = FakeFeature(type_id)
            self.assertEqual(dc.editable(f), (command, f))
        self.assertIsNone(dc.editable(types.SimpleNamespace(TypeId="PartDesign::Pad")))
        self.assertIsNone(dc.editable(None))

    def test_not_offered_named_per_command(self):
        self.assertIn("Overflow behaviour", dc.not_offered_note("blend"))
        self.assertIn("Parting / Step draft", dc.not_offered_note("draft"))
        self.assertIn("Alternate Thickness", dc.not_offered_note("shell"))
        for command in dc.COMMAND_INFO:
            self.assertTrue(dc.NOT_OFFERED[command])


if __name__ == "__main__":
    unittest.main()
