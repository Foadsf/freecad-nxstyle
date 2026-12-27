# SPDX-License-Identifier: LGPL-2.1-or-later
"""Regression tests for the UI/interaction bug hunt (UI-01..UI-21, LC-UI-01/03/04/05/06/07).

Real offscreen Qt where a widget is the point; FreeCAD is a mutable stand-in, as in
test_finder_qt.py. Modules load under an isolated package name so other suites' stubs
cannot contaminate this one. Tests marked "guard" pass on the pre-fix code too; the
rest falsify there.
"""
import copy
import importlib
import math
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    if os.environ.get("NXSTYLE_REQUIRE_QT") == "1":
        raise
    QtCore = None

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_bughunt_ui"


class Vec:
    def __init__(self, x=0, y=0, z=0):
        self.x, self.y, self.z = x, y, z

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return Vec(self.y * o.z - self.z * o.y, self.z * o.x - self.x * o.z, self.x * o.y - self.y * o.x)

    def __mul__(self, k):
        return Vec(self.x * k, self.y * k, self.z * k)

    __rmul__ = __mul__


class ParamGroup:
    def __init__(self):
        self.values = {}

    def _get(self, name, default=None):
        return self.values.get(name, default)

    def _set(self, name, value):
        self.values[name] = value

    GetBool = GetInt = GetUnsigned = GetString = _get
    SetBool = SetInt = SetUnsigned = SetString = _set

    def Attach(self, _obj):
        pass


class FakeObj:
    """A FreeCAD document object stand-in: TypeId, derivation, parent group, sub-objects."""

    def __init__(self, name, type_id="Part::Feature", derived=(), parent=None, label=None):
        self.Name, self.TypeId, self.Label = name, type_id, label or name
        self._derived = set(derived) | {type_id}
        self._parent = parent
        self.PropertiesList = []
        self.Document = None
        self.ViewObject = types.SimpleNamespace(Visibility=True)
        self.Shape = None
        self.InList = []

    def isDerivedFrom(self, type_id):
        return type_id in self._derived

    def getParentGeoFeatureGroup(self):
        return self._parent

    def getSubObject(self, sub, _mode=0):
        return getattr(self, "subs", {}).get(sub)


class FakeDoc:
    def __init__(self, name, objects=()):
        self.Name, self.Label, self.FileName = name, name, ""
        self.Objects = list(objects)
        self.UndoNames = []
        self.transactions, self.recomputes, self.aborts = [], 0, 0
        for o in self.Objects:
            o.Document = self

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)

    def openTransaction(self, name):
        self.transactions.append(("open", name))

    def commitTransaction(self):
        self.transactions.append(("commit", None))

    def abortTransaction(self):
        self.aborts += 1
        self.transactions.append(("abort", None))

    def recompute(self):
        self.recomputes += 1


