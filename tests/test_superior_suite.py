# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless unit tests for the NX Superior Suite (no FreeCAD required):
- Synchronous Modeling math & validation (sync_core)
- Part Families, ISO 13584-20 PLIB P21 export & Reuse Library tables (part_family_core)
- Assembly Reference Sets & Arrangements (assembly_config_core)
- 2D/3D nonlinear tolerance sensitivity & Cogorno fastener joints (tolerance_nd)
- NX 1-256 Layer Settings & Categories (layers_core)
- Stackup Datum Shift, Simultaneous vs Separate Requirements & fast Monte Carlo (stackup)
- Theme stylesheet cache & TextSchema O(1) lookup (theme, nx_prt_core)
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "NXStyle"))

from nxstyle import (  # noqa: E402
    assembly_config_core,
    layers_core,
    nx_prt_core,
    p21,
    part_family_core,
    stackup,
    sync_core,
    theme,
    tolerance_nd,
)


class SyncCoreTests(unittest.TestCase):
    def test_pull_offset_replace_validation(self):
        self.assertEqual(sync_core.validate_pull_face(5.0, 1), [])
        self.assertTrue(sync_core.validate_pull_face(0.0, 1))
        self.assertTrue(sync_core.validate_pull_face(5.0, 0))
        self.assertTrue(sync_core.validate_offset_region(float("nan"), 1))
        self.assertEqual(sync_core.validate_replace_face(0.0, True, True), [])
        self.assertEqual(len(sync_core.validate_replace_face(0.0, False, False)), 2)

    def test_cylinder_resize_action(self):
        self.assertEqual(sync_core.cylinder_resize_action(6.0, 10.0, is_hole=True), ("cut", 0.0, 5.0))
        self.assertEqual(sync_core.cylinder_resize_action(10.0, 6.0, is_hole=True), ("fuse", 3.0, 5.0))
        self.assertEqual(sync_core.cylinder_resize_action(8.0, 12.0, is_hole=False), ("fuse", 0.0, 6.0))
        self.assertEqual(sync_core.cylinder_resize_action(12.0, 8.0, is_hole=False), ("cut", 4.0, 6.0))
        self.assertTrue(sync_core.validate_resize_cylinder(10.0, 10.0))
        self.assertTrue(sync_core.validate_resize_cylinder(10.0, -2.0))


class PartFamilyAndReuseTests(unittest.TestCase):
    def test_family_roundtrip_csv_json_and_iso13584_p21(self):
        tbl = part_family_core.PartFamilyTable(
            "FlangeFamily",
            ["OD", "Bore", "Thickness"],
            [
                part_family_core.FamilyMember("FLG-01", {"OD": 80.0, "Bore": 20.0, "Thickness": 10.0}, ["Chamfer1"], "Small"),
                part_family_core.FamilyMember("FLG-02", {"OD": 120.0, "Bore": 30.0, "Thickness": 14.0}, [], "Large"),
            ],
        )
        self.assertEqual(tbl.validate(), [])
        re_json = part_family_core.PartFamilyTable.from_json(tbl.to_json())
        self.assertEqual([m.part_no for m in re_json.members], ["FLG-01", "FLG-02"])

        re_csv = part_family_core.PartFamilyTable.from_csv(tbl.to_csv(), family_name="FlangeFamily")
        self.assertEqual(re_csv.members[0].suppressed, ["Chamfer1"])
        self.assertAlmostEqual(re_csv.members[1].values["OD"], 120.0)

        # ISO 13584-20 PLIB Part 21 output must parse cleanly with nxstyle.p21
        step_text = tbl.to_iso13584_p21()
        self.assertIn("ISO13584_EXPRESSIONS_SCHEMA", step_text)
        parsed = p21.loads(step_text)
        types = {r.name for inst in parsed.sections[0].instances.values() for r in inst.records}
        self.assertTrue({"REAL_VARIABLE", "REAL_LITERAL", "EQUALS_EXPRESSION", "SIMPLE_GENERIC_EXPRESSION"} <= types)

    def test_family_validation_catches_duplicates_and_missing_params(self):
        bad = part_family_core.PartFamilyTable(
            "Bad",
            ["L", "W"],
            [
                part_family_core.FamilyMember("P1", {"L": 10.0}),
                part_family_core.FamilyMember("P1", {"L": 10.0, "W": float("inf")}),
            ],
        )
        errs = bad.validate()
        self.assertTrue(any("Duplicate" in e for e in errs))
        self.assertTrue(any("missing parameter" in e for e in errs))
        self.assertTrue(any("not finite" in e for e in errs))

    def test_reuse_library_specs(self):
        shcs = part_family_core.reuse_spec("iso4762", "M6", 20.0)
        self.assertEqual((shcs["d"], shcs["dk"], shcs["k"], shcs["s"]), (6.0, 10.0, 6.0, 5.0))
        washer = part_family_core.reuse_spec("iso7089", "M8")
        self.assertEqual((washer["d1"], washer["d2"], washer["h"]), (8.4, 16.0, 1.6))
        bearing = part_family_core.reuse_spec("iso15", "608")
        self.assertEqual((bearing["d"], bearing["D"], bearing["B"]), (8.0, 22.0, 7.0))
        with self.assertRaises(ValueError):
            part_family_core.reuse_spec("iso4762", "M6", -5.0)


