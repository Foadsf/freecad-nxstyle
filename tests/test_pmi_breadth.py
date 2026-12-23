# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 8 PMI breadth: datum targets, frame modifiers, surface/weld/edge kinds, angular and
coordinate dimensions, click placement geometry, AP242 loss reduction (no FreeCAD needed).
Falsifies on the tranche 7 tree: none of these kinds, modifiers or AP242 records existed."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import ap242, drf, gdt, pmi, pmi_views  # noqa: E402


def anns():
    return [
        {"id": "A1", "kind": "datum_target", "letter": "A", "target": 1, "target_type": "area",
         "target_shape": "circle", "size": 8.0, "feature": "Face1", "feature_type": "plane",
         "location": (10.0, 10.0, 0.0)},
        {"id": "A2", "kind": "datum_target", "letter": "A", "target": 2, "target_type": "point",
         "feature": "Face1", "feature_type": "plane", "location": (50.0, 10.0, 0.0)},
        {"id": "A3", "kind": "datum_target", "letter": "A", "target": 3, "target_type": "point",
         "movable": True, "feature": "Face1", "feature_type": "plane", "location": (10.0, 30.0, 0.0)},
        {"id": "B", "kind": "datum", "letter": "B", "feature": "Face9", "feature_type": "hole"},
        {"id": "Size", "kind": "dimension", "dim_type": "diameter", "nominal": 10.0, "plus": 0.015,
         "minus": 0.0, "feature": "Face9", "feature_type": "hole"},
        {"id": "Pos", "kind": "fcf", "characteristic": "position", "tolerance": 0.05, "diameter": True,
         "modifier": "MMC", "datums": [["A", ""], ["B", "MMC", "T"]], "feature": "Face9",
         "feature_type": "hole", "modifiers": ["P", "F"], "projected_height": 12.0},
        {"id": "Prof", "kind": "fcf", "characteristic": "profile of a surface", "tolerance": 0.2,
         "datums": [["A", ""]], "feature": "Face3", "feature_type": "plane",
         "modifiers": ["CZ", "UZ"], "unequal_offset": 0.05},
        {"id": "Flat", "kind": "fcf", "characteristic": "flatness", "tolerance": 0.02,
         "feature": "Face3", "feature_type": "plane", "modifiers": ["T", "F"]},
        {"id": "Ang", "kind": "dimension", "dim_type": "angle", "nominal": 30.0, "plus": 0.5,
         "minus": 0.5, "feature": "Face3 | Face1", "feature_type": "other"},
        {"id": "Coord", "kind": "dimension", "dim_type": "coordinate", "nominal": -12.5, "plus": 0.1,
         "minus": 0.1, "axis": "Y", "origin": "A", "feature": "Face9", "feature_type": "hole"},
        {"id": "Surf", "kind": "surface_texture", "parameter": "Ra", "value": 0.8, "lay": "=",
         "process": "ground", "feature": "Face3", "feature_type": "plane"},
        {"id": "Weld", "kind": "weld", "weld_type": "fillet", "size": 5.0, "length": 50.0, "pitch": 100.0,
         "contour": "convex", "other_side": True, "feature": "Edge1", "feature_type": "other"},
        {"id": "Edge", "kind": "edge_condition", "edge": "external", "condition": "chamfer",
         "size_min": 0.2, "size_max": 0.5, "feature": "Edge2", "feature_type": "other"},
    ]


def errors(annotations, standard="ISO"):
    return [m for s, _, m in pmi.check(annotations, standard) if s == "error"]


