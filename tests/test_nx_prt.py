# SPDX-License-Identifier: LGPL-2.1-or-later
"""Reading Siemens NX, Parasolid, JT and PLM XML files, without FreeCAD.

Two kinds of evidence: files made here byte by byte from the published formats
(``exchange_bytes``), whose size is known, and small real files (``tests/data/nx``, see
the README there).  What FreeCAD builds from them is checked by ``fc_nx_prt.py``.
"""

import ast
import os
import random
import re
import struct
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "NXStyle"), str(ROOT / "tests")]

import exchange_bytes as made  # noqa: E402
from nxstyle import exchange_read, jt_core, jt_mesh, jt_read, nx_container, nx_structure, xt_core  # noqa: E402
from nxstyle.exchange_model import ExchangeError, IDENTITY, is_rigid, multiply  # noqa: E402

REAL = ROOT / "tests" / "data" / "nx"
JT_VERSIONS = ("8.0", "8.1", "9.5", "10.5")


def box(points):
    return tuple(round(f(p[i] for p in points), 4) for f in (min, max) for i in range(3))


def volume(body):
    """Volume inside the facets, by the divergence theorem; negative when they face inwards."""
    total = 0.0
    for a, b, c in ((body.points[i] for i in t) for t in body.triangles):
        total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]))
    return total / 6


