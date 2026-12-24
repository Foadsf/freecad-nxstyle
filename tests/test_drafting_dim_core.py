# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 7 drafting dimensioning decisions (pure core).

Falsifies on the tranche 6 tree: drafting_dim_core did not exist there.
Real-host behaviour is pinned in tests/fc_drafting.py.
"""

import math
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))

from nxstyle import drafting_dim_core as core  # noqa: E402


class DimensionParams(unittest.TestCase):
    def test_format_spec_carries_prefix_decimals_suffix(self):
        self.assertEqual(core.format_spec({"prefix": "4X ", "decimals": 3,
                                           "suffix": " TYP"}), "4X %.3w TYP")

    def test_reference_presentation_parenthesises(self):
        self.assertEqual(core.format_spec({"presentation": "reference"}), "(%.2w)")
        self.assertEqual(core.format_spec({"presentation": "reference", "prefix": "REF "}),
                         "(REF %.2w)")

    def test_format_spec_keeps_the_radius_and_diameter_signs(self):
        self.assertEqual(core.format_spec({"method": "diameter", "prefix": "2X "}), "2X ⌀%.2w")
        self.assertEqual(core.format_spec({"method": "radial", "presentation": "reference"}), "(R%.2w)")
        self.assertEqual(core.format_spec({"method": "diameter", "prefix": "4X ⌀"}), "4X ⌀%.2w")
        self.assertEqual(core.format_spec({"method": "linear", "prefix": "R"}), "R%.2w")

    def test_parse_format_spec_round_trips(self):
        for params in ({"prefix": "4X ", "decimals": 3, "suffix": " TYP"},
                       {"presentation": "reference", "decimals": 0},
                       {"decimals": 2}):
            prefix, decimals, suffix, reference = core.parse_format_spec(
                core.format_spec(params))
            self.assertEqual(prefix, params.get("prefix", ""))
            self.assertEqual(decimals, params["decimals"])
            self.assertEqual(suffix, params.get("suffix", ""))
            self.assertEqual(reference, params.get("presentation") == "reference")
        self.assertIsNone(core.parse_format_spec("not a spec"))
        for suffix in (" (TYP)", "(2x)", " (REF) "):
            params = {"suffix": suffix}
            self.assertEqual(core.parse_format_spec(core.format_spec(params)), ("", 2, suffix, False))
        self.assertEqual(core.parse_format_spec(core.format_spec({"prefix": "(A) "})), ("(A) ", 2, "", False))

    def test_tolerance_host_values(self):
        self.assertEqual(core.tolerance_host_values({"tolerance_type": "none"}),
                         (0.0, 0.0, True))
        self.assertEqual(core.tolerance_host_values(
            {"tolerance_type": "symmetric", "upper": 0.1}), (0.1, -0.1, True))
        self.assertEqual(core.tolerance_host_values(
            {"tolerance_type": "bilateral", "upper": 0.1, "lower": -0.05}),
            (0.1, -0.05, False))
        self.assertEqual(core.tolerance_host_values(
            {"tolerance_type": "limit", "upper": 0.1, "lower": -0.05}),
            (0.1, -0.05, False))

    def test_tolerance_text(self):
        self.assertEqual(core.tolerance_text({"tolerance_type": "symmetric", "upper": 0.1}),
                         "±0.10")
        self.assertEqual(core.tolerance_text(
            {"tolerance_type": "bilateral", "upper": 0.1, "lower": -0.05}),
            "+0.10 / -0.05")
        self.assertEqual(core.tolerance_text(
            {"tolerance_type": "limit", "upper": 0.1, "lower": -0.05}, nominal=80.0),
            "80.10 / 79.95")
        self.assertEqual(core.tolerance_text({"tolerance_type": "none"}), "")

    def test_validate_refuses_what_cannot_build(self):
        self.assertTrue(core.validate({"method": "spiral"}))
        self.assertTrue(core.validate({"decimals": 9}))
        self.assertTrue(core.validate({"decimals": 1.5}))
        self.assertTrue(core.validate({"tolerance_type": "symmetric", "upper": -0.1}))
        self.assertTrue(core.validate({"tolerance_type": "bilateral",
                                       "upper": -0.2, "lower": 0.1}))
        self.assertTrue(core.validate({"prefix": "100%"}))
        self.assertTrue(core.validate({"presentation": "basic",
                                       "tolerance_type": "symmetric", "upper": 0.1}))
        self.assertEqual(core.validate({}), [])
        self.assertEqual(core.validate({"method": "chamfer",
                                        "tolerance_type": "limit",
                                        "upper": 0.1, "lower": 0.0}), [])

    def test_infer_method_rapid_dimension(self):
        self.assertEqual(core.infer_method([{"kind": "circle"}]), "diameter")
        self.assertEqual(core.infer_method([{"kind": "point"}] * 2), "linear")
        self.assertEqual(core.infer_method([{"kind": "edge"}] * 2), "angular")
        self.assertEqual(core.infer_method([{"kind": "point"}] * 3), "angular")
        self.assertEqual(core.infer_method([{"kind": "edge"}]), "linear")
        self.assertIsNone(core.infer_method([{"kind": "point"}]))
        self.assertIsNone(core.infer_method([]))

    def test_chamfer_leg_and_angle(self):
        host, leg, angle = core.chamfer_leg((0, 0), (2, 2))
        self.assertEqual((host, leg), ("DistanceX", 2.0))
        self.assertAlmostEqual(angle, 45.0)
        host, leg, angle = core.chamfer_leg((0, 0), (1, 3))
        self.assertEqual((host, leg), ("DistanceY", 3.0))
        self.assertAlmostEqual(angle, math.degrees(math.atan2(1, 3)))
        with self.assertRaises(ValueError):
            core.chamfer_leg((1, 1), (1, 1))

    def test_not_offered_names_feature_parameters_blocked(self):
        note = core.not_offered_note()
        self.assertIn("Feature Parameters", note)
        self.assertIn("reference-only", note)


class DimensionSets(unittest.TestCase):
    POINTS = [(0.0, 0.0), (30.0, 5.0), (80.0, -2.0), (55.0, 9.0)]

    def test_ordinate_values_signed_from_datum(self):
        self.assertEqual(core.set_members("ordinate", "horizontal", self.POINTS),
                         [(0, 1, 30.0), (0, 2, 80.0), (0, 3, 55.0)])
        self.assertEqual(core.set_members("ordinate", "vertical", self.POINTS),
                         [(0, 1, 5.0), (0, 2, -2.0), (0, 3, 9.0)])

    def test_baseline_values_absolute_from_origin(self):
        self.assertEqual(core.set_members("baseline", "vertical", self.POINTS),
                         [(0, 1, 5.0), (0, 2, 2.0), (0, 3, 9.0)])

    def test_chain_values_consecutive(self):
        self.assertEqual(core.set_members("chain", "horizontal", self.POINTS),
                         [(0, 1, 30.0), (1, 2, 50.0), (2, 3, 25.0)])

    def test_set_refuses_degenerate_input(self):
        with self.assertRaises(ValueError):
            core.set_members("ordinate", "horizontal", [(0, 0)])
        with self.assertRaises(ValueError):
            core.set_members("spiral", "horizontal", self.POINTS)
        with self.assertRaises(ValueError):
            core.set_members("chain", "diagonal", self.POINTS)

    def test_baseline_members_stack_apart(self):
        offsets = [core.set_member_offset("baseline", "horizontal", i) for i in range(3)]
        self.assertEqual([o[1] for o in offsets], [10.0, 20.0, 30.0])
        self.assertEqual(core.set_member_offset("ordinate", "vertical", 2), (10.0, 0.0))
        self.assertEqual(core.set_host_type("vertical"), "DistanceY")


class PartsList(unittest.TestCase):
    COMPONENTS = [
        {"name": "Plate", "label": "Plate", "source": "Doc/PlateSrc",
         "material": "Steel", "note": ""},
        {"name": "Pin", "label": "Pin", "source": "Doc/PinSrc", "material": "", "note": ""},
        {"name": "Pin2", "label": "Pin", "source": "Doc/PinSrc", "material": "", "note": ""},
        {"name": "Bolt", "label": "Bolt", "source": "Doc/BoltSrc", "qty": 4,
         "material": "Zinc", "note": "check torque"},
    ]

    def test_grouping_quantity_and_numbering(self):
        rows = core.parts_list_rows(self.COMPONENTS)
        self.assertEqual([(r["item"], r["label"], r["qty"]) for r in rows],
                         [(1, "Plate", 1), (2, "Pin", 2), (3, "Bolt", 4)])
        self.assertEqual(rows[1]["names"], ["Pin", "Pin2"])

    def test_balloon_numbers_follow_rows(self):
        rows = core.parts_list_rows(self.COMPONENTS)
        self.assertEqual(core.balloon_number(rows, "Doc/PinSrc"), "2")
        self.assertIsNone(core.balloon_number(rows, "Doc/Ghost"))

    def test_renumber_reorders_and_renumbers(self):
        rows = core.parts_list_rows(self.COMPONENTS)
        out = core.renumber(rows, ["Doc/BoltSrc", "Doc/PlateSrc", "Doc/PinSrc"])
        self.assertEqual([(r["item"], r["label"]) for r in out],
                         [(1, "Bolt"), (2, "Plate"), (3, "Pin")])
        self.assertEqual(core.balloon_number(out, "Doc/PinSrc"), "3")
        # a source missing from the order keeps its place at the end
        out = core.renumber(rows, ["Doc/PinSrc"])
        self.assertEqual([r["label"] for r in out], ["Pin", "Plate", "Bolt"])

    def test_table_shape(self):
        table = core.parts_list_table(core.parts_list_rows(self.COMPONENTS))
        self.assertEqual(table[0], core.PARTS_LIST_COLUMNS)
        self.assertEqual(table[2], ["2", "2", "Pin", "", ""])
        self.assertEqual(table[3], ["3", "4", "Bolt", "Zinc", "check torque"])


class Preferences(unittest.TestCase):
    def test_standard_defaults_projection(self):
        self.assertEqual(core.prefs_for_standard("ASME")["projection"], "Third angle")
        self.assertEqual(core.prefs_for_standard("ISO")["projection"], "First angle")
        self.assertEqual(core.prefs_for_standard("JIS")["projection"], "First angle")
        self.assertEqual(core.prefs_for_standard("DIN")["projection"], "First angle")
        # an explicit projection survives a standard change
        prefs = core.prefs_for_standard("ASME", {"projection": "First angle"})
        self.assertEqual(prefs["projection"], "First angle")

    def test_sheet_override_wins_over_profile(self):
        effective = core.effective_prefs(
            {"standard": "ASME", "projection": "Third angle", "decimals": 3},
            {"decimals": 1})
        self.assertEqual(effective["standard"], "ASME")
        self.assertEqual(effective["projection"], "Third angle")
        self.assertEqual(effective["decimals"], 1)

    def test_normalize_refuses_nonsense(self):
        prefs = core.normalize_prefs({"standard": "MARS", "arrow_style": "laser",
                                      "decimals": 99, "text_height": -4})
        self.assertEqual(prefs["standard"], "ISO")
        self.assertEqual(prefs["arrow_style"], "filled")
        self.assertEqual(prefs["decimals"], 6)
        self.assertEqual(prefs["text_height"], core.PREF_DEFAULTS["text_height"])

    def test_host_mappings(self):
        self.assertEqual(core.host_arrow_style({"arrow_style": "tick"}), "Tick")
        self.assertEqual(core.host_dimension_style({"standard": "ASME"}), "ASME Inlined")
        self.assertEqual(core.host_dimension_style({"standard": "JIS"}), "ISO Oriented")
        self.assertEqual(core.dimension_defaults({"decimals": 3,
                                                  "tolerance_type": "symmetric"}),
                         {"decimals": 3, "tolerance_type": "symmetric"})


class AuxiliaryAndRevolved(unittest.TestCase):
    FRONT = ((0, -1, 0), (1, 0, 0))       # viewer on -Y, paper x +X, paper y +Z

    def test_auxiliary_normal_to_inclined_edge(self):
        # edge rising at 45 degrees in the front view: model dir (1,0,1)/sqrt2
        direction, xdirection = core.auxiliary_direction(*self.FRONT, (1, 1))
        s = 1 / math.sqrt(2)
        self.assertTrue(all(abs(a - b) < 1e-12
                            for a, b in zip(xdirection, (s, 0, s))), xdirection)
        # viewer perpendicular to the edge, in the parent paper plane
        self.assertAlmostEqual(sum(a * b for a, b in zip(direction, xdirection)), 0.0)
        self.assertAlmostEqual(direction[1], 0.0)
        self.assertAlmostEqual(math.sqrt(sum(a * a for a in direction)), 1.0)

    def test_auxiliary_horizontal_edge_looks_along_paper_y(self):
        direction, xdirection = core.auxiliary_direction(*self.FRONT, (1, 0))
        self.assertEqual(xdirection, (1.0, 0.0, 0.0))
        self.assertEqual(direction, (0.0, 0.0, 1.0))      # top view direction

    def test_auxiliary_looks_from_the_edge_side_whatever_its_vertex_order(self):
        for offset, x in (((10, 0), 1), ((-10, 0), -1)):
            slope = (-x * 2, 3)                       # rising towards the middle
            got = [core.auxiliary_direction(*self.FRONT, d, offset) for d in (slope, (-slope[0], -slope[1]))]
            self.assertEqual(got[0], got[1], "the vertex order must not matter")
            direction, _xdirection = got[0]
            self.assertGreater(direction[0] * x, 0.5, (offset, direction))
            self.assertGreater(direction[2], 0.3, (offset, direction))

    def test_auxiliary_degenerate_edge_refused(self):
        self.assertIsNone(core.auxiliary_direction(*self.FRONT, (0, 0)))

    def test_revolved_section_plane_contains_axis(self):
        normal, direction, xdirection = core.revolved_section(*self.FRONT, (0, 1))
        # vertical axis in the front view is +Z; section normal is paper x
        self.assertEqual(xdirection, (0.0, 0.0, 1.0))
        self.assertEqual(normal, direction)
        self.assertAlmostEqual(sum(a * b for a, b in zip(normal, xdirection)), 0.0)


class HoleCallouts(unittest.TestCase):
    def test_plain_hole(self):
        lines = core.hole_callout_lines({"diameter": 6.0, "depth": 12.0,
                                         "depth_type": "dimension", "form": "simple"})
        self.assertEqual(lines, ["Ø6.00 ↧12.00"])

    def test_through_all_and_count(self):
        lines = core.hole_callout_lines({"diameter": 6.0, "depth_type": "through_all"},
                                        count=4)
        self.assertEqual(lines, ["4X Ø6.00 THRU"])

    def test_threaded(self):
        lines = core.hole_callout_lines({"threaded": True, "thread_size": "M6",
                                         "thread_class": "6H", "depth": 12.0,
                                         "depth_type": "dimension"})
        self.assertEqual(lines, ["M6 6H ↧12.00"])

    def test_counterbore_second_line(self):
        lines = core.hole_callout_lines({"diameter": 6.0, "depth": 12.0,
                                         "depth_type": "dimension", "form": "counterbore",
                                         "cut_diameter": 10.0, "cut_depth": 5.0})
        self.assertEqual(lines, ["Ø6.00 ↧12.00", "⌴ Ø10.00 ↧5.00"])

    def test_screw_standard_cuts_are_stated(self):
        base = {"diameter": 6.6, "depth": 12.0, "depth_type": "dimension", "form": "standard",
                "cut_diameter": 11.0, "cut_depth": 6.4, "countersink_angle": 90.0}
        self.assertEqual(core.hole_callout_lines(dict(base, cut_type="ISO 4762"))[1], "⌴ Ø11.00 ↧6.40")
        self.assertEqual(core.hole_callout_lines(dict(base, cut_type="ISO 10642"))[1], "⌵ Ø11.00 x 90°")
        self.assertEqual(core.hole_callout_lines(dict(base, cut_type="Own cut"))[1],
                         "Own cut Ø11.00 ↧6.40")

    def test_countersink_second_line(self):
        lines = core.hole_callout_lines({"diameter": 6.0, "depth": 12.0,
                                         "depth_type": "dimension", "form": "countersink",
                                         "cut_diameter": 12.0, "countersink_angle": 90.0})
        self.assertEqual(lines[1], "⌵ Ø12.00 x 90°")


if __name__ == "__main__":
    unittest.main()
