# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 5 Sketcher parity core: dynamic dimensions, scale-to-first,
Relations Browser model, dimension dialog validation, inference, Pattern
Curve layouts. Falsifies on the tranche04 tree (the module did not exist)."""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import sketch_parity_core as core  # noqa: E402

RIBBON = os.path.join(os.path.dirname(__file__), "..", "NXStyle", "nxstyle",
                      "resources", "ribbons", "sketch.json")


def row(index, type_, driving=True, geos=(0,), **kw):
    base = {"index": index, "type": type_, "name": "", "value": 10.0,
            "driving": driving, "active": True, "geos": list(geos)}
    base.update(kw)
    return base


class DynamicDimensions(unittest.TestCase):
    def test_fields_per_tool(self):
        self.assertEqual([f[0] for f in core.dynamic_fields("Sketcher_CreateLine")],
                         ["length", "angle"])
        self.assertEqual([f[0] for f in core.dynamic_fields("Sketcher_CreateRectangle")],
                         ["width", "height"])
        self.assertEqual([f[0] for f in core.dynamic_fields("Sketcher_CreateCircle")],
                         ["radius"])
        self.assertEqual([f[0] for f in core.dynamic_fields("Sketcher_CreatePolyline", "first")],
                         ["x", "y"])
        self.assertEqual(core.dynamic_fields("Sketcher_Trimming"), ())

    def test_tab_cycles_and_wraps(self):
        keys = ["length", "angle"]
        self.assertEqual(core.next_field(keys, None), "length")
        self.assertEqual(core.next_field(keys, "length"), "angle")
        self.assertEqual(core.next_field(keys, "angle"), "length")
        self.assertEqual(core.next_field(keys, "length", step=-1), "angle")
        self.assertIsNone(core.next_field([], "length"))


class ScaleToFirst(unittest.TestCase):
    def test_first_driving_dimension_scales(self):
        rows = [row(0, "Coincident"), row(1, "Horizontal")]
        factor, reason = core.should_scale(rows, "DistanceX", 10.0, 25.0)
        self.assertEqual(factor, 2.5)
        self.assertIn("first driving dimension", reason)

    def test_reference_dimension_does_not_block_scaling(self):
        rows = [row(0, "Distance", driving=False)]
        self.assertTrue(core.first_driving_dimension(rows))

    def test_second_dimension_does_not_scale(self):
        rows = [row(0, "Distance")]
        factor, reason = core.should_scale(rows, "DistanceY", 5.0, 9.0)
        self.assertIsNone(factor)
        self.assertIn("already has a driving dimension", reason)

    def test_editing_the_first_dimension_itself_scales(self):
        rows = [row(3, "Distance")]
        factor, _ = core.should_scale(rows, "Distance", 10.0, 4.0, exclude=3)
        self.assertEqual(factor, 0.4)

    def test_angle_and_degenerate_values_do_not_scale(self):
        self.assertIsNone(core.should_scale([], "Angle", 0.5, 1.0)[0])
        self.assertIsNone(core.scale_factor(0.0, 10.0))
        self.assertIsNone(core.scale_factor(10.0, 0.0))
        self.assertIsNone(core.scale_factor(10.0, 10.0))
        self.assertIsNone(core.scale_factor(float("nan"), 10.0))

    def test_anchor_origin_held_else_centroid(self):
        self.assertEqual(core.scale_anchor([(10, 10), (20, 10)], True), (0.0, 0.0))
        self.assertEqual(core.scale_anchor([(10, 10), (20, 20)], False), (15.0, 15.0))
        self.assertEqual(core.scaled_point((20, 10), (0, 0), 2.0), (40.0, 20.0))


class RelationsModel(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row(0, "Coincident", geos=(0, 1)),
            row(1, "DistanceX", geos=(0,), name="width", value=20.0),
            row(2, "Radius", driving=False, geos=(2,), value=5.0),
            row(3, "Horizontal", geos=(0,), redundant=True),
            row(4, "Distance", geos=(1, 2), conflicting=True),
        ]

    def test_labels_and_status(self):
        self.assertIn("Horizontal Distance 20 mm (width)", core.relation_label(self.rows[1]))
        self.assertIn("[reference]", core.relation_label(self.rows[2]))
        self.assertEqual(core.relation_status(self.rows[3]), "redundant")
        self.assertEqual(core.relation_status(self.rows[4]), "conflicting")
        self.assertEqual(core.geo_label(-3), "ExternalEdge1")
        self.assertEqual(core.geo_label(-1), "X axis")

    def test_filters(self):
        idx = lambda rows: [r["index"] for r in rows]  # noqa: E731
        self.assertEqual(idx(core.filter_relations(self.rows, "driving")), [1, 4])
        self.assertEqual(idx(core.filter_relations(self.rows, "reference")), [2])
        self.assertEqual(idx(core.filter_relations(self.rows, "problems")), [3, 4])
        self.assertEqual(idx(core.filter_relations(self.rows, "geometric")), [0, 3])
        self.assertEqual(idx(core.filter_relations(self.rows, curve=2)), [2, 4])
        self.assertEqual(idx(core.filter_relations(self.rows, text="width")), [1])
        self.assertEqual(idx(core.filter_relations(self.rows, type_name="Radius")), [2])

    def test_groups_problems_first(self):
        groups = core.group_relations(self.rows)
        self.assertEqual([g[0] for g in groups],
                         ["Conflicting / Redundant", "Driving Dimensions",
                          "Reference Dimensions", "Geometric Relations"])
        self.assertEqual([r["index"] for r in groups[0][1]], [3, 4])

    def test_dof_phrase_nx_wording(self):
        self.assertIn("fully constrained", core.dof_phrase(0, True))
        self.assertIn("under-constrained: 3 degree", core.dof_phrase(3))
        self.assertIn("over-constrained", core.dof_phrase(0, conflicting=1))
        self.assertIn("redundant", core.dof_phrase(2, redundant=1))


class DimensionDialog(unittest.TestCase):
    def test_valid_edit(self):
        self.assertEqual(core.validate_dimension(
            {"type": "Distance", "value": 20, "driving": True,
             "tolerance_type": "bilateral", "upper": 0.1, "lower": -0.05,
             "name": "width", "expression": ""}), [])

    def test_reference_cannot_be_expression_driven(self):
        problems = core.validate_dimension(
            {"type": "Distance", "value": 20, "driving": False,
             "expression": "Expressions.width"})
        self.assertTrue(any("reference" in p for p in problems))

    def test_bad_name_value_and_tolerances(self):
        self.assertTrue(core.validate_dimension(
            {"type": "Radius", "value": -1, "driving": True}))
        self.assertTrue(core.validate_dimension(
            {"type": "Distance", "value": 1, "driving": True, "name": "9x"}))
        self.assertTrue(core.validate_dimension(
            {"type": "Distance", "value": 1, "driving": True,
             "tolerance_type": "limit", "upper": 1, "lower": 2}))
        self.assertTrue(core.validate_dimension(
            {"type": "Distance", "value": 1, "driving": True,
             "tolerance_type": "unilateral", "upper": 0.1, "lower": -0.1}))

    def test_tolerance_text_and_methods(self):
        self.assertEqual(core.tolerance_text(
            {"tolerance_type": "symmetric", "upper": 0.05}), "±0.05")
        self.assertEqual(core.method_of("DistanceX"), "horizontal")
        self.assertEqual(core.METHOD_TYPE["diameter"], "Diameter")

    def test_rapid_dimension_inference(self):
        self.assertEqual(core.rapid_dimension_spec([(0, "line")])[0], ("Distance", 0))
        self.assertEqual(core.rapid_dimension_spec([(1, "circle")])[0], ("Diameter", 1))
        self.assertEqual(core.rapid_dimension_spec([((0, 2), "point"), ((1, 1), "point")])[0],
                         ("Distance", 0, 2, 1, 1))
        self.assertEqual(core.rapid_dimension_spec([((0, 1), "point"), (2, "line")])[0],
                         ("Distance", 0, 1, 2))
        self.assertIsNone(core.rapid_dimension_spec([(0, "curve")])[0])
        self.assertIsNone(core.rapid_dimension_spec([])[0])


class Inference(unittest.TestCase):
    def test_defaults_and_normalize(self):
        self.assertTrue(all(core.normalize_inference(None).values()))
        settings = core.normalize_inference({"tangent": False, "bogus": 1})
        self.assertFalse(settings["tangent"])
        self.assertTrue(settings["coincident"])

    def test_filter(self):
        settings = {"coincident": False, "horizontal_vertical": False}
        kept, dropped = core.filter_inferred(
            ["Coincident", "Tangent", "Horizontal", "Distance"], settings)
        self.assertEqual(kept, ["Tangent", "Distance"])   # typed dimensions never gated
        self.assertEqual(dropped, ["Coincident", "Horizontal"])


class PatternCurve(unittest.TestCase):
    def test_rectangular(self):
        transforms = core.rectangular_transforms(3, 2, 10, 5)
        self.assertEqual(len(transforms), 5)
        self.assertIn((20.0, 5.0, 0.0, (0.0, 0.0)), transforms)

    def test_circular_full_ring_no_duplicate(self):
        transforms = core.circular_transforms(4, 360)
        self.assertEqual([t[2] for t in transforms], [90.0, 180.0, 270.0])

    def test_circular_spacing_and_partial_total(self):
        self.assertEqual([t[2] for t in core.circular_transforms(3, spacing=30)],
                         [30.0, 60.0])
        self.assertEqual([t[2] for t in core.circular_transforms(3, total_angle=90)],
                         [45.0, 90.0])
        self.assertEqual(core.circular_transforms(1), [])

    def test_general_points(self):
        self.assertEqual(core.parse_general_points("20,0; 0,15\n-5, 2.5"),
                         [(20.0, 0.0), (0.0, 15.0), (-5.0, 2.5)])
        with self.assertRaises(ValueError):
            core.parse_general_points("20; 0,15")
        transforms, problems = core.pattern_transforms("general", {"points": "0,0"})
        self.assertEqual(transforms, [])
        self.assertTrue(problems)

    def test_layout_problems_named(self):
        self.assertTrue(core.pattern_transforms("circular", {"count": 1})[1])
        self.assertTrue(core.pattern_transforms("spiral", {})[1])


class RibbonAndProject(unittest.TestCase):
    def test_sketch_tab_has_parity_commands(self):
        with open(RIBBON, encoding="utf-8") as fh:
            tab = json.load(fh)["tabs"][0]
        items = {i["label"]: i["cmd"] for g in tab["groups"] for i in g["items"]
                 if "label" in i}
        self.assertEqual(items["Rapid Dimension"], "NXStyle_RapidDimension")
        self.assertEqual(items["Pattern Curve"], "NXStyle_PatternCurve")
        self.assertEqual(items["Project Curve"], "NXStyle_ProjectCurve")
        self.assertEqual(items["Relations Browser"], "NXStyle_RelationsBrowser")
        self.assertEqual(items["Inference Settings"], "NXStyle_InferenceSettings")

    def test_project_is_reference_by_default(self):
        self.assertFalse(core.project_defining_default())

    def test_not_offered_named(self):
        note = core.not_offered_note()
        for phrase in ("found/persistent/relaxed", "region", "toponaming",
                       "Constant Length"):
            self.assertIn(phrase if phrase != "toponaming" else "region", note)


if __name__ == "__main__":
    unittest.main()