# the classes below name Qt types in their bodies, so without PySide6 the module cannot even be defined
if QtCore is None:
    raise unittest.SkipTest("PySide6 required for the UI bug-hunt tests")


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
        cls.reset_host()
        cls.mods = {}
        for name in ("config", "prefs", "commands", "shortcuts", "refs", "primitive_core", "finder",
                     "selection_filter", "controller", "primitive_ui", "move_ui", "navigation", "ribbon",
                     "precise_input", "quickpick", "navigator_status", "shell", "sketch_core",
                     "sketch_typed", "titleblock_ui", "icon_theme", "collector_ui"):
            cls.mods[name] = importlib.import_module(PKG + "." + name)
        cls.mods["config"]._cfg = copy.deepcopy(cls.mods["config"].DEFAULTS)

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    @classmethod
    def reset_host(cls):
        App, Gui = cls.App, cls.Gui
        cls.warnings, cls.runs, cls.gates = [], [], []
        cls.params, cls.docs, cls.command_actions = {}, {}, {}
        cls.dialog_open = False
        cls.active_transaction = None
        cls.selection = []
        App.Console = types.SimpleNamespace(
            PrintWarning=cls.warnings.append, PrintMessage=lambda s: None,
            PrintError=cls.warnings.append, PrintLog=lambda s: None)
        App.ParamGet = lambda path: cls.params.setdefault(path, ParamGroup())
        App.Version = lambda: ["1", "1", "4"]
        App.Vector = Vec
        App.ActiveDocument = None
        App.listDocuments = lambda: dict(cls.docs)
        App.getDocument = lambda name: cls.docs[name]
        App.getUserConfigDir = lambda: "/nonexistent"
        App.Units = types.SimpleNamespace(
            listSchemas=lambda i=None: ["Standard (mm, kg, s)"] if i is None else "Standard (mm, kg, s)",
            setSchema=lambda i: None)
        App.getActiveTransaction = lambda: cls.active_transaction
        App.setActiveTransaction = lambda name, _x=True: setattr(cls, "active_transaction", name)
        App.closeActiveTransaction = lambda abort=False: (
            cls.runs.append(("closeTransaction", abort)), setattr(cls, "active_transaction", None))
        App.addDocumentObserver = lambda o: None
        App.removeDocumentObserver = lambda o: None
        Gui.Selection = types.SimpleNamespace(
            getSelectionEx=lambda *a: list(cls.selection),
            getSelection=lambda: [s.Object for s in cls.selection],
            clearSelection=lambda: cls.runs.append(("clearSelection",)),
            addSelection=lambda *a: cls.runs.append(("addSelection",) + a),
            addObserver=lambda o: None, removeObserver=lambda o: None,
            clearPreselection=lambda: None,
            addSelectionGate=lambda gate, mode=0: cls.gates.append(("add", gate)),
            removeSelectionGate=lambda: cls.gates.append(("remove",)),
            isSelected=lambda o, sub="": False)
        Gui.Control = types.SimpleNamespace(
            activeDialog=lambda: cls.dialog_open,
            closeDialog=lambda: cls.runs.append(("closeDialog",)),
            showDialog=lambda p: cls.runs.append(("showDialog", p)),
            activeTaskDialog=lambda: None)
        Gui.Command = types.SimpleNamespace(get=cls._command)
        Gui.listCommands = lambda: list(cls.command_actions)
        Gui.runCommand = lambda name: cls.runs.append(("runCommand", name))
        Gui.getMainWindow = lambda: cls.mw
        Gui.ActiveDocument = None
        Gui.getDocument = lambda name: None
        Gui.updateCommands = lambda: None
        Gui.listWorkbenches = lambda: {}
        Gui.getIcon = lambda name: QtGui.QIcon()

    @classmethod
    def _command(cls, name):
        if name not in cls.command_actions:
            raise KeyError(name)
        acts = cls.command_actions[name]
        return types.SimpleNamespace(
            getAction=lambda: list(acts), isActive=lambda: bool(acts and acts[0].isEnabled()),
            getInfo=lambda: {"pixmap": "", "menuText": name, "toolTip": ""},
            setShortcut=lambda seq: None)

    def setUp(self):
        self.reset_host()
        self.mods["config"]._cfg = copy.deepcopy(self.mods["config"].DEFAULTS)
        self.mods["commands"].pending_feature.update(command=None, sketch=None)
        self.mods["commands"].pending_feature.pop("support", None)
        self.mods["commands"].last_command["name"] = None
        self.mods["commands"].stop_immediate_hide()
        sf = self.mods["selection_filter"]
        sf._manager = None
        self.mods["ribbon"]._sub_cache.update(count=-1, index={})
        if hasattr(self.mods["ribbon"]._sub_cache, "pop"):
            self.mods["ribbon"]._sub_cache.pop("names", None)
        for w in self.mw.findChildren(QtWidgets.QDockWidget):
            w.setParent(None)
            w.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def action(self, name, text=None, enabled=True):
        act = QtGui.QAction(text or name, self.mw)
        act.setObjectName(name)
        act.setEnabled(enabled)
        self.command_actions[name] = [act]
        return act

    def sel(self, obj, subs=("",), doc="Doc"):
        return types.SimpleNamespace(Object=obj, ObjectName=obj.Name, DocumentName=doc,
                                     SubElementNames=list(subs), SubObjects=[])


class HoleTests(Harness):
    def sketch(self, geo_types, construction=(), parent=None, map_mode="FlatFace", support=None):
        sk = FakeObj("Sketch", "Sketcher::SketchObject", parent=parent)
        sk.Document = FakeDoc("Doc", [sk])
        sk.Geometry = [types.SimpleNamespace(TypeId=t) for t in geo_types]
        sk.getConstruction = lambda i: i in construction
        sk.MapMode = map_mode
        sk.AttachmentSupport = support if support is not None else [(FakeObj("Pad"), ("Face1",))]
        return sk

    def test_point_only_sketch_reaches_hole(self):
        cmd = self.mods["commands"]
        hole_ui = importlib.import_module(PKG + ".hole_ui")
        cmd.pending_feature["command"] = "PartDesign_Hole"
        sk = self.sketch(["Part::GeomPoint"])
        with mock.patch.object(hole_ui, "start", return_value=object()) as start:
            self.assertTrue(cmd.continue_pending_feature(sk))
        start.assert_called_once_with(sketch=sk)
        self.assertNotIn(("runCommand", "PartDesign_Hole"), self.runs)

    def test_line_sketch_does_not_reach_hole(self):
        cmd = self.mods["commands"]
        cmd.pending_feature["command"] = "PartDesign_Hole"
        self.assertFalse(cmd.continue_pending_feature(self.sketch(["Part::GeomLineSegment"] * 4)))
        self.assertNotIn(("runCommand", "PartDesign_Hole"), self.runs)
        self.assertTrue(any("circle" in w.lower() for w in self.warnings))

    def test_construction_circle_only_does_not_reach_hole(self):
        cmd = self.mods["commands"]
        cmd.pending_feature["command"] = "PartDesign_Hole"
        sk = self.sketch(["Part::GeomCircle"], construction=(0,))
        self.assertFalse(cmd.continue_pending_feature(sk))

    def test_circle_sketch_reaches_hole(self):  # guard (route changed in tranche 1: NX dialog, not stock)
        cmd = self.mods["commands"]
        hole_ui = importlib.import_module(PKG + ".hole_ui")
        cmd.pending_feature["command"] = "PartDesign_Hole"
        sk = self.sketch(["Part::GeomCircle"])
        with mock.patch.object(hole_ui, "start", return_value=object()) as start:
            self.assertTrue(cmd.continue_pending_feature(sk))
        start.assert_called_once_with(sketch=sk)
        self.assertNotIn(("runCommand", "PartDesign_Hole"), self.runs)

    def test_lost_attachment_to_picked_face_does_not_reach_hole(self):
        cmd = self.mods["commands"]
        cmd.pending_feature["command"] = "PartDesign_Hole"
        cmd.pending_feature["support"] = ("Doc", "Pad", "Face6")
        sk = self.sketch(["Part::GeomCircle"], map_mode="Deactivated", support=[])
        self.assertFalse(cmd.continue_pending_feature(sk))
        self.assertNotIn(("runCommand", "PartDesign_Hole"), self.runs)

    def test_hole_makes_picked_face_body_active_before_new_sketch(self):
        cmd = self.mods["commands"]
        body = FakeObj("Body", "PartDesign::Body")
        other = FakeObj("Body1", "PartDesign::Body")
        pad = FakeObj("Pad", "PartDesign::Pad", derived=("PartDesign::Feature",), parent=body)
        doc = FakeDoc("Doc", [body, other, pad])
        self.docs["Doc"] = doc
        self.App.ActiveDocument = doc
        type(self).selection = [self.sel(pad, ("Face6",))]
        made_active = []
        view = types.SimpleNamespace(getActiveObject=lambda kind: None,
                                     setActiveObject=lambda kind, o: made_active.append(o))
        self.Gui.ActiveDocument = types.SimpleNamespace(ActiveView=view)
        self.Gui.getDocument = lambda name: types.SimpleNamespace(ActiveView=view)
        hole = cmd.SketchFirstFeature("PartDesign_Hole", "Hole", "tip", "PartDesign_Hole")
        # the registered Hole command, however it is built, must do this; use the table entry if present
        hole = getattr(cmd, "HoleFeature", lambda *a: hole)("PartDesign_Hole", "Hole", "tip", "PartDesign_Hole") \
            if hasattr(cmd, "HoleFeature") else hole
        hole.Activated()
        self.assertEqual(made_active, [body])
        self.assertEqual(cmd.pending_feature.get("support"), ("Doc", "Pad", "Face6"))


