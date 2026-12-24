# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the Pattern/Mirror/Rib panels; only FreeCAD's host is mocked.

Tranche 2 slice B. Covers construction, preselection distribution, collector refusals,
layout/mode switch rebuilding the preview feature type in one transaction, Edit Parameters
round-trips (including Mirror Body with an empty plane collector), Rib closed/open section
validation, and Apply/Cancel. Falsifies on the pre-slice tree (the modules did not exist).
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
PKG = "_nxstyle_pattern_ui_qt"


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)


DERIVED = {
    "PartDesign::Body": {"PartDesign::Body"},
    "Sketcher::SketchObject": {"Sketcher::SketchObject"},
    "App::Line": {"App::Line"}, "App::Plane": {"App::Plane"},
}


def derived(type_id):
    if type_id in DERIVED:
        return DERIVED[type_id]
    if type_id.startswith("PartDesign::") or type_id.startswith("Part::"):
        return {type_id, "PartDesign::Feature", "Part::Feature"}
    return {type_id}


class FakeShape:
    def __init__(self, edges=()):
        self.Edges = list(edges)
        self.Faces, self.Solids = [], [object()]

    def isNull(self):
        return False

    def getElement(self, name):
        if name.startswith("Face"):
            return types.SimpleNamespace(Surface=types.SimpleNamespace(
                Axis=Vec(0, 0, 1), Position=Vec(0, 0, 7)))
        raise KeyError(name)


class FakeObj:
    def __init__(self, name, type_id, body=None, label=None):
        self.Name, self.Label, self.TypeId = name, label or name, type_id
        self._body = body
        self.Document = None
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Shape = FakeShape()
        self.Placement = types.SimpleNamespace(
            Base=Vec(), Rotation=types.SimpleNamespace(multVec=lambda v: v))

    def isDerivedFrom(self, kind):
        return kind in derived(self.TypeId)

    def getParentGeoFeatureGroup(self):
        return self._body

    def getGlobalPlacement(self):
        return self.Placement


class FakeFeature(FakeObj):
    SURFACES = {
        "PartDesign::LinearPattern": (
            ["Originals", "Direction", "Reversed", "Length", "Offset", "Occurrences", "Mode",
             "Direction2", "Reversed2", "Length2", "Offset2", "Occurrences2", "Mode2"],
            {"Mode": ["Overall length", "Offset"], "Mode2": ["Extent", "Spacing"]}),
        "PartDesign::PolarPattern": (
            ["Originals", "Axis", "Reversed", "Angle", "Offset", "Occurrences", "Mode"],
            {"Mode": ["Overall angle", "Offset angle"]}),
        "PartDesign::Mirrored": (["Originals", "MirrorPlane", "TransformMode"],
                                 {"TransformMode": ["Features", "Whole shape"]}),
        "Part::Mirroring": (["Source", "Normal", "Base"], {}),
        "PartDesign::Pad": (["Type", "Length", "Midplane", "Reversed", "TaperAngle",
                             "Profile"], {"Type": ["Length", "UpToLast", "UpToFace"]}),
    }

    def __init__(self, name, type_id, body=None, label=None):
        super().__init__(name, type_id, body, label)
        props, enums = self.SURFACES.get(type_id, ([], {}))
        self.PropertiesList, self._enums = list(props), dict(enums)
        self.valid = True

    def getEnumerationsOfProperty(self, name):
        return self._enums.get(name)

    def isValid(self):
        return self.valid

    def getStatusString(self):
        return "" if self.valid else "cannot build"


class FakeBody(FakeObj):
    def __init__(self, doc):
        super().__init__("Body", "PartDesign::Body")
        self.Document, self.Tip, self.made = doc, None, []
        axes = []
        for role, type_id in (("X_Axis", "App::Line"), ("Y_Axis", "App::Line"), ("Z_Axis", "App::Line"),
                              ("XY_Plane", "App::Plane")):
            feat = FakeObj(role, type_id, body=self)
            feat.Role, feat.Document = role, doc
            axes.append(feat)
            doc.objects[role] = feat
        self.Origin = types.SimpleNamespace(OriginFeatures=axes)

    def newObject(self, type_id, name):
        unique, i = name, 1
        while unique in self.Document.objects:
            unique, i = f"{name}{i:03d}", i + 1
        f = FakeFeature(unique, type_id, body=self)
        f.Document = self.Document
        self.made.append(f)
        self.Document.objects[f.Name] = f
        return f


