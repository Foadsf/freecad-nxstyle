# SPDX-License-Identifier: LGPL-2.1-or-later
"""Snap points (selection_intent) against fake geometry; no FreeCAD, no Qt.

The vector mirrors FreeCAD's: multiply() scales the vector itself and returns it,
while the * operator returns a new one. The real kernel is checked by
tests/fc_selection_intent.py.
"""
import importlib
import math
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_selection_snap"


class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def multiply(self, k):
        self.x, self.y, self.z = self.x * k, self.y * k, self.z * k
        return self

    def __mul__(self, k):
        return Vector(self.x * k, self.y * k, self.z * k)

    def __add__(self, o):
        return Vector(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vector(self.x - o.x, self.y - o.y, self.z - o.z)

    @property
    def Length(self):
        return math.sqrt(self.x ** 2 + self.y ** 2 + self.z ** 2)

    def xyz(self):
        return (round(self.x, 6), round(self.y, 6), round(self.z, 6))


class Vertex:
    ShapeType = "Vertex"

    def __init__(self, point):
        self.Point = point


class Circle:
    def __init__(self, centre, radius):
        self.Center, self.Radius = centre, radius

    XAxis = property(lambda self: Vector(1, 0, 0))
    YAxis = property(lambda self: Vector(0, 1, 0))


class CircleEdge:
    """A full circle in the XY plane, its seam on +X."""
    ShapeType = "Edge"

    def __init__(self, centre, radius):
        self.Curve = Circle(centre, radius)
        self.Length = 2 * math.pi * radius
        self.Vertexes = [Vertex(centre + Vector(radius))]
        self.Edges = [self]

    def valueAt(self, length):
        a = length / self.Curve.Radius
        r = self.Curve.Radius
        return self.Curve.Center + Vector(r * math.cos(a), r * math.sin(a))

    def getParameterByLength(self, length):
        return length

    def _nearest(self, p):
        c = self.Curve.Center
        d = p - c
        flat = math.hypot(d.x, d.y)
        k = self.Curve.Radius / flat if flat else 0.0
        return c + Vector(d.x * k, d.y * k) if k else c + Vector(self.Curve.Radius)

    def distToShape(self, other):
        if other.ShapeType == "Edge":             # only asked of coincident circles
            seam = self.Vertexes[0].Point
            return 0.0, [(seam, seam)], []
        q = self._nearest(other.Point)
        return (q - other.Point).Length, [(q, other.Point)], []

    def isSame(self, other):
        return other is self


class Plane:
    pass


class HoledFace:
    """A flat face in z = 0 with one circular hole."""
    ShapeType = "Face"
    Surface = Plane()

    def __init__(self, centre, radius):
        self.Edges = [CircleEdge(centre, radius)]

    def distToShape(self, other):
        p = other.Point
        return 0.0, [(Vector(p.x, p.y, 0), p)], []


class Snaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        app = types.ModuleType("FreeCAD")
        app.Vector = Vector
        part = types.ModuleType("Part")
        part.Vertex = Vertex
        cls.host = mock.patch.dict(sys.modules, {PKG: package, "FreeCAD": app, "Part": part})
        cls.host.start()
        cls.intent = importlib.import_module(PKG + ".selection_intent")

    @classmethod
    def tearDownClass(cls):
        cls.host.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def snap(self, kind, shape, *picked, context=None):
        return self.intent.snap_point(kind, shape, Vector(*picked), context).xyz()

    def test_quadrants_on_all_four_sides(self):
        circle = CircleEdge(Vector(20, 0), 5)
        for picked, expected in (((26, 0), (25, 0, 0)), ((14, 0), (15, 0, 0)),
                                 ((20, 6), (20, 5, 0)), ((20, -6), (20, -5, 0))):
            self.assertEqual(self.snap("quadrant", circle, *picked), expected)

    def test_far_click_on_a_holed_face_keeps_the_spot(self):
        face = HoledFace(Vector(0, 0), 4)
        self.assertEqual(self.snap("inferred", face, 30, 17), (30, 17, 0))
        self.assertEqual(self.snap("inferred", face, 7, 0), (7, 0, 0))

    def test_click_near_the_hole_snaps_to_its_centre_or_quadrant(self):
        face = HoledFace(Vector(0, 0), 4)
        at45 = 4.5 / math.sqrt(2)
        self.assertEqual(self.snap("inferred", face, at45, at45), (0, 0, 0))
        self.assertEqual(self.snap("inferred", face, -4.3, 0.2), (-4, 0, 0))

    def test_inferred_on_a_circle_rim_gives_the_centre(self):
        circle = CircleEdge(Vector(20, 0), 5)
        for picked in ((25, 0), (15, 0), (20, 5), (23.5, 3.6)):
            self.assertEqual(self.snap("inferred", circle, *picked), (20, 0, 0))

    def test_intersection_skips_a_copy_of_the_picked_edge(self):
        # a second getSubObject call gives the same edge as another object
        picked, copy = CircleEdge(Vector(0, 0), 5), CircleEdge(Vector(0, 0), 5)
        context = types.SimpleNamespace(Edges=[copy])
        with self.assertRaises(self.intent.SnapError):
            self.snap("intersection", picked, 5, 0, context=context)

    def test_context_is_read_in_the_frame_of_the_picked_element(self):
        asked = []
        top = types.SimpleNamespace(getSubObject=lambda name: asked.append(name) or "shape")
        self.assertEqual(self.intent.context_of(top, "Body.Sketch.Edge3"), "shape")
        self.assertEqual(self.intent.context_of(top, "Edge3"), "shape")
        self.assertEqual(asked, ["Body.Sketch.", ""])


if __name__ == "__main__":
    unittest.main()
