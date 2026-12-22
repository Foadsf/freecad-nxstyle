# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the Edge Blend/Chamfer/Draft/Shell panels; only FreeCAD's
host is mocked.

Tranche 2 slice A of the NX parity programme. These tests fail on the base tree
(dressup_ui did not exist there). They cover dialog construction per command,
collector refusals with reasons, validation blocking OK, Apply/Cancel transaction
semantics, the no-variable-radius and Join/Mode honesty rules, and the Edit Parameters
round-trip against stand-in PartDesign dressup features.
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
PKG = "_nxstyle_dressup_ui_qt"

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


class FakeObject:
    def __init__(self, name, type_id, doc, body=None):
        self.Name, self.Label, self.TypeId = name, name, type_id
        self.Document = doc
        self._body = body
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Shape = types.SimpleNamespace(isNull=lambda: False, Solids=[object()],
                                           Edges=[], Faces=[])

    def isDerivedFrom(self, kind):
        return kind == self.TypeId or kind in ("PartDesign::Feature", "Part::Feature")

    def getParentGeoFeatureGroup(self):
        return self._body


class FakeFeature(FakeObject):
    def __init__(self, name, type_id, doc, body):
        super().__init__(name, type_id, doc, body)
        self.PropertiesList = list(PROPS[type_id])
        self.valid = True

    def getEnumerationsOfProperty(self, name):
        return ENUMS.get(name)

    def isValid(self):
        return self.valid

    def getStatusString(self):
        return "" if self.valid else "dressup misses the solid"


class FakeBody:
    def __init__(self, doc):
        self.Name, self.Label, self.TypeId = "Body", "Body", "PartDesign::Body"
        self.Document = doc
        self.Tip = None
        self.made = []

    def isDerivedFrom(self, kind):
        return kind == "PartDesign::Body"

    def newObject(self, type_id, name):
        unique, n = name, 1
        while unique in self.Document.objects:
            n += 1
            unique = f"{name}{n}"
        f = FakeFeature(unique, type_id, self.Document, self)
        self.made.append(f)
        self.Document.objects[f.Name] = f
        return f


class FakeDoc:
    def __init__(self):
        self.Name = "Doc"
        self.objects = {}
        self.UndoNames = []
        self.recomputes = 0

    def getObject(self, name):
        return self.objects.get(name)

    def recompute(self):
        self.recomputes += 1
        return 1


