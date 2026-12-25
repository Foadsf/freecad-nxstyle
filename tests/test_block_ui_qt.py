# SPDX-License-Identifier: LGPL-2.1-or-later
"""Real offscreen Qt for the Block UI kit and the Hole panel; only FreeCAD's host is mocked.

Tranche 1 of the NX parity programme. The kit tests cover the dialog anatomy NX commands
share (sections, collector marks, direction/limits blocks, OK/Apply following the status);
the Hole tests cover construction, validation, OK/Apply/Cancel transaction semantics and the
Edit Parameters round-trip against a stand-in PartDesign::Hole.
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
PKG = "_nxstyle_block_ui_qt"


class Vec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class FakeFeature:
    ENUMS = {
        "HoleCutType": ["None", "Counterbore", "Countersink", "Counterdrill"],
        "DepthType": ["Dimension", "ThroughAll"],
        "DrillPoint": ["Flat", "Angled"],
        "ThreadType": ["ISOMetricProfile", "UNC"],
        "ThreadSize": ["M5", "M6", "M8"],
        "ThreadClass": ["6H"],
        "ThreadFit": ["Standard"],
    }

    def __init__(self, name="Hole"):
        self.Name, self.Label, self.TypeId = name, name, "PartDesign::Hole"
        self.PropertiesList = ["Threaded", "ThreadType", "ThreadSize", "ThreadClass",
                               "ThreadFit", "ModelThread", "Tapered", "TaperedAngle",
                               "HoleCutType", "HoleCutDiameter", "HoleCutDepth",
                               "HoleCutCountersinkAngle", "Diameter", "DepthType", "Depth",
                               "DrillPoint", "DrillPointAngle", "DrillForDepth", "Reversed",
                               "Profile"]
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Profile = None
        self.valid = True

    def getEnumerationsOfProperty(self, name):
        return self.ENUMS.get(name)

    def isValid(self):
        return self.valid

    def getStatusString(self):
        return "" if self.valid else "hole misses the solid"


class HostThreadFeature(FakeFeature):
    """FreeCAD 1.1's thread behaviour: size and class lists (and screw-standard cuts) exist
    only for a chosen Thread Type, choosing a size sets the tap drill Diameter, and writing
    Diameter or Depth reloads a standard cut's table size."""

    TABLES = {"ISOMetricProfile": (["M5", "M6"], ["6H"], {"M5": 4.2, "M6": 5.0}),
              "UNC": (["#10", "1/4"], ["1B", "2B"], {"#10": 3.8, "1/4": 5.1})}

    def __init__(self, name="Hole"):
        super().__init__(name)
        self.Threaded, self.ThreadType, self.ThreadSize = False, "None", "---"
        self.ThreadClass, self.ThreadFit, self.HoleCutType = "None", "Standard", "None"

    def getEnumerationsOfProperty(self, name):
        sizes, classes, _drills = self.TABLES.get(self.ThreadType, (["---"], ["None"], {}))
        cuts = ["ISO 4762"] if self.ThreadType == "ISOMetricProfile" else []
        return {"ThreadType": ["None"] + list(self.TABLES), "ThreadSize": sizes,
                "ThreadClass": classes, "HoleCutType": self.ENUMS["HoleCutType"] + cuts,
                }.get(name, self.ENUMS.get(name))

    def __setattr__(self, name, value):
        object.__setattr__(self, name, value)
        if name == "ThreadType":
            sizes, classes, drills = self.TABLES.get(value, (["---"], ["None"], {}))
            if getattr(self, "ThreadSize", None) not in sizes:
                self.ThreadSize = sizes[0]
            self.ThreadClass = classes[0]
        elif name == "ThreadSize" and self.Threaded:
            drill = self.TABLES.get(self.ThreadType, ([], [], {}))[2].get(value)
            if drill:
                self.Diameter = drill
        elif name in ("Diameter", "Depth") and getattr(self, "HoleCutType", "None") == "ISO 4762":
            self.HoleCutDiameter = 11.0


class FakeBody:
    kind = FakeFeature

    def __init__(self, doc):
        self.Name, self.Label, self.TypeId = "Body", "Body", "PartDesign::Body"
        self.Document = doc
        self.Tip = None
        self.made = []

    def isDerivedFrom(self, kind):
        return kind == "PartDesign::Body"

    def newObject(self, type_id, name):
        f = self.kind(name)
        f.Document = self.Document
        self.made.append(f)
        self.Document.objects[f.Name] = f
        return f


