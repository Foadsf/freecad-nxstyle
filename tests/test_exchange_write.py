# SPDX-License-Identifier: LGPL-2.1-or-later
"""Writing Parasolid, JT and PLM XML files, without FreeCAD.

A file that our own reader opens may still be one that Parasolid refuses.  So every
Parasolid file is held against the rules of the format as well (``xt_rules``), and the
rules are held against a file that NX wrote and against files that are wrong on purpose.
What FreeCAD writes is checked by ``fc_exchange_write.py``.
"""

import copy
import math
import re
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "NXStyle"), str(ROOT / "tests")]

import xt_rules  # noqa: E402
from nxstyle import exchange_read, jt_core, jt_write, plmxml_write, xt_core, xt_model, xt_step, xt_write as X  # noqa: E402
from nxstyle.exchange_model import IDENTITY  # noqa: E402

REAL = ROOT / "tests" / "data" / "nx"


def rules(data):
    stream = xt_core.decode(data)
    return xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream)))


def block(size=(0.01, 0.02, 0.03), name="block", kind="solid", sides=6, density=None, color=None):
    """A box with one corner at the origin, metres."""
    corner = {(i, j, k): X.Vertex((i * size[0], j * size[1], k * size[2])) for i in (0, 1) for j in (0, 1) for k in (0, 1)}
    edges, faces = {}, []

    def fin(a, b):
        key = (a, b) if a < b else (b, a)
        if key not in edges:
            p, q = corner[key[0]].point, corner[key[1]].point
            way = [y - x for x, y in zip(p, q)]
            length = math.hypot(*way)
            edges[key] = X.Edge(X.Curve(X.LINE, {"pvec": p, "direction": tuple(v / length for v in way)}),
                                corner[key[0]], corner[key[1]], span=((0.0, p), (length, q)))
        return X.Fin(edges[key], key == (a, b))

    for axis in range(3):
        for side in (0, 1):
            one, two = (axis + 1) % 3, (axis + 2) % 3

            def at(a, b):
                c = [0, 0, 0]
                c[axis], c[one], c[two] = side, a, b
                return tuple(c)
            ring = [at(0, 0), at(1, 0), at(1, 1), at(0, 1)]
            if not side:
                ring.reverse()
            unit = [tuple(float(i == n) for i in range(3)) for n in range(3)]
            surface = X.Surface(X.PLANE, {"pvec": corner[ring[0]].point, "normal": unit[axis], "x_axis": unit[one]})
            faces.append(X.Face(surface, bool(side), [[fin(a, b) for a, b in zip(ring, ring[1:] + ring[:1])]], color))
    return X.Body(kind, [faces[:sides]], name, density)


