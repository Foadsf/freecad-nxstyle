# SPDX-License-Identifier: LGPL-2.1-or-later
"""Mocked-host Qt for tranche 2 slice C: the Extrude CommandBox rows (target Body, Body Type, Limits,
Draft), the Intersect tool + Boolean (Common) build, the Sheet Part::Extrusion build, and the Boolean
swap on edit. Only FreeCAD's host is mocked; no geometry is computed, so shapes and panel behaviour on a
real FreeCAD host remain unverified (see the slice report)."""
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
PKG = "_nxstyle_extrude_qt"


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def multiply(self, k):
        return Vec(self.x * k, self.y * k, self.z * k)


class Rotation:
    def multVec(self, v):
        return v

    def inverted(self):
        return self


class Quantity:
    def __init__(self, value):
        self.Value = float(value)


class Shape:
    def __init__(self, solids=1):
        self.Solids = [types.SimpleNamespace(Volume=100.0)] * solids
        self.Faces = [object()]

    def isNull(self):
        return False


class FakeObj:
    ENUMS = {"Type": ["Length", "TwoLengths", "ThroughAll"], "SideType": ["One side", "Two sides",
                                                                           "Symmetric"]}

    def __init__(self, doc, type_id, name):
        self.Document, self.TypeId, self.Name, self.Label = doc, type_id, name, name
        self.PropertiesList = ["Profile", "Base", "BaseFeature", "Type", "SideType", "Length", "Length2",
                               "Midplane", "Reversed", "TaperAngle", "TaperAngle2", "Solid", "Support",
                               "Group", "Tip", "UseCustomVector", "Direction"]
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Shape = Shape()
        self.Group = []
        self.Tip = None
        self.BaseFeature = None
        self.Profile = None
        self.Solid = True
        self._body = None
        self.ExpressionEngine = []

    def isDerivedFrom(self, kind):
        return self.TypeId == kind

    def getParentGeoFeatureGroup(self):
        return self._body

    def getEnumerationsOfProperty(self, name):
        return self.ENUMS.get(name)

    def getGlobalPlacement(self):
        return types.SimpleNamespace(Rotation=Rotation(), Base=Vec())

    def addObject(self, obj):
        self.Group.append(obj)

    def isValid(self):
        return True

    def getStatusString(self):
        return ""


class FakeExtrusion(FakeObj):
    """Part::Extrusion as FreeCAD 1.1 has it: its own length and taper names, and a Base that takes one
    object (a (sketch, subs) pair raises TypeError)."""
    LENGTHS = ("LengthFwd", "LengthRev", "TaperAngle", "TaperAngleRev")

    def __init__(self, doc, type_id, name):
        super().__init__(doc, type_id, name)
        self.PropertiesList = ["Base", "Dir", "DirLink", "DirMode", "FaceMakerClass", "InnerWireTaper",
                               "LengthFwd", "LengthRev", "Reversed", "Solid", "Symmetric", "TaperAngle",
                               "TaperAngleRev"]
        self.LengthFwd = self.LengthRev = self.TaperAngle = self.TaperAngleRev = 0.0
        self.Symmetric = self.Reversed = False
        self.Base, self.DirMode, self.Dir = None, "Custom", None
        del self.Profile

    def __setattr__(self, name, value):
        if name == "Base" and isinstance(value, (tuple, list)):
            raise TypeError("Type must be App.DocumentObject or None, not tuple")
        if name in ("Length", "Length2", "Midplane", "SideType", "Type", "TaperAngle2") \
                and name in self.__dict__.get("PropertiesList", ()):
            raise AttributeError(f"Part::Extrusion has no property {name}")
        if name in self.LENGTHS and not isinstance(value, Quantity):
            value = Quantity(value)
        object.__setattr__(self, name, value)


class FakeBody(FakeObj):
    def __init__(self, doc, type_id, name):
        super().__init__(doc, type_id, name)

    def newObject(self, type_id, name):
        obj = self.Document.addObject(type_id, name)
        obj._body = self
        self.Group.append(obj)
        if type_id.startswith("PartDesign::") and type_id != "PartDesign::SubShapeBinder":
            obj.BaseFeature = self.Tip
            self.Tip = obj
        return obj