class FakeDoc:
    def __init__(self):
        self.Name, self.objects, self.UndoNames = "Doc", {}, []
        self.recomputes, self.removed = 0, []

    def getObject(self, name):
        return self.objects.get(name)

    def addObject(self, type_id, name):
        f = FakeFeature(name, type_id)
        f.Document = self
        self.objects[f.Name] = f
        return f

    def removeObject(self, name):
        self.removed.append(name)
        self.objects.pop(name, None)

    def recompute(self):
        self.recomputes += 1
        return 1


def edge(x0, y0, x1, y1):
    return types.SimpleNamespace(Vertexes=[types.SimpleNamespace(Point=Vec(x0, y0)),
                                           types.SimpleNamespace(Point=Vec(x1, y1))])


@unittest.skipIf(QtCore is None, "PySide6 required for Block UI interaction checks")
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
        cls.pattern_ui = importlib.import_module(PKG + ".pattern_ui")
        cls.rib_ui = importlib.import_module(PKG + ".rib_ui")
        cls.pattern_core = importlib.import_module(PKG + ".pattern_core")
        cls.sf = importlib.import_module(PKG + ".selection_filter")
        cls.feature_ui = importlib.import_module(PKG + ".feature_ui")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    @classmethod
    def reset_host(cls):
        App, Gui = cls.App, cls.Gui
        cls.runs, cls.dialog_open, cls.transaction, cls.selection = [], False, None, []
        App.Console = types.SimpleNamespace(PrintWarning=lambda s: None,
                                            PrintMessage=lambda s: None,
                                            PrintError=lambda s: None,
                                            PrintLog=lambda s: None)
        App.Vector = Vec
        App.ActiveDocument = cls.doc
        App.listDocuments = lambda: {"Doc": cls.doc}
        App.getDocument = lambda _name: cls.doc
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
        self.feature_ui.HISTORY.clear()
        self.feature_ui._remembered.clear()
        self.body = FakeBody(self.doc)
        self.doc.objects["Body"] = self.body
        self.pad = FakeFeature("Pad", "PartDesign::Pad", body=self.body, label="Extrude")
        self.pad.Document = self.doc
        self.doc.objects["Pad"] = self.pad

    def preselect(self, obj_name, sub=""):
        type(self).selection = [types.SimpleNamespace(
            DocumentName="Doc", ObjectName=obj_name, SubElementNames=[sub] if sub else [])]