class ShortcutRepeatTests(Harness):
    def test_f4_is_repeat_not_touch(self):
        table = self.mods["shortcuts"].TABLE
        f4 = [e for e in table if e.keys == "F4"]
        self.assertEqual([e.cmd for e in f4], ["NXStyle_RepeatCommand"])

    def test_nx_modelling_commands_are_repeatable_toggles_are_not(self):
        cmd = self.mods["commands"]
        for name in ("NXStyle_Extrude", "NXStyle_Revolve", "NXStyle_Hole", "NXStyle_Block",
                     "NXStyle_Cylinder", "NXStyle_MoveObject", "NXStyle_EdgeBlend"):
            cmd.remember(name)
            self.assertEqual(cmd.last_command["name"], name, name)
        for name in ("NXStyle_TouchMode", "NXStyle_RepeatCommand", "NXStyle_SnapView",
                     "NXStyle_App_modeling", "NXStyle_ShowHide"):
            cmd.remember(name)
            self.assertEqual(cmd.last_command["name"], "NXStyle_EdgeBlend", name)


class RefsTests(Harness):
    def body_and_feature(self):
        body = FakeObj("Body", "PartDesign::Body")
        feat = FakeObj("Pad", "PartDesign::Pad", derived=("PartDesign::Feature",), parent=body)
        face = types.SimpleNamespace(Surface=types.SimpleNamespace(), Area=10.0,
                                     CenterOfMass=types.SimpleNamespace(distanceToPoint=lambda p: 0.0))
        body.Shape = types.SimpleNamespace(getElement=lambda leaf: face, Faces=[face])
        feat.subs = {"Edge3": object(), "Vertex2": object(), "Face1": face, "Bogus9": None}
        return body, feat

    def test_edge_vertex_and_invalid_picks_stay_as_picked(self):
        refs = self.mods["refs"]
        _body, feat = self.body_and_feature()
        for sub in ("Edge3", "Vertex2", "", "Bogus9"):
            obj, name = refs.stable(feat, sub)
            self.assertIs(obj, feat, sub)
            self.assertEqual(name, sub, sub)

    def test_matching_face_maps_to_body(self):  # guard
        refs = self.mods["refs"]
        body, feat = self.body_and_feature()
        self.assertEqual(refs.stable(feat, "Face1"), (body, "Face1"))