class FakeDoc:
    def __init__(self):
        self.Name = "Doc"
        self.objects = {}
        self.UndoNames = []
        self.recomputes = 0

    @property
    def Objects(self):
        return list(self.objects.values())

    def getObject(self, name):
        return self.objects.get(name)

    def addObject(self, type_id, name):
        unique, n = name, 1
        while unique in self.objects:
            unique = f"{name}{n:03d}"
            n += 1
        cls = {"PartDesign::Body": FakeBody, "Part::Extrusion": FakeExtrusion}.get(type_id, FakeObj)
        obj = cls(self, type_id, unique)
        self.objects[unique] = obj
        return obj

    def removeObject(self, name):
        self.objects.pop(name, None)

    def recompute(self):
        self.recomputes += 1
        return 1


def fake_session(controller, doc, sketch, sketch_body, **over):
    s = types.SimpleNamespace(
        adapter=controller.ExtrudeAdapter(), doc=doc, sketch=sketch, sketch_body=sketch_body, edges=None,
        mode="unite", edit=False, stage="parameterize", swapping=False, error=None, warnings=[],
        notice=None, candidates=[(sketch_body.Name, sketch_body.Label, True)], target_name=sketch_body.Name,
        body_type="solid", extrude_limits=(0.0, 25.0), extrude_typed=None, extrude_set=False,
        draft=(5.0, 0.0), draft_set=False, draft_error=None, limit_error=None, axis_error=None,
        has_body=True, has_solid=True,
        feature_name=None, result_name=None, carried={}, key=None, base_volume=100.0, base_solids=1)
    for k, v in over.items():
        setattr(s, k, v)
    s.feature = lambda: doc.getObject(s.feature_name) if s.feature_name else None
    s.result = lambda: doc.getObject(s.result_name) if s.result_name else s.feature()
    s.section_text = lambda: sketch.Label
    return s


@unittest.skipIf(QtCore is None, "PySide6 required for Extrude controller checks")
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
        cls.reset_host()
        cls.controller = importlib.import_module(PKG + ".controller")
        cls.core = importlib.import_module(PKG + ".command_core")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    @classmethod
    def reset_host(cls):
        App, Gui = cls.App, cls.Gui
        App.Console = types.SimpleNamespace(PrintWarning=lambda s: None, PrintMessage=lambda s: None,
                                            PrintError=lambda s: None, PrintLog=lambda s: None)
        App.ActiveDocument = None
        App.Vector = Vec
        App.listDocuments = lambda: {"Doc": cls.doc} if getattr(cls, "doc", None) else {}
        App.getActiveTransaction = lambda: getattr(cls, "transaction", None)
        App.setActiveTransaction = lambda name, _x=True: setattr(cls, "transaction", name)
        App.closeActiveTransaction = lambda abort=False: setattr(cls, "transaction", None)
        Gui.Selection = types.SimpleNamespace(
            getSelectionEx=lambda *a: [], getSelection=lambda: [], clearSelection=lambda: None,
            addSelection=lambda *a: None, addObserver=lambda o: None, removeObserver=lambda o: None)
        Gui.Control = types.SimpleNamespace(activeDialog=lambda: False, closeDialog=lambda: None)
        Gui.updateCommands = lambda: None
        Gui.getMainWindow = lambda: None
        Gui.getDocument = lambda name: types.SimpleNamespace(
            setEdit=lambda f, i: setattr(cls, "edited", f.Name), getInEdit=lambda: None,
            resetEdit=lambda: None)

    def setUp(self):
        self.doc = FakeDoc()
        type(self).doc = self.doc
        self.reset_host()
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        self.sketch._body = self.body
        self.body.Group.append(self.sketch)
        self.base = self.body.newObject("PartDesign::Pad", "Pad")
        self.base.Length = Quantity(10)
        # a swap reopens the panel by queueing Controller._attach: run it here, against a stand-in,
        # so it does not fire in a later test's event loop
        attach = mock.patch.object(self.controller.Controller, "_attach")
        attach.start()
        self.addCleanup(attach.stop)
        self.addCleanup(self.app.processEvents)


