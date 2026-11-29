# SPDX-License-Identifier: LGPL-2.1-or-later
"""Which opened documents get rebuilt so their model is on screen (no FreeCAD needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "NXStyle"))
from nxstyle import open_core as oc  # noqa: E402


class _Shape:
    def __init__(self, null):
        self._null = null

    def isNull(self):
        return self._null


class _Obj:
    def __init__(self, type_id, null=None):
        self.TypeId = type_id
        if null is not None:
            self.Shape = _Shape(null)


class _Doc:
    def __init__(self, filename, objects):
        self.FileName = filename
        self.Objects = list(objects)


class RebuildOnOpen(unittest.TestCase):
    def test_document_xml_only_file_is_rebuilt(self):
        # the measured case: every feature null after load, Bodies and Parts around them
        doc = _Doc("C:/x/enclosure.FCStd", [
            _Obj("App::Part"), _Obj("PartDesign::Body", null=True), _Obj("Part::Cut", null=True),
            _Obj("PartDesign::Pad", null=True), _Obj("Spreadsheet::Sheet"), _Obj("TechDraw::DrawPage")])
        self.assertTrue(oc.needs_rebuild_on_open(doc))

    def test_file_freecad_saved_is_left_alone(self):
        # FreeCAD caches every feature's shape: one real shape means the file carried them
        doc = _Doc("C:/x/part.FCStd", [_Obj("Part::Box", null=False), _Obj("Part::Cut", null=True)])
        self.assertFalse(oc.needs_rebuild_on_open(doc))

    def test_new_document_is_left_alone(self):
        self.assertFalse(oc.needs_rebuild_on_open(_Doc("", [_Obj("Part::Box", null=True)])))

    def test_document_without_geometry_features_is_left_alone(self):
        doc = _Doc("C:/x/sheet.FCStd", [_Obj("Spreadsheet::Sheet"), _Obj("App::Part"),
                                        _Obj("PartDesign::Body", null=True)])
        self.assertFalse(oc.needs_rebuild_on_open(doc))

    def test_body_alone_is_not_evidence(self):
        doc = _Doc("C:/x/body.FCStd", [_Obj("PartDesign::Body", null=True)])
        self.assertEqual(oc.shape_features(doc), [])


if __name__ == "__main__":
    unittest.main()