class TextAndPlan(unittest.TestCase):
    def test_texts(self):
        a = {x["id"]: x for x in anns()}
        self.assertEqual(pmi.text(a["A1"]), "datum target A1 (area Ø8.000) at (10.000, 10.000, 0.000)")
        self.assertIn("movable point", pmi.text(a["A3"]))
        self.assertEqual(pmi.text(a["Pos"]), "position | Ø0.050 (M) | A | B (M)▷ Ⓟ 12.000 Ⓕ")
        self.assertEqual(pmi.text(a["Prof"]), "profile of a surface | 0.200 | A CZ UZ 0.050")
        self.assertEqual(pmi.text(a["Flat"]), "flatness | 0.020 Ⓕ Ⓣ")
        self.assertEqual(pmi.text(a["Ang"]), "30.000° ±0.500")
        self.assertEqual(pmi.text(a["Coord"]), "Y -12.500 from A ±0.100")
        self.assertEqual(pmi.text(a["Surf"]), "Ra 0.8 µm, lay =, ground")
        self.assertEqual(pmi.text(a["Weld"]), "5.000 fillet weld 50.000 long at 100.000 pitch convex both sides")
        self.assertEqual(pmi.text(a["Edge"]), "external edge chamfer 0.200-0.500")

    def test_the_breadth_set_is_clean(self):
        self.assertEqual(errors(anns()), [])

    def test_inspection_plan_and_gauges_include_the_new_kinds(self):
        plan = pmi.inspection_plan(pmi.number(anns()))
        kinds = [r["kind"] for r in plan]
        for kind in ("datum target", "angle", "coordinate", "Ra", "fillet weld", "edge condition"):
            self.assertIn(kind, kinds)
        surf = next(r for r in plan if r["kind"] == "Ra")
        self.assertEqual((surf["lower"], surf["upper"]), (0.0, 0.8))
        self.assertIn("profilometer", surf["method"])
        pos = next(r for r in plan if r["id"] == "Pos")
        self.assertIn("B(M)▷", pos["datums"])
        self.assertIn("Ⓟ 12.000", pos["note"])
        gauges = pmi.gauges(anns())
        pads = [g for g in gauges if "datum target" in g["element"]]
        self.assertEqual(len(pads), 3)
        self.assertEqual(pads[0]["size"], 8.0)

    def test_angle_and_coordinate_general_tolerances(self):
        ang = {"id": "a", "kind": "dimension", "dim_type": "angle", "nominal": 30.0, "shorter_side": 40.0}
        p, m, src = pmi.deviations(ang, "ISO 2768-mK")
        self.assertAlmostEqual(p, 0.5)          # ISO 2768-m, shorter side <= 50: ±30'
        coord = {"id": "c", "kind": "dimension", "dim_type": "coordinate", "nominal": -40.0, "axis": "X"}
        p, m, src = pmi.deviations(coord, "ISO 2768-mK")
        self.assertAlmostEqual(p, 0.3)


class Checks(unittest.TestCase):
    def mutate(self, fn, standard="ISO"):
        a = anns()
        fn({x["id"]: x for x in a})
        return errors(a, standard)

    def test_projected_zone_rules(self):
        self.assertTrue(any("projection height" in e for e in
                            self.mutate(lambda a: a["Pos"].update(projected_height=0.0))))
        self.assertTrue(any("projected tolerance zone" in e for e in
                            self.mutate(lambda a: a["Flat"].update(modifiers=["P"], projected_height=5.0))))

    def test_tangent_plane_and_free_state_rules(self):
        self.assertTrue(any("tangent plane" in e for e in
                            self.mutate(lambda a: a["Pos"].update(modifiers=["T"]))))
        runout = [{"id": "R", "kind": "fcf", "characteristic": "circular runout", "tolerance": 0.02,
                   "datums": [["B", ""]], "feature": "Face9", "feature_type": "hole", "modifiers": ["F"]},
                  {"id": "B", "kind": "datum", "letter": "B", "feature": "Face9", "feature_type": "hole"}]
        self.assertTrue(any("free state" in e for e in errors(runout)))

    def test_cz_sz_and_uz_rules(self):
        self.assertTrue(any("contradict" in e for e in
                            self.mutate(lambda a: a["Prof"].update(modifiers=["CZ", "SZ"]))))
        self.assertTrue(any("outside the tolerance zone" in e for e in
                            self.mutate(lambda a: a["Prof"].update(unequal_offset=0.3))))
        self.assertTrue(any("unequally disposed" in e for e in
                            self.mutate(lambda a: a["Pos"].update(modifiers=["UZ"], unequal_offset=0.01))))

    def test_datum_target_rules(self):
        self.assertTrue(any("needs its size" in e for e in self.mutate(lambda a: a["A1"].update(size=0.0))))
        dup = anns() + [dict(anns()[1], id="A2b")]
        self.assertTrue(any("identified twice" in e for e in errors(dup)))
        both = anns() + [{"id": "DA", "kind": "datum", "letter": "A", "feature": "Face1",
                          "feature_type": "plane"}]
        self.assertTrue(any("defined by datum targets" in e for e in errors(both)))
        mmb = self.mutate(lambda a: a["Pos"].update(datums=[["A", "MMC"]]))
        self.assertTrue(any("established by datum targets" in e for e in mmb))

    def test_datum_translation_rules(self):
        plane = self.mutate(lambda a: a["Prof"].update(datums=[["A", "", "T"]]))
        self.assertTrue(any("datum translation" in e for e in plane))

    def test_surface_weld_edge_rules(self):
        self.assertTrue(any("upper limit" in e for e in self.mutate(lambda a: a["Surf"].update(value=0.0))))
        self.assertTrue(any("pitch must exceed" in e for e in self.mutate(lambda a: a["Weld"].update(pitch=40.0))))
        self.assertTrue(any("needs its size" in e for e in self.mutate(lambda a: a["Weld"].update(size=0.0))))
        self.assertTrue(any("size range" in e for e in self.mutate(lambda a: a["Edge"].update(size_min=0.9))))


