# SPDX-License-Identifier: LGPL-2.1-or-later
"""A Part.Compound has no CenterOfMass on every FreeCAD build (the Linux 1.1.4 AppImage has none):
the clearance fingerprint must use CenterOfGravity, which every shape has."""
import ast
import types
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "NXStyle" / "nxstyle" / "clearance.py"


def fingerprint_with(solid):
    """clearance.fingerprint alone: the module needs a FreeCAD host, the function does not."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fingerprint"]
    scope = {"solid_of": lambda _obj: solid}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(SOURCE), "exec"), scope)
    return scope["fingerprint"]


class CompoundCentre(unittest.TestCase):
    def test_a_compound_without_center_of_mass_is_fingerprinted(self):
        box = types.SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=2, YMax=2, ZMax=2)
        compound = types.SimpleNamespace(
            BoundBox=box, Volume=8.0, Area=24.0, CenterOfGravity=types.SimpleNamespace(x=1.0, y=1.0, z=1.0),
            Solids=[1, 2], Faces=[], Edges=[], Vertexes=[])
        result = fingerprint_with(compound)([types.SimpleNamespace(Name="Part")])
        self.assertEqual(result["Part"][8:11], [1.0, 1.0, 1.0])


if __name__ == "__main__":
    unittest.main()
