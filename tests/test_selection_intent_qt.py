# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection Intent widgets and collectors (tranche 4), real offscreen Qt, host mocked:
the multi-kind Type Filter checklist, Face Rule / Snap Point pickers, per-command rule
memory, face-rule expansion in a collector, cue text, and QuickPick in sketch edit.
These fail on the tranche-3 base (single-kind combo, no face rule, no sketch QuickPick).
"""

import importlib
import os
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_selection_intent_qt"

PROPS = {
    "PartDesign::Draft": ["Base", "NeutralPlane", "PullDirection", "Angle", "Reversed"],
    "PartDesign::Thickness": ["Base", "Value", "Reversed", "Join", "Mode", "Intersection"],
}


class FakeObject:
    def __init__(self, name, type_id, doc, body=None):
        self.Name, self.Label, self.TypeId = name, name, type_id
        self.Document = doc
        self._body = body
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Shape = types.SimpleNamespace(isNull=lambda: False, Solids=[object()],
                                           Edges=[], Faces=[])
        self.PropertiesList = list(PROPS.get(type_id, []))
        self.valid = True

    def isDerivedFrom(self, kind):
        return kind == self.TypeId or kind in ("PartDesign::Feature", "Part::Feature")

    def getParentGeoFeatureGroup(self):
        return self._body

    def getEnumerationsOfProperty(self, _name):
        return None

    def isValid(self):
        return self.valid

    def getStatusString(self):
        return ""


class FakeBody(FakeObject):
    def __init__(self, doc):
        super().__init__("Body", "PartDesign::Body", doc)
        self.Tip = None

    def isDerivedFrom(self, kind):
        return kind == "PartDesign::Body"

    def newObject(self, type_id, name):
        f = FakeObject(name, type_id, self.Document, self)
        self.Document.objects[name] = f
        return f


class FakeDoc:
    def __init__(self):
        self.Name = "Doc"
        self.objects = {}
        self.UndoNames = []

    def getObject(self, name):
        return self.objects.get(name)

    def recompute(self):
        return 1


@unittest.skipIf(QtCore is None, "PySide6 required for selection intent widget checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.mw = QtWidgets.QMainWindow()
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        cls.App = types.ModuleType("FreeCAD")
        cls.Gui = types.ModuleType("FreeCADGui")
        cls.host = mock.patch.dict(sys.modules, {
            PKG: package, "PySide": wrapper, "FreeCAD": cls.App, "FreeCADGui": cls.Gui})
        cls.host.start()
        cls.doc = None
        cls.reset_host()
        cls.sf = importlib.import_module(PKG + ".selection_filter")
        cls.core = importlib.import_module(PKG + ".selection_core")
        cls.quickpick = importlib.import_module(PKG + ".quickpick")
        cls.dressup = importlib.import_module(PKG + ".dressup_ui")
        cls.feature_ui = importlib.import_module(PKG + ".feature_ui")
        cls.navigation = importlib.import_module(PKG + ".navigation")
        cls.primitive_core = importlib.import_module(PKG + ".primitive_core")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    @classmethod
    def reset_host(cls):
        App, Gui = cls.App, cls.Gui
        cls.dialog_open, cls.transaction = False, None
        cls.selection_calls = []
        cls.in_edit = None
        App.Vector = lambda x=0, y=0, z=0: types.SimpleNamespace(x=x, y=y, z=z)
        App.Console = types.SimpleNamespace(PrintWarning=lambda s: None,
                                            PrintMessage=lambda s: None,
                                            PrintError=lambda s: None,
                                            PrintLog=lambda s: None)
        App.ActiveDocument = cls.doc
        App.listDocuments = lambda: {"Doc": cls.doc} if cls.doc is not None else {}
        App.getDocument = lambda name: cls.doc
        App.getActiveTransaction = lambda: cls.transaction
        App.setActiveTransaction = lambda name, _x=True: setattr(cls, "transaction", name)
        App.closeActiveTransaction = lambda abort=False: setattr(cls, "transaction", None)
        Gui.Selection = types.SimpleNamespace(
            getSelectionEx=lambda *a: [], getSelection=lambda: [],
            clearSelection=lambda: cls.selection_calls.append(("clear",)),
            addSelection=lambda *a: cls.selection_calls.append(("add",) + a),
            removeSelection=lambda *a: None,
            isSelected=lambda *a: True,
            clearPreselection=lambda: None,
            setPreselection=lambda *a: None,
            addObserver=lambda o: None, removeObserver=lambda o: None,
            addSelectionGate=lambda gate, mode=0: None, removeSelectionGate=lambda: None)
        Gui.Control = types.SimpleNamespace(
            activeDialog=lambda: cls.dialog_open,
            closeDialog=lambda: setattr(cls, "dialog_open", False),
            showDialog=lambda p: setattr(cls, "dialog_open", True))
        Gui.updateCommands = lambda: None
        Gui.getMainWindow = lambda: cls.mw
        Gui.ActiveDocument = types.SimpleNamespace(getInEdit=lambda: cls.in_edit)

    def setUp(self):
        self.doc = FakeDoc()
        type(self).doc = self.doc
        self.reset_host()
        self.sf._manager = None
        self.feature_ui._remembered.clear()
        self.body = FakeBody(self.doc)
        self.pad = FakeObject("Pad", "PartDesign::Pad", self.doc, self.body)
        self.body.Tip = self.pad
        self.sketch = FakeObject("Sketch", "Sketcher::SketchObject", self.doc, self.body)
        self.sketch.isDerivedFrom = lambda kind: kind in (
            "Sketcher::SketchObject", "PartDesign::Feature")
        self.doc.objects.update({"Body": self.body, "Pad": self.pad, "Sketch": self.sketch})


class TypeFilterChecklist(Harness):
    def test_kinds_combine_and_label_names_them(self):
        widget = self.sf.TypeFilter(self.mw)
        self.assertEqual(widget.currentText(), "No Selection Filter")
        widget._checks["face"].setChecked(True)
        widget._checks["edge"].setChecked(True)
        widget._checks["vertex"].setChecked(True)
        self.assertEqual(self.sf.manager().global_kinds, ("edge", "face", "vertex"))
        self.assertEqual(widget.currentText(), "Edge + Face + Point")
        self.assertEqual(widget.text(), "Edge + Face + Point")
        widget._checks["edge"].setChecked(False)
        self.assertEqual(self.sf.manager().global_kinds, ("face", "vertex"))
        widget.reset()
        self.assertEqual(self.sf.manager().global_kinds, ())
        self.assertEqual(widget.currentText(), "No Selection Filter")

    def test_combo_spellings_still_mean_single_kind(self):
        widget = self.sf.TypeFilter(self.mw)
        widget.setCurrentIndex(widget.findData("face"))
        self.assertEqual(self.sf.manager().global_kinds, ("face",))
        self.assertEqual(self.sf.manager().global_kind, "face")
        self.assertEqual(widget.currentIndex(), widget.findData("face"))
        widget.setCurrentIndex(0)
        self.assertEqual(self.sf.manager().global_kinds, ())

    def test_verdict_refusal_names_the_combined_filter(self):
        self.sf.manager().set_global(kinds=("face", "edge"))
        ok, reason, _pick = self.sf.manager().verdict("Doc", "Sketch", "", layer=None)
        self.assertFalse(ok)
        self.assertIn("the Type Filter is Edge + Face", reason)
        self.assertIn("is a sketch", reason)
        ok, _reason, _pick = self.sf.manager().verdict("Doc", "Pad", "Face1", layer=None)
        self.assertTrue(ok)
        ok, _reason, _pick = self.sf.manager().verdict("Doc", "Pad", "Edge1", layer=None)
        self.assertTrue(ok)
        ok, reason, _pick = self.sf.manager().verdict("Doc", "Pad", "Vertex1", layer=None)
        self.assertFalse(ok)
        self.assertIn("Edge + Face", reason)


class RulePickers(Harness):
    def test_face_rule_rib_greyed_with_reason(self):
        widget = self.sf.FaceRule(self.mw)
        i = widget.findData("rib")
        self.assertGreaterEqual(i, 0)
        item = widget.model().item(i)
        self.assertFalse(item.isEnabled())
        self.assertIn("not offered", widget.itemData(i, QtCore.Qt.ToolTipRole))
        widget.setCurrentIndex(widget.findData("boss"))
        self.assertEqual(self.sf.manager().face_rule, "boss")

    def test_top_bar_intent_survives_opening_a_command(self):
        # Setting Snap Point / Face Rule with no command open, then opening a
        # dialog, must not reset the intent the user just chose; a command's own
        # default (Edge Blend Tangent) still applies to an untouched rule.
        m = self.sf.manager()
        m.set_snap_point("midpoint")
        m.set_face_rule("boss")
        rules = m.activate_command("Sphere")
        self.assertEqual(rules["snap"], "midpoint")
        self.assertEqual(rules["face"], "boss")
        m.deactivate_command("Sphere")
        rules = m.activate_command("Edge Blend", defaults={"curve": "tangent"})
        self.assertEqual(rules["curve"], "tangent")
        m.deactivate_command("Edge Blend")

    def test_a_rule_a_command_only_opened_with_does_not_override_a_later_choice(self):
        m = self.sf.manager()
        m.activate_command("Extrude", {"curve": "inferred"})
        m.deactivate_command("Extrude")
        m.set_curve_rule("single")                  # the Selection bar, no command open
        self.assertEqual(m.activate_command("Extrude", {"curve": "inferred"})["curve"], "single")
        m.deactivate_command("Extrude")

    def test_snap_point_options_match_point_dialog_types(self):
        widget = self.sf.SnapPoint(self.mw)
        labels = [widget.itemText(i) for i in range(widget.count())]
        for label in ("End Point", "Mid Point", "Intersection Point", "Quadrant Point",
                      "Existing Point"):
            self.assertIn(label, labels)
            self.assertIn(label, self.primitive_core.POINT_TYPES)
        widget.setCurrentIndex(widget.findData("midpoint"))
        self.assertEqual(self.sf.manager().snap_point, "midpoint")
        self.assertIn("datum-point", widget.toolTip())

    def test_rule_change_remembered_for_active_command_only(self):
        m = self.sf.manager()
        m.activate_command("Shell", {"face": "single"})
        widget = self.sf.FaceRule(self.mw)
        widget.setCurrentIndex(widget.findData("boss"))
        self.assertEqual(m.remembered_intent("Shell")["face"], "boss")
        self.assertEqual(m.remembered_intent("Draft", {"face": "single"})["face"], "single")
        m.deactivate_command("Shell")


    def test_a_commands_rules_end_with_it(self):
        m = self.sf.manager()
        curve, face = self.sf.CurveRule(self.mw), self.sf.FaceRule(self.mw)
        m.set_face_rule("boss")
        m.activate_command("Edge Blend", {"curve": "tangent", "face": "single"})
        self.assertEqual(curve.currentData(), "tangent")
        m.deactivate_command("Edge Blend")
        self.assertEqual((m.curve_rule, m.face_rule), ("inferred", "boss"))
        self.assertEqual((curve.currentData(), face.currentData()), ("inferred", "boss"))
        # the restore is not the user's choice: the command keeps its own default
        self.assertEqual(m.remembered_intent("Edge Blend", {"curve": "tangent"})["curve"],
                         "tangent")


class SketchHits(Harness):
    def test_points_listed_and_placed_globally(self):
        import types as t

        class Vec:
            def __init__(self, x=0, y=0, z=0):
                self.x, self.y, self.z = x, y, z

        def placed(dx):
            return t.SimpleNamespace(multVec=lambda p: Vec(p.x + dx, p.y, p.z))

        centre = Vec(50, 50)
        rim = [Vec(70, 50), Vec(50, 70)]
        circle = t.SimpleNamespace(TypeId="Part::GeomCircle", toShape=lambda: t.SimpleNamespace(
            discretize=lambda Number: rim))
        vertices = [(0, 3)]
        sketch = t.SimpleNamespace(
            Name="Sketch", Document=t.SimpleNamespace(Name="Doc"), Geometry=[circle],
            Placement=placed(0), getGlobalPlacement=lambda: placed(100),
            isDerivedFrom=lambda kind: kind == "Sketcher::SketchObject",
            getGeoVertexIndex=lambda i: vertices[i] if i < len(vertices) else (-2000, 0),
            getPoint=lambda g, p: centre)
        type(self).in_edit = t.SimpleNamespace(Object=sketch)
        self.sf.App.Vector = Vec
        view = t.SimpleNamespace(getPointOnScreen=lambda p: (p.x, p.y))
        subs = lambda xy: [row["sub"] for row in self.sf._edited_sketch_hits(view, xy)]
        self.assertEqual(subs((150, 50)), ["Vertex1"])
        self.assertEqual(subs((170, 50)), ["Edge1"])
        self.assertEqual(subs((70, 50)), [])


class PointStepContext(Harness):
    """Move Object and the primitives hand snap points the element's global shape."""

    def pick(self, module, panel_type):
        ui = importlib.import_module(PKG + module)
        intent = importlib.import_module(PKG + ".selection_intent")
        seen = []
        shapes = {"Box.Edge1": "edge", "Box.": "global shape"}
        top = types.SimpleNamespace(getSubObject=shapes.get)
        self.App.getDocument = lambda _n: types.SimpleNamespace(getObject=lambda _o: top)
        step = types.SimpleNamespace(
            pending=[], take=lambda shape, picked, context: seen.append((shape, context))
            or (True, ""))
        panel = types.SimpleNamespace(
            busy=False, open=True, active="point", steps={"point": step},
            verdict=lambda pick: (True, ""), _poll=lambda **kw: None,
            _clear_selection=lambda: None, warnings=[])
        picked = types.SimpleNamespace(leaf=types.SimpleNamespace(Shape="local shape"),
                                       label="Edge1")
        with mock.patch.object(ui.sf, "Resolved", lambda *a: picked), \
                mock.patch.object(intent.App, "Vector", lambda *a: a):
            getattr(ui, panel_type).addSelection(panel, "Doc", "Asm", "Box.Edge1", (0, 0, 0))
        self.assertEqual(seen, [("edge", "global shape")])

    def test_move_object(self):
        self.pick(".move_ui", "MovePanel")

    def test_primitive_point_step(self):
        self.pick(".primitive_ui", "PrimitivePanel")