class ConfigTests(Harness):
    def test_wrong_type_values_fall_back_with_warning(self):
        config = self.mods["config"]
        cfg = copy.deepcopy(config.DEFAULTS)
        config._merge(cfg, {"colors": "red", "carbon": None, "edge_width": "wide",
                            "hide_menubar": "yes", "navigation": 7})
        self.assertEqual(cfg["colors"], config.DEFAULTS["colors"])
        self.assertEqual(cfg["carbon"], config.DEFAULTS["carbon"])
        self.assertEqual(cfg["edge_width"], config.DEFAULTS["edge_width"])
        self.assertIs(cfg["hide_menubar"], True)
        self.assertEqual(cfg["navigation"], config.DEFAULTS["navigation"])
        self.assertTrue(self.warnings)

    def test_bad_colour_falls_back_good_values_merge(self):
        config = self.mods["config"]
        cfg = copy.deepcopy(config.DEFAULTS)
        config._merge(cfg, {"colors": {"preselection": "#RGB", "selection": "#00FF00"},
                            "rotate_degrees_per_pixel": 1, "import_preferences": True,
                            "normal_profile": {"config": "/x", "data": "/y"}})
        self.assertEqual(cfg["colors"]["preselection"], config.DEFAULTS["colors"]["preselection"])
        self.assertEqual(cfg["colors"]["selection"], "#00FF00")
        self.assertEqual(cfg["rotate_degrees_per_pixel"], 1)
        self.assertIs(cfg["import_preferences"], True)
        self.assertEqual(cfg["normal_profile"], {"config": "/x", "data": "/y"})

    def test_packed_rejects_short_hex_and_apply_falls_back(self):
        prefs = self.mods["prefs"]
        with self.assertRaises(ValueError):
            prefs.packed("#RGB")
        cfg = copy.deepcopy(self.mods["config"].DEFAULTS)
        cfg["colors"] = {"preselection": "red", "selection": "#00FF00", "body": None, "edges": "#111111"}
        prefs.apply(cfg)  # must not throw: bad colours fall back to the defaults
        view = self.params[prefs.VIEW]
        self.assertEqual(view.values["HighlightColor"], prefs.packed("#FF2020"))
        self.assertEqual(view.values["SelectionColor"], prefs.packed("#00FF00"))


class FinderTests(Harness):
    def test_enter_runs_best_title_match_not_first_metadata_hit(self):
        finder_mod = self.mods["finder"]
        ribbon = types.SimpleNamespace(locations={}, labels={})
        finder = finder_mod.CommandFinder(ribbon, self.mw)
        self.addCleanup(finder.deleteLater)
        rows = [("Aaa_Other", "Other", "Other", "Pad tools"), ("Zzz_Pad", "Pad", "Pad", "Modeling")]
        for name, title, native, where in rows:
            item = QtGui.QStandardItem(f"{title}  {native}  {name}  {where}  ")
            item.setData(name, finder_mod.ROLE_CMD)
            item.setData(title, finder_mod.ROLE_TITLE)
            item.setData(native, finder_mod.ROLE_NATIVE)
            item.setData(where, finder_mod.ROLE_LOCATION)
            finder.model.appendRow(item)
            self.action(name)
        finder._dirty = False
        ran = []
        finder._run = ran.append
        finder.setText("pad")
        finder._return()
        self.assertEqual(ran, ["Zzz_Pad"])


class GateTests(Harness):
    def test_push_during_foreign_dialog_defers_until_it_closes(self):
        sf = self.mods["selection_filter"]
        manager = sf.manager()
        type(self).dialog_open = True
        token = manager.push(sf.Layer("Collector", kinds=("face",)))
        self.assertEqual(self.gates, [])  # FreeCAD's gate is left alone
        type(self).dialog_open = False
        manager.sync()
        self.assertEqual([g[0] for g in self.gates], ["add"])
        manager.pop(token)

    def test_pop_with_dialog_still_open_defers_global_gate(self):
        sf = self.mods["selection_filter"]
        manager = sf.manager()
        manager.global_kind = "face"
        token = manager.push(sf.Layer("Collector", kinds=("edge",)), own_dialog=True) \
            if "own_dialog" in sf.GateManager.push.__code__.co_varnames else manager.push(
                sf.Layer("Collector", kinds=("edge",)))
        self.gates.clear()
        type(self).dialog_open = True  # a dialog remains underneath / is still closing
        manager.pop(token)
        self.assertEqual(self.gates, [])
        type(self).dialog_open = False
        manager.sync()
        self.assertEqual([g[0] for g in self.gates], ["add"])


class EscTests(Harness):
    def key(self, kind=QtCore.QEvent.KeyPress):
        return QtGui.QKeyEvent(kind, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier)

    def test_esc_in_outside_text_field_does_not_cancel_primitive(self):
        prim = self.mods["primitive_ui"]
        panel = types.SimpleNamespace(open=True, form=QtWidgets.QWidget(self.mw), cancel=lambda: None)
        filt = prim._EscFilter(panel)
        outside = QtWidgets.QLineEdit(self.mw)
        self.assertFalse(filt.eventFilter(outside, self.key()))
        inside = QtWidgets.QLineEdit(panel.form)
        self.assertTrue(filt.eventFilter(inside, self.key()))

    def test_esc_in_finder_does_not_cancel_controller(self):
        ctl_mod = self.mods["controller"]
        ctl = ctl_mod.Controller()
        anchor = QtWidgets.QWidget(self.mw)
        ctl.session = types.SimpleNamespace(stage="parameterize", swapping=False, filtered=[],
                                            anchor=anchor, box=None)
        finder = QtWidgets.QLineEdit(self.mw)
        finder.setObjectName("NXCommandFinder")
        # Esc queues the cancel on the event loop: run it here, or it fires in a later test's loop
        with mock.patch.object(ctl, "cancel") as cancel:
            filt = ctl_mod._CancelFilter(ctl)
            self.assertFalse(filt.eventFilter(finder, self.key()))
            self.assertTrue(filt.eventFilter(anchor, self.key()))
            self.app.processEvents()
        cancel.assert_called_once()

    def test_dialog_button_is_scoped_to_the_panel(self):
        prim = self.mods["primitive_ui"]
        dock = QtWidgets.QDockWidget("Tasks", self.mw)
        dock.setObjectName("Tasks")
        host = QtWidgets.QWidget(dock)
        lay = QtWidgets.QVBoxLayout(host)
        foreign = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok, host)
        own_host = QtWidgets.QWidget(host)
        form = QtWidgets.QWidget(own_host)
        own = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok, own_host)
        lay.addWidget(foreign)
        lay.addWidget(own_host)
        dock.setWidget(host)
        self.mw.addDockWidget(QtCore.Qt.LeftDockWidgetArea, dock)
        dock.show()
        got = prim._dialog_button(QtWidgets.QDialogButtonBox.Ok, form)
        self.assertIs(got, own.button(QtWidgets.QDialogButtonBox.Ok))