class CommandBoxRows(Harness):
    def box(self, **over):
        ctl = types.SimpleNamespace(calls=[],
                                    change_boolean=lambda m: ctl.calls.append(("boolean", m)),
                                    change_target=lambda n: ctl.calls.append(("target", n)),
                                    change_body_type=lambda t: ctl.calls.append(("body_type", t)),
                                    change_extrude_limits=lambda a, b: ctl.calls.append(("limits", a, b)),
                                    change_draft=lambda a, b: ctl.calls.append(("draft", a, b)))
        s = fake_session(self.controller, self.doc, self.sketch, self.body, **over)
        return self.controller.CommandBox(ctl, s), ctl, s

    def test_rows_and_intersect_enabled(self):
        box, _ctl, _s = self.box()
        self.assertEqual([box.body.itemText(i) for i in range(box.body.count())], ["New body", "Body"])
        self.assertEqual(box.body.currentData(), "Body")
        intersect = box.boolean.findData("intersect")
        self.assertTrue(box.boolean.model().item(intersect).isEnabled())
        self.assertEqual(box.body_type.currentData(), "solid")
        self.assertEqual((box.start.value(), box.end.value()), (0.0, 25.0))
        self.assertEqual(box.draft.value(), 5.0)
        self.assertIn("Offset", box.note.text())
        self.assertNotIn("Intersect", box.note.text())

    def test_edit_disables_target_body_type_and_wrapper_booleans(self):
        box, _ctl, _s = self.box(edit=True, mode="subtract")
        self.assertFalse(box.body.isEnabled())
        self.assertFalse(box.body_type.isEnabled())
        self.assertTrue(box.boolean.isEnabled())                 # Unite <-> Subtract swap stays open
        for key in ("new_body", "intersect"):
            self.assertFalse(box.boolean.model().item(box.boolean.findData(key)).isEnabled())
        self.assertTrue(box.boolean.model().item(box.boolean.findData("unite")).isEnabled())

    def test_edit_locks_a_boolean_that_cannot_change(self):
        for mode, body_type in (("new_body", "solid"), ("intersect", "solid"), ("new_body", "sheet")):
            with self.subTest(mode=mode, body_type=body_type):
                box, _ctl, _s = self.box(edit=True, mode=mode, body_type=body_type)
                self.assertFalse(box.boolean.isEnabled())
                self.assertIn("first solid", box.boolean.toolTip())


class Builds(Harness):
    def test_intersect_builds_tool_and_common_wrapper(self):
        s = fake_session(self.controller, self.doc, self.sketch, self.body, mode="intersect")
        plan = self.core.plan_extrude("intersect", True, True)
        feature, result = self.controller.ExtrudeAdapter().build(s, plan)
        self.assertEqual(feature.TypeId, "PartDesign::Pad")
        self.assertIsNot(feature._body, self.body)               # the tool lives in its own Body
        self.assertEqual(result.TypeId, "PartDesign::Boolean")
        self.assertEqual(result.Type, "Common")
        self.assertEqual(result.Group, [feature._body])
        self.assertIs(result._body, self.body)                   # wrapped into the target
        self.assertFalse(feature._body.ViewObject.Visibility)
        binder = feature.Profile[0]
        self.assertEqual(binder.TypeId, "PartDesign::SubShapeBinder")

    def test_unite_in_another_body_builds_there_through_a_binder(self):
        other = self.doc.addObject("PartDesign::Body", "Body001")
        other.newObject("PartDesign::Pad", "Pad")
        s = fake_session(self.controller, self.doc, self.sketch, self.body)
        plan = self.core.plan_extrude("unite", True, True, target="Body001", target_solid=True)
        feature, result = self.controller.ExtrudeAdapter().build(s, plan)
        self.assertIs(feature._body, other)
        self.assertIs(result, feature)
        self.assertEqual(feature.Profile[0].TypeId, "PartDesign::SubShapeBinder")

    def test_sheet_builds_part_extrusion_with_solid_off(self):
        s = fake_session(self.controller, self.doc, self.sketch, self.body, mode="new_body",
                         body_type="sheet")
        plan = self.core.plan_extrude("new_body", True, True, body_type="sheet")
        feature, result = self.controller.ExtrudeAdapter().build(s, plan)
        self.assertIs(result, feature)
        self.assertEqual(feature.TypeId, "Part::Extrusion")
        self.assertFalse(feature.Solid)
        self.assertIs(feature.Base, self.sketch)
        self.assertEqual((feature.LengthFwd.Value, feature.LengthRev.Value), (25.0, 0.0))
        self.assertEqual(feature.TaperAngle.Value, 5.0)
        self.assertTrue(self.controller.ExtrudeAdapter().accepts(feature))