def tolerant_block():
    """The same box with one edge that has a width: a curve on each of its two faces."""
    body = block()
    first, second = body.shells[0][0], body.shells[0][2]
    shared = next(f.edge for f in first.loops[0] for g in second.loops[0] if f.edge is g.edge)
    shared.curve, shared.tolerance = None, 1e-6
    shared.start.tolerance = shared.end.tolerance = 2e-6
    for face in (first, second):
        s = face.surface.values
        across = (s["normal"][1] * s["x_axis"][2] - s["normal"][2] * s["x_axis"][1],
                  s["normal"][2] * s["x_axis"][0] - s["normal"][0] * s["x_axis"][2],
                  s["normal"][0] * s["x_axis"][1] - s["normal"][1] * s["x_axis"][0])
        for fin in face.loops[0]:
            if fin.edge is shared:
                ends = (shared.start.point, shared.end.point) if fin.forward else (shared.end.point, shared.start.point)
                flat = [tuple(sum((a - b) * c for a, b, c in zip(p, s["pvec"], d)) for d in (s["x_axis"], across)) for p in ends]
                fin.flat, fin.ends = X.Spline(1, flat, [0.0, 1.0], [2, 2]), ends
    return body


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def read(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return exchange_read.read(str(path))


class Parasolid(Case):
    def test_a_solid_in_both_encodings(self):
        body = block(density=2700.0, color=(1.0, 0.5, 0.0))
        for name, data in (("a.x_t", X.text(body, "a b")), ("a.x_b", X.header("a", "binary").encode() + X.binary(body))):
            self.assertEqual(rules(data), [], name)
            got, = self.read(name, data).bodies
            self.assertEqual((got.kind, got.name, got.faces, got.density), ("solid", "block", 6, 2700.0))
            self.assertEqual(set(got.face_colors), {(1.0, 0.5, 0.0)})
            self.assertEqual([max(p[i] for p in got.corners) for i in range(3)], [10.0, 20.0, 30.0])

    def test_both_encodings_hold_the_same_records(self):
        body = tolerant_block()
        one, two = xt_core.decode(X.text(body)), xt_core.decode(X.binary(body))
        self.assertEqual({i: (n.kind, n.values) for i, n in one.nodes.items()}, {i: (n.kind, n.values) for i, n in two.nodes.items()})

    def test_an_edge_with_a_width(self):
        data = X.text(tolerant_block())
        self.assertEqual(rules(data), [])
        self.assertAlmostEqual(self.read("t.x_t", data).bodies[0].tolerance, 0.002)            # mm: that of its vertices

    def test_a_sheet_with_open_edges(self):
        data = X.text(block(kind="sheet", sides=5))
        self.assertEqual(rules(data), [])
        got, = self.read("s.x_t", data).bodies
        self.assertEqual((got.kind, got.faces), ("sheet", 5))

    def test_a_void(self):
        outer, inner = block((0.03, 0.03, 0.03)), block((0.01, 0.01, 0.01))
        for face in inner.shells[0]:
            face.natural = not face.natural
            face.loops = [[X.Fin(f.edge, not f.forward) for f in reversed(loop)] for loop in face.loops]
        moved = {id(v): v for f in inner.shells[0] for loop in f.loops for fin in loop for v in (fin.edge.start, fin.edge.end)}
        for vertex in moved.values():
            vertex.point = tuple(v + 0.01 for v in vertex.point)
        for thing in ({id(f.edge.curve): f.edge.curve for face in inner.shells[0] for loop in face.loops for f in loop}.values(),
                      [f.surface for f in inner.shells[0]]):
            for item in thing:
                item.values["pvec"] = tuple(v + 0.01 for v in item.values["pvec"])
        data = X.text(X.Body("solid", [outer.shells[0], inner.shells[0]], "hollow"))
        self.assertEqual(rules(data), [])
        self.assertEqual(xt_model.Model(xt_core.decode(data)).nodes[1]["body_type"], 1)
        got, = self.read("v.x_t", data).bodies
        self.assertEqual((got.kind, got.faces), ("solid", 12))

    def test_several_bodies_in_one_file(self):
        data = X.text([block(name="one"), block(name="two")])
        self.assertEqual(rules(data), [])
        self.assertEqual([b.name for b in self.read("m.x_t", data).bodies], ["one", "two"])

    def test_an_assembly_uses_one_part_twice(self):
        part = block()
        turned = (0.0, -1.0, 0.0, 0.1, 1.0, 0.0, 0.0, 0.2, 0.0, 0.0, 1.0, 0.3, 0.0, 0.0, 0.0, 1.0)
        inner = X.Assembly("inner", [(part, turned, "b")])
        data = X.text(X.Assembly("outer", [(part, IDENTITY, "a"), (inner, IDENTITY, "sub")]))
        self.assertEqual(rules(data), [])
        root = self.read("asm.x_t", data).root
        self.assertEqual([(c.name, n) for c, _m, n in root.children], [("block", "a"), ("inner", "sub")])
        (again, matrix, _name), = root.children[1][0].children
        self.assertIs(again.bodies[0], root.children[0][0].bodies[0])
        self.assertEqual([round(v, 9) for v in matrix], [0, -1, 0, 100, 1, 0, 0, 200, 0, 0, 1, 300, 0, 0, 0, 1])

    def test_more_records_than_a_short_pointer_holds(self):
        data = X.binary([block(name=f"b{i}") for i in range(400)])
        self.assertGreater(len(xt_core.decode(data).nodes), 33000)
        self.assertEqual(len(self.read("many.x_b", data).bodies), 400)

    def test_the_text_file_is_as_the_reference_wants_it(self):
        lines = X.text(block(name="Größe\n;"), "C:/Users/someone/x y").decode("latin-1").split("\n")
        self.assertLessEqual(max(map(len, lines)), 80)
        end = next(i for i, line in enumerate(lines) if line.startswith("**END_OF_HEADER"))
        self.assertTrue(all(len(line) == 80 for line in lines[:end + 1] if line.startswith("**") and not line.startswith("**PART")))
        self.assertIn("SCH=SCH_1300000_13006;", lines)
        self.assertNotIn("Users/", "".join(lines[:end]))
        self.assertFalse([line for line in lines[end + 1:-2] if line.endswith(" ") or len(line) < 79])      # as in files from NX

    def test_models_that_break_the_format_are_refused(self):
        with self.assertRaisesRegex(X.XTWriteError, "faces"):
            X.text(block(sides=5))                          # an open box is no solid
        with self.assertRaisesRegex(X.XTWriteError, "without faces"):
            X.text(X.Body("solid", [[]]))
        body = block()
        body.shells[0][0].loops[0].pop()
        with self.assertRaisesRegex(X.XTWriteError, "do not meet"):
            X.text(body)
        body = tolerant_block()
        next(f for face in body.shells[0] for f in face.loops[0] if f.flat).flat = None
        with self.assertRaisesRegex(X.XTWriteError, "tolerant edge needs"):
            X.text(body)
        body = block()
        body.shells[0][0].surface.values["pvec"] = (math.nan, 0.0, 0.0)
        with self.assertRaisesRegex(X.XTWriteError, "finite"):
            X.text(body)


class Rules(unittest.TestCase):
    """The checker itself: silent on Parasolid's own file, and loud on each kind of mistake."""

    def test_a_file_that_nx_wrote_keeps_them(self):
        stream = xt_core.decode((REAL / "bottle.x_t").read_bytes())
        self.assertEqual(xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream))), [])
        stream = xt_core.decode(zlib.decompress((REAL / "mtc-polycarb.partition.z").read_bytes()), whole=False)
        self.assertEqual(xt_rules.violations(stream, xt_step.Geometry(xt_model.Model(stream))), [])

    def test_mistakes_are_found(self):
        whole = xt_core.decode(X.text(tolerant_block()))
        first = {kind: whole.of_type(kind)[0].index for kind in {n.kind for n in whole.nodes.values()}}
        dull = next(n.index for n in whole.of_type(X.EDGE) if n["tolerance"] is None)
        cases = [
            (first[X.FIN], "sense", "-"), (first[X.FIN], "other", 0), (first[X.FIN], "next_at_vx", 0), (first[X.FIN], "vertex", 0),
            (first[X.LOOP], "face", first[X.FACE] + 1), (first[X.FACE], "front_shell", 0), (first[X.FACE], "previous", 5),
            (first[X.SHELL], "body", 1), (1, "highest_node_id", 3), (1, "shell", 0), (1, "boundary_curve", 0), (1, "vertex", 0),
            (first[X.REGION], "type", "S"), (first[X.PLANE], "normal", (0.0, 0.0, 0.5)), (first[X.PLANE], "geometric_owner", 0),
            (first[X.PLANE], "node_id", 0), (first[X.POINT], "pvec", (0.0, 0.0, 0.001)), (dull, "curve", 0), (dull, "tolerance", 1e-6),
            (first[X.TRIMMED], "parm_1", 0.5), (first[X.TRIMMED], "sense", "-"), (first[X.SP_CURVE], "surface", first[X.PLANE] + 1),
            (first[X.NURBS_CURVE], "n_vertices", 3), (first[X.NURBS_CURVE], "periodic", True),
        ]
        for index, name, value in cases:
            broken = copy.deepcopy(whole)
            broken.nodes[index].values[name] = value
            try:
                found = xt_rules.violations(broken, xt_step.Geometry(xt_model.Model(broken)))
            except (KeyError, xt_core.XTError) as err:      # the mistake breaks the walk itself
                found = [str(err)]
            self.assertTrue(found, (whole.nodes[index].kind, name, value))
        far = copy.deepcopy(whole)              # still the same plane, but Parasolid's world ends at 500 m
        plane = far.nodes[first[X.PLANE]]
        plane.values["pvec"] = tuple(p + 600.0 * x for p, x in zip(plane["pvec"], plane["x_axis"]))
        self.assertIn("500 m", " ".join(xt_rules.violations(far, xt_step.Geometry(xt_model.Model(far)))))


