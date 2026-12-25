# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tranche 8 PMI breadth dialogs and click placement, real offscreen Qt, FreeCAD host stubbed.
Falsifies on the tranche 7 tree: the panels and PlacementSession did not exist."""
import importlib
import math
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
PKG = "_nxstyle_pmi_breadth_qt"


class Vector:
    def __init__(self, *args):
        if len(args) == 1 and hasattr(args[0], "x"):
            args = (args[0].x, args[0].y, args[0].z)
        self.x, self.y, self.z = (list(args) + [0.0, 0.0, 0.0])[:3]

    def __iter__(self):
        return iter((self.x, self.y, self.z))

    @property
    def Length(self):
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)

    def __add__(self, other):
        return Vector(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other):
        return Vector(self.x - other.x, self.y - other.y, self.z - other.z)


class FakeDoc:
    Label = "Part"
    Objects = []

    def getObject(self, name):
        return None


@unittest.skipIf(QtCore is None, "PySide6 required for PMI breadth dialog checks")
class Harness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        wrapper = types.ModuleType("PySide")
        wrapper.QtCore, wrapper.QtGui, wrapper.QtWidgets = QtCore, QtGui, QtWidgets
        app = types.ModuleType("FreeCAD")
        app.Vector = Vector
        app.GuiUp = False
        app.ActiveDocument = FakeDoc()
        gui = types.ModuleType("FreeCADGui")
        gui.Control = types.SimpleNamespace(activeDialog=lambda: False, closeDialog=lambda: None)
        gui.Selection = types.SimpleNamespace(clearSelection=lambda: None)
        cls.host = mock.patch.dict(sys.modules, {
            PKG: package, "PySide": wrapper, "FreeCAD": app, "FreeCADGui": gui})
        cls.host.start()
        cls.ui = importlib.import_module(PKG + ".pmi_ui")
        cls.ui.refs.selection_refs = lambda: []       # nothing picked: panels still build

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def panel(self, cls):
        p = cls()
        self.addCleanup(p.form.deleteLater)
        return p

    def test_new_panels_values(self):
        target = self.panel(self.ui.DatumTargetPanel)
        target.target_type.setCurrentText("Area")
        target.size.setValue(8.0)
        target.movable.setChecked(True)
        self.assertEqual(target.values()["TargetType"], "Area")
        self.assertEqual(target.values()["TargetSize"], 8.0)
        self.assertTrue(target.values()["Movable"])

        surf = self.panel(self.ui.SurfaceTexturePanel)
        surf.value.setValue(0.8)
        surf.lay.setCurrentText("X")
        self.assertEqual((surf.values()["Value"], surf.values()["Lay"]), (0.8, "X"))

        weld = self.panel(self.ui.WeldPanel)
        weld.size.setValue(5.0)
        weld.length.setValue(50.0)
        weld.pitch.setValue(100.0)
        self.assertEqual(weld.values()["WeldType"], "Fillet")
        self.assertEqual(weld.values()["WeldPitch"], 100.0)

        edge = self.panel(self.ui.EdgeConditionPanel)
        edge.condition.setCurrentText("Chamfer")
        edge.size_max.setValue(0.5)
        self.assertEqual(edge.values()["Condition"], "Chamfer")

    def test_angular_and_coordinate_panels(self):
        ang = self.panel(self.ui.AngularPanel)
        self.assertEqual(ang.values()["DimensionType"], "Angle")
        coord = self.panel(self.ui.CoordinatePanel)
        coord.axis.setCurrentText("Y")
        coord.origin.setText("A")
        self.assertEqual(coord.values()["DimensionType"], "Coordinate")
        self.assertEqual((coord.values()["Axis"], coord.values()["Origin"]), ("Y", "A"))

    def test_frame_panel_modifiers_and_translation(self):
        frame = self.panel(self.ui.FramePanel)
        frame.frame_modifiers["Projected Zone"].setChecked(True)
        frame.frame_modifiers["Free State"].setChecked(True)
        frame.projected_height.setText("12")
        frame.datums[0][0].setText("A")
        frame.datums[1][0].setText("B")
        frame.datums[1][1].setCurrentText("MMC")
        frame.datums[1][2].setChecked(True)
        values = frame.values()
        self.assertEqual(values["FrameModifiers"], ["Projected Zone", "Free State"])
        self.assertEqual(values["ProjectedHeight"], 12.0)
        self.assertEqual(values["DatumReferences"], ["A", "B(M)(T)"])
        self.assertEqual(self.ui.parse_datum("B(M)(T)"), ["B", "MMC", "T"])

    def test_datum_target_takes_the_clicked_point_and_typed_coordinates(self):
        gui = sys.modules["FreeCADGui"]
        clicked = [types.SimpleNamespace(PickedPoints=[Vector(12, 7, 0)])]
        with mock.patch.object(self.ui.refs, "selection_refs", return_value=[("plate", "Face1")]), \
                mock.patch.object(self.ui.refs, "describe", return_value="Plate:Face1"), \
                mock.patch.object(gui.Selection, "getSelectionEx", create=True,
                                  return_value=clicked):
            target = self.panel(self.ui.DatumTargetPanel)
        self.assertEqual(tuple(target.values()["TargetLocation"]), (12, 7, 0))
        target.location[0].setValue(40.0)
        self.assertEqual(tuple(target.values()["TargetLocation"]), (40, 7, 0))
        self.assertTrue(target.values()["TargetLocated"])
        with mock.patch.object(self.ui, "target_problem", return_value="off the face"), \
                mock.patch.object(self.ui.QtWidgets.QMessageBox, "information") as told:
            self.assertFalse(target.accept())
        told.assert_called_once()

    def test_coordinate_axis_updates_the_nominal_preview(self):
        def measure(panel, _shapes):
            axis = getattr(panel, "axis", None)
            return axis.currentText() if axis is not None else "X"

        with mock.patch.object(self.ui.CoordinatePanel, "measure", measure):
            coord = self.panel(self.ui.CoordinatePanel)
            coord.axis.setCurrentText("Z")
            self.assertEqual(coord.nominal.text(), "Z")

    def test_label_drag_is_one_transaction(self):
        doc = mock.Mock()
        obj = types.SimpleNamespace(Anchor=Vector(0, 0, 0), LabelOffset=Vector(-30, 0, 20),
                                    Views=[], Document=doc)
        session = self.ui.PlacementSession(obj)
        session.press(Vector(5, 0, 5))
        session.move(Vector(6, 0, 6))
        session.release()
        self.assertEqual([c[0] for c in doc.method_calls],
                         ["openTransaction", "commitTransaction"])
        doc.reset_mock()
        session = self.ui.PlacementSession(obj)
        session.press(Vector(9, 0, 9))
        session.cancel()
        self.assertEqual([c[0] for c in doc.method_calls],
                         ["openTransaction", "abortTransaction"])
        doc.reset_mock()
        self.ui.PlacementSession(obj).cancel()          # Esc before any click: nothing to undo
        self.assertEqual(doc.method_calls, [])

    def test_place_at_click_is_offered(self):
        for cls in (self.ui.DimensionPanel, self.ui.FramePanel, self.ui.DatumTargetPanel):
            self.assertTrue(self.panel(cls).place_at_click.isChecked())

    def test_placement_session_press_drag_release_and_cancel(self):
        obj = types.SimpleNamespace(Anchor=Vector(10, 5, 10), LabelOffset=Vector(-30, 0, 20),
                                    Views=[])
        session = self.ui.PlacementSession(obj)
        session.press(Vector(30, 99, 25))          # Front plane: Y projected away
        self.assertEqual(tuple(obj.LabelOffset), (20.0, 0.0, 15.0))
        session.move(Vector(35, 0, 20))            # drag
        self.assertEqual(tuple(obj.LabelOffset), (25.0, 0.0, 10.0))
        session.release(Vector(35, 0, 20))
        self.assertTrue(session.done)
        session.move(Vector(0, 0, 0))              # after release, moves do nothing
        self.assertEqual(tuple(obj.LabelOffset), (25.0, 0.0, 10.0))

        obj2 = types.SimpleNamespace(Anchor=Vector(0, 0, 0), LabelOffset=Vector(-30, 0, 20), Views=[])
        session2 = self.ui.PlacementSession(obj2)
        session2.press(Vector(5, 0, 5))
        session2.cancel()                          # Esc: back to the column row
        self.assertEqual(tuple(obj2.LabelOffset), (-30.0, 0.0, 20.0))


if __name__ == "__main__":
    unittest.main()
