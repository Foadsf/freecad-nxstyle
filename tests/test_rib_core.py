# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Rib decisions: validation, closed-profile check, Pad mapping (no FreeCAD needed).

Tranche 2 slice B. These tests falsify on the pre-slice tree (rib_core did not exist).
The mapping stand-in carries the PartDesign::Pad property/enum surface Rib writes.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import rib_core as rc  # noqa: E402


class FakePad:
    def __init__(self, name="Rib", label=None, omit=(), type_enum=None):
        self.TypeId, self.Name = "PartDesign::Pad", name
        self.Label = label if label is not None else name
        self.PropertiesList = [p for p in ("Type", "Length", "Midplane", "Reversed",
                                           "TaperAngle", "Profile") if p not in omit]
        self._type_enum = type_enum or ["Length", "UpToLast", "UpToFirst", "UpToFace"]

    def getEnumerationsOfProperty(self, name):
        return self._type_enum if name == "Type" else None


# A closed rectangle and an open three-sided section, as endpoint records.
RECT = {"Edge1": ((0, 0), (10, 0)), "Edge2": ((10, 0), (10, 5)),
        "Edge3": ((10, 5), (0, 5)), "Edge4": ((0, 5), (0, 0))}
OPEN = {"Edge1": ((0, 0), (10, 0)), "Edge2": ((10, 0), (10, 5)),
        "Edge3": ((10, 5), (0, 5))}


class Validation(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(rc.validate({}), [])

    def test_thickness_positive_draft_bounded(self):
        self.assertTrue(rc.validate({"thickness": 0}))
        self.assertTrue(rc.validate({"thickness": -1}))
        self.assertTrue(rc.validate({"draft_angle": 45}))
        self.assertTrue(rc.validate({"draft_angle": -60}))
        self.assertEqual(rc.validate({"thickness": 2, "draft_angle": -3}), [])


class Profile(unittest.TestCase):
    def test_closed_loop_passes(self):
        self.assertEqual(rc.profile_problem(RECT), "")

    def test_closed_circle_passes(self):
        self.assertEqual(rc.profile_problem({"Edge1": ((5, 5), (5, 5))}), "")

    def test_open_profile_refused_by_name(self):
        problem = rc.profile_problem(OPEN)
        self.assertIn("open", problem)
        self.assertIn("not offered", problem)

    def test_branching_and_empty_and_missing_refused(self):
        branch = dict(RECT, Edge5=((0, 0), (10, 5)), Edge6=((10, 5), (0, 0)))
        self.assertIn("branches", rc.profile_problem(branch))
        self.assertIn("empty", rc.profile_problem({}))
        self.assertIn("not found", rc.profile_problem(RECT, ["Edge9"]))

    def test_subset_of_edges_checked(self):
        self.assertEqual(rc.profile_problem(dict(RECT, Edge9=((0, 0), (1, 1))),
                                            list(RECT)), "")


class Mapping(unittest.TestCase):
    def test_writes_symmetric_pad(self):
        f = FakePad()
        skipped = rc.apply_to_feature(f, {"thickness": 4, "draft_angle": 2})
        self.assertEqual(skipped, [])
        self.assertEqual((f.Type, f.Length, f.Midplane, f.Reversed, f.TaperAngle),
                         ("Length", 4.0, True, False, 2.0))

    def test_missing_property_and_enum_reported(self):
        f = FakePad(omit=("TaperAngle",))
        self.assertEqual([n for n, _w in rc.apply_to_feature(f, {})], ["TaperAngle"])
        g = FakePad(type_enum=["Dimension", "ThroughAll"])
        skipped = rc.apply_to_feature(g, {})
        self.assertEqual([n for n, _w in skipped], ["Type"])

    def test_round_trip(self):
        f = FakePad()
        rc.apply_to_feature(f, {"thickness": 6, "draft_angle": 1.5})
        p = rc.params_from_feature(f)
        self.assertEqual((p["thickness"], p["draft_angle"]), (6.0, 1.5))

    def test_editable_only_rib_named_pads(self):
        self.assertIsNotNone(rc.editable(FakePad("Rib")))
        self.assertIsNotNone(rc.editable(FakePad("Rib001")))
        self.assertIsNotNone(rc.editable(FakePad("Pad", label="Rib 2")))
        # A plain Extrude pad must not be claimed, nor a lookalike name.
        self.assertIsNone(rc.editable(FakePad("Pad", label="Extrude")))
        self.assertIsNone(rc.editable(FakePad("Ribbon")))
        other = FakePad("Rib")
        other.TypeId = "PartDesign::Pocket"
        self.assertIsNone(rc.editable(other))
        self.assertIsNone(rc.editable(None))

    def test_not_offered_is_explicit(self):
        text = " ".join(f"{n} {w}" for n, w in rc.NOT_OFFERED)
        for word in ("open profile", "Subtract", "until face", "network"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
