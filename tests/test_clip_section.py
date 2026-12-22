# SPDX-License-Identifier: LGPL-2.1-or-later
"""apply_clip_section / clear_clip_section against a view that behaves as FreeCAD's
View3DInventorViewer::toggleClippingPlane: toggle 1 is ignored while a plane exists."""
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_clip_section"


class View:
    plane = None

    def hasClippingPlane(self):
        return self.plane is not None

    def toggleClippingPlane(self, toggle, before_editing, no_manip, placement=None):
        if self.plane is not None:
            if toggle <= 0:
                self.plane = None
        elif toggle != 0:
            self.plane = placement


class ClipSection(unittest.TestCase):
    def setUp(self):
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        app = mock.MagicMock(name="FreeCAD")
        app.Matrix = lambda *values: values
        app.Placement = lambda matrix: matrix
        stubs = {PKG: package, "FreeCAD": app, "FreeCADGui": mock.MagicMock(),
                 PKG + ".config": mock.MagicMock(), PKG + ".prefs": mock.MagicMock()}
        patcher = mock.patch.dict(sys.modules, stubs)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.commands = importlib.import_module(PKG + ".commands")
        self.doc = mock.MagicMock()
        app.ActiveDocument = self.doc
        app.listDocuments.return_value = {"part": self.doc}
        self.view = View()
        for target, value in (("_view3d", lambda: self.view),
                              ("_section_shapes", lambda *_: (object(), object()))):
            p = mock.patch.object(self.commands, target, value)
            p.start()
            self.addCleanup(p.stop)

    def test_a_second_apply_moves_the_clipping_plane(self):
        apply = self.commands.apply_clip_section
        apply((0, 0, 1), (0, 0, 1))
        first = self.view.plane
        apply((0, 0, 9), (0, 0, 1))
        self.assertNotEqual(self.view.plane, first)
        self.assertEqual(self.view.plane[11], 9)

    def test_cap_and_curves_are_added_and_removed_in_transactions(self):
        self.doc.getObject.return_value = None
        self.commands.apply_clip_section((0, 0, 1), (0, 0, 1))
        names = [c[0] for c in self.doc.method_calls]
        self.assertLess(names.index("openTransaction"), names.index("addObject"))
        self.assertIn("commitTransaction", names[names.index("addObject"):])
        self.doc.reset_mock()
        self.doc.getObject.return_value = object()
        self.commands.clear_clip_section()
        self.assertIsNone(self.view.plane)
        self.assertEqual([c[0] for c in self.doc.method_calls if c[0] != "getObject"],
                         ["openTransaction", "removeObject", "removeObject",
                          "commitTransaction", "recompute"])


if __name__ == "__main__":
    unittest.main()