class AssemblyConfigTests(unittest.TestCase):
    def test_reference_set_classification(self):
        self.assertTrue(assembly_config_core.classify_for_reference_set("PartDesign::Body", "Model"))
        self.assertFalse(assembly_config_core.classify_for_reference_set("Sketcher::SketchObject", "Model"))
        self.assertFalse(assembly_config_core.classify_for_reference_set("PartDesign::Plane", "Model"))
        self.assertTrue(assembly_config_core.classify_for_reference_set("Sketcher::SketchObject", "Entire Part"))
        self.assertFalse(assembly_config_core.classify_for_reference_set("PartDesign::Body", "Empty"))

    def test_arrangements_save_diff_roundtrip(self):
        store = assembly_config_core.ArrangementStore()
        store.save("Closed", {"Door": [0, 0, 0, 0, 0, 0, 1]}, joints={"Hinge": 0.0})
        store.save("Open", {"Door": [10, 0, 0, 0, 0, 0.707, 0.707]}, joints={"Hinge": 90.0})
        diff = store.diff("Closed", "Open")
        self.assertIn("Door", diff["moved_components"])
        self.assertEqual(diff["changed_joints"]["Hinge"], {"from": 0.0, "to": 90.0})

        reloaded = assembly_config_core.ArrangementStore.from_json(store.to_json())
        self.assertEqual(reloaded.names(), ["Closed", "Open"])
        self.assertEqual(reloaded.active, "Open")