class DrfTargets(unittest.TestCase):
    def test_three_point_targets_arrest_like_a_plane(self):
        a = ("targets", [("point", (0, 0, 0), (0, 0, 1), False), ("point", (10, 0, 0), (0, 0, 1), False),
                         ("point", (0, 10, 0), (0, 0, 1), False)], None)
        b = ("targets", [("point", (0, 0, 0), (1, 0, 0), False), ("point", (0, 10, 0), (1, 0, 0), False)], None)
        c = ("targets", [("point", (0, 0, 0), (0, 1, 0), False)], None)
        self.assertEqual(drf.report(["A", "B", "C"], [a, b, c]),
                         "A | B | C arrests 6 of 6 degrees of freedom (A 3, B 2, C 1)")

    def test_movable_targets_arrest_one_fewer(self):
        area = ("targets", [("area", (0, 0, 0), (0, 0, 1), True)], None)
        self.assertEqual(drf.analyse([area])[0], [2])
        point = ("targets", [("point", (0, 0, 0), (0, 0, 1), True)], None)
        self.assertEqual(drf.analyse([point])[0], [0])
        fixed_area = ("targets", [("area", (0, 0, 0), (0, 0, 1), False)], None)
        self.assertEqual(drf.analyse([fixed_area])[0], [3])


class Rendering(unittest.TestCase):
    def test_frame_modifiers_and_translation_drawn(self):
        svg, w = gdt.feature_control_frame("position", "0.05", True, "MMC",
                                           [("A", ""), ("B", "MMC", "T")],
                                           modifiers=["P", "F"], projected_height="12")
        self.assertIn(">P<", svg)
        self.assertIn(">F<", svg)
        self.assertIn(">12<", svg)
        plain, w0 = gdt.feature_control_frame("position", "0.05", True, "MMC", [("A", ""), ("B", "MMC")])
        self.assertGreater(w, w0)

    def test_new_symbols(self):
        for svg, size in (gdt.datum_target_symbol("A", 1, "area", "Ø8", movable=True),
                          gdt.surface_texture_symbol("0.8", "Ra", "=", "ground"),
                          gdt.weld_symbol("fillet", "5", "50", "100", "convex", other_side=True),
                          gdt.edge_symbol("external", "chamfer", "0.2-0.5")):
            self.assertIn("<svg", svg)
            self.assertGreater(size[0], 0)
            self.assertGreater(size[1], 0)
        self.assertIn("A1", gdt.datum_target_symbol("A", 1)[0])
        with self.assertRaises(ValueError):
            gdt.weld_symbol("laser")