class FakeSketch:
    def __init__(self, doc, body, centres=1):
        self.Name, self.Label, self.TypeId = "Sketch", "Sketch", "Sketcher::SketchObject"
        self.Document = doc
        self._body = body
        self.Geometry = [types.SimpleNamespace(TypeId="Part::GeomCircle",
                                               Center=Vec(10.0 * i, 5.0, 0.0))
                         for i in range(centres)]

    def getConstruction(self, _i):
        return False

    def getParentGeoFeatureGroup(self):
        return self._body

    def isDerivedFrom(self, kind):
        return kind == "Sketcher::SketchObject"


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
        cls.reset_host()
        cls.block_ui = importlib.import_module(PKG + ".block_ui")
        cls.hole_core = importlib.import_module(PKG + ".hole_core")
        cls.hole_ui = importlib.import_module(PKG + ".hole_ui")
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
        App.Console = types.SimpleNamespace(PrintWarning=lambda s: None,
                                            PrintMessage=lambda s: None,
                                            PrintError=lambda s: None,
                                            PrintLog=lambda s: None)
        App.ActiveDocument = None
        App.listDocuments = lambda: {"Doc": cls.doc} if getattr(cls, "doc", None) else {}
        App.getActiveTransaction = lambda: cls.transaction
        App.setActiveTransaction = lambda name, _x=True: setattr(cls, "transaction", name)
        App.closeActiveTransaction = lambda abort=False: (
            cls.runs.append(("closeTransaction", abort)), setattr(cls, "transaction", None))
        Gui.Selection = types.SimpleNamespace(
            getSelectionEx=lambda *a: [], getSelection=lambda: [],
            clearSelection=lambda: None, addSelection=lambda *a: None,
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
        self.hole_ui._remembered.clear()
        self.hole_ui.HISTORY.clear()
        self.body = FakeBody(self.doc)
        self.sketch = FakeSketch(self.doc, self.body)


class Kit(Harness):
    def test_sections_collapse_and_rows_hide(self):
        dlg = self.block_ui.BlockDialog("Hole")
        section = dlg.add_section("Dimensions")
        field = self.block_ui.LengthField("nxTestLength")
        section.add_row("Diameter", field)
        dlg.finish()
        dlg.show()
        self.assertTrue(field.isVisible())
        section.set_collapsed(True)
        self.assertTrue(section.collapsed)
        self.assertFalse(field.isVisible())
        section.set_collapsed(False)
        section.set_row_visible(field, False)
        self.assertFalse(field.isVisible())
        dlg.close()

    def test_selection_block_marks_and_counts(self):
        block = self.block_ui.SelectionBlock("placement", "Specify Point", minimum=1,
                                             rules=[("Single Curve", "single")])
        self.assertEqual(block.mark.text(), self.block_ui.MARK_REQUIRED)
        self.assertFalse(block.valid)
        block.set_items(["Centre 1 at 0, 5 (Sketch)"])
        self.assertEqual(block.mark.text(), self.block_ui.MARK_OK)
        self.assertEqual(block.count.text(), "(1)")
        self.assertTrue(block.valid)
        block.set_problem("no axis")
        self.assertFalse(block.valid)
        self.assertEqual(block.message.text(), "no axis")
        self.assertEqual(block.rule_key(), "single")

    def test_direction_and_limits_blocks(self):
        direction = self.block_ui.DirectionBlock([("Normal", "normal"), ("ZC", "zc")])
        self.assertEqual(direction.value(), "normal")
        direction.set_reversed(True)
        self.assertTrue(direction.reversed())
        limits = self.block_ui.LimitsBlock([("Dimension", "dimension", True),
                                            ("Through All", "through_all", False)])
        limits.show()
        self.assertTrue(limits.value.isVisible())
        limits.set_kind("through_all")
        self.assertFalse(limits.value.isVisible())
        self.assertEqual(limits.kind_key(), "through_all")
        limits.close()

    def test_ok_and_apply_follow_the_status(self):
        dlg = self.block_ui.BlockDialog("Hole")
        dlg.add_section("Type")
        dlg.finish()
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Apply
            | QtWidgets.QDialogButtonBox.Cancel)
        dlg.attach_buttons(buttons)
        dlg.set_status("error", "Diameter must be a positive length")
        self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertFalse(buttons.button(QtWidgets.QDialogButtonBox.Apply).isEnabled())
        self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Cancel).isEnabled())
        dlg.set_status("ok", "ready")
        self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertTrue(self.block_ui.BlockDialog.is_apply(QtWidgets.QDialogButtonBox.Apply))
        self.assertFalse(self.block_ui.BlockDialog.is_apply(QtWidgets.QDialogButtonBox.Ok))