class CollectorIntent(Harness):
    def open_panel(self, command):
        panel = self.dressup.start(command)
        self.assertIsNotNone(panel)
        return panel

    def test_face_collectors_carry_face_rule_and_cue(self):
        panel = self.open_panel("shell")
        block = panel.blocks["faces"]
        self.assertEqual(block.rule_key(), "single")
        labels = [block.rule.itemText(i) for i in range(block.rule.count())]
        self.assertIn("Boss Faces", labels)
        self.assertIn("Blend Faces", labels)
        rib = block.rule.model().item(block.rule.findData("rib"))
        self.assertFalse(rib.isEnabled())
        self.assertEqual(panel.cue_text(), "Select face to remove (shell opening)")
        self.assertEqual(self.sf.manager().cue_text(), panel.cue_text())
        panel.reject()
        type(self).dialog_open = False
        self.assertEqual(self.sf.manager().cue_text(), "")

        panel = self.open_panel("draft")
        self.assertEqual(panel.cue_text(), "Select face to draft")
        panel.reject()
        type(self).dialog_open = False

    def test_face_rule_remembered_per_command(self):
        panel = self.open_panel("shell")
        panel.blocks["faces"].set_rule("boss")
        panel.blocks["faces"].rule_changed.emit("boss")
        panel.reject()
        type(self).dialog_open = False

        panel = self.open_panel("shell")
        self.assertEqual(panel.blocks["faces"].rule_key(), "boss")
        self.assertEqual(self.sf.manager().face_rule, "boss")
        panel.reject()
        type(self).dialog_open = False

        panel = self.open_panel("draft")
        self.assertEqual(panel.blocks["faces"].rule_key(), "single")
        panel.reject()
        type(self).dialog_open = False

    def test_face_pick_expands_to_the_rule_set(self):
        fake = types.ModuleType(PKG + ".selection_intent")
        fake.expand_face_pick = lambda pick, rule: (
            ["Face1", "Face2", "Face3"], "") if rule == "boss" else ([pick.sub], "")
        with mock.patch.dict(sys.modules, {PKG + ".selection_intent": fake}):
            panel = self.open_panel("shell")
            panel.blocks["faces"].set_rule("boss")
            panel.addSelection("Doc", "Pad", "Face1")
            self.assertEqual([p.sub for p in panel.picks["faces"]],
                             ["Face1", "Face2", "Face3"])
            self.assertEqual(panel.blocks["faces"].count.text(), "(3)")
            self.assertIn("ready", panel.cue_text())
            panel.reject()
            type(self).dialog_open = False

    def test_unprovable_face_rule_notes_why_nothing_joined(self):
        fake = types.ModuleType(PKG + ".selection_intent")
        fake.expand_face_pick = lambda pick, rule: (
            [pick.sub], "Boss Faces: no clean boss here; the single face was taken")
        with mock.patch.dict(sys.modules, {PKG + ".selection_intent": fake}):
            panel = self.open_panel("shell")
            panel.blocks["faces"].set_rule("boss")
            panel.addSelection("Doc", "Pad", "Face1")
            self.assertEqual([p.sub for p in panel.picks["faces"]], ["Face1"])
            self.assertIn("no clean boss", panel.refused["faces"])
            self.assertIn("no clean boss", self.sf.manager().recent_rejection())
            panel.reject()
            type(self).dialog_open = False