class Sheet(Harness):
    def session(self, **over):
        s = fake_session(self.controller, self.doc, self.sketch, self.body, mode="new_body",
                         body_type="sheet", **over)
        ctl = self.controller.Controller()
        ctl.session, ctl.validate, s.stage = s, lambda force=False: None, "parameterize"
        return ctl, s

    def built(self, **over):
        ctl, s = self.session(**over)
        plan = self.core.plan_extrude("new_body", True, True, body_type="sheet")
        feature, _result = s.adapter.build(s, plan)
        s.feature_name = feature.Name
        return ctl, s, feature

    @staticmethod
    def shown(f):
        return (f.LengthFwd.Value, f.LengthRev.Value, f.Symmetric, f.Reversed,
                f.TaperAngle.Value, f.TaperAngleRev.Value)

    def test_start_end_symmetric_and_second_draft_reach_the_extrusion(self):
        ctl, s, f = self.built()
        self.assertTrue(ctl.change_extrude_limits(-4.0, 10.0))
        self.assertTrue(ctl.change_draft(5.0, 10.0))
        self.assertEqual(self.shown(f), (10.0, 4.0, False, False, 5.0, 10.0))
        self.assertEqual(s.adapter._limits_of(f), (-4.0, 10.0))
        self.assertTrue(ctl.change_extrude_limits(-6.0, 6.0))       # symmetric: one draft on both halves
        self.assertEqual(self.shown(f), (12.0, 0.0, True, False, 5.0, 5.0))
        self.assertEqual(s.adapter._limits_of(f), (-6.0, 6.0))
        self.assertTrue(ctl.change_extrude_limits(-8.0, 0.0))
        self.assertEqual(self.shown(f)[:4], (8.0, 0.0, False, True))
        self.assertEqual(s.adapter._limits_of(f), (-8.0, 0.0))
        s.draft = (0.0, 0.0)
        s.adapter.read(s, f)
        self.assertEqual((s.body_type, s.draft[0], s.extrude_limits), ("sheet", 5.0, (-8.0, 0.0)))

    def test_sheet_of_picked_curves_is_refused_not_widened_to_the_sketch(self):
        ctl, s = self.session(edges=["Edge1"])
        plan = self.core.plan_extrude("new_body", True, True, body_type="sheet")
        with self.assertRaisesRegex(self.core.CommandError, "picked curves"):
            s.adapter.build(s, plan)
        self.assertIn("picked curves", s.adapter.problem(s))
        s.body_type = "solid"
        self.assertFalse(ctl.change_body_type("sheet"))
        self.assertEqual(s.body_type, "solid")
        self.assertIn("picked curves", s.notice)

    def test_edit_parameters_reads_a_bare_base(self):
        ctl, s, f = self.built()
        s.edit, s.sketch = True, None
        s.remember_visibility = lambda *a: None
        for name in ("_suspend_gate", "_start_timer", "_listen", "_watch"):
            patch = mock.patch.object(ctl, name)
            patch.start()
            self.addCleanup(patch.stop)
        ctl._edit(s, f)
        self.assertIs(s.sketch, self.sketch)
        self.assertIsNone(s.edges)


