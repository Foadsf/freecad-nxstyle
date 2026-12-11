# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the engineering/data bug hunt (EN-01..EN-36, lower-confidence items
that reproduced). Expected values are derived in the comments from the governing definitions
(uniform-distribution variance, maximum material boundary, ISO 286/10303 semantics, ...),
not copied from the code under test. FreeCAD-host findings (EN-03/05/09/20/35) are fixed by
inspection in their modules and have no headless test here."""

import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))

from nxstyle import (alignment, ap242, carbon, express, express_eval, fem_guide, gdt, iso,  # noqa: E402
                     iso10303, msa, p21, package, parametric, pmi, position_eval, stackup,
                     thread_core)

HEAD = ("ISO-10303-21;HEADER;FILE_DESCRIPTION((''),'2;1');"
        "FILE_NAME('','2026-01-01T00:00',(''),(''),'','','');FILE_SCHEMA(('S'));ENDSEC;")


def p21_file(body, head=HEAD):
    return p21.loads(head + "DATA;" + body + "ENDSEC;END-ISO-10303-21;")


def evaluator(schema):
    d = express.Dictionary.from_text(schema)
    return express_eval.Evaluator(p21_file(""), d)


def ev(schema, text):
    e = evaluator(schema)
    return e.eval(express_eval.parse_expr(text), express_eval._Scope())


def check_errors(schema, body):
    d = express.Dictionary.from_text(schema)
    return [i.message for i in express.check(p21_file(body), d) if i.level == "error"]


class Stackup(unittest.TestCase):
    def test_en01_uniform_sd(self):
        # Uniform on [-t, t]: variance = (2t)^2/12 = t^2/3, so SD = t/sqrt(3), not t/3.
        r = stackup.analyse([stackup.Contributor("u", 0, 0.3, distribution="uniform")],
                            lsl=-0.3, usl=0.3)
        self.assertAlmostEqual(r.stat["sd"], 0.3 / math.sqrt(3))
        self.assertAlmostEqual(r.stat["cp"], 0.6 / (6 * 0.3 / math.sqrt(3)))
        # mixed: variances add -- normal (t/3)^2 plus uniform t^2/3
        r = stackup.analyse([stackup.Contributor("n", 0, 0.3),
                             stackup.Contributor("u", 0, 0.3, distribution="uniform")])
        self.assertAlmostEqual(r.stat["sd"], math.sqrt(0.01 + 0.03))

    def test_en28_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):
            stackup.geometric("pos", -0.1)
        with self.assertRaises(ValueError):
            stackup.flatness("flat", -0.1)
        with self.assertRaises(ValueError):
            stackup.bonus("b", -1.0, 2.0)
        with self.assertRaises(ValueError):
            stackup.Contributor("x", 1, 0.1, direction=0)
        c = [stackup.Contributor("x", 1, 0.1)]
        for kw in ({"sigma": 0}, {"samples": -1}, {"lsl": 2.0, "usl": 1.0}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                stackup.analyse(c, **kw)
        with self.assertRaises(ValueError):
            stackup.monte_carlo(c, 0)


def datum_anns(hole=True, lower_ref=False):
    ft = "hole" if hole else "pin"
    anns = [
        {"id": "size", "kind": "dimension", "dim_type": "diameter", "feature": "F",
         "feature_type": ft, "nominal": 10.0, "plus": 0.1 if hole else 0.0,
         "minus": 0.0 if hole else 0.1},
        {"id": "dat", "kind": "datum", "letter": "B", "feature": "F", "feature_type": ft},
        {"id": "o1", "kind": "fcf", "characteristic": "perpendicularity", "feature": "F",
         "feature_type": ft, "tolerance": 0.1, "modifier": "MMC", "datums": [["A", ""]]},
        {"id": "o2", "kind": "fcf", "characteristic": "parallelism", "feature": "F",
         "feature_type": ft, "tolerance": 0.2, "modifier": "MMC", "datums": [["A", ""]]},
    ]
    if lower_ref:
        anns.append({"id": "use", "kind": "fcf", "characteristic": "position", "feature": "G",
                     "feature_type": "hole", "tolerance": 0.2, "modifier": "MMC", "diameter": True,
                     "datums": [["A", ""], ["B", ""]], "frame": "composite",
                     "lower": {"tolerance": 0.05, "modifier": "MMC",
                               "datums": [["A", ""], ["B", "MMC"]]}})
    else:
        anns.append({"id": "use", "kind": "fcf", "characteristic": "position", "feature": "G",
                     "feature_type": "hole", "tolerance": 0.05, "modifier": "",
                     "datums": [["B", "MMC"]]})
    return anns


class Pmi(unittest.TestCase):
    def test_en02_mmb_is_the_most_restrictive_virtual_condition(self):
        # Datum hole MMC 10.0, orientation VCs 9.9 and 9.8: the simulator pin is the maximum
        # material boundary, the smallest VC (a 9.9 pin could reject a conforming hole whose
        # boundary is 9.8). Datum pin mirrors: largest VC.
        sim = [g for g in pmi.gauges(datum_anns(True)) if "simulator" in g["element"]]
        self.assertEqual(len(sim), 1)
        self.assertAlmostEqual(sim[0]["size"], 9.8)
        sim = [g for g in pmi.gauges(datum_anns(False)) if "simulator" in g["element"]]
        self.assertAlmostEqual(sim[0]["size"], 10.2)

    def test_en08_size_not_overwritten_by_distance(self):
        anns = [
            {"id": "d", "kind": "dimension", "dim_type": "diameter", "feature": "F",
             "feature_type": "hole", "nominal": 10.0, "plus": 0.1, "minus": 0.1, "number": 1},
            {"id": "dist", "kind": "dimension", "dim_type": "distance", "feature": "F",
             "feature_type": "hole", "nominal": 25.0, "plus": 0.2, "minus": 0.2, "number": 2},
            {"id": "f", "kind": "fcf", "characteristic": "position", "feature": "F",
             "feature_type": "hole", "tolerance": 0.05, "modifier": "MMC", "datums": [],
             "number": 3},
        ]
        row = next(r for r in pmi.inspection_plan(anns) if r["id"] == "f")
        # bonus from the hole size 9.9..10.1: 0.05 + 0.2 at LMC, not from 25 +/- 0.2
        self.assertAlmostEqual(row["upper_at_departure"], 0.25)

    def test_en16_lower_row_mmc_reference_gets_a_simulator(self):
        sim = [g for g in pmi.gauges(datum_anns(True, lower_ref=True)) if "simulator" in g["element"]]
        self.assertEqual(len(sim), 1)
        self.assertAlmostEqual(sim[0]["size"], 9.8)

    def test_en17_lower_zero_and_negative_are_errors_not_single_row(self):
        for tol in (0.0, -0.05):
            a = {"id": "f", "kind": "fcf", "characteristic": "position", "feature_type": "hole",
                 "tolerance": 0.1, "modifier": "", "datums": [], "frame": "composite",
                 "lower": {"tolerance": tol, "modifier": "", "datums": []}}
            self.assertIsNotNone(pmi.lower(a))
            errors = [m for sev, _i, m in pmi.check([a]) if sev == "error"]
            self.assertTrue(any("lower row" in m and "greater than zero" in m for m in errors), errors)


class Ap242(unittest.TestCase):
    def test_en04_fits_matched_by_letter_and_kind_not_file_order(self):
        # entities in the opposite order to the fits list: classes must not swap
        text = "#1=LIMITS_AND_FITS('G','shaft','8','');#2=LIMITS_AND_FITS('H','hole','9','');"
        out, n = ap242.fix_limits_and_fits(text, [("H", 7, "hole"), ("g", 6, "shaft")])
        self.assertEqual(n, 2)
        self.assertIn("#1=LIMITS_AND_FITS('g','shaft','6','')", out)
        self.assertIn("#2=LIMITS_AND_FITS('H','hole','7','')", out)

    def test_en04_spacing_and_ambiguous_declines(self):
        text = "#1 = LIMITS_AND_FITS ( 'H' , 'hole' , '9' , '' ) ;"
        out, n = ap242.fix_limits_and_fits(text, [("H", 7, "hole")])
        self.assertEqual(n, 1)
        self.assertIn("LIMITS_AND_FITS('H','hole','7','')", out)
        # two H holes of different grades and no nominals to tell them apart: decline
        text = "#1=LIMITS_AND_FITS('H','hole','9','');#2=LIMITS_AND_FITS('H','hole','10','');"
        out, n = ap242.fix_limits_and_fits(text, [("H", 7, "hole"), ("H", 8, "hole")])
        self.assertEqual((out, n), (text, 0))

    def test_en04_nominals_disambiguate_through_the_graph(self):
        # two H holes, nominals 20 (H8) emitted before 10 (H7); the graph ties each
        # LIMITS_AND_FITS to its dimension's nominal
        text = (HEAD + "DATA;"
                "#1=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(20.),#9);"
                "#2=SHAPE_DIMENSION_REPRESENTATION('',(#1),#8);"
                "#3=DIMENSIONAL_SIZE(#7,'diameter');"
                "#4=DIMENSIONAL_CHARACTERISTIC_REPRESENTATION(#3,#2);"
                "#5=LIMITS_AND_FITS('H','hole','10','');"
                "#6=PLUS_MINUS_TOLERANCE(#5,#3);"
                "#11=LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(10.),#9);"
                "#12=SHAPE_DIMENSION_REPRESENTATION('',(#11),#8);"
                "#13=DIMENSIONAL_SIZE(#7,'diameter');"
                "#14=DIMENSIONAL_CHARACTERISTIC_REPRESENTATION(#13,#12);"
                "#15=LIMITS_AND_FITS('H','hole','9','');"
                "#16=PLUS_MINUS_TOLERANCE(#15,#13);"
                "ENDSEC;END-ISO-10303-21;")
        out, n = ap242.fix_limits_and_fits(text, [("H", 7, "hole", 10.0), ("H", 8, "hole", 20.0)])
        self.assertEqual(n, 2)
        self.assertIn("#5=LIMITS_AND_FITS('H','hole','8','')", out)
        self.assertIn("#15=LIMITS_AND_FITS('H','hole','7','')", out)

    def test_en36_summary_parses_strings_and_named_sections(self):
        text = (HEAD.replace("FILE_SCHEMA(('S'))", "FILE_SCHEMA(('AP242'))")
                + "DATA('x',('AP242'));"
                "#1=DATUM('a; #5=','',#4,.F.,'A');"
                "#2=DIMENSIONAL_SIZE(#3,'diameter');"
                "#6=DATUM('it''s','',#4,.F.,'B');"
                "ENDSEC;DATA('y',('AP242'));"
                "#7=DIMENSIONAL_LOCATION('distance','',#3,#4);"
                "ENDSEC;END-ISO-10303-21;")
        s = ap242.summary(text)
        self.assertEqual(s["schema"], "AP242")
        self.assertEqual(s["datums"], ["A", "B"])
        self.assertEqual(s["dimensions"], {"diameter": 1})
        self.assertEqual(s["locations"], 1)


class ExpressEval(unittest.TestCase):
    SCHEMA = ("SCHEMA s; TYPE colour = ENUMERATION OF (red, green, blue); END_TYPE;"
              "ENTITY e; c : colour; END_ENTITY; END_SCHEMA;")

    def test_en06_atan_quadrants(self):
        # two-argument ATAN(y, x) is quadrant-aware: ATAN(1, -1) = 3pi/4
        for args, want in (((1, 1), math.pi / 4), ((1, -1), 3 * math.pi / 4),
                           ((-1, -1), -3 * math.pi / 4), ((-1, 1), -math.pi / 4),
                           ((1, 0), math.pi / 2), ((-1, 0), -math.pi / 2), ((0, -1), math.pi)):
            self.assertAlmostEqual(ev(self.SCHEMA, f"ATAN({args[0]}.0, {args[1]}.0)"), want)

    def test_en14_blength_is_the_bit_count(self):
        e = evaluator(self.SCHEMA)
        self.assertEqual(e.builtin("BLENGTH", [p21.Binary("111")]), 3)
        self.assertEqual(e.builtin("BLENGTH", [p21.Binary("")]), 0)

    def test_en15_enumeration_declaration_order(self):
        self.assertIs(ev(self.SCHEMA, "red < green"), True)
        self.assertIs(ev(self.SCHEMA, "green < blue"), True)
        self.assertIs(ev(self.SCHEMA, "blue > red"), True)
        self.assertIs(ev(self.SCHEMA, "red >= green"), False)

    def test_lc07_repeat_does_not_materialise(self):
        # a huge range whose WHILE fails immediately must return at once (it used to build
        # the whole increment sequence first; on the old code this does not finish)
        schema = ("SCHEMA s; FUNCTION f : INTEGER; LOCAL n : INTEGER := 0; END_LOCAL;"
                  "REPEAT i := 1 TO 1000000000000 WHILE FALSE; n := n + 1; END_REPEAT;"
                  "RETURN (n); END_FUNCTION; END_SCHEMA;")
        self.assertEqual(ev(schema, "f()"), 0)


class ExpressCheck(unittest.TestCase):
    def test_en07_array_bounds_are_indices(self):
        schema = "SCHEMA s; ENTITY e; a : ARRAY [2:4] OF REAL; END_ENTITY; END_SCHEMA;"
        self.assertTrue(check_errors(schema, "#1=E((1.,2.));"))       # 2 elements: wrong
        self.assertEqual(check_errors(schema, "#1=E((1.,2.,3.));"), [])
        self.assertTrue(check_errors(schema, "#1=E((1.,2.,3.,4.));"))

    def test_en24_binary_width_and_set_duplicates_by_value(self):
        schema = ("SCHEMA s; ENTITY e; b : BINARY(4) FIXED; s : SET OF REAL;"
                  "END_ENTITY; END_SCHEMA;")
        self.assertTrue(check_errors(schema, '#1=E("0FF",(1.,2.));'))  # 8 bits in BINARY(4) FIXED
        self.assertTrue(check_errors(schema, '#1=E("0F",(1,1.));'))   # 1 and 1.0 are one value
        self.assertEqual(check_errors(schema, '#1=E("0F",(1.,2.));'), [])


class CarbonStub:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def call(self, op, args=None):
        self.calls.append((op, args or {}))
        return self.answers.get(op, {})


class Carbon(unittest.TestCase):
    def test_en10_archived_newest_method_is_never_edited(self):
        stub = CarbonStub({
            "items.getMakeMethods": {"results": [
                {"id": "m1", "status": "Active", "version": 1},
                {"id": "m2", "status": "Archived", "version": 2}]},
            "items.getMethodMaterialsByMakeMethod": {"results": []},
        })
        pub = carbon.Publisher(stub, dry_run=True)
        method, _lines = pub.method_for_lines({"id": "i1"}, "P rev A")
        self.assertEqual(method["id"], "m1")                    # the Active method, not v2 Archived
        draft = pub.new_draft({"id": "i1"}, method, "P rev A")
        self.assertEqual(draft["version"], 3)                   # past the archived version too

    def test_en10_no_draft_or_active_raises(self):
        stub = CarbonStub({"items.getMakeMethods": {"results": [
            {"id": "m2", "status": "Archived", "version": 2}]}})
        pub = carbon.Publisher(stub, dry_run=True)
        with self.assertRaises(carbon.CarbonError):
            pub.method_for_lines({"id": "i1"}, "P rev A")

    def test_en12_fine_tolerances_not_rounded_to_zero(self):
        feats = carbon.characteristics([{"number": 1, "nominal": 10.00004, "lower": 10.0,
                                         "upper": 10.00008, "kind": "diameter",
                                         "requirement": "x"}])
        self.assertEqual(feats[0]["nominalValue"], "10.00004")
        self.assertEqual(feats[0]["tolerancePlus"], "0.00004")
        self.assertNotEqual(feats[0]["toleranceMinus"], "0")

    def test_en18_inspection_plan_matched_by_revision_name(self):
        name_a = f"P-1 rev A {carbon.PLAN_SUFFIX}"
        name_b = f"P-1 rev B {carbon.PLAN_SUFFIX}"
        stub = CarbonStub({
            "quality.getInspectionDocumentsForItem": {"results": [
                {"id": "docA", "drawingNumber": "P-1", "name": name_a},
                {"id": "docB", "drawingNumber": "P-1", "name": name_b}]},
            "quality.getInspectionFeatures": {"results": []},
        })
        pub = carbon.Publisher(stub)
        pub.push_inspection_plan({"id": "i1"}, {"part_number": "P-1", "revision": "B"},
                                 [{"label": "1", "description": "x", "nominalValue": "10",
                                   "tolerancePlus": "0.1", "toleranceMinus": "0.1",
                                   "unit": "mm", "type": "Measurement"}])
        saves = [a for op, a in stub.calls if op == "quality.saveInspectionDocument"]
        self.assertEqual([s["inspectionDocumentId"] for s in saves], ["docB"])

    def test_lc11_invalid_retry_after_does_not_crash(self):
        seen = []

        def transport(method, url, headers, body, timeout):
            seen.append(1)
            if len(seen) == 1:
                return 429, {"Retry-After": "tomorrow"}, b""
            return 200, {}, b'{"id": "x"}'
        slept = []
        client = carbon.Client("https://example.invalid", "crbn_abcdefgh1234",
                               transport=transport, sleep=slept.append)
        self.assertEqual(client.call("items.getParts", {}), {"id": "x"})
        self.assertEqual(len(slept), 1)


class AlignmentMsaFem(unittest.TestCase):
    def test_en11_disjoint_spacings_use_closest_endpoints(self):
        # hole spacing 100..101, pin spacing 90..99: the closest pair is (100, 99)
        r = alignment.analyse(alignment.TWO_HOLES, (12, 12), (9, 9), (12, 12), (9, 9),
                              (100, 101), (90, 99))
        self.assertAlmostEqual(r["rotation"], alignment.rotation_two_holes(100, 99, 3.0))

    def test_en29_acceptance_zone_at_exactly_half_span(self):
        self.assertEqual(msa.acceptance(0.0, 1.0, 0.5), (0.5, 0.5))
        self.assertEqual(msa.decide(0.5, 0.0, 1.0, 0.5), "conforms")

    def test_en34_exactly_one_next_step(self):
        states = fem_guide.states([("Fem::FemAnalysis", ""), ("Fem::FemResult", "")])
        self.assertEqual(list(states.values()).count("next"), 1)
        self.assertEqual(states["material"], "next")


class P21(unittest.TestCase):
    def test_en13_writer_refuses_invalid_files(self):
        with self.assertRaises(p21.P21Error):
            p21.dumps(p21.File())                               # no header records
        f = p21.File(("S",))
        f.add("A", p21.Ref(0))
        with self.assertRaises(p21.P21Error):
            p21.dumps(f)
        f = p21.File(("S",))
        f.add("FOO BAR", 1)
        with self.assertRaises(p21.P21Error):
            p21.dumps(f)
        f = p21.File(("S",))
        f.add("A", "x" * (p21.MAX_STRING + 1))
        with self.assertRaises(p21.P21Error):
            p21.dumps(f)
        f = p21.File(("S",))
        f.sections[0].name, f.sections[0].schemas = "x", []
        with self.assertRaises(p21.P21Error):
            p21.dumps(f)
        f = p21.File(("S",))
        f.sections.append(p21.Section())
        with self.assertRaises(p21.P21Error):
            p21.dumps(f)                                        # two unnamed DATA sections
        # a minimal valid file still round-trips
        f = p21.File(("S",))
        f.add("A", 1)
        self.assertEqual(p21.loads(p21.dumps(f))[1].params, [1])

    def test_en23_string_header_arguments_are_single_values(self):
        text = p21.dumps(p21.File(schemas="AP242", author="Foad", description="desc",
                                  organization="org"))
        self.assertIn("FILE_SCHEMA(('AP242'))", text)
        self.assertIn("('Foad')", text)
        self.assertIn("FILE_DESCRIPTION(('desc')", text)

    def test_en32_tuple_contained_dangling_ref(self):
        f = p21.File(("S",))
        f.add("A", [(p21.Ref(99),)])
        self.assertEqual([(i, int(r)) for i, r in f.dangling()], [(1, 99)])

    def test_en33_malformed_directives_raise_p21error(self):
        for s in ("\\S\\", r"\X\Z", r"\X\ZZ", r"\X2\ZZZZ\X0\\", r"\X2\D800\X0\\",
                  r"\X4\00110000\X0\\"):
            with self.subTest(s=s), self.assertRaises(p21.P21Error):
                p21.decode_string(s)


class PackageIsoThread(unittest.TestCase):
    def test_en19_duplicate_manifest_entries_rejected_and_checked(self):
        m = {"format": package.FORMAT, "profile": "partial",
             "package": {"part_number": "P", "revision": "A"},
             "files": [{"path": "a.step", "sha256": "x"}, {"path": "a.step", "sha256": "y"}]}
        self.assertTrue(any("duplicate" in p for p in package.check_manifest(m)))
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "a.step"), "wb") as fh:
                fh.write(b"data")
            package.write_manifest(d, {"part_number": "P", "revision": "A"}, profile="partial")
            import json
            with open(os.path.join(d, package.MANIFEST), encoding="utf-8") as fh:
                manifest = json.load(fh)
            manifest["files"].append({"path": "a.step", "bytes": 4, "sha256": "0" * 64,
                                      "role": "model (STEP)"})
            with open(os.path.join(d, package.MANIFEST), "w", encoding="utf-8") as fh:
                json.dump(manifest, fh)
            problems = package.verify(d)
            self.assertTrue(any("duplicate" in p for p in problems), problems)
            self.assertTrue(any("changed" in p for p in problems), problems)

    def test_en21_grade1_delta_classes_named_unsupported(self):
        for cls in ("K", "M", "N", "P", "R", "S"):
            with self.subTest(cls=cls), self.assertRaises(ValueError) as cm:
                iso.hole(cls, 1, 25)
            self.assertIn(f"{cls}1", str(cm.exception))
            self.assertIn("IT0", str(cm.exception))

    def test_en22_extension_width_at_the_surface(self):
        # external, surface radius 4.9 (blank under the 10 mm major): the extension runs at
        # the flank half-width at 4.9, crest - 0.1*slope, not the major-diameter crest
        pts = thread_core.profile(10, 8.5, 1.5, 60, internal=False, surface=4.9)
        slope = math.tan(math.radians(30))
        self.assertAlmostEqual(max(a for _r, a in pts), 7 * 1.5 / 16)   # crest at major, kept
        outer = [a for r, a in pts if r > 5.0]
        self.assertTrue(outer)
        for a in outer:
            self.assertAlmostEqual(abs(a), 7 * 1.5 / 16 - 0.1 * slope)
        # internal, bore over the minor diameter: extension at the flank width there
        pts = thread_core.profile(10, 8.5, 1.5, 60, internal=True, surface=4.35)
        crest = 1.5 / 16 + 0.75 * slope
        inner = [a for r, a in pts if r < 4.25]
        for a in inner:
            self.assertAlmostEqual(abs(a), crest - 0.1 * slope)

    def test_en31_flank_meet_depth_is_radial(self):
        with self.assertRaises(thread_core.CommandError) as cm:
            thread_core.profile(10, 5, 1.5, 60)
        # flanks meet at radial depth crest/slope = (7*1.5/16)/tan(30) = 1.137, not twice it
        self.assertIn(f"{(7 * 1.5 / 16) / math.tan(math.radians(30)):.4g}", str(cm.exception))


class Iso10303Parametric(unittest.TestCase):
    def test_en25_bom_malformed_quantities_and_cycles(self):
        # (a) short PRODUCT: a problem, not a crash
        b = iso10303.bom(p21_file("#1=PRODUCT('P');"))
        self.assertTrue(b["problems"])
        # (b) plain-number and Typed quantities count, not silently 1
        body = ("#1=PRODUCT('ASM','Asm','',());#2=PRODUCT('BOLT','Bolt','',());"
                "#11=PRODUCT_DEFINITION_FORMATION('','',#1);"
                "#12=PRODUCT_DEFINITION_FORMATION('','',#2);"
                "#21=PRODUCT_DEFINITION('design','',#11,#9);"
                "#22=PRODUCT_DEFINITION('design','',#12,#9);"
                "#9=PRODUCT_DEFINITION_CONTEXT('','','');"
                "#31=QUANTIFIED_ASSEMBLY_COMPONENT_USAGE('1','','',#21,#22,$,3);"
                "#32=QUANTIFIED_ASSEMBLY_COMPONENT_USAGE('2','','',#21,#22,$,COUNT_MEASURE(4.));")
        b = iso10303.bom(p21_file(body))
        self.assertEqual(b["parts"], [{"id": "BOLT", "name": "Bolt", "quantity": 7}])
        # (c) a cycle is reported, not silently truncated
        body = ("#1=PRODUCT('A','A','',());#2=PRODUCT('B','B','',());"
                "#11=PRODUCT_DEFINITION_FORMATION('','',#1);"
                "#12=PRODUCT_DEFINITION_FORMATION('','',#2);"
                "#21=PRODUCT_DEFINITION('design','',#11,#9);"
                "#22=PRODUCT_DEFINITION('design','',#12,#9);"
                "#9=PRODUCT_DEFINITION_CONTEXT('','','');"
                "#31=NEXT_ASSEMBLY_USAGE_OCCURRENCE('1','','',#21,#22,$);"
                "#32=NEXT_ASSEMBLY_USAGE_OCCURRENCE('2','','',#22,#21,$);")
        b = iso10303.bom(p21_file(body))
        self.assertTrue(any("cycl" in p for p in b["problems"]), b["problems"])

    def test_en26_composite_segment_same_sense(self):
        body = ("#1=CARTESIAN_POINT('',(0.,0.,0.));#2=CARTESIAN_POINT('',(10.,0.,0.));"
                "#3=DIRECTION('',(1.,0.,0.));#4=VECTOR('',#3,10.);#5=LINE('',#1,#4);"
                "#6=TRIMMED_CURVE('',#5,(#1),(#2),.T.,.CARTESIAN.);"
                "#7=COMPOSITE_CURVE_SEGMENT(.CONTINUOUS.,.F.,#6);"
                "#8=COMPOSITE_CURVE('',(#7),.F.);")
        rd = parametric._Reader(p21_file(body))
        edges = parametric._composite_edges(rd, p21.Ref(8))
        self.assertEqual(edges[0]["p1"], [10.0, 0.0, 0.0])      # reversed segment
        self.assertEqual(edges[0]["p2"], [0.0, 0.0, 0.0])


class PositionGdt(unittest.TestCase):
    def test_en27_size_reject_fails_lower_row_and_bad_input_raises(self):
        # hole 9.95 is beyond MMC 10.0 (a size reject) though its deviation is in the zone
        r = position_eval.evaluate([{"basic": (0, 0), "actual": (0, 0), "size": 9.95}],
                                   0.1, "MMC", mmc=10.0,
                                   lower={"tolerance": 0.2, "modifier": "MMC"})
        self.assertFalse(r["features"][0]["lower_ok"])
        self.assertFalse(r["lower_pass"])
        self.assertFalse(r["pass"])
        with self.assertRaises(ValueError):
            position_eval.evaluate([], 0.1)
        with self.assertRaises(ValueError):
            position_eval.best_fit([(0, 0)], [(0, 0), (1, 1)], [0.1])
        with self.assertRaises(ValueError):
            position_eval.best_fit([(0, 0)], [(0, 0)], [0.1], motions=("foo",))
        with self.assertRaises(ValueError):
            position_eval.best_fit([(0, 0)], [(0, 0)], [0.0])

    def test_en30_stacked_frame_rows_span_the_common_width(self):
        svg, width, _h = gdt.stacked_frame(
            "position", [("0.25", True, "MMC", [("A", ""), ("B", ""), ("C", "")]),
                         ("0.05", True, "MMC", [])])
        full = f'width="{width - gdt.STROKE:.3f}"'
        self.assertGreaterEqual(svg.count(full), 2)             # both row borders


if __name__ == "__main__":
    unittest.main()