class Placement(unittest.TestCase):
    def test_click_places_in_the_view_plane(self):
        front = pmi_views.STANDARD["Front"]       # looking along +Y, up +Z: plane is XZ
        offset = pmi_views.offset_for_click((10.0, 5.0, 10.0), (30.0, 99.0, 25.0), *front)
        self.assertEqual(offset, (20.0, 0.0, 15.0))   # the click's Y is projected away

    def test_click_from_another_view_follows_the_camera_ray(self):
        front = pmi_views.STANDARD["Front"]
        ray = (-1.0, 1.0, -1.0)                       # seen obliquely; the label plane is y = 5
        for depth in (0.0, 40.0):                     # wherever on the ray the view puts its point
            clicked = tuple(p + depth * r for p, r in zip((30.0, 5.0, 25.0), ray))
            hit = pmi_views.ray_to_plane(clicked, ray, (10.0, 5.0, 10.0), *front)
            for got, want in zip(hit, (30.0, 5.0, 25.0)):
                self.assertAlmostEqual(got, want)

    def test_a_label_plane_seen_edge_on_has_no_hit(self):
        front = pmi_views.STANDARD["Front"]           # plane XZ, seen from the top
        self.assertIsNone(pmi_views.ray_to_plane((30.0, 70.0, 25.0), (0.0, 0.0, -1.0), (10.0, 5.0, 10.0), *front))

    def test_drag_moves_by_cursor_travel_in_the_plane(self):
        front = pmi_views.STANDARD["Front"]
        offset = pmi_views.drag_offset((20.0, 0.0, 15.0), (30.0, 0.0, 25.0), (35.0, 50.0, 20.0), *front)
        self.assertEqual(offset, (25.0, 0.0, 10.0))


class Ap242Plan(unittest.TestCase):
    def setUp(self):
        self.p = {r["id"]: r for r in ap242.plan(anns(), "ISO", "ISO 2768-mK")}

    def test_modifiers_and_translation_planned(self):
        self.assertEqual(self.p["Pos"]["modifiers"], ["F"])       # P is the projected zone, not a modifier
        self.assertEqual(self.p["Pos"]["projected_height"], 12.0)
        self.assertEqual(self.p["Pos"]["translation"], ["B"])
        self.assertEqual(self.p["Prof"]["modifiers"], ["CZ"])
        self.assertTrue(any("unequally disposed" in w for w in self.p["Prof"]["not_written"]))
        self.assertEqual(self.p["Flat"]["modifiers"], ["F", "T"])

    def test_datum_targets_and_new_kinds_planned(self):
        self.assertEqual(self.p["A1"]["target"], "A1")
        self.assertEqual(self.p["Surf"]["kind"], "surface_texture")
        self.assertTrue(self.p["Surf"]["not_written"])

    def test_angle_and_coordinate_types(self):
        self.assertEqual(self.p["Ang"]["type"], "Location_Angular")
        self.assertEqual(self.p["Coord"]["type"], "Location_LinearDistance")
        self.assertIn("coordinate Y -12.5 from A", self.p["Coord"]["descriptions"])

    def test_descriptions_carry_what_has_no_slot(self):
        dim = {"id": "D", "kind": "dimension", "dim_type": "diameter", "nominal": 10.0, "fit": "H7",
               "envelope": True, "count": 4, "feature_type": "hole"}
        r = ap242.plan([dim], "ISO")[0]
        self.assertEqual(r["descriptions"], ["ISO 14405 envelope (E)", "4X"])
        basic = {"id": "B", "kind": "dimension", "dim_type": "distance", "nominal": 40.0, "basic": True}
        self.assertEqual(ap242.plan([basic], "ISO")[0]["descriptions"], ["basic (theoretically exact)"])
        general = {"id": "G", "kind": "dimension", "dim_type": "distance", "nominal": 40.0}
        r = ap242.plan([general], "ISO", "ISO 2768-mK")[0]
        self.assertIsNone(r["upper"])                  # plan contract: not an individual tolerance
        self.assertEqual(r["general"], (0.3, -0.3))    # but its limits are written, source described
        self.assertEqual(r["descriptions"], ["ISO 2768-m general tolerance"])