class TransactionOwnershipTests(Harness):
    def primitive_panel(self):
        prim = self.mods["primitive_ui"]
        panel = object.__new__(prim.PrimitivePanel)
        panel.open, panel.timer, panel.esc, panel.token = True, None, None, None
        panel.doc = FakeDoc("Doc")
        panel.selection, panel.visibility = [], {}
        panel.name, panel.command, panel.mode = "Block", "Block", "none"
        panel.feature_name = panel.body_name = panel.boolean_name = None
        panel.error, panel.warnings, panel.undo_names = None, [], []
        panel.type = types.SimpleNamespace(currentText=lambda: "Origin and Edge Lengths")
        panel.target = None
        panel.edit = False
        panel.form = QtWidgets.QWidget(self.mw)
        return panel

    def test_primitive_cancel_leaves_foreign_transaction(self):
        panel = self.primitive_panel()
        panel.transaction = "Block"
        type(self).active_transaction = "Foreign"
        panel._end("cancelled", abort=True)
        self.assertEqual(self.active_transaction, "Foreign")
        self.assertNotIn(("closeTransaction", True), self.runs)

    def test_primitive_commit_leaves_foreign_transaction(self):
        panel = self.primitive_panel()
        panel.transaction = "Block"
        panel.values = lambda: {"type": "x", "dims": {}}
        panel.vector = panel.reverse = None
        panel.committed = []
        type(self).active_transaction = "Foreign"
        self.assertFalse(panel._commit())
        self.assertEqual(self.active_transaction, "Foreign")

    def test_move_reset_leaves_foreign_transaction(self):
        move = self.mods["move_ui"]
        panel = object.__new__(move.MovePanel)
        panel.previewed, panel.copies, panel.name = True, [], move.NAME
        panel.doc = FakeDoc("Doc")
        panel.transaction = move.NAME
        type(self).active_transaction = "Foreign"
        with self.assertRaises(Exception):
            panel._reset()
        self.assertEqual(self.active_transaction, "Foreign")

    def test_controller_abort_leaves_foreign_transaction(self):
        ctl_mod = self.mods["controller"]
        ctl = ctl_mod.Controller()
        ctl.session = types.SimpleNamespace(doc=FakeDoc("Doc"), error=None, transaction="Extrude",
                                            adapter=types.SimpleNamespace(name="Extrude"), edit=False)
        type(self).active_transaction = "Foreign"
        ctl._abort()
        self.assertEqual(self.active_transaction, "Foreign")


class ControllerCancelSelectionTests(Harness):
    def test_cancel_keeps_fresh_pick(self):
        ctl_mod = self.mods["controller"]
        ctl = ctl_mod.Controller()
        doc = FakeDoc("Doc")
        self.docs["Doc"] = doc
        sketch = FakeObj("Sketch", "Sketcher::SketchObject")
        fresh = FakeObj("Body", "PartDesign::Body")
        type(self).selection = [self.sel(fresh, ("Face1",))]
        ctl.session = types.SimpleNamespace(
            doc=doc, stage="parameterize", edges=["Edge1"], sketch=sketch, visibility={},
            selection=[], active_body=None, gate_kind=None, box=None, anchor=None, filtered=[],
            adapter=types.SimpleNamespace(name="Extrude"), edit=False, mode="unite",
            feature_name=None, result_body=None, error=None, warnings=[], undo_names=[],
            feature=lambda: None)
        ctl._end("cancelled")
        self.assertNotIn(("clearSelection",), self.runs)