class ToleranceNDAndStackupTests(unittest.TestCase):
    def test_nonlinear_jacobian_matches_exact_derivatives(self):
        # y = L1*cos(theta) + L2*sin(theta)
        L1, L2, th = 50.0, 20.0, math.radians(30.0)
        vs = [
            tolerance_nd.Variable("L1", L1, 0.10),
            tolerance_nd.Variable("L2", L2, 0.08),
            tolerance_nd.Variable("theta", th, math.radians(0.5)),
        ]
        res = tolerance_nd.analyse_nonlinear(
            vs, lambda x: x[0] * math.cos(x[2]) + x[1] * math.sin(x[2]), samples=10000, seed=42
        )
        # Exact partial derivatives: dy/dL1 = cos(th), dy/dL2 = sin(th), dy/dth = -L1*sin(th) + L2*cos(th)
        self.assertAlmostEqual(res["sensitivities"][0], math.cos(th), places=6)
        self.assertAlmostEqual(res["sensitivities"][1], math.sin(th), places=6)
        self.assertAlmostEqual(res["sensitivities"][2], -L1 * math.sin(th) + L2 * math.cos(th), places=5)
        self.assertAlmostEqual(sum(r["variance_pct"] for r in res["ranked_contributors"]), 100.0, places=6)
        # Monte Carlo sigma matches linearized sigma closely for small perturbations
        self.assertAlmostEqual(res["mc"]["sd"], res["stat"]["sd"], delta=0.005)

    def test_cogorno_fastener_joints(self):
        # Floating M6 in ISO 273 Medium 6.6 +0.2/0 hole -> allowable position tol = 0.6 mm
        fl = tolerance_nd.solve_fastener_joint("floating", 6.0, 6.6, 6.8, iso_size="M6")
        self.assertAlmostEqual(fl["clearance_hole_position_tol"], 0.6, places=6)
        self.assertAlmostEqual(fl["hole_virtual_condition"], 6.0, places=6)
        self.assertAlmostEqual(fl["hole_resultant_condition"], 7.6, places=6)
        self.assertEqual(fl["iso_273_reference"]["ISO 273 Medium"], 6.6)
        self.assertTrue(fl["assembles_worst_case"])

        # Fixed M6 split equally: 0.3 mm each
        fx = tolerance_nd.solve_fastener_joint("fixed", 6.0, 6.6, 6.8)
        self.assertAlmostEqual(fx["fixed_hole_position_tol"], 0.3, places=6)
        self.assertAlmostEqual(fx["clearance_hole_position_tol"], 0.3, places=6)

    def test_datum_shift_simultaneous_vs_separate_requirements(self):
        d1 = stackup.datum_shift("Hole A shift", 10.4, 10.0, drf="A|B(M)|C(M)", separate=False)
        d2 = stackup.datum_shift("Hole B shift", 10.2, 10.0, drf="A|B(M)|C(M)", separate=False)
        self.assertAlmostEqual(d1.tolerance, 0.2)
        self.assertAlmostEqual(d2.tolerance, 0.1)

        sim = stackup.apply_simultaneous_requirements([d1, d2])
        # Under SIM REQT, smaller shift on same DRF is zeroed out so shift is counted once
        self.assertAlmostEqual(sum(c.tolerance for c in sim), 0.2)

        s1 = stackup.datum_shift("Hole A shift", 10.4, 10.0, drf="A|B(M)|C(M)", separate=True)
        s2 = stackup.datum_shift("Hole B shift", 10.2, 10.0, drf="A|B(M)|C(M)", separate=True)
        sep = stackup.apply_simultaneous_requirements([s1, s2])
        # Under SEP REQT, both shifts remain active
        self.assertAlmostEqual(sum(c.tolerance for c in sep), 0.3)


class LayersCoreTests(unittest.TestCase):
    def test_layer_states_categories_and_persistence(self):
        mgr = layers_core.LayerManager(work_layer=1)
        self.assertEqual(mgr.state_of(1), "work")
        self.assertEqual(layers_core.default_layer_for_type("PartDesign::Plane"), 61)
        self.assertEqual(layers_core.default_layer_for_type("Sketcher::SketchObject"), 21)

        mgr.set_category_state("Datums", "invisible")
        self.assertFalse(mgr.is_visible(61))
        self.assertFalse(mgr.is_selectable(61))
        mgr.set_state(21, "visible_only")
        self.assertTrue(mgr.is_visible(21))
        self.assertFalse(mgr.is_selectable(21))

        with self.assertRaises(ValueError):
            mgr.set_state(1, "invisible")  # cannot hide work layer

        reloaded = layers_core.LayerManager.from_json(mgr.to_json())
        self.assertEqual(reloaded.work_layer, 1)
        self.assertFalse(reloaded.is_visible(61))
        self.assertEqual(reloaded.state_of(21), "visible_only")


class PerformanceUpgradeTests(unittest.TestCase):
    def test_theme_stylesheet_cache_tracks_variants(self):
        try:
            theme.set_variant("light")
            s_light = theme.stylesheet("ribbon.qss")
            self.assertIs(theme.stylesheet("ribbon.qss"), s_light)
            theme.set_variant("dark")
            s_dark = theme.stylesheet("ribbon.qss")
            self.assertNotEqual(s_light, s_dark)
            self.assertIs(theme.stylesheet("ribbon.qss"), s_dark)
        finally:
            theme.set_variant("light")

    def test_text_schema_o1_index(self):
        n1 = nx_prt_core.NodeDefinition(10, "A", "", 1, 0, False, (), 1)
        n2 = nx_prt_core.NodeDefinition(20, "B", "", 1, 0, False, (), 2)
        sch = nx_prt_core.TextSchema(30, 2, 0, 100, (n1, n2), 5, 1)
        self.assertIs(sch.node(10), n1)
        self.assertIs(sch.node(20), n2)
        with self.assertRaises(KeyError):
            sch.node(99)


if __name__ == "__main__":
    unittest.main()