class PatternPanel(Harness):
    def test_create_linear_with_preselection_and_origin_axis_default(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_pattern()
        self.assertIsNotNone(panel)
        self.assertEqual([p.label for p in panel.picks["originals"]], ["Extrude"])
        self.assertIsNone(panel.error)
        panel.count.setValue(4)
        panel.length.set_value_mm(60.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual(f.TypeId, "PartDesign::LinearPattern")
        self.assertEqual((f.Occurrences, f.Length, f.Mode), (4, 60.0, "Overall length"))
        self.assertEqual(f.Originals, [self.pad])
        self.assertEqual(f.Direction[0].Name, "X_Axis")   # no pick: Body origin default
        self.assertIn(("closeTransaction", False), self.runs)

    def test_use_direction_2_makes_a_grid_and_edit_keeps_it(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_pattern()
        self.assertTrue(panel.count2.isHidden() and panel.blocks["direction2"].isHidden())
        panel.count.setValue(5)
        panel.second.setChecked(True)
        self.assertFalse(panel.count2.isHidden() or panel.blocks["direction2"].isHidden())
        panel.count2.setValue(10)
        panel.spacing_mode2.setCurrentIndex(panel.spacing_mode2.findData("pitch"))
        panel.pitch2.set_value_mm(6.0)
        panel.reversed2.setChecked(True)
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual((f.Direction[0].Name, f.Direction2[0].Name), ("X_Axis", "Y_Axis"))
        self.assertEqual((f.Occurrences, f.Occurrences2, f.Length2, f.Reversed2), (5, 10, 54.0, True))
        type(self).dialog_open = False                # the stand-in host does not close it on OK
        panel = self.pattern_ui.start_pattern(feature=f)
        v = panel.values()
        self.assertEqual((v["second"], v["count2"], v["length2"], v["reversed2"]), (True, 10, 54.0, True))
        self.assertEqual(len(panel.picks["direction2"]), 1)
        panel.second.setChecked(False)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual((f.Direction2, f.Occurrences2), (None, 1))

    def test_the_preview_waits_until_a_number_is_typed(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_pattern()
        f = self.body.made[-1]
        before = f.Occurrences
        clock = iter([10.0, 10.1, 10.2, 10.3, 10.75])
        real, self.feature_ui.time = self.feature_ui.time, types.SimpleNamespace(monotonic=lambda: next(clock))
        try:
            panel.count.setValue(1 + before)         # 10.0: typed so far
            panel.count.setValue(19)                 # 10.1: typed on
            panel._poll()                            # 10.2
            panel._poll()                            # 10.3
            self.assertEqual(f.Occurrences, before)
            panel._poll()                            # 10.75: nothing changed for half a second
            self.assertEqual(f.Occurrences, 19)
        finally:
            self.feature_ui.time = real
        panel.count.setValue(7)
        self.assertTrue(panel.accept())              # OK does not wait, and uses what is typed
        self.assertEqual(f.Occurrences, 7)

    def test_direction_2_along_direction_1_is_refused(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_pattern()
        panel.second.setChecked(True)
        panel.activate("direction2")
        panel.addSelection("Doc", "X_Axis", "")
        panel._poll(force=True)
        self.assertIn("same line as Direction 1", panel.error or "")
        self.assertFalse(panel.accept())
        panel.reject()

    def test_layout_switch_rebuilds_preview_type_in_same_transaction(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_pattern()
        first = panel.feature()
        self.assertEqual(first.TypeId, "PartDesign::LinearPattern")
        panel.layout_combo.setCurrentIndex(panel.layout_combo.findData("circular"))
        panel.layout_combo.activated.emit(panel.layout_combo.currentIndex())
        second = panel.feature()
        self.assertEqual(second.TypeId, "PartDesign::PolarPattern")
        self.assertIn(first.Name, self.doc.removed)
        self.assertEqual(second.Axis[0].Name, "Z_Axis")
        self.assertEqual(second.Angle, 360.0)
        self.assertTrue(panel.accept())
        self.assertEqual(self.feature_ui.HISTORY[-1]["outcome"], "committed")

    def test_circular_command_preset_and_pitch_mode(self):
        self.preselect("Pad")
        panel = self.pattern_ui.COMMANDS["NXStyle_PatternCircular"].panel_factory()
        self.pattern_ui.start_panel(panel)
        self.assertEqual(panel.values()["layout"], "circular")
        panel.angle_mode.setCurrentIndex(panel.angle_mode.findData("pitch"))
        panel.angle_pitch.setValue(45.0)
        panel.count.setValue(4)
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual((f.Mode, f.Offset), ("Offset angle", 45.0))

    def test_collector_refusal_names_the_reason(self):
        panel = self.pattern_ui.start_pattern()
        panel.addSelection("Doc", "Pad", "Face1")     # originals takes features, not faces
        self.assertEqual(panel.picks["originals"], [])
        self.assertIn("Refused", panel.refused["originals"])
        self.assertIn("a face", panel.refused["originals"])
        panel.reject()
        self.assertIn(("closeTransaction", True), self.runs)

    def test_edit_round_trip(self):
        f = FakeFeature("PatternFeature", "PartDesign::LinearPattern", body=self.body)
        f.Document = self.doc
        self.doc.objects[f.Name] = f
        self.pattern_core.apply_pattern(
            f, {"count": 5, "spacing_mode": "pitch", "pitch": 12, "reversed": True},
            originals=[self.pad], direction_link=(self.doc.objects["X_Axis"], [""]))
        panel = self.pattern_ui.start_pattern(feature=f)
        v = panel.values()
        self.assertEqual((v["layout"], v["count"], v["spacing_mode"], v["pitch"],
                          v["reversed"]), ("linear", 5, "pitch", 12.0, True))
        self.assertEqual(len(panel.picks["originals"]), 1)
        self.assertEqual(len(panel.picks["direction"]), 1)
        self.assertFalse(panel.layout_combo.isEnabled())
        panel.pitch.set_value_mm(20.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(f.Offset, 20.0)
        self.assertEqual(self.body.made, [])          # edit creates no new feature

    def test_not_offered_named_in_dialog(self):
        panel = self.pattern_ui.start_pattern()
        note = panel.form.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIn("Polygon", note.text())
        self.assertIn("suppression", note.text())
        panel.reject()


class MirrorPanel(Harness):
    def test_mirror_feature_with_face_plane(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_mirror()
        self.assertIsNotNone(panel.error)             # plane still required
        panel.activate("plane")
        panel.addSelection("Doc", "Pad", "Face1")
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual(f.TypeId, "PartDesign::Mirrored")
        self.assertEqual(f.Originals, [self.pad])
        self.assertEqual(f.MirrorPlane, (self.pad, ["Face1"]))

    def test_mirror_body_mode_switch_and_limitation_named(self):
        self.preselect("Body")
        panel = self.pattern_ui.start_mirror(mode="body")
        panel.activate("plane")
        panel.addSelection("Doc", "XY_Plane", "")
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertIn("outside the Body timeline", panel.dialog.status.text())
        self.assertTrue(panel.accept())
        f = self.doc.objects["MirrorBody"]
        self.assertEqual(f.TypeId, "Part::Mirroring")
        self.assertIs(f.Source, self.body)
        self.assertEqual((f.Normal.x, f.Normal.y, f.Normal.z), (0.0, 0.0, 1.0))

    def test_body_in_place_mirrors_the_whole_body_and_edit_keeps_it(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_mirror(mode="united")
        panel.activate("plane")
        panel.addSelection("Doc", "Pad", "Face1")
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual((f.TypeId, f.TransformMode, f.Originals), ("PartDesign::Mirrored", "Whole shape", []))
        type(self).dialog_open = False                # the stand-in host does not close it on OK
        panel = self.pattern_ui.start_mirror(feature=f)
        self.assertEqual((panel.values()["mode"], panel.error), ("united", None))
        self.assertEqual([p.leaf for p in panel.picks["originals"]], [self.body])
        self.assertTrue(panel.accept())
        self.assertEqual((f.TransformMode, f.Originals), ("Whole shape", []))

    def test_mirror_feature_leaves_the_whole_shape_mode(self):
        f = FakeFeature("MirrorFeature", "PartDesign::Mirrored", body=self.body)
        self.pattern_core.apply_mirror(f, {"mode": "feature"}, originals=[self.pad])
        self.assertEqual((f.TransformMode, f.Originals), ("Features", [self.pad]))

    def test_mirror_body_edit_with_empty_plane_collector(self):
        f = FakeFeature("MirrorBody", "Part::Mirroring")
        f.Document, f.Source = self.doc, self.body
        f.Normal, f.Base = Vec(1, 0, 0), Vec(5, 0, 0)
        self.doc.objects[f.Name] = f
        panel = self.pattern_ui.start_mirror(feature=f)
        self.assertEqual(panel.picks["plane"], [])
        self.assertIsNone(panel.error)                # Normal/Base carried in params
        self.assertTrue(panel.accept())
        self.assertEqual((f.Normal.x, f.Base.x), (1.0, 5.0))
        self.assertEqual(self.body.made, [])

    def test_mode_switch_rebuilds_preview_type(self):
        self.preselect("Pad")
        panel = self.pattern_ui.start_mirror()
        panel.activate("plane")
        panel.addSelection("Doc", "Pad", "Face1")
        panel._poll(force=True)
        first = panel.feature()
        self.assertEqual(first.TypeId, "PartDesign::Mirrored")
        panel.mode_combo.setCurrentIndex(panel.mode_combo.findData("body"))
        panel.mode_combo.activated.emit(panel.mode_combo.currentIndex())
        second = panel.feature()
        self.assertEqual(second.TypeId, "Part::Mirroring")
        self.assertIn(first.Name, self.doc.removed)
        self.assertIs(second.Source, self.pad)
        self.assertEqual(second.Base.z, 7.0)          # plane read from the face pick
        self.assertTrue(panel.accept())

    def test_body_pick_refused_in_feature_mode(self):
        panel = self.pattern_ui.start_mirror()
        panel.addSelection("Doc", "Body", "")
        self.assertEqual(panel.picks["originals"], [])
        self.assertIn("switch Mode to Body", panel.refused["originals"])
        panel.reject()


class ClickOnASelectedFeature(Harness):
    """FreeCAD answers a click on a face of a selected feature with the body around it."""

    def click(self, active, preselected):
        body_sub = {"Pad.": self.pad, "Pad.Face1": self.pad}
        self.body.getSubObject = lambda sub, _mode=0: body_sub.get(sub)
        self.preselect("Body", "Pad.")
        panel = self.pattern_ui.start_mirror()
        self.assertEqual([p.leaf for p in panel.picks["originals"]], [self.pad])
        panel.activate(active)
        added = []
        self.Gui.Selection.addSelection = lambda *a: added.append(a)
        self.Gui.Selection.getPreselection = lambda: types.SimpleNamespace(
            DocumentName="Doc", ObjectName="Body" if preselected else "", SubElementNames=preselected)
        self.assertFalse(self.sf.manager().gate.allow(self.doc, self.body, ""))
        QtWidgets.QApplication.processEvents()
        got = list(added), panel.refused[active]
        panel.reject()
        type(self).dialog_open = False            # the stand-in host does not close it
        return got

    def test_the_face_under_the_pointer_is_the_plane(self):
        self.assertEqual(self.click("plane", ("Pad.Face1",)), ([("Doc", "Body", "Pad.Face1")], ""))
        self.assertEqual(self.sf.manager().recent_rejection(), "")

    def test_the_body_stays_refused_without_a_face_the_collector_takes(self):
        for active, preselected in (("plane", ()), ("originals", ("Pad.Face1",))):
            with self.subTest(active=active):
                added, refused = self.click(active, preselected)
                self.assertEqual(added, [])
                self.assertIn("Refused", refused)


class RibPanel(Harness):
    def sketch(self, edges, name="Sketch"):
        sk = FakeObj(name, "Sketcher::SketchObject", body=self.body)
        sk.Document = self.doc
        sk.Shape = FakeShape(edges)
        self.doc.objects[name] = sk
        return sk

    def closed_sketch(self):
        return self.sketch([edge(0, 0, 10, 0), edge(10, 0, 10, 5),
                            edge(10, 5, 0, 5), edge(0, 5, 0, 0)])

    def test_closed_profile_creates_symmetric_rib_pad(self):
        sk = self.closed_sketch()
        panel = self.rib_ui.start(sketch=sk)
        self.assertIsNotNone(panel)
        self.assertIsNone(panel.error)
        panel.thickness.set_value_mm(4.0)
        panel.draft.setValue(2.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        f = self.body.made[-1]
        self.assertEqual((f.Name, f.TypeId), ("Rib", "PartDesign::Pad"))
        self.assertEqual((f.Length, f.Midplane, f.TaperAngle, f.Profile),
                         (4.0, True, 2.0, sk))
        self.assertIn("Unite", panel.boolean_note.text())

    def test_open_profile_refused_with_reason(self):
        sk = self.sketch([edge(0, 0, 10, 0), edge(10, 0, 10, 5), edge(10, 5, 0, 5)])
        panel = self.rib_ui.start(sketch=sk)
        self.assertIn("open", panel.error)
        self.assertIn("not offered", panel.error)
        self.assertFalse(panel.accept())
        self.assertTrue(panel.open)
        panel.reject()
        self.assertIn(("closeTransaction", True), self.runs)
        self.assertEqual(self.body.made, [])

    def test_apply_commits_and_warns_same_sketch_then_cancel(self):
        panel = self.rib_ui.start(sketch=self.closed_sketch())
        self.assertTrue(panel.apply())
        self.assertTrue(panel.open)
        self.assertEqual(len(panel.committed), 1)
        self.assertIn("same sketch", panel.dialog.status.text())
        panel.reject()

    def test_edit_round_trip_and_plain_pad_not_claimed(self):
        self.assertIsNone(self.rib_ui.editable(self.pad))
        f = FakeFeature("Rib", "PartDesign::Pad", body=self.body)
        f.Document, f.Profile = self.doc, self.closed_sketch()
        f.Length, f.TaperAngle, f.Midplane = 6.0, 1.5, True
        self.doc.objects["Rib"] = f
        self.assertIs(self.rib_ui.editable(f), f)
        panel = self.rib_ui.start(feature=f)
        self.assertEqual(panel.values(), {"thickness": 6.0, "draft_angle": 1.5})
        panel.thickness.set_value_mm(8.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(f.Length, 8.0)
        self.assertEqual(self.body.made, [])

    def test_command_names_registered(self):
        self.assertEqual(set(self.pattern_ui.COMMANDS),
                         {"NXStyle_PatternFeature", "NXStyle_PatternCircular",
                          "NXStyle_MirrorFeature", "NXStyle_MirrorBody"})
        self.assertEqual(set(self.rib_ui.COMMANDS), {"NXStyle_Rib"})


if __name__ == "__main__":
    unittest.main()
