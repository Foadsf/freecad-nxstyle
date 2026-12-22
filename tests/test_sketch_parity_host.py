# SPDX-License-Identifier: LGPL-2.1-or-later
"""sketch_parity_host against a fake sketch; no FreeCAD, no Qt.

The fake keeps what was measured on FreeCAD 1.1: ExternalGeometry groups the
sub-names of one source object, ExternalGeo holds one curve each after the two
axes, and a bound constraint stays bound until its expression is set to None.
The real kernel is checked by tests/fc_sketcher.py.
"""
import importlib
from pathlib import Path
import sys
import types
import unittest
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle"
PKG = "_nxstyle_sketch_parity_host"
UNDEF = -2000


class Constraint:
    def __init__(self, ctype, first, value=0.0, name=""):
        self.Type, self.First, self.Value, self.Name = ctype, first, value, name
        self.Second = self.Third = UNDEF
        self.FirstPos = self.SecondPos = self.ThirdPos = 0
        self.IsActive = True


class Sketch:
    def __init__(self):
        self.Document = types.SimpleNamespace(
            openTransaction=lambda _n: None, commitTransaction=lambda: None,
            abortTransaction=lambda: None, recompute=lambda: None)
        self.ExternalGeo = ["x axis", "y axis"]
        self.links = []                     # [(object name, [subs])]
        self.defining = []
        self.Constraints = []
        self.ExpressionEngine = []
        self.ConflictingConstraints = self.RedundantConstraints = []
        self.PartiallyRedundantConstraints = self.MalformedConstraints = []

    @property
    def ExternalGeometry(self):
        return [(name, tuple(subs)) for name, subs in self.links]

    def addExternal(self, obj, sub, defining=False, intersection=False):
        for name, subs in self.links:
            if name == obj:
                subs.append(sub)
                break
        else:
            self.links.append((obj, [sub]))
        self.ExternalGeo.append(f"{obj}.{sub}")
        self.defining.append(bool(defining))

    def toggleConstruction(self, geo):
        self.defining[-geo - 3] = not self.defining[-geo - 3]

    def solve(self):
        return 0

    def getDriving(self, _index):
        return True

    def setDriving(self, *_a):
        pass

    def setDatum(self, index, value):
        if not any(path.endswith(f"[{index}]") for path, _ in self.ExpressionEngine):
            self.Constraints[index].Value = value

    def setExpression(self, path, expression):
        self.ExpressionEngine = [(p, e) for p, e in self.ExpressionEngine if p != path]
        if expression:
            self.ExpressionEngine.append((path, expression))

    def renameConstraint(self, index, name):
        self.Constraints[index].Name = name


class Host(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        package = types.ModuleType(PKG)
        package.__path__ = [str(PACKAGE)]
        app = types.ModuleType("FreeCAD")
        app.Units = types.SimpleNamespace(Quantity=lambda v, _u: v, Length=1, Angle=2)
        sketcher = types.ModuleType("Sketcher")

        class Facade:
            def __init__(self, geo):
                self.geo = geo

            def testFlag(self, name):
                sketch = Host.sketch
                return name == "Defining" and sketch.defining[sketch.ExternalGeo.index(self.geo) - 2]

        sketcher.ExternalGeometryFacade = Facade
        cls.patch = mock.patch.dict(sys.modules, {PKG: package, "FreeCAD": app,
                                                  "Sketcher": sketcher})
        cls.patch.start()
        cls.host = importlib.import_module(PKG + ".sketch_parity_host")

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        for name in list(sys.modules):
            if name.startswith(PKG + ".") or name == PKG:
                del sys.modules[name]

    def setUp(self):
        Host.sketch = self.sk = Sketch()

    def test_a_second_edge_of_the_same_solid_projects(self):
        ids = [self.host.project_curve(self.sk, "Pad", f"Edge{n}", n == 2) for n in (1, 2, 3)]
        self.assertEqual(ids, [-3, -4, -5])
        self.assertEqual(self.host.external_defining_map(self.sk),
                         {0: False, 1: True, 2: False})

    def test_convert_one_curve_of_a_grouped_source(self):
        for n in (1, 2):
            self.host.project_curve(self.sk, "Pad", f"Edge{n}")
        self.sk.Constraints = [Constraint("Radius", 0, 4.0)]      # not on a projection
        self.host.convert_projected(self.sk, 1, True)
        self.assertEqual(self.sk.defining, [False, True])
        self.sk.Constraints.append(Constraint("PointOnObject", -4))
        with self.assertRaisesRegex(ValueError, "delete them"):
            self.host.convert_projected(self.sk, 1, False)

    def test_a_cleared_formula_unbinds(self):
        self.sk.Constraints = [Constraint("Distance", 0, 12.0, "span")]
        self.sk.ExpressionEngine = [(".Constraints.span", "5 mm + 7 mm")]
        values = {"type": "Distance", "value": 30.0, "driving": True, "expression": "",
                  "name": "span"}
        self.host.apply_dimension(self.sk, 0, values, scale_first=False)
        self.assertEqual(self.sk.ExpressionEngine, [])
        self.assertEqual(self.sk.Constraints[0].Value, 30.0)


if __name__ == "__main__":
    unittest.main()