class HolePanel(Harness):
    def dialog_reset(self):
        type(self).dialog_open = False

    def open_panel(self, **kw):
        panel = self.hole_ui.start(**kw)
        self.assertIsNotNone(panel)
        return panel

    def test_create_ok_commits_one_feature_with_dialog_values(self):
        panel = self.open_panel(sketch=self.sketch)
        self.assertEqual(panel.placement.count.text(), "(1)")
        self.assertIsNone(panel.error)
        panel.diameter.set_value_mm(8.0)
        panel.limits.value.set_value_mm(20.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(len(self.body.made), 1)
        f = self.body.made[0]
        self.assertEqual((f.Diameter, f.Depth, f.HoleCutType), (8.0, 20.0, "None"))
        self.assertIn(("closeTransaction", False), self.runs)
        self.assertEqual(self.hole_ui.HISTORY[-1]["outcome"], "committed")

    def test_counterbore_rows_and_values(self):
        panel = self.open_panel(sketch=self.sketch)
        panel.form_combo.setCurrentIndex(panel.form_combo.findData("counterbore"))
        panel._changed()
        self.assertFalse(panel.cut_diameter.isHidden())
        panel.cut_diameter.set_value_mm(11.0)
        panel.cut_depth.set_value_mm(6.0)
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[0]
        self.assertEqual((f.HoleCutType, f.HoleCutDiameter, f.HoleCutDepth),
                         ("Counterbore", 11.0, 6.0))

    def test_invalid_values_block_ok(self):
        panel = self.open_panel(sketch=self.sketch)
        panel.diameter.set_value_mm(0.0)
        panel._poll(force=True)
        self.assertIsNotNone(panel.error)
        self.assertFalse(panel.accept())
        self.assertTrue(panel.open)
        panel.reject()
        self.assertIn(("closeTransaction", True), self.runs)

    def test_cancel_aborts_and_leaves_nothing_committed(self):
        panel = self.open_panel(sketch=self.sketch)
        self.assertEqual(len(self.body.made), 1)      # preview exists inside the transaction
        self.assertTrue(panel.reject())
        self.assertIn(("closeTransaction", True), self.runs)
        self.assertEqual(self.hole_ui.HISTORY[-1]["outcome"], "cancelled")
        self.assertEqual(panel.committed, [])

    def test_apply_commits_and_stays_open(self):
        panel = self.open_panel(sketch=self.sketch)
        self.assertTrue(panel.apply())
        self.assertTrue(panel.open)
        self.assertEqual(len(panel.committed), 1)
        self.assertIn("Applied", panel.dialog.status.text())
        panel.reject()

    def test_edit_round_trip_shows_current_values(self):
        f = FakeFeature()
        f.Document = self.doc
        f.Profile = self.sketch
        self.doc.objects[f.Name] = f
        self.hole_core.apply_to_feature(f, {"form": "countersink", "diameter": 9.652,
                                            "depth_type": "through_all", "cut_diameter": 19.05,
                                            "countersink_angle": 82.0, "reversed": True})
        panel = self.open_panel(feature=f)
        v = panel.values()
        self.assertEqual(v["form"], "countersink")
        self.assertAlmostEqual(v["diameter"], 9.652)
        self.assertEqual(v["depth_type"], "through_all")
        self.assertAlmostEqual(v["countersink_angle"], 82.0)
        self.assertTrue(v["reversed"])
        panel.countersink_angle.setValue(90.0)
        panel._poll(force=True)
        self.assertTrue(panel.accept())
        self.assertEqual(f.HoleCutCountersinkAngle, 90.0)
        self.assertEqual(self.body.made, [])          # edit creates no new feature

    def test_threaded_hole_uses_host_enumerations(self):
        panel = self.open_panel(sketch=self.sketch)
        panel.threaded.setChecked(True)
        panel._changed()
        sizes = [panel.thread_fields["thread_size"].itemData(i)
                 for i in range(panel.thread_fields["thread_size"].count())]
        self.assertEqual(sizes, ["M5", "M6", "M8"])
        panel.thread_fields["thread_size"].setCurrentIndex(
            panel.thread_fields["thread_size"].findData("M6"))
        panel._poll(force=True)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        f = self.body.made[0]
        self.assertTrue(f.Threaded)
        self.assertEqual(f.ThreadSize, "M6")

    def _items(self, panel, key):
        combo = panel.thread_fields[key]
        return [combo.itemData(i) for i in range(combo.count())]

    def _choose(self, panel, key, value):
        combo = panel.thread_fields[key]
        self.assertGreaterEqual(combo.findData(value), 0, value)
        combo.setCurrentIndex(combo.findData(value))
        panel._changed()

    def test_threaded_on_a_host_with_no_lists_until_a_type_is_set(self):
        self.body.kind = HostThreadFeature
        panel = self.open_panel(sketch=self.sketch)
        panel.threaded.setChecked(True)
        panel._changed()
        self.assertIsNone(panel.error)
        self.assertEqual(self._items(panel, "thread_size"), ["M5", "M6"])
        self.assertEqual(panel.diameter.value_mm(), 4.2)         # the tap drill, not 6 mm
        self.assertTrue(panel.accept())
        # the next Hole remembers Threaded and must not open in error
        self.dialog_reset()
        panel = self.open_panel(sketch=self.sketch)
        self.assertIsNone(panel.error)
        self.assertEqual(panel.values()["thread_size"], "M5")
        panel.reject()

    def test_thread_type_change_refreshes_size_and_class(self):
        self.body.kind = HostThreadFeature
        panel = self.open_panel(sketch=self.sketch)
        panel.threaded.setChecked(True)
        panel._changed()
        self._choose(panel, "thread_type", "UNC")
        self.assertEqual(self._items(panel, "thread_size"), ["#10", "1/4"])
        self.assertEqual(self._items(panel, "thread_class"), ["1B", "2B"])
        self.assertIsNone(panel.error)
        self.assertEqual(panel.warnings, [])
        self._choose(panel, "thread_size", "1/4")
        self.assertEqual(panel.diameter.value_mm(), 5.1)
        panel.reject()

    def _host_hole(self, **props):
        f = HostThreadFeature()
        f.Document, f.Profile = self.doc, self.sketch
        for name, value in props.items():
            setattr(f, name, value)
        self.doc.objects[f.Name] = f
        return f

    def test_edit_threaded_hole_opens_and_changes_nothing(self):
        f = self._host_hole(Threaded=True, ThreadType="ISOMetricProfile", ThreadSize="M6",
                            Diameter=5.5, Depth=12.0)
        panel = self.open_panel(feature=f)
        self.assertIsNone(panel.error)
        self.assertTrue(panel.accept())
        self.assertEqual((f.ThreadSize, f.Diameter), ("M6", 5.5))

    def test_edit_keeps_a_standard_screw_cut(self):
        f = self._host_hole(Threaded=True, ThreadType="ISOMetricProfile", ThreadSize="M6",
                            Diameter=5.0, Depth=12.0, HoleCutType="ISO 4762")
        f.HoleCutDiameter = 13.0
        panel = self.open_panel(feature=f)
        self.assertIsNone(panel.error)
        self.assertEqual(panel.values()["form"], "standard")
        self.assertIn("ISO 4762", panel.form_combo.currentText())
        self.assertTrue(panel.cut_diameter.isHidden())
        self.assertTrue(panel.accept())
        self.assertEqual((f.HoleCutType, f.HoleCutDiameter), ("ISO 4762", 13.0))
        self.assertNotIn("form", {k for k, v in self.hole_ui._remembered.items() if v == "standard"})

    def test_direction_offers_only_reverse(self):
        panel = self.open_panel(sketch=self.sketch)
        self.assertTrue(panel.direction.combo.isHidden())
        self.assertFalse(panel.direction.reverse.isHidden())
        panel.reject()

    def test_not_offered_options_are_named_in_the_dialog(self):
        panel = self.open_panel(sketch=self.sketch)
        note = panel.form.findChild(QtWidgets.QLabel, "nxNotOffered")
        self.assertIsNotNone(note)
        self.assertIn("Hole Series", note.text())
        panel.reject()


if __name__ == "__main__":
    unittest.main()