class Case(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.folder = Path(self._folder.name)

    def write(self, name, data):
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def read(self, name, data):
        return exchange_read.read(self.write(name, data))

    def refused(self, name, data, *words):
        with self.assertRaises(ExchangeError) as caught:
            self.read(name, data)
        for word in words:
            self.assertIn(word, str(caught.exception))
        return str(caught.exception)


class Parasolid(Case):
    records = made.block_records((10, 20, 30), at=(1, 2, 3))

    def test_a_block_from_the_format_reference_in_every_encoding(self):
        for name, data, version in (("a.x_t", made.xt_text(self.records), "13.0, text"),
                                    ("a.x_b", made.xt_binary(self.records), "13.0, binary"),
                                    ("a.xmt_bin", made.xt_binary(self.records, described=True), "33.0, binary")):
            with self.subTest(name=name):
                result = self.read(name, data)
                self.assertEqual((result.format, result.version, result.missing), ("Parasolid XT", version, []))
                body, = result.bodies
                self.assertEqual((body.kind, body.faces, len(body.corners)), ("solid", 6, 8))
                self.assertEqual(box(body.corners), (1, 2, 3, 11, 22, 33))      # metres in the file
                self.assertEqual(body.step.count("ADVANCED_FACE("), 6)

    def test_a_field_the_base_layout_does_not_have_is_taken_from_the_file(self):
        stream = xt_core.decode(made.xt_binary(self.records, described=True))
        self.assertEqual({v["extra"] for v in stream.of_type(18)}, {7})

    def test_without_the_description_the_same_records_are_refused(self):
        data = made.xt_binary(self.records, described=True).replace(b"SCH_3300171_33103_13006", b"SCH_1300000_13006\0\0\0\0\0\0")
        self.refused("a.x_b", data, "Parasolid")

    def test_every_cut_is_refused(self):
        for whole in (made.xt_text(self.records), made.xt_binary(self.records)):
            for part in range(1, 20):
                with self.subTest(part=part):
                    self.refused("cut.x_b", whole[:len(whole) * part // 20])

    def test_damage_is_named(self):
        whole = made.xt_binary(self.records)
        self.refused("a.x_b", whole + b"more", "after the end mark")
        self.refused("a.x_b", whole.replace(b"SCH_1300000_13006", b"SCH_0400000_04000"), "before Parasolid 5")
        self.refused("a.x_b", b"B" + whole[4:], "")

    def test_a_missing_face_is_not_passed_over(self):
        records = [r for r in self.records if r[0] != 50] + [r for r in self.records if r[0] == 50][1:]
        try:
            result = self.read("a.x_b", made.xt_binary(records))
        except ExchangeError:
            return
        self.assertTrue(result.missing)

    def test_real_file_of_1997(self):
        result = exchange_read.read(str(REAL / "bottle.x_t"))
        body, = result.bodies
        self.assertEqual((result.version, body.kind, body.faces, result.missing), ("9.0, text", "solid", 10, []))


class NXParts(Case):
    partition = made.xt_binary(made.block_records((10, 20, 30)), described=True, guise="partition")

    def test_a_part_in_the_container_of_later_releases(self):
        attributes = (b'<?xml version="1.0"?><Attributes><Attribute owner="part" title="MATERIAL" value="STEEL"/></Attributes>')
        result = self.read("plate.prt", made.nx_part(self.partition, part__attrs=attributes))
        self.assertEqual(result.format, "Siemens NX part")
        self.assertIn("SPLMSSTR", result.version)
        body, = result.bodies
        self.assertEqual((body.kind, body.faces, box(body.corners)), ("solid", 6, (0, 0, 0, 10, 20, 30)))
        self.assertEqual((result.root.name, result.root.attributes), ("plate", {"MATERIAL": "STEEL"}))

    def test_real_part_of_a_later_release(self):
        """NIST's own part, its Parasolid partition as NX wrote it."""
        partition = zlib.decompress((REAL / "mtc-polycarb.partition.z").read_bytes())
        body, = self.read("polycarb.prt", made.nx_part(partition)).bodies
        self.assertEqual((body.kind, body.faces), ("solid", 35))
        sides = [round(b - a, 2) for a, b in zip(box(body.corners)[:3], box(body.corners)[3:])]
        self.assertLessEqual(max(sides), 81.0)

    def test_real_unigraphics_part(self):
        result = exchange_read.read(str(REAL / "hub.prt"))
        body, = result.bodies
        self.assertEqual((body.kind, body.faces, result.missing), ("solid", 23, []))
        self.assertIn("Parasolid 11.0, OLE", result.version)

    def test_component_tree_as_nx_keeps_it(self):
        """The placements of a real assembly; the numbers are those of NX's own JT export of it."""
        items = nx_structure.occurrences((REAL / "mtc-structure.bin").read_bytes())
        self.assertEqual(len(items), 36)
        self.assertEqual(sorted({i.part.lower() for i in items}), [         # NX writes some of them in capitals
            "90591a141 hex nut", "91274a118 shcs", "91274a141 shcs", "91304a112 fhscs", "nist mtc crada box",
            "nist mtc crada cover", "nist mtc crada plate", "nist mtc crada polycarb"])
        scene = jt_core.Scene(jt_core.File((REAL / "mtc-one-part.jt").read_bytes()))
        exported = {}
        self.assertGreater(len(scene.nodes), 100)
        for name, place in self._places(scene):
            exported.setdefault(name.lower(), []).append(place)
        for name in {i.part.lower() for i in items}:
            here = sorted(tuple(round(v, 3) + 0.0 for v in i.origin) for i in items if i.part.lower() == name)
            there = sorted(tuple(round(v, 3) + 0.0 for v in p) for p in exported[name])
            self.assertEqual(len(here), len(there), name)
            for a, b in zip(here, there):
                for x, y in zip(a, b):
                    self.assertAlmostEqual(x, y, delta=0.002, msg=name)

    @staticmethod
    def _places(scene):
        for number in scene.nodes[0].children:
            node = scene.nodes[number]
            children = [node] if node.properties.get("JT_PROP_NAME") else [scene.nodes[n] for n in node.children]
            for child in children:
                move = [scene.attributes[a].matrix for a in child.attributes if scene.attributes[a].matrix]
                yield jt_read._name(child), tuple(move[0][12:15]) if move else (0.0, 0.0, 0.0)

    def test_assembly_from_files_in_its_folder(self):
        names = sorted({i.part for i in nx_structure.occurrences((REAL / "mtc-structure.bin").read_bytes())})
        for name in names[1:]:
            self.write(f"{name}.prt", made.nx_part(self.partition))
        result = self.read("top.prt", made.nx_part(self.partition, FastLoad__Structure=(REAL / "mtc-structure.bin").read_bytes()))
        self.assertTrue(all(is_rigid(m, 1e-9) for _c, m, _n in result.root.children))
        lost = [t for t in result.missing if names[0] in t]
        self.assertEqual((len(result.root.children), len(lost), len(result.missing)), (26, 1, 1))       # ten nuts are not there
        self.assertIn("not in the folder", lost[0])
        self.assertTrue(any("millimetres" in t for t in result.notes))

    def test_a_folder_name_in_a_reference_cannot_lead_out_of_the_folder(self):
        outside = self.folder / "secret.prt"
        outside.write_bytes(made.nx_part(self.partition))
        inner = self.folder / "job"
        inner.mkdir()
        from nxstyle.exchange_files import Folder
        self.assertIsNone(Folder(str(inner), ".prt").find("..\\secret"))
        self.assertIsNone(Folder(str(inner), ".prt").find(str(outside)))

    def test_damaged_containers(self):
        whole = made.nx_part(self.partition)
        self.refused("a.prt", whole[:len(whole) // 2], "cut off")
        self.refused("a.prt", whole[:0x1F] + b"\xff" * 4 + whole[0x23:], "entries")
        self.refused("a.prt", made.splmsstr({"UG_PART/other": b"nothing"}), "no NX model")
        self.refused("a.prt", made.nx_part(b"PS\0\0" + b"\0" * 400))
        real = (REAL / "hub.prt").read_bytes()
        for part in (10, 600, len(real) // 3, len(real) * 2 // 3):
            self.refused("hub.prt", real[:part])
        circle = bytearray(real)
        first = struct.unpack_from("<I", real, 76)[0]
        start = (first + 1) * 512
        circle[start:start + 512] = b"".join(struct.pack("<I", i) for i in range(128))
        self.refused("hub.prt", bytes(circle), "broken")

    def test_a_small_file_cannot_ask_for_all_the_memory(self):
        bomb = zlib.compress(b"PS\0\0\0\x3f: TRANSMIT FILE (partition) created by" + bytes(100 << 20), 9)
        self.assertLess(len(bomb), 200_000)
        with self.assertRaises(nx_container.ContainerError):
            nx_container.parasolid_blocks(bomb)


class JTFiles(Case):
    def test_facets_of_a_block_in_every_version(self):
        for version in JT_VERSIONS:
            with self.subTest(version=version):
                result = self.read("b.jt", made.jt_block(version, (10.0, 20.0, 30.0)))
                body, = result.bodies
                self.assertEqual((result.version, body.kind, len(body.triangles)), (f"JT {version}", "facets", 12))
                self.assertAlmostEqual(volume(body), 6000.0, places=6)
                self.assertEqual(result.root.attributes, {"Finish": "ground"})
                self.assertTrue(any("facets" in t for t in result.notes), "the result has to say that it is facets only")

    def test_units(self):
        for unit, size in (("Inches", 25.4), ("Meters", 1000.0), ("Centimeters", 10.0)):
            body, = self.read("b.jt", made.jt_block("9.5", (1.0, 2.0, 3.0), unit=unit)).bodies
            self.assertAlmostEqual(volume(body) / (6 * size ** 3), 1.0, places=5)
        result = self.read("b.jt", made.jt_block("9.5", (1.0, 2.0, 3.0), unit="cubits"))
        self.assertTrue(any("does not state its unit" in t for t in result.notes))

    def test_exact_geometry_comes_before_facets(self):
        exact = made.xt_binary(made.block_records((10, 20, 30), at=(1, 2, 3)))
        for version in JT_VERSIONS:
            with self.subTest(version=version):
                result = self.read("b.jt", made.jt_block(version, (10.0, 20.0, 30.0), exact, at=(1.0, 2.0, 3.0)))
                body, = result.bodies
                self.assertEqual((body.kind, body.faces, box(body.corners)), ("solid", 6, (1, 2, 3, 11, 22, 33)))
                self.assertEqual((result.missing, result.notes), ([], []))

    def test_exact_geometry_that_is_not_where_the_facets_are_is_not_used(self):
        elsewhere = made.xt_binary(made.block_records((10, 20, 30), at=(500, 0, 0)))
        result = self.read("b.jt", made.jt_block("10.5", (10.0, 20.0, 30.0), elsewhere))
        self.assertEqual([b.kind for b in result.bodies], ["facets"])
        self.assertIn("does not lie where the facets", result.missing[0])

    def test_assembly_with_inch_and_metric_parts(self):
        for version in JT_VERSIONS:
            with self.subTest(version=version):
                result = self.read("m.jt", made.jt_assembly(version))
                (plate, first, _), (same, second, _), (pin, third, _) = result.root.children
                self.assertEqual((result.root.name, plate.name, pin.name), ("machine", "plate", "pin"))
                self.assertIs(plate, same)
                self.assertAlmostEqual(volume(plate.bodies[0]), 6 * 25.4 ** 3, places=2)
                self.assertAlmostEqual(volume(pin.bodies[0]), 6000.0, places=3)
                self.assertEqual((plate.bodies[0].color, pin.bodies[0].color), (None, (1.0, 0.0, 0.0)))
                self.assertEqual(first, IDENTITY)
                expected = (0, -1, 0, 101.6, 1, 0, 0, 127.0, 0, 0, 1, 152.4, 0, 0, 0, 1)
                for got, want in zip(second, expected):
                    self.assertAlmostEqual(got, want, places=4)
                self.assertTrue(is_rigid(third, 1e-6), "the scale was a change of unit")
                self.assertAlmostEqual(third[3], 254.0, places=3)

    def test_real_file_from_nx(self):
        """The scene graph of a NIST assembly as NX wrote it, with the data of one of its eight parts."""
        result = exchange_read.read(str(REAL / "mtc-one-part.jt"))
        self.assertEqual(result.version, "JT 10.5")
        body, = result.bodies
        self.assertEqual((body.kind, body.faces), ("solid", 35))
        self.assertTrue(result.missing, "seven parts have no data here, and that has to be said")
        self.assertFalse(any("polycarb" in t for t in result.missing))

    def test_real_facets_from_nx_agree_with_the_exact_part(self):
        """All three levels of detail: arithmetic coding, move to front, check sums."""
        file = jt_core.File((REAL / "mtc-one-part.jt").read_bytes())
        shapes = [jt_mesh.shape(file, name) for name, (_a, _b, kind) in file.segments.items() if jt_core.SHAPE <= kind <= 16]
        sizes = []
        for points, triangles in shapes:
            total = 0.0
            for a, b, c in triangles:
                a, b, c = points[a], points[b], points[c]
                total += (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
                          + a[2] * (b[0] * c[1] - b[1] * c[0])) / 6
            sizes.append((len(triangles), total / 17025.6682))         # the exact volume, by FreeCAD
        self.assertEqual(len(sizes), 3)
        coarse, middle, fine = [ratio for _count, ratio in sorted(sizes)]
        self.assertAlmostEqual(fine, 1.0, delta=0.002)
        self.assertAlmostEqual(middle, 1.0, delta=0.02)
        self.assertAlmostEqual(coarse, 1.0, delta=0.02)

    def test_changed_mesh_fails_its_check_sum(self):
        for version in ("9.5", "10.5"):
            data = bytearray(made.jt_block(version, (10.0, 20.0, 30.0)))
            at = data.find(struct.pack("<I", 4) * 6)            # the number of corners of each side
            self.assertGreater(at, 0)
            data[at] = 5
            self.refused("b.jt", bytes(data), "check sum")

    def test_damaged_files(self):
        whole = made.jt_block("9.5", (10.0, 20.0, 30.0))
        for part in (20, 82, 100, len(whole) // 2, len(whole) - 10):
            self.refused("b.jt", whole[:part])
        self.refused("b.jt", whole.replace(b"Version 9.5", b"Version 7.3"), "7.3 is not supported")
        loop = made.JT("9.5")
        loop.count = 100
        loop.node(made.PARTITION, 0, [1])
        loop.node(made.GROUP, 1, [2])
        loop.node(made.GROUP, 2, [1])
        self.refused("b.jt", loop.data(), "contains itself")

    def test_packets_of_numbers(self):
        def packet(coder, bits, count, table=b""):
            words = bits.ljust((len(bits) + 31) // 32 * 32, "0")
            raw = b"".join(struct.pack("<I", int(words[i:i + 32], 2)) for i in range(0, len(words), 32))
            return jt_core.Reader(struct.pack("<B", coder) + table + struct.pack("<iii", len(bits), count, len(raw) // 4) + raw, "<")

        # field widths grow and shrink in steps of two; the first bit says whether the width changes
        self.assertEqual(jt_mesh.packet_8(packet(1, "110" + "01" + "0" + "11" + "0" + "10", 3)), [1, -1, -2])
        # two values, 10 seen once and 20 seen three times
        head = f"{2:032b}{6:06b}{6:06b}{6:06b}{0:06b}{10:032b}"
        rows = f"{2:06b}{1:06b}{0:06b}" + f"{3:06b}{3:06b}{10:06b}"
        bits = (head + rows).ljust((len(head + rows) + 7) // 8 * 8, "0")
        table = b"\1" + int(bits, 2).to_bytes(len(bits) // 8, "big") + struct.pack("<i", 0)
        got = jt_mesh.packet_8(packet(2, "0110", 4, table))
        self.assertEqual(sorted(set(got)), [10, 20])
        self.assertEqual(got[0], got[3])
        self.assertEqual(jt_mesh.packet_9(jt_core.Reader(made.packet([5, -6, 7], 9), "<")), [5, -6, 7])
        with self.assertRaises(jt_core.JTError):
            jt_mesh.packet_9(jt_core.Reader(struct.pack("<iBi", 1 << 30, 0, 64), "<"))


PLMXML = """<?xml version="1.0" encoding="utf-8"?>
<PLMXML xmlns="http://www.plmxml.org/Schemas/PLMXMLSchema" schemaVersion="6">
 <ProductDef id="id1">
  <InstanceGraph id="id2" rootRefs="id3">
   <Part id="id3" name="machine" type="assembly" instanceRefs="id4 id5"/>
   <ProductInstance id="id4" name="left" partRef="#id6"/>
   <ProductInstance id="id5" name="right" partRef="#id6"><Transform id="id7">1 0 0 0 0 1 0 0 0 0 1 0 0.1 0.2 0.3 1</Transform></ProductInstance>
   <Part id="id6" name="block"><Representation id="id8" format="JT" location="{location}"/></Part>
  </InstanceGraph>
 </ProductDef>
</PLMXML>"""


class PLMXMLFiles(Case):
    def test_assembly_of_jt_files(self):
        self.write("block.jt", made.jt_block("9.5", (10.0, 20.0, 30.0)))
        for name in ("a.plmxml", "a.prtxml"):               # what counts is the content
            with self.subTest(name=name):
                result = self.read(name, PLMXML.format(location="block.jt").encode())
                self.assertEqual((result.format, result.root.name, result.missing), ("PLM XML", "machine", []))
                (left, first, one), (right, second, two) = result.root.children
                self.assertEqual((one, two), ("left", "right"))
                self.assertIs(left, right)
                self.assertEqual(first, IDENTITY)
                self.assertEqual([round(second[i], 6) for i in (3, 7, 11)], [100.0, 200.0, 300.0])      # metres in the file
                self.assertAlmostEqual(volume(left.bodies[0]), 6000.0, places=6)

    def test_a_part_that_is_not_there_is_named(self):
        self.refused("a.plmxml", PLMXML.format(location="gone.jt").encode(), "gone.jt")

    def test_hostile_xml(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE PLMXML [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><PLMXML>&b;</PLMXML>'
        self.refused("a.plmxml", bomb)
        self.refused("a.plmxml", PLMXML.format(location="block.jt").encode()[:500])
        loop = PLMXML.replace('name="block">', 'name="block" instanceRefs="id4">').format(location="block.jt")
        self.write("block.jt", made.jt_block("9.5", (10.0, 20.0, 30.0)))
        started = time.monotonic()
        try:
            self.read("a.plmxml", loop.encode())
        except ExchangeError:
            pass
        self.assertLess(time.monotonic() - started, 5)


class Recognition(Case):
    def test_the_content_decides_not_the_extension(self):
        records = made.block_records((1, 1, 1))
        for data, kind in ((made.xt_text(records), "Parasolid XT"), (made.jt_block("9.5", (1.0, 1.0, 1.0)), "JT"),
                           (made.nx_part(made.xt_binary(records, True, "partition")), "Siemens NX part")):
            self.assertEqual(self.read("part.prt", data).format, kind)

    def test_other_files_are_named(self):
        for data, word in ((b"#UGC:2 PART 1 2 3\n#-END_OF_UGC_HEADER\n", "Creo"), (b"ISO-10303-21;\nHEADER;", "STEP"),
                           (b"PK\3\4rest", "ZIP"), (b"", "empty"), (b"<?xml version='1.0'?><html/>", "<html>"),
                           (b"\0\1\2nothing known" * 9, "no NX, Parasolid, JT or PLM XML")):
            with self.subTest(word=word):
                message = self.refused("thing.prt", data, word)
                self.assertTrue(message.startswith("thing.prt is "))

    def test_a_folder_or_a_missing_file(self):
        for path in (self.folder, self.folder / "gone.prt"):
            with self.assertRaises(ExchangeError):
                exchange_read.read(str(path))

    def test_describe_lists_the_content_and_what_is_missing(self):
        text = exchange_read.describe(str(REAL / "mtc-one-part.jt"))
        for part in ("Kind: JT, JT 10.5", "1 solid", "35 faces, exact", "Not read:"):
            self.assertIn(part, text)

    def test_freecad_is_told_every_extension(self):
        init = (ROOT / "NXStyle" / "Init.py").read_text(encoding="utf-8")
        listed = {e for line in re.findall(r"\(([^()]*)\)\",\s*\"nxstyle\.nx_prt_import\"", init) for e in line.replace("*", "").split()}
        self.assertEqual(listed, set(exchange_read.EXTENSIONS))


class Hostile(Case):
    def test_damaged_files_end_in_a_result_or_a_clear_refusal(self):
        """Random damage, the same on every run: nothing else than ExchangeError may come out, and soon."""
        records = made.block_records((10, 20, 30))
        files = {"a.x_t": made.xt_text(records), "a.x_b": made.xt_binary(records, True),
                 "a.prt": made.nx_part(made.xt_binary(records, True, "partition")), "hub.prt": (REAL / "hub.prt").read_bytes()}
        files |= {f"{v}.jt": made.jt_assembly(v) for v in JT_VERSIONS}
        chance = random.Random(20261228)
        for name, whole in files.items():
            for turn in range(25):
                data = bytearray(whole)
                at = chance.randrange(len(data))
                if turn % 3 == 0:
                    del data[at:at + chance.randrange(1, 60)]
                elif turn % 3 == 1:
                    data[at] = chance.randrange(256)
                else:
                    data[at:at + 4] = chance.choice((b"\xff\xff\xff\x7f", b"\x7f\xff\xff\xff", b"\xff" * 4))
                started = time.monotonic()
                try:
                    self.read(name, bytes(data))
                except ExchangeError as err:
                    self.assertGreater(len(str(err)), 10)
                self.assertLess(time.monotonic() - started, 10, name)


class Rules(unittest.TestCase):
    def test_nothing_is_sewn_or_replaced_by_a_simple_shape(self):
        forbidden = {"makeBox", "makeCylinder", "makeSphere", "makeCone", "makeTorus", "makeWedge", "makePrism", "makeSolid",
                     "sewShape", "removeSplitter", "makeShapeFromMesh", "fix"}
        tree = ast.parse((ROOT / "NXStyle" / "nxstyle" / "exchange_occt.py").read_text(encoding="utf-8"))
        calls = {getattr(n.func, "attr", getattr(n.func, "id", "")) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        self.assertEqual(calls & forbidden, set())

    def test_no_vendor_schema_in_the_repository(self):
        found = [os.path.join(folder, f) for top in ("NXStyle", "tests", "docs") for folder, dirs, files in os.walk(ROOT / top)
                 if "node_modules" not in folder for f in files if f.endswith((".sch_txt", ".s_t"))]
        self.assertEqual(found, [])

    def test_the_readers_do_not_need_freecad(self):
        for path in (ROOT / "NXStyle" / "nxstyle").glob("*.py"):
            if re.match(r"(xt|jt)_|nx_(container|part|structure)|plmxml_read|exchange_(model|read|files)", path.stem):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"import (FreeCAD|Part|Mesh)\b", path.name)

    def test_matrices(self):
        turn = (0, -1, 0, 5, 1, 0, 0, 6, 0, 0, 1, 7, 0, 0, 0, 1)
        self.assertEqual(multiply(turn, IDENTITY), turn)
        self.assertTrue(is_rigid(turn))
        self.assertFalse(is_rigid((-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)), "a mirror is no placement")


if __name__ == "__main__":
    unittest.main()