class JTFiles(Case):
    TRIANGLES = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 20.0, 0.0), (10.0, 0.0, 0.0), (10.0, 20.0, 30.0), (0.0, 20.0, 0.0)]

    def part(self, xt=None, **more):
        shape = jt_write.Shape(self.TRIANGLES, [(0.0, 0.0, 1.0)] * 6, (1.0, 0.0, 0.0))
        return jt_write.Part("plate; left", [shape], xt, 123.0, 0.1, 15.0, {"Finish": "ground", "Größe": "µ"}, **more)

    def test_facets_colour_and_attributes(self):
        result = self.read("p.jt", jt_write.data(self.part(), "p.jt"))
        self.assertEqual((result.version, result.missing), ("JT 8.1", []))
        body, = result.bodies
        self.assertEqual((body.kind, len(body.triangles), body.color), ("facets", 2, (1.0, 0.0, 0.0)))
        self.assertEqual({tuple(p) for p in body.points}, set(self.TRIANGLES))
        self.assertEqual((result.root.name, result.root.attributes["Finish"], result.root.attributes["Größe"]), ("plate_ left", "ground", "µ"))

    def test_exact_geometry(self):
        xt = X.binary(block())
        shape = jt_write.Shape([(x, y, z) for a in ((0, 0, 0), (10, 20, 0), (10, 0, 30)) for x, y, z in [map(float, a)]],
                               [(0.0, 0.0, 1.0)] * 3)
        body, = self.read("e.jt", jt_write.data(jt_write.Part("block", [shape], xt), "e.jt")).bodies
        self.assertEqual((body.kind, body.faces), ("solid", 6))

    def test_every_byte_belongs_to_a_segment(self):
        data = jt_write.data(self.part(X.binary(block())), "p.jt")
        self.assertEqual(data[:14] + data[75:80], b"Version 8.1 JT \n\r\n ")
        file = jt_core.File(data)
        at = 85 + 4 + 16 + 4 + 28 * len(file.segments)
        for start, length, kind in sorted(file.segments.values()):
            self.assertEqual(start, at)
            self.assertEqual(struct.unpack("<ii", data[start + 16:start + 24]), (kind, length))
            at += length
        self.assertEqual(at, len(data))
        self.assertEqual(file.kinds(), {1: 1, 7: 1, 17: 1})

    def test_the_scene_is_laid_out_as_the_reference_says(self):
        file = jt_core.File(jt_write.data(self.part(), "p.jt"))
        body = file.segment(file.scene)
        length, = struct.unpack_from("<i", body)
        partition = body[4:4 + length]
        # GUID, base type, node 0, flags, no attributes, one child, box flag, name, two boxes, area, counts, box
        self.assertEqual(struct.unpack_from("<iIiii", partition, 17)[:4], (0, 0, 0, 1))
        flag, size = struct.unpack_from("<ii", partition, 37)
        self.assertEqual((flag, partition[45:45 + 2 * size].decode("utf-16-le")), (1, "p.jt"))
        rest = struct.unpack_from("<6ff6i6f", partition, 45 + 2 * size)
        self.assertEqual(rest[:7], (0.0, 0.0, 0.0, 10.0, 20.0, 30.0, 123.0))
        self.assertEqual(rest[7:13], (6, 6, 5, 5, 2, 2))
        self.assertEqual(45 + 2 * size + 4 * 19, length)

    def test_an_assembly(self):
        part = self.part()
        turned = (0.0, -1.0, 0.0, 40.0, 1.0, 0.0, 0.0, 5.0, 0.0, 0.0, 1.0, 6.0, 0.0, 0.0, 0.0, 1.0)
        root = self.read("a.jt", jt_write.data(jt_write.Assembly("top", [(part, IDENTITY, "l"), (part, turned, "r")]), "a.jt")).root
        self.assertEqual([(n, m) for _c, m, n in root.children], [("l", IDENTITY), ("r", turned)])
        self.assertIs(root.children[0][0], root.children[1][0])

    def test_shapes_without_triangles_are_refused(self):
        for points, normals in (([], []), (self.TRIANGLES[:4], [(0, 0, 1)] * 4), (self.TRIANGLES, [(0, 0, 1)] * 5)):
            with self.assertRaises(jt_write.JTWriteError):
                jt_write.data(jt_write.Part("x", [jt_write.Shape(points, normals)]), "x.jt")