class NavigationTests(Harness):
    def mouse(self):
        nav = self.mods["navigation"]
        m = nav.NxMouse.__new__(nav.NxMouse)
        QtCore.QObject.__init__(m)
        m.widget = QtWidgets.QWidget(self.mw)
        m.view = types.SimpleNamespace()
        m.cfg = {}
        m.mode = None
        m.mb2 = m.extra_lmb = m.extra_rmb = m.rmb_pending = m.lmb_pending = False
        m.swallow_release = None
        m.moved = m.hold_used = False
        m.armed = None
        m.hover_timer = m.hold_timer = m.lmb_timer = m.radial_timer = types.SimpleNamespace(stop=lambda: None, start=lambda *a: None)
        m.owns_mouse = lambda: True
        m.replayed = []
        m.replay = lambda kind, button, p: m.replayed.append((kind, button))
        return m

    def ev(self, kind, button):
        return QtGui.QMouseEvent(kind, QtCore.QPointF(10, 10), QtCore.QPointF(10, 10),
                                 button, button, QtCore.Qt.NoModifier)

    def test_left_double_click_flushes_held_press_first(self):
        m = self.mouse()
        m.lmb_pending, m.lmb_pos = True, QtCore.QPoint(10, 10)
        consumed = m._handle(QtCore.QEvent.MouseButtonDblClick, self.ev(QtCore.QEvent.MouseButtonDblClick,
                                                                        QtCore.Qt.LeftButton))
        self.assertFalse(consumed)
        self.assertEqual(m.replayed, [(QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton)])
        self.assertFalse(m.lmb_pending)

    def test_mb2_double_click_accepts_once(self):
        m = self.mouse()
        accepts = []
        m._mb2_click = lambda: accepts.append(1)
        m.read_orbit = lambda: None
        for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease,
                     QtCore.QEvent.MouseButtonDblClick, QtCore.QEvent.MouseButtonRelease):
            m._handle(kind, self.ev(kind, QtCore.Qt.MiddleButton))
        self.assertEqual(len(accepts), 1)

    def test_focus_loss_resets_gesture_state(self):  # LC-UI-07
        m = self.mouse()
        m.swallow_release, m.extra_lmb, m.rmb_pending = QtCore.Qt.LeftButton, True, True
        m.eventFilter(m.widget, QtGui.QFocusEvent(QtCore.QEvent.FocusOut))
        self.assertIsNone(m.swallow_release)
        self.assertFalse(m.extra_lmb)
        self.assertFalse(m.rmb_pending)


class ShellTests(Harness):
    def shell(self):
        shell_mod = self.mods["shell"]
        sh = shell_mod.Shell.__new__(shell_mod.Shell)
        QtCore.QObject.__init__(sh)
        sh.cfg = {"new_part_datum": True}
        sh.current_app = {"id": "modeling"}
        sh._known_docs, sh._waiting_docs = set(), {}
        sh.mw = self.mw
        return sh

    def new_doc(self, name="New"):
        doc = FakeDoc(name)
        self.docs[name] = doc
        self.App.ActiveDocument = doc
        view = object()
        self.Gui.getDocument = lambda n: types.SimpleNamespace(
            mdiViewsOfType=lambda kind: [view], ActiveView=view, Document=doc)
        return doc

    def test_programmatic_empty_document_is_not_templated(self):
        sh = self.shell()
        self.new_doc()
        sh._new_part_template()
        self.assertNotIn(("runCommand", "PartDesign_Body"), self.runs)

    def test_expected_new_document_is_templated(self):  # guard
        sh = self.shell()
        self.new_doc()
        if hasattr(sh, "_expect_new_document"):
            sh._expect_new_document()
        sh._new_part_template()
        self.assertIn(("runCommand", "PartDesign_Body"), self.runs)

    def test_history_respects_recent_files_count(self):
        sh = self.shell()
        lst = QtWidgets.QListWidget(self.mw)
        sh.history_dock = types.SimpleNamespace(widget=lambda: lst)
        group = self.App.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")
        group.values["RecentFiles"] = 2
        for i in range(6):
            group.values[f"MRU{i}"] = f"/tmp/part{i}.FCStd"
        sh._fill_history()
        self.assertEqual(lst.count(), 2)

    def test_application_switch_refused_during_dialog(self):  # LC-UI-07
        sh = self.shell()
        sh.apps = [{"id": "modeling", "title": "Modeling", "workbench": "PartDesignWorkbench"}]
        sh._app = lambda app_id: sh.apps[0]
        switched = []
        sh._switch_application = switched.append
        type(self).dialog_open = True
        sh.switch_application("modeling")
        self.assertEqual(switched, [])


class RibbonTests(Harness):
    def test_dropdown_syncs_enabled_state(self):
        ribbon = self.mods["ribbon"]
        self.action("Test_On", "On", enabled=True)
        self.action("Test_Off", "Off", enabled=False)
        ran = []
        button = ribbon.DropdownButton("Group", [("Test_On", "On"), ("Test_Off", "Off")],
                                       "small", self.mw, on_run=ran.append)
        self.addCleanup(button.deleteLater)
        button.menu().aboutToShow.emit()
        items = {a.data(): a for a in button.menu().actions()}
        self.assertTrue(items["Test_On"].isEnabled())
        self.assertFalse(items["Test_Off"].isEnabled())
        items["Test_Off"].trigger()
        self.assertEqual(ran, [])

    def test_sub_action_cache_keys_on_names_not_count(self):
        ribbon = self.mods["ribbon"]
        group = self.action("GroupA")
        sub = QtGui.QAction("Sub", self.mw)
        sub.setObjectName("SubA")
        self.command_actions["GroupA"] = [group, sub]
        self.assertIs(ribbon.sub_actions()["SubA"], sub)
        group2 = self.action("GroupB")
        sub2 = QtGui.QAction("Sub", self.mw)
        sub2.setObjectName("SubB")
        type(self).command_actions = {"GroupB": [group2, sub2]}  # same count, different commands
        index = ribbon.sub_actions()
        self.assertIs(index.get("SubB"), sub2)
        self.assertNotIn("SubA", index)