class QuickPickSketch(Harness):
    def rows(self):
        return [
            {"doc": "Doc", "top": "Sketch", "sub": "Edge3", "label": "Line 3 of Sketch",
             "ok": True, "reason": "", "sketch": True},
            {"doc": "Doc", "top": "Pad", "sub": "Face1", "label": "Face1 of Pad",
             "ok": False, "reason": "the Type Filter is Curve, and Face1 of Pad is a face",
             "sketch": False},
            {"doc": "Doc", "top": "Sketch", "sub": "Edge5",
             "label": "Arc 5 (construction) of Sketch", "ok": True, "reason": "",
             "sketch": True},
        ]

    def test_sketch_rows_named_and_refused_greyed_with_reason(self):
        menu = self.quickpick.QuickPick(self.rows(), self.mw)
        texts = [a.text() for a in menu.row_actions]
        self.assertEqual(texts[0], "Line 3 of Sketch")
        self.assertIn("refused: the Type Filter is Curve", texts[1])
        self.assertFalse(menu.row_actions[1].isEnabled())
        self.assertTrue(menu.row_actions[2].isEnabled())
        self.assertFalse(menu.choose(1))
        menu.deleteLater()

    def test_choosing_a_sketch_row_replaces_the_selection(self):
        edited = types.SimpleNamespace(Object=self.sketch)
        type(self).in_edit = edited
        self.reset_host()
        type(self).in_edit = edited
        menu = self.quickpick.QuickPick(self.rows(), self.mw)
        self.assertTrue(menu.choose(2))
        self.assertEqual(type(self).selection_calls,
                         [("clear",), ("add", "Doc", "Sketch", "Edge5")])
        menu.deleteLater()

    def test_navigation_defers_in_sketch_only_without_a_tool(self):
        mouse = self.navigation.NxMouse.__new__(self.navigation.NxMouse)
        mouse.cfg = {"quickpick_hold_ms": 500}
        mouse.mode = None
        event = types.SimpleNamespace(modifiers=lambda: QtCore.Qt.NoModifier)
        edited = types.SimpleNamespace(Object=self.sketch)
        type(self).in_edit = edited
        self.reset_host()
        type(self).in_edit = edited
        mouse.sketch_tool_active = lambda: False
        self.assertTrue(mouse._defer_lmb(event))
        mouse.sketch_tool_active = lambda: True
        self.assertFalse(mouse._defer_lmb(event))
        # a dragger (non-sketch in-edit) still owns MB1
        type(self).in_edit = types.SimpleNamespace(Object=self.pad)
        mouse.sketch_tool_active = lambda: False
        self.assertFalse(mouse._defer_lmb(event))


if __name__ == "__main__":
    unittest.main()