@unittest.skipIf(QtCore is None, "PySide6 required for dressup panel checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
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
        cls.selection = []
        cls.reset_host()
        cls.core = importlib.import_module(PKG + ".dressup_core")
        cls.ui = importlib.import_module(PKG + ".dressup_ui")
        cls.feature_ui = importlib.import_module(PKG + ".feature_ui")
        cls.sf = importlib.import_module(PKG + ".selection_filter")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    @classmethod
    def reset_host(cls):
        App, Gui = cls.App, cls.Gui
        cls.runs, cls.dialog_open, cls.transaction = [], False, None
        cls.selection = []
        App.Console = types.SimpleNamespace(PrintWarning=lambda s: None,
                                            PrintMessage=lambda s: None,
                                            PrintError=lambda s: None,
                                            PrintLog=lambda s: None)
        App.ActiveDocument = cls.doc
        App.listDocuments = lambda: {"Doc": cls.doc} if cls.doc is not None else {}
        App.getDocument = lambda name: cls.doc
        App.getActiveTransaction = lambda: cls.transaction
        App.setActiveTransaction = lambda name, _x=True: setattr(cls, "transaction", name)
        App.closeActiveTransaction = lambda abort=False: (
            cls.runs.append(("closeTransaction", abort)), setattr(cls, "transaction", None))
        Gui.Selection = types.SimpleNamespace(
            getSelectionEx=lambda *a: list(cls.selection), getSelection=lambda: [],
            clearSelection=lambda: None, addSelection=lambda *a: None,
            removeSelection=lambda *a: None,
            addObserver=lambda o: None, removeObserver=lambda o: None,
            addSelectionGate=lambda gate, mode=0: None, removeSelectionGate=lambda: None)
        Gui.Control = types.SimpleNamespace(
            activeDialog=lambda: cls.dialog_open,
            closeDialog=lambda: setattr(cls, "dialog_open", False),
            showDialog=lambda p: setattr(cls, "dialog_open", True))
        Gui.updateCommands = lambda: None
        Gui.getMainWindow = lambda: None

    def setUp(self):
        self.doc = FakeDoc()
        type(self).doc = self.doc
        self.reset_host()
        self.sf._manager = None
        self.feature_ui._remembered.clear()
        self.feature_ui.HISTORY.clear()
        self.body = FakeBody(self.doc)
        self.pad = FakeObject("Pad", "PartDesign::Pad", self.doc, self.body)
        self.body.Tip = self.pad
        self.datum = FakeObject("XY_Plane", "App::Plane", self.doc, None)
        self.doc.objects.update({"Body": self.body, "Pad": self.pad,
                                 "XY_Plane": self.datum})

    def preselect(self, *subs):
        """Preselection as (object name, sub-name) pairs, taken into the collectors."""
        type(self).selection = [
            types.SimpleNamespace(DocumentName="Doc", ObjectName=obj,
                                  SubElementNames=[sub]) for obj, sub in subs]

    def open_panel(self, command, **kw):
        panel = self.ui.start(command, **kw)
        self.assertIsNotNone(panel)
        return panel

    def close(self, panel):
        panel.reject()
        type(self).dialog_open = False


class Construction(Harness):
    def test_each_dialog_constructs_with_collectors_and_not_offered(self):
        cases = [
            ("blend", (("Pad", "Edge1"),), "Edge Blend", "edges", "Overflow behaviour"),
            ("chamfer", (("Pad", "Edge1"),), "Chamfer", "edges", "distance sets"),
            ("draft", (("Pad", "Face2"), ("XY_Plane", ""), ("Pad", "Edge5")),
             "Draft", "faces", "Parting / Step draft"),
            ("shell", (("Pad", "Face6"),), "Shell", "faces", "Alternate Thickness"),
        ]
        for command, selection, title, main, note_text in cases:
            with self.subTest(command=command):
                self.preselect(*selection)
                panel = self.open_panel(command)
                self.assertEqual(panel.form.title, title)
                self.assertEqual(panel.blocks[main].count.text(), "(1)")
                self.assertIsNone(panel.error)
                note = panel.form.findChild(QtWidgets.QLabel, "nxNotOffered")
                self.assertIsNotNone(note)
                self.assertIn(note_text, note.text())
                self.close(panel)

    def test_edge_collectors_default_to_tangent_curve_rule(self):
        for command in ("blend", "chamfer"):
            with self.subTest(command=command):
                self.preselect(("Pad", "Edge1"))
                panel = self.open_panel(command)
                self.assertEqual(panel.blocks["edges"].rule_key(), "tangent")
                self.close(panel)

    def test_commands_and_editable_routing(self):
        self.assertEqual(sorted(self.ui.COMMANDS),
                         ["NXStyle_Chamfer", "NXStyle_Draft", "NXStyle_EdgeBlend",
                          "NXStyle_Shell"])
        for command in self.ui.COMMANDS.values():
            self.assertTrue(command.IsActive())
            self.assertIn("MenuText", command.GetResources())
        f = FakeFeature("Fillet", "PartDesign::Fillet", self.doc, self.body)
        self.assertEqual(self.ui.editable(f), ("blend", f))
        self.assertIsNone(self.ui.editable(self.pad))


class CollectorRefusals(Harness):
    def test_preselected_face_refused_for_edge_blend_with_reason(self):
        self.preselect(("Pad", "Face1"))
        panel = self.open_panel("blend")
        self.assertEqual(panel.blocks["edges"].count.text(), "(0)")
        self.assertIn("takes an edge", panel.refused["edges"])
        self.assertIsNotNone(panel.error)             # collector unsatisfied blocks OK
        self.assertFalse(panel.accept())
        panel.reject()

    def test_refused_preselection_is_deselected(self):
        removed = []
        self.Gui.Selection.removeSelection = lambda obj, sub: removed.append((obj.Name, sub))
        self.preselect(("Pad", "Edge1"), ("Pad", "Face1"))
        panel = self.open_panel("blend")
        self.assertEqual(removed, [("Pad", "Face1")])          # the edge it took stays selected
        self.assertEqual(len(panel.picks["edges"]), 1)
        self.assertIn("takes an edge", panel.refused["edges"])
        panel.reject()

    def test_pick_outside_a_body_refused_with_reason(self):
        box = FakeObject("Box", "Part::Box", self.doc, None)
        self.doc.objects["Box"] = box
        panel = self.open_panel("blend")
        panel.addSelection("Doc", "Box", "Edge1")
        self.assertIn("not in one", panel.refused["edges"])
        self.assertEqual(panel.picks["edges"], [])
        panel.addSelection("Doc", "Pad", "Face1")
        self.assertIn("takes an edge", panel.refused["edges"])
        panel.addSelection("Doc", "Pad", "Edge1")
        self.assertEqual(len(panel.picks["edges"]), 1)
        self.assertIsNone(panel.error)
        panel.reject()


class BlendSession(Harness):
    def test_ok_commits_one_feature_with_dialog_values(self):
        self.preselect(("Pad", "Edge1"), ("Pad", "Edge2"))
        panel = self.open_panel("blend")
        panel.radius.set_value_mm(4.5)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(len(self.body.made), 1)
        f = self.body.made[0]
        self.assertEqual(f.TypeId, "PartDesign::Fillet")
        self.assertEqual(f.Base, (self.pad, ["Edge1", "Edge2"]))
        self.assertEqual(f.Radius, 4.5)
        self.assertIn(("closeTransaction", False), self.runs)
        self.assertEqual(self.feature_ui.HISTORY[-1]["outcome"], "committed")
        self.assertEqual(self.feature_ui.HISTORY[-1]["command"], "Edge Blend")

    def test_invalid_radius_blocks_ok_and_cancel_aborts(self):
        self.preselect(("Pad", "Edge1"))
        panel = self.open_panel("blend")
        panel.radius.set_value_mm(0.0)
        panel._poll(force=True)
        self.assertIn("Radius must be a positive length", panel.error)
        self.assertFalse(panel.accept())
        self.assertTrue(panel.open)
        panel.reject()
        self.assertIn(("closeTransaction", True), self.runs)
        self.assertEqual(panel.committed, [])

    def test_apply_commits_stays_and_clears_collectors(self):
        self.preselect(("Pad", "Edge1"))
        panel = self.open_panel("blend")
        self.assertTrue(panel.apply())
        self.assertTrue(panel.open)
        self.assertEqual(len(panel.committed), 1)
        self.assertEqual(panel.picks["edges"], [])
        self.assertIsNotNone(panel.error)             # next set needs new edges
        panel.reject()
        self.assertEqual(self.runs.count(("closeTransaction", False)), 1)
        self.assertIn(("closeTransaction", True), self.runs)

    def test_cancel_leaves_nothing_committed(self):
        self.preselect(("Pad", "Edge1"))
        panel = self.open_panel("blend")
        self.assertEqual(len(self.body.made), 1)      # preview inside the transaction
        self.assertTrue(panel.reject())
        self.assertIn(("closeTransaction", True), self.runs)
        self.assertEqual(panel.committed, [])
        self.assertEqual(self.feature_ui.HISTORY[-1]["outcome"], "cancelled")

    def test_a_pick_the_gate_stops_is_explained_in_the_dialog(self):
        self.preselect(("Pad", "Edge1"))
        panel = self.open_panel("blend")
        refused = types.SimpleNamespace(key="other", label="Edge1 of OtherBox", kind="edge",
                                        body=object(), owner="Body001", through_link=None)
        ok, why = panel.verdict(refused)
        self.assertFalse(ok)
        self.sf.manager().note_rejection(refused, why)     # what the installed gate does
        self.assertIn("works on one body", panel.blocks["edges"].message.text())
        loose = types.SimpleNamespace(**dict(vars(refused), key="loose", label="Edge1 of Loose",
                                             body=None, owner=""))
        self.assertIn("not in one", panel.verdict(loose)[1])
        panel.reject()
        self.assertNotIn(panel._gate_refused, self.sf.manager().listeners)

    def test_variable_radius_has_no_control_and_is_listed_as_not_offered(self):
        self.preselect(("Pad", "Edge1"))
        panel = self.open_panel("blend")
        for name in ("nxBlendRadiusType", "nxBlendStartRadius", "nxBlendEndRadius"):
            self.assertIsNone(panel.form.findChild(QtWidgets.QWidget, name), name)
        note = panel.form.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIn("Variable radius", note.text())
        panel.reject()


class ChamferDraftShell(Harness):
    def test_chamfer_asymmetric_flip_commits(self):
        self.preselect(("Pad", "Edge3"))
        panel = self.open_panel("chamfer")
        panel.chamfer_type.setCurrentIndex(panel.chamfer_type.findData("asymmetric"))
        panel._changed()
        self.assertFalse(panel.distance2.isHidden())
        self.assertTrue(panel.angle.isHidden())
        panel.distance.set_value_mm(3.0)
        panel.distance2.set_value_mm(1.0)
        panel.flip.setChecked(True)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        f = self.body.made[0]
        self.assertEqual((f.ChamferType, f.Size, f.Size2, f.FlipDirection),
                         ("Two distances", 3.0, 1.0, True))

    def test_draft_collectors_angle_and_reverse_commit(self):
        self.preselect(("Pad", "Face2"), ("XY_Plane", ""), ("Pad", "Edge5"))
        panel = self.open_panel("draft")
        self.assertEqual(panel.blocks["neutral"].count.text(), "(1)")
        self.assertEqual(panel.blocks["pull"].count.text(), "(1)")
        panel.angle.setValue(3.0)
        panel.reversed.setChecked(True)
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[0]
        self.assertEqual(f.Base, (self.pad, ["Face2"]))
        self.assertEqual(f.NeutralPlane, (self.datum, [""]))
        self.assertEqual(f.PullDirection, (self.pad, ["Edge5"]))
        self.assertEqual((f.Angle, f.Reversed), (3.0, True))

    def test_draft_without_neutral_plane_blocks_ok(self):
        self.preselect(("Pad", "Face2"))
        panel = self.open_panel("draft")
        self.assertEqual(panel.active, "neutral")     # NX steps to the next collector
        self.assertIsNotNone(panel.error)
        self.assertFalse(panel.accept())
        panel.reject()

    def test_shell_join_mode_come_from_the_host_and_direction_maps(self):
        self.preselect(("Pad", "Face6"))
        panel = self.open_panel("shell")
        joins = [panel.join.itemData(i) for i in range(panel.join.count())]
        self.assertEqual(joins, ["Arc", "Intersection"])   # host enumerations, once previewed
        self.assertTrue(panel.join.isEnabled())
        panel.join.setCurrentIndex(panel.join.findData("Intersection"))
        panel.mode.setCurrentIndex(panel.mode.findData("Pipe"))
        panel.direction.setCurrentIndex(panel.direction.findData("outside"))
        panel.thickness.set_value_mm(1.5)
        panel._changed()
        self.assertTrue(panel.accept())
        f = self.body.made[0]
        self.assertEqual((f.Base, f.Value, f.Reversed, f.Join, f.Mode),
                         ((self.pad, ["Face6"]), 1.5, False, "Intersection", "Pipe"))  # host Reversed = interior


class EditRoundTrip(Harness):
    def existing(self, name, type_id, **props):
        f = FakeFeature(name, type_id, self.doc, self.body)
        for key, value in props.items():
            setattr(f, key, value)
        self.doc.objects[f.Name] = f
        return f

    def test_blend_edit_prefills_collectors_and_radius(self):
        f = self.existing("EdgeBlend", "PartDesign::Fillet",
                          Base=(self.pad, ["Edge1", "Edge2"]), Radius=7.0,
                          UseAllEdges=False)
        panel = self.open_panel("blend", feature=f)
        self.assertEqual(panel.blocks["edges"].count.text(), "(2)")
        self.assertAlmostEqual(panel.values()["radius"], 7.0)
        panel.radius.set_value_mm(8.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(f.Radius, 8.0)
        self.assertEqual(self.body.made, [])          # edit creates no new feature

    def test_chamfer_edit_offset_and_angle(self):
        f = self.existing("Chamfer", "PartDesign::Chamfer",
                          Base=(self.pad, ["Edge1"]), ChamferType="Distance and Angle",
                          Size=2.5, Angle=35.0, FlipDirection=True, UseAllEdges=False)
        panel = self.open_panel("chamfer", feature=f)
        v = panel.values()
        self.assertEqual((v["chamfer_type"], v["angle"], v["flip"]),
                         ("offset_angle", 35.0, True))
        self.assertAlmostEqual(v["distance"], 2.5)
        self.close(panel)

    def test_draft_edit_prefills_all_collectors(self):
        f = self.existing("Draft", "PartDesign::Draft",
                          Base=(self.pad, ["Face2"]), NeutralPlane=(self.datum, [""]),
                          PullDirection=(self.pad, ["Edge5"]), Angle=-2.0, Reversed=True)
        panel = self.open_panel("draft", feature=f)
        for key in ("faces", "neutral", "pull"):
            self.assertEqual(panel.blocks[key].count.text(), "(1)", key)
        self.assertEqual(panel.values(), {"angle": -2.0, "reversed": True})
        self.close(panel)

    def test_shell_edit_prefills_direction_join_mode(self):
        f = self.existing("Shell", "PartDesign::Thickness",
                          Base=(self.pad, ["Face6"]), Value=2.5, Reversed=True,
                          Join="Arc", Mode="Pipe", Intersection=True)
        panel = self.open_panel("shell", feature=f)
        v = panel.values()
        self.assertEqual((v["direction"], v["join"], v["mode"], v["intersection"]),
                         ("inside", "Arc", "Pipe", True))  # host Reversed = interior
        self.assertAlmostEqual(v["thickness"], 2.5)
        self.assertEqual(panel.blocks["faces"].count.text(), "(1)")
        self.close(panel)


if __name__ == "__main__":
    unittest.main()