class CommandFixTests(Harness):
    def test_suppress_groups_by_document(self):
        cmd = self.mods["commands"]
        feats = []
        for doc_name in ("DocA", "DocB"):
            f = FakeObj("Pad" + doc_name, "PartDesign::Pad")
            f.PropertiesList = ["Suppressed"]
            f.Suppressed = False
            f.Document = FakeDoc(doc_name, [f])
            feats.append(f)
        type(self).selection = [self.sel(f, doc=f.Document.Name) for f in feats]
        cmd.ToggleSuppress().Activated()
        self.assertTrue(all(f.Suppressed for f in feats))
        for f in feats:
            self.assertEqual(f.Document.recomputes, 1)
            self.assertIn(("open", "Suppress"), f.Document.transactions)
            self.assertIn(("commit", None), f.Document.transactions)

    def test_expressions_name_clash_and_transaction_abort(self):
        cmd = self.mods["commands"]
        part = FakeObj("Expressions", "Part::Feature")
        doc = FakeDoc("Doc", [part])
        self.App.ActiveDocument = doc
        created = []

        def add_object(type_id, name):
            sheet = FakeObj(name, type_id)
            sheet.Document = doc
            sheet.set = lambda cell, value: (_ for _ in ()).throw(RuntimeError("boom"))
            created.append(sheet)
            doc.Objects.append(sheet)
            return sheet

        doc.addObject = add_object
        sys.modules["Spreadsheet"] = types.ModuleType("Spreadsheet")
        self.addCleanup(lambda: sys.modules.pop("Spreadsheet", None))
        with self.assertRaises(RuntimeError):
            cmd.Expressions().Activated()
        self.assertEqual(created[0].TypeId, "Spreadsheet::Sheet")
        self.assertNotEqual(created[0].Name, "Expressions")
        self.assertEqual(doc.aborts, 1)

    def test_immediate_hide_stops_at_document_switch(self):
        cmd = self.mods["commands"]
        doc1, doc2 = FakeDoc("Doc1"), FakeDoc("Doc2")
        obj = FakeObj("Box")
        doc2.Objects = [obj]
        obj.Document = doc2
        type(self).docs = {"Doc1": doc1, "Doc2": doc2}
        cmd.immediate_hide.active = True
        cmd.immediate_hide.doc = "Doc1"
        cmd.immediate_hide.addSelection("Doc2", "Box", "")
        self.assertTrue(obj.ViewObject.Visibility)
        self.assertFalse(cmd.immediate_hide.active)


class PrimitiveCoreTests(Harness):
    def test_nan_and_infinite_dimensions_refused(self):
        pc = self.mods["primitive_core"]
        bad = [("Cone", {"baseDiameter": math.nan, "topDiameter": 0, "height": 1}),
               ("Cone", {"baseDiameter": math.inf, "topDiameter": 0, "height": 1}),
               ("Cylinder", {"diameter": 10, "height": math.inf}),
               ("Sphere", {"diameter": math.nan})]
        for command, dims in bad:
            with self.subTest(command=command, dims=dims), self.assertRaises(pc.CommandError):
                pc.check_dimensions(command, dims)
        with self.assertRaises(pc.CommandError):
            pc.block_box("Origin and Edge Lengths", (0, 0, 0),
                         {"length": math.inf, "width": 1, "height": 1})


class PreciseInputTests(Harness):
    def test_drop_and_paste_mark_field_typed(self):
        precise = self.mods["precise_input"]
        field = QtWidgets.QWidget(self.mw)
        filt = precise.PreciseInput()
        with mock.patch.object(precise, "field_of", return_value=field):
            filt.eventFilter(field, QtCore.QEvent(QtCore.QEvent.Drop))
            self.assertTrue(field.property(precise.TYPED))
            field.setProperty(precise.TYPED, False)
            paste = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_V, QtCore.Qt.ControlModifier)
            filt.eventFilter(field, paste)
            self.assertTrue(field.property(precise.TYPED))


class LeakTests(Harness):
    def test_quickpick_menu_deletes_on_close(self):
        qp = self.mods["quickpick"]
        menu = qp.QuickPick([{"label": "Face1", "ok": True, "reason": ""}], self.mw)
        self.assertTrue(menu.testAttribute(QtCore.Qt.WA_DeleteOnClose))
        menu.deleteLater()

    def test_curve_rule_unregisters_listener(self):
        sf = self.mods["selection_filter"]
        manager = sf.manager()
        before = len(manager.rule_listeners)
        rule = sf.CurveRule(self.mw)
        self.assertEqual(len(manager.rule_listeners), before + 1)
        rule.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertEqual(len(manager.rule_listeners), before)