class SwapOnEdit(Harness):
    def test_swap_rewires_next_tip_and_group(self):
        pad = self.body.newObject("PartDesign::Pad", "Pad")
        pad.Profile = (self.sketch, [""])
        pad.Length = Quantity(25)
        following = self.body.newObject("PartDesign::Pocket", "Pocket")
        ctl = self.controller.Controller()
        s = fake_session(self.controller, self.doc, self.sketch, self.body, edit=True, mode="unite",
                         feature_name=pad.Name, result_name=pad.Name)
        ctl.session = s
        plan = self.core.swap_plan("PartDesign::Pad", "subtract")
        ctl._do_swap("subtract", plan)
        new = s.feature()
        self.assertEqual(new.TypeId, "PartDesign::Pocket")
        self.assertIs(following.BaseFeature, new)
        self.assertIs(self.body.Tip, following)
        self.assertEqual([o.Name for o in self.body.Group],
                         ["Sketch", self.base.Name, new.Name, following.Name])
        self.assertIsNone(self.doc.getObject(pad.Name))
        self.assertEqual(s.mode, "subtract")
        self.assertEqual(type(self).edited, new.Name)            # panel reopened on the replacement

    def test_referencing_dressup_is_detected_and_refused(self):
        pad = self.body.newObject("PartDesign::Pad", "Pad")
        fillet = self.body.newObject("PartDesign::Fillet", "Fillet")
        fillet.Base = (pad, ["Edge1"])
        ctl = self.controller.Controller()
        s = fake_session(self.controller, self.doc, self.sketch, self.body, edit=True,
                         feature_name=pad.Name, result_name=pad.Name)
        ctl.session = s
        ctl.validate = lambda force=False: None
        self.assertEqual(ctl._referencing(s, pad), ["Fillet"])
        self.assertFalse(ctl.change_boolean("subtract"))
        self.assertIn("Fillet refers to this feature", s.notice)


class ChangeRefusals(Harness):
    def ctl_with(self, **over):
        ctl = self.controller.Controller()
        s = fake_session(self.controller, self.doc, self.sketch, self.body, **over)
        ctl.session = s
        ctl.validate = lambda force=False: None
        return ctl, s

    def test_same_side_limits_stay_typed_with_the_reason(self):
        ctl, s = self.ctl_with()
        self.assertFalse(ctl.change_extrude_limits(5, 25))
        self.assertIn("start limit off", s.limit_error)
        self.assertEqual(s.extrude_typed, (5.0, 25.0))

    def test_draft_out_of_range_refused(self):
        ctl, s = self.ctl_with()
        self.assertFalse(ctl.change_draft(95))
        self.assertIn("outside", s.draft_error)

    def test_target_and_body_type_refused_on_edit_and_sheet_boolean(self):
        ctl, s = self.ctl_with(edit=True)
        self.assertFalse(ctl.change_target("Body001"))
        self.assertIn("not offered", s.notice)
        self.assertFalse(ctl.change_body_type("sheet"))
        ctl, s = self.ctl_with(mode="unite")
        self.assertFalse(ctl.change_body_type("sheet"))          # Sheet is Boolean None only
        self.assertEqual(s.body_type, "solid")
        self.assertIn("Sheet body with Boolean Unite", s.notice)


class RevolveAxis(Harness):
    def test_a_new_specify_vector_survives_the_rebuild(self):
        # the rebuild read the old feature's axis back over the one just chosen: XC was never applied
        ctl = self.controller.Controller()
        rebuilt = []
        for name in ("_remove_box", "_abort", "_close_panel", "_restore_visibility", "log"):
            setattr(ctl, name, lambda *a: None)
        ctl._plan = lambda s, mode: {}
        ctl._rebuild = lambda mode, plan, tries: rebuilt.append(dict(ctl.session.axis))
        old = {"vector": "sketch_v", "point": (0.0, 0.0, 0.0)}
        adapter = types.SimpleNamespace(sync=lambda s, f: setattr(s, "axis", dict(old)), carry=lambda f: {})
        ctl.session = types.SimpleNamespace(stage="parameterize", swapping=False, edit=False, mode="new_body",
                                            axis=dict(old), axis_error=None, axis_pick=False,
                                            adapter=adapter, feature=lambda: object(), carried={})
        self.assertTrue(ctl.change_axis("XC", None))
        self.assertEqual(rebuilt, [{"vector": "XC", "point": (0.0, 0.0, 0.0)}])


if __name__ == "__main__":
    unittest.main()