STEP = """ISO-10303-21;
HEADER;
FILE_DESCRIPTION((''),'2;1');
FILE_NAME('','','','','','','');
FILE_SCHEMA(('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));
ENDSEC;
DATA;
#4 = PRODUCT_DEFINITION_SHAPE('','',#3);
#10 = ADVANCED_FACE('',(),#11,.T.);
#17 = CARTESIAN_POINT('',(0.,0.,0.));
#26 = PRODUCT_DEFINITION_SHAPE('','',#3);
#100 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.),#101);
#101 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );
#200 = DATUM_FEATURE('','',#26,.T.);
#201 = GEOMETRIC_ITEM_SPECIFIC_USAGE('','',#200,#26,#10);
#202 = DATUM('','',#26,.F.,'A');
#203 = SHAPE_ASPECT_RELATIONSHIP('',$,#200,#202);
#300 = LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(0.05),#101);
#301 = SHAPE_ASPECT('','',#26,.T.);
#302 = ( GEOMETRIC_TOLERANCE('','',#300,#301) GEOMETRIC_TOLERANCE_WITH_MODIFIERS((.FREE_STATE.)) POSITION_TOLERANCE() );
#303 = TOLERANCE_ZONE_FORM('cylindrical or circular');
#304 = TOLERANCE_ZONE('','',#26,.F.,(#302),#303);
#305 = RUNOUT_ZONE_DEFINITION(#304,());
#306 = RUNOUT_ZONE_ORIENTATION(#307);
#307 = PLANE_ANGLE_MEASURE_WITH_UNIT(PLANE_ANGLE_MEASURE(12.),#101);
ENDSEC;
END-ISO-10303-21;
"""


class Ap242Injection(unittest.TestCase):
    def test_projected_zone_injected(self):
        text, done = ap242.inject_projected_zones(STEP, [12.0])
        self.assertEqual(done, 1)
        self.assertIn("PROJECTED_ZONE_DEFINITION(#304,#", text)
        self.assertNotIn("RUNOUT_ZONE", text)
        s = ap242.summary(text)
        self.assertEqual(s["projected_zones"], 1)
        self.assertEqual(ap242.file_modifiers(text), [("POSITION_TOLERANCE", 0.05, ["F"], 12.0, None)])

    def test_projected_zone_count_mismatch_declines(self):
        self.assertEqual(ap242.inject_projected_zones(STEP, [9.0]), (STEP, 0))

    def test_datum_target_injected(self):
        text, done = ap242.inject_datum_targets(STEP, [("A", "A1"), ("A", "A2")])
        self.assertEqual(done, 2)
        s = ap242.summary(text)
        self.assertEqual(s["datum_targets"], ["A1", "A2"])
        self.assertEqual(s["datums"], ["A"])

    def test_unequal_zone_injection_is_available_but_not_used_by_write(self):
        # valid AP242, but OCCT's reader drops the tolerance (measured on the real host), so
        # write() itemises the UZ offset instead of injecting; the pure transform stays tested
        text, done = ap242.inject_unequal_zones(STEP, [("POSITION_TOLERANCE", 0.05, 0.02)])
        self.assertEqual(done, 1)
        self.assertEqual(ap242.summary(text)["unequal_zones"], 1)

    def test_pmi_values_import_modifiers_and_descriptions(self):
        kind, v = ap242.pmi_values({"kind": "fcf", "type": "Position", "value": 0.05, "diameter": True,
                                    "material": "M", "datums": [("A", 1, "", False), ("B", 2, "M", True)],
                                    "modifiers": ["F"], "projected_height": 12.0})
        self.assertEqual(v["DatumReferences"], ["A", "B(M)(T)"])
        self.assertEqual(v["FrameModifiers"], ["P", "F"])
        self.assertEqual(v["ProjectedHeight"], 12.0)
        kind, v = ap242.pmi_values({"kind": "dimension", "type": "Location_Angular", "upper": 0.5,
                                    "lower": -0.5})
        self.assertEqual(v["DimensionType"], "Angle")
        kind, v = ap242.pmi_values({"kind": "dimension", "type": "Size_Diameter", "fit": ("H", 7, "hole"),
                                    "descriptions": ["ISO 14405 envelope (E)", "4X"]})
        self.assertTrue(v["Envelope"])
        self.assertEqual(v["Quantity"], 4)


if __name__ == "__main__":
    unittest.main()