class NavigatorTests(Harness):
    def tree(self):
        tree = QtWidgets.QTreeWidget(self.mw)
        tree.setColumnCount(3)
        tops = {}
        for doc_name in ("Doc1", "Doc2"):
            top = QtWidgets.QTreeWidgetItem(tree, ["Same label", "", doc_name])
            child = QtWidgets.QTreeWidgetItem(top, ["Pad", "", "Pad"])
            child.setToolTip(0, "original tip")
            tops[doc_name] = (top, child)
        return tree, tops

    def test_decorate_right_document_and_clear_previous(self):
        nav = self.mods["navigator_status"]
        tree, tops = self.tree()
        type(self).docs = {"Doc1": FakeDoc("Doc1"), "Doc2": FakeDoc("Doc2")}
        for doc in self.docs.values():
            doc.Label = "Same label"
        strip = nav.NavigatorStatus(self.mw)
        with mock.patch.object(nav, "model_tree", return_value=tree):
            strip.decorate({"doc": "Doc2", "suppressed": [("Pad", "Pad")], "errors": []})
            self.assertFalse(tops["Doc1"][1].font(0).strikeOut())
            self.assertTrue(tops["Doc2"][1].font(0).strikeOut())
            strip.decorate({"doc": "Doc1", "suppressed": [], "errors": []})
            self.assertFalse(tops["Doc2"][1].font(0).strikeOut())
            self.assertEqual(tops["Doc2"][1].toolTip(0), "original tip")


class LowerConfidenceTests(Harness):
    def test_typed_guard_clears_typed_on_abort(self):  # LC-UI-01
        guard = self.mods["sketch_typed"].TypedGuard()
        guard.typed = [(10.0, False)]
        guard.open_name = "Add sketch line"
        guard.slotAbortTransaction(FakeDoc("Doc"))
        self.assertEqual(guard.typed, [])

    def test_profile_negative_length_and_radius(self):  # LC-UI-03
        core = self.mods["sketch_core"]
        shown, point = core.profile_point(("length", "angle"), {"length": -10, "angle": 30},
                                          (0, 0), start=(0, 0))
        self.assertEqual(shown["length"], 10)
        self.assertAlmostEqual(shown["angle"], 210)
        self.assertAlmostEqual(point[0], -10 * math.cos(math.radians(30)))
        specs = core.profile_constraints(("length", "angle"), {"length": -10, "angle": 0}, 0, 1, 2)
        self.assertIn(("Distance", 0, 10), specs)
        self.assertIn(("Horizontal", 0), specs)
        shown, _point = core.profile_point(("radius", "sweep"), {"radius": -5, "sweep": 90},
                                           (0, 0), start=(0, 0), direction=(1, 0))
        self.assertEqual(shown["radius"], 5)

    def test_body_plan_dedupes_and_refuses_non_body_boolean_tool(self):  # LC-UI-04
        move = self.mods["move_ui"]
        body = FakeObj("Body", "PartDesign::Body")
        base_src = FakeObj("Base", "Part::Feature")
        fb1 = FakeObj("FeatureBase", "PartDesign::FeatureBase", derived=("PartDesign::FeatureBase",))
        fb2 = FakeObj("FeatureBase1", "PartDesign::FeatureBase", derived=("PartDesign::FeatureBase",))
        for fb in (fb1, fb2):
            fb.PropertiesList = []
        body.Group = [fb1, fb2]
        body.BaseFeature = base_src
        body.Origin = None
        plan = move.body_plan(body)
        self.assertEqual(plan, [(base_src, "source")])
        boolean = FakeObj("Boolean", "PartDesign::Boolean", derived=("PartDesign::Boolean",))
        boolean.PropertiesList = []
        tool = FakeObj("Tool", "Part::Feature")
        boolean.Group = [tool]
        body.Group = [boolean]
        self.assertIsInstance(move.body_plan(body), str)

    def test_titleblock_density_quantity_and_abort(self):  # LC-UI-05
        tb = self.mods["titleblock_ui"]
        rho = types.SimpleNamespace(Value=7.85, getValueAs=lambda unit: 7850.0)
        mat = types.SimpleNamespace(Name="Steel", getPhysicalValue=lambda key: rho)
        obj = FakeObj("Pad")
        obj.ShapeMaterial = mat
        obj.Shape = types.SimpleNamespace(Volume=1000.0)
        obj.InListRecursive = []
        name, mass = tb.material_and_mass([obj])
        self.assertEqual(name, "Steel")
        self.assertEqual(mass, "0.008 kg")
        doc = FakeDoc("Doc")
        page = types.SimpleNamespace(Document=doc)
        panel = object.__new__(tb.TitleBlockPanel)
        panel.page, panel.edits, panel.template, panel.rows = page, {}, None, None
        panel.revisions = types.SimpleNamespace(isChecked=lambda: False)
        with mock.patch.object(tb, "apply", side_effect=RuntimeError("boom")):
            self.assertFalse(panel.accept())
        self.assertEqual(doc.aborts, 1)

    def test_icon_binding_follows_rebind(self):  # LC-UI-06
        icon_theme = self.mods["icon_theme"]
        act = QtGui.QAction("Pad", self.mw)
        pix = QtGui.QPixmap(16, 16)
        pix.fill(QtGui.QColor("magenta"))
        act.setIcon(QtGui.QIcon(pix))
        self.mods["config"]._cfg = {"icon_theme": "nx"}
        icon_theme.bind(act, "PartDesign_Pad")
        first = act.icon().cacheKey()
        icon_theme.bind(act, "PartDesign_Pocket")
        self.assertEqual(icon_theme.binding_of(act).command, "PartDesign_Pocket")
        self.assertNotEqual(act.icon().cacheKey(), first)


if __name__ == "__main__":
    unittest.main()