class PLMXMLFiles(Case):
    def test_an_assembly_with_its_parts(self):
        triangles = jt_write.Shape(JTFiles.TRIANGLES, [(0.0, 0.0, 1.0)] * 6)
        (self.folder / "top_pin.jt").write_bytes(jt_write.data(jt_write.Part("pin", [triangles]), "top_pin.jt"))
        turned = (0.0, -1.0, 0.0, 40.0, 1.0, 0.0, 0.0, 5.0, 0.0, 0.0, 1.0, 6.0, 0.0, 0.0, 0.0, 1.0)
        pin = plmxml_write.Node('pin <"&\x01', "top_pin.jt", (0, 0, 0, 10, 20, 30), properties={"Finish": "a&b"})
        data = plmxml_write.data(plmxml_write.Node("top", children=[(pin, IDENTITY, "l"), (pin, turned, "r")]))
        tree = ElementTree.fromstring(data)
        self.assertEqual(tree.tag, "{http://www.plmxml.org/Schemas/PLMXMLSchema}PLMXML")
        ids = [e.get("id") for e in tree.iter() if e.get("id")]
        self.assertEqual(len(ids), len(set(ids)))
        last = [e.text.split() for e in tree.iter() if e.tag.endswith("Transform")]
        self.assertIn(["0.04", "0.005", "0.006", "1"], [r[12:] for r in last])         # metres, in the last row
        result = self.read("top.plmxml", data)
        self.assertEqual(result.missing, [])
        self.assertEqual([(c.name, n) for c, _m, n in result.root.children], [('pin <"& ', "l"), ('pin <"& ', "r")])
        self.assertEqual([round(v, 9) for v in result.root.children[1][1]], list(turned))
        self.assertEqual(result.root.children[0][0].attributes["Finish"], "a&b")


class Wiring(unittest.TestCase):
    def test_freecad_offers_every_format_that_is_written(self):
        source = (ROOT / "NXStyle" / "nxstyle" / "exchange_write.py").read_text(encoding="utf-8")
        formats = set(re.findall(r'"(\.\w+)": "', re.search(r"FORMATS = \{.*?\}", source, re.S).group()))
        told = (ROOT / "NXStyle" / "Init.py").read_text(encoding="utf-8")
        offered = set()
        for names in re.findall(r'addExportType\("[^(]*\(([^)]*)\)",\s*"nxstyle.exchange_write"\)', told):
            offered |= {n.strip("*") for n in names.split()}
        self.assertEqual(offered, formats)
        self.assertNotIn(".prt", offered)

    def test_the_writers_do_not_need_freecad(self):
        for name in ("xt_write", "jt_write", "plmxml_write"):
            self.assertNotRegex((ROOT / "NXStyle" / "nxstyle" / f"{name}.py").read_text(encoding="utf-8"), r"(?m)^\s*(import|from) (FreeCAD|Part)")


if __name__ == "__main__":
    unittest.main()
