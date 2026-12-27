# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Part Navigator decisions (nxstyle/navigator_core.py, no FreeCAD needed).

Tranche 3 of the NX parity programme. Falsifies on the pre-tranche tree
(navigator_core did not exist). The fake document mirrors the host surface measured
on FreeCAD 1.1.4: Body.Group timeline order, BaseFeature chain, Tip, InList/OutList,
Suppressed, ExpressionEngine, transactions with abort restoring state (the fake
snapshots the chain/group/tip/suppression on open and restores on abort, as the
host's undo does).
"""

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import navigator_core as nc  # noqa: E402

DERIVED = {"PartDesign::Body": {"PartDesign::Body"},
           "Sketcher::SketchObject": {"Sketcher::SketchObject"}}


def derived(type_id):
    if type_id in DERIVED:
        return DERIVED[type_id]
    if type_id.startswith("PartDesign::"):
        return {type_id, "PartDesign::Feature"}
    return {type_id}


class FakeObj:
    def __init__(self, name, type_id, label=None):
        self.Name, self.Label, self.TypeId = name, label or name, type_id
        self.PropertiesList = ["Label"]
        self.ExpressionEngine = []
        self.InList, self.OutList = [], []
        self.State = ["Up-to-date"]
        self.Document = None

    def isDerivedFrom(self, kind):
        return kind in derived(self.TypeId)

    def getStatusString(self):
        return "broken" if "Invalid" in self.State else ""

    def getEditorMode(self, _prop):
        return []


class FakeFeature(FakeObj):
    def __init__(self, name, type_id="PartDesign::Pad"):
        super().__init__(name, type_id)
        self.PropertiesList = ["Label", "Length", "Suppressed", "BaseFeature", "Profile"]
        self.Length = 10.0
        self.Suppressed = False
        self.BaseFeature = None
        self.Profile = None


class FakeDoc:
    def __init__(self, objects):
        self.Name, self.Label = "Doc", "Doc"
        self.Objects = list(objects)
        for o in self.Objects:
            o.Document = self
        self.transactions = []
        self._snapshot = None
        self.recomputes = 0

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def _state(self):
        return [(o, copy.copy(o.__dict__)) for o in self.Objects]

    def openTransaction(self, name):
        self.transactions.append(("open", name))
        self._snapshot = (self._state(), list(self.Objects))

    def commitTransaction(self):
        self.transactions.append(("commit", None))
        self._snapshot = None

    def abortTransaction(self):
        self.transactions.append(("abort", None))
        if self._snapshot:
            state, objects = self._snapshot
            for obj, saved in state:
                obj.__dict__.clear()
                obj.__dict__.update(saved)
            self.Objects = objects
            self._snapshot = None

    def removeObject(self, name):
        self.Objects = [o for o in self.Objects if o.Name != name]
        for o in self.Objects:
            if hasattr(o, "Group"):
                o.Group = [g for g in o.Group if g.Name != name]

    def recompute(self):
        self.recomputes += 1
        return 1


def make_doc():
    body = FakeObj("Body", "PartDesign::Body")
    body.PropertiesList = ["Label", "Group", "Tip"]
    body.Origin = None
    sk1 = FakeObj("Sketch", "Sketcher::SketchObject")
    pad = FakeFeature("Pad")
    pad.Profile = (sk1, [])
    sk2 = FakeObj("Sketch2", "Sketcher::SketchObject")
    boss = FakeFeature("Boss")
    boss.Profile = (sk2, [])
    boss.BaseFeature = pad
    sheet = FakeObj("Expressions", "Spreadsheet::Sheet")
    body.Group = [sk1, pad, sk2, boss]
    body.Tip = boss
    pad.InList, pad.OutList = [body, boss], [sk1]
    boss.InList, boss.OutList = [body], [sk2, pad]
    sk1.InList, sk2.InList = [pad], [boss]
    doc = FakeDoc([body, sk1, pad, sk2, boss, sheet])
    return doc, body, pad, boss, sheet


class Rows(unittest.TestCase):
    def test_timeline_order_types_and_status(self):
        _doc, body, pad, boss, _sheet = make_doc()
        boss.Suppressed = True
        rows = nc.timeline_rows(body)
        self.assertEqual([r["name"] for r in rows], ["Sketch", "Pad", "Sketch2", "Boss"])
        self.assertEqual([r["type"] for r in rows], ["Sketch", "Extrude", "Sketch", "Extrude"])
        self.assertEqual(rows[3]["status"], "current")
        self.assertTrue(rows[3]["suppressed"])

    def test_rolled_back_and_failed_marks(self):
        _doc, body, pad, boss, _sheet = make_doc()
        body.Tip = pad
        boss.State = ["Invalid"]
        rows = {r["name"]: r for r in nc.timeline_rows(body)}
        self.assertEqual(rows["Pad"]["status"], "current")
        self.assertTrue(rows["Boss"]["rolled_back"])
        self.assertTrue(rows["Boss"]["failed"])
        self.assertEqual(rows["Boss"]["error"], "broken")

    def test_other_objects_excludes_body_contents(self):
        doc, _body, _pad, _boss, sheet = make_doc()
        self.assertEqual([o.Name for o in nc.other_objects(doc)], ["Expressions"])

    def test_dependencies_parents_children_without_body(self):
        _doc, _body, pad, _boss, _sheet = make_doc()
        parents, children = nc.dependencies(pad)
        self.assertEqual([p["name"] for p in parents], ["Sketch"])
        self.assertEqual([c["name"] for c in children], ["Boss"])

    def test_detail_rows_show_expression_beside_value(self):
        _doc, _body, pad, _boss, _sheet = make_doc()
        pad.ExpressionEngine = [("Length", "Expressions.width")]
        rows = {r[0]: r for r in nc.detail_rows(pad)}
        self.assertEqual(rows["Length"][2], "Expressions.width")
        self.assertEqual(rows["Suppressed"][1], "False")


class Operations(unittest.TestCase):
    def test_make_current_and_rollback_to_start(self):
        doc, body, pad, boss, _sheet = make_doc()
        ok, _ = nc.make_current(doc, body, pad)
        self.assertTrue(ok)
        self.assertIs(body.Tip, pad)
        ok, _ = nc.make_current(doc, body, None)
        self.assertTrue(ok)
        self.assertIsNone(body.Tip)
        self.assertIn(("open", "Make Current: start of history"), doc.transactions)

    def test_toggle_suppress_and_expression_binding_refusal(self):
        doc, _body, _pad, boss, _sheet = make_doc()
        ok, _ = nc.toggle_suppress(doc, boss)
        self.assertTrue(ok and boss.Suppressed)
        boss.ExpressionEngine = [("Suppressed", "Expressions.flag")]
        ok, problems = nc.toggle_suppress(doc, boss)
        self.assertFalse(ok)
        self.assertIn("suppressed by expression", problems[0])

    def test_delete_repairs_chain_and_tip_keeps_sketch(self):
        doc, body, pad, boss, _sheet = make_doc()
        ok, problems = nc.delete_feature(doc, body, boss)
        self.assertTrue(ok, problems)
        self.assertIs(body.Tip, pad)
        self.assertIsNotNone(doc.getObject("Sketch2"))     # sketch kept
        self.assertIsNone(doc.getObject("Boss"))
        ok, _ = nc.delete_feature(doc, body, pad)
        self.assertTrue(ok)
        self.assertIsNone(body.Tip)

    def test_delete_dependents_excludes_next_in_chain(self):
        doc, body, pad, boss, _sheet = make_doc()
        pattern = FakeFeature("Pattern", "PartDesign::LinearPattern")
        pattern.InList, pad.InList = [body], [body, boss, pattern]
        doc.Objects.append(pattern)
        self.assertEqual([d["name"] for d in nc.delete_dependents(body, pad)],
                         ["Pattern"])


class Reorder(unittest.TestCase):
    def test_plan_move(self):
        _doc, body, _pad, _boss, _sheet = make_doc()
        rows = nc.timeline_rows(body)
        self.assertEqual(nc.plan_move(rows, "Boss", "Pad", after=False)[0],
                         ["Boss", "Pad"])
        self.assertEqual(nc.plan_move(rows, "Pad", "Boss", after=True)[0],
                         ["Boss", "Pad"])
        order, problem = nc.plan_move(rows, "Sketch", "Pad", after=True)
        self.assertIsNone(order)
        self.assertIn("only solid features", problem)
        order, problem = nc.plan_move(rows, "Pad", "Pad", after=True)
        self.assertIsNone(order)
        self.assertEqual(problem, "")

    def test_apply_reorder_rewires_chain_and_group(self):
        doc, body, pad, boss, _sheet = make_doc()
        ok, problems = nc.apply_reorder(doc, body, ["Boss", "Pad"])
        self.assertTrue(ok, problems)
        self.assertIsNone(boss.BaseFeature)
        self.assertIs(pad.BaseFeature, boss)
        self.assertEqual([o.Name for o in body.Group],
                         ["Sketch2", "Boss", "Sketch", "Pad"])
        self.assertIs(body.Tip, pad)                       # the Tip follows the end of the history

    def test_apply_reorder_refuses_when_host_cannot_build(self):
        doc, body, pad, boss, _sheet = make_doc()
        real_recompute = doc.recompute

        def breaking_recompute():
            # the host's verdict: Pad cannot build on Boss in this fake history
            if pad.BaseFeature is boss:
                pad.State = ["Invalid"]
            return real_recompute()
        doc.recompute = breaking_recompute
        ok, problems = nc.apply_reorder(doc, body, ["Boss", "Pad"])
        self.assertFalse(ok)
        self.assertIn("cannot build in that position", problems[0])
        self.assertIn("history is unchanged", problems[0])
        self.assertIs(boss.BaseFeature, pad)               # aborted, restored
        self.assertEqual([o.Name for o in body.Group],
                         ["Sketch", "Pad", "Sketch2", "Boss"])

    def test_not_offered_named(self):
        self.assertNotIn("Assembly / Constraint Navigator", nc.not_offered_note())  # tranche 6 built it


if __name__ == "__main__":
    unittest.main()
