# SPDX-License-Identifier: LGPL-2.1-or-later
"""The file level of JT, the lightweight format Siemens PLM products exchange.

Written from two published documents: Siemens' "JT File Format Reference"
version 9.5 revision D, and version 10, which is also ISO 14306.  They allow
applications that read JT to be written and passed on, with this notice:
the JT data format and its data structures are copyright Siemens Industry
Software Inc.; JT is a trademark of Siemens.  No JT Open toolkit code is used.

A JT file is a header, a table of contents, and segments.  One segment holds
the "logical scene graph": the tree of assemblies and parts with their names,
units, colours and positions.  Shapes (triangles) and exact B-rep live in
segments of their own that the scene graph points at.

This module opens the file, unpacks segments and reads the scene graph.  The
triangles are decoded in :mod:`jt_mesh`, and :mod:`jt_read` puts it together.
"""

import lzma
import re
import struct
import uuid
import zlib


class JTError(ValueError):
    """The file is not JT, is damaged, or uses something not supported."""


#: No segment of a real file unpacks to more than this.
UNPACK_LIMIT = 1 << 30
#: Entries in a table of contents or children of a node, at most.
COUNT_LIMIT = 5_000_000

LSG = 1
PMI = 3
META = 4
SHAPE = 6
XT_BREP = 17
JT_BREP = 2
ULP = 20
MULTI_XT = 30


def _class(text):
    return uuid.UUID(text)


_TAIL = "-2ac8-11d1-9b6b-0080c7bb5997"
END_OF_ELEMENTS = _class("ffffffff-ffff-ffff-ffff-ffffffffffff")

PARTITION = _class("10dd103e" + _TAIL)
GROUP = _class("10dd101b" + _TAIL)
INSTANCE = _class("10dd102a" + _TAIL)
LOD = _class("10dd102c" + _TAIL)
RANGE_LOD = _class("10dd104c" + _TAIL)
SWITCH = _class("10dd10f3" + _TAIL)
BASE_NODE = _class("10dd1035" + _TAIL)
PART = _class("ce357244-38fb-11d1-a506-006097bdc6e1")
META_DATA = _class("ce357245-38fb-11d1-a506-006097bdc6e1")
GROUPS = {PARTITION, GROUP, LOD, RANGE_LOD, SWITCH, PART, META_DATA}

TRI_STRIP_SHAPE = _class("10dd1077" + _TAIL)
POLYGON_SHAPE = _class("10dd1048" + _TAIL)
POLYLINE_SHAPE = _class("10dd1046" + _TAIL)
POINT_SHAPE = _class("98134716-0010-0818-1998-080009835d5a")
NULL_SHAPE = _class("d239e7b6-dd77-4289-a07d-b0ee79f79494")

MATERIAL = _class("10dd1030" + _TAIL)
TRANSFORM = _class("10dd1083" + _TAIL)

STRING_ATOM = _class("10dd106e" + _TAIL)
INTEGER_ATOM = _class("10dd102b" + _TAIL)
FLOAT_ATOM = _class("10dd1019" + _TAIL)
REFERENCE_ATOM = _class("10dd1004" + _TAIL)
DATE_ATOM = _class("ce357246-38fb-11d1-a506-006097bdc6e1")
LATE_LOADED_ATOM = _class("e0b05be5-fbbd-11d1-a3a7-00aa00d10954")

XT_ELEMENT = _class("873a70e0-2ac9-11d1-9b6b-0080c7bb5997")
TRI_STRIP_LOD = _class("10dd10ab" + _TAIL)
POLYGON_LOD = _class("10dd109f" + _TAIL)
POLYLINE_LOD = _class("10dd10a1" + _TAIL)


class Reader:
    """A cursor over bytes that refuses to run past their end."""

    def __init__(self, data, order, position=0):
        self.data = data
        self.order = order
        self.at = position
        self._formats = {
            code: struct.Struct(order + code) for code in "bBhHiIqQfd"}

    def _one(self, code):
        form = self._formats[code]
        if self.at + form.size > len(self.data):
            raise JTError("the file ends in the middle of a record")
        value = form.unpack_from(self.data, self.at)[0]
        self.at += form.size
        return value

    def i8(self):
        return self._one("b")

    def u8(self):
        return self._one("B")

    def i16(self):
        return self._one("h")

    def u16(self):
        return self._one("H")

    def i32(self):
        return self._one("i")

    def u32(self):
        return self._one("I")

    def u64(self):
        return self._one("Q")

    def f32(self):
        return self._one("f")

    def many(self, code, count):
        size = struct.calcsize(code) * count
        if count < 0 or self.at + size > len(self.data):
            raise JTError("the file ends in the middle of a list")
        values = struct.unpack_from("%s%d%s" % (self.order, count, code),
                                    self.data, self.at)
        self.at += size
        return values

    def raw(self, count):
        if count < 0 or self.at + count > len(self.data):
            raise JTError("the file ends in the middle of a block")
        block = self.data[self.at:self.at + count]
        self.at += count
        return block

    def guid(self):
        first, second, third = self._one("I"), self._one("H"), self._one("H")
        rest = self.raw(8)
        return uuid.UUID(fields=(first, second, third, rest[0], rest[1],
                                 int.from_bytes(rest[2:], "big")))

    def text(self):
        """An MbString: a count and that many UTF-16 units."""
        count = self.i32()
        if count < 0 or count > COUNT_LIMIT:
            raise JTError("a text of %d characters" % count)
        block = self.raw(count * 2)
        name = "utf-16-le" if self.order == "<" else "utf-16-be"
        return block.decode(name, "replace")

    def left(self):
        return len(self.data) - self.at


class File:
    """An opened JT file: its version and where every segment is."""

    def __init__(self, data):
        if not is_jt(data[:80]):
            raise JTError("this is not a JT file")
        try:
            self.version = tuple(
                int(x) for x in
                data[:80].decode("latin-1").split()[1].split("."))[:2]
        except (ValueError, IndexError):
            raise JTError("the JT version cannot be read") from None
        self.major = self.version[0]
        if self.major < 8 or self.major > 10:
            raise JTError(
                "JT version %d.%d is not supported (8.0 to 10.x are)"
                % self.version)
        self.data = data
        if len(data) < 81:
            raise JTError("the file ends inside its header")
        self.order = "<" if data[80] == 0 else ">"
        reader = Reader(data, self.order, 85)
        table = reader.u64() if self.major >= 10 else reader.i32()
        self.scene = reader.guid()
        if not 0 < table < len(data):
            raise JTError("the table of contents is outside the file; "
                          "the file is probably cut short")
        reader.at = table
        count = reader.i32()
        entry = 32 if self.major >= 10 else 28
        if count < 0 or count * entry > len(data):
            raise JTError("the table of contents is damaged")
        self.segments = {}
        for _ in range(count):
            name = reader.guid()
            start = reader.u64() if self.major >= 10 else reader.i32()
            length = reader.u32()
            kind = reader.u32() >> 24
            self.segments[name] = (start, length, kind)

    def kinds(self):
        """How many segments of each type there are."""
        found = {}
        for _start, _length, kind in self.segments.values():
            found[kind] = found.get(kind, 0) + 1
        return found

    def segment(self, name):
        """The content of a segment after its header, unpacked."""
        if name not in self.segments:
            raise JTError("a segment the file refers to is missing")
        start, length, kind = self.segments[name]
        if start < 0 or start + length > len(self.data) or length < 24:
            raise JTError("a segment lies outside the file; "
                          "the file is probably cut short")
        body = self.data[start + 24:start + length]
        if SHAPE <= kind <= 16:
            return body
        reader = Reader(body, self.order)
        flag = reader.i32()
        packed = reader.i32()
        method = reader.u8()
        if flag not in (2, 3) or method == 1:
            # The three fields are there in either case; they only say that
            # nothing is packed.
            return body[9:]
        block = reader.raw(packed - 1)
        if method == 2:
            return _unpack(zlib.decompressobj(), block)
        if method == 3:
            return _unpack(lzma.LZMADecompressor(), block)
        raise JTError("a segment is packed in an unknown way (%d)" % method)

    def elements(self, body, start=0):
        """Yield (class, base type, id, reader, end) until the end marker."""
        reader = Reader(body, self.order, start)
        while reader.left() >= 20:
            length = reader.i32()
            begin = reader.at
            if length < 16 or begin + length > len(body):
                raise JTError("a record says it is longer than the file")
            kind = reader.guid()
            if kind == END_OF_ELEMENTS:
                return
            base = reader.u8()
            name = reader.i32() if length >= 21 else -1
            inner = Reader(body, self.order, reader.at)
            yield kind, base, name, inner, begin + length
            reader.at = begin + length

    def after_elements(self, body, start=0):
        """Where the bytes after an end marker begin."""
        reader = Reader(body, self.order, start)
        while reader.left() >= 20:
            length = reader.i32()
            begin = reader.at
            if length < 16 or begin + length > len(body):
                raise JTError("a record says it is longer than the file")
            kind = reader.guid()
            reader.at = begin + length
            if kind == END_OF_ELEMENTS:
                return reader.at
        return len(body)


def is_jt(head):
    """Whether these first bytes start a JT file."""
    return re.match(rb"Version \d{1,2}\.\d", head) is not None


def _unpack(tool, block):
    try:
        # real segments shrink to a tenth or so; more than a thousandth is no JT data
        limit = min(UNPACK_LIMIT, max(1 << 24, 1000 * len(block)))
        data = tool.decompress(block, limit)
    except (zlib.error, lzma.LZMAError) as error:
        raise JTError("a packed segment is damaged (%s)" % error) from None
    if len(data) >= limit:
        raise JTError("a packed segment is unreasonably large")
    return data

class Node:
    """A node of the scene graph."""

    __slots__ = ("kind", "number", "ignored", "attributes", "children",
                 "file_name", "box", "properties")

    def __init__(self, kind, number):
        self.kind = kind
        self.number = number
        self.ignored = False
        self.attributes = []
        self.children = []
        self.file_name = ""
        self.box = None
        self.properties = {}


class Attribute:
    """A colour or a position attached to a node."""

    __slots__ = ("kind", "ignored", "final", "forced", "matrix", "color",
                 "transparency")

    def __init__(self, kind):
        self.kind = kind
        self.ignored = self.final = self.forced = False
        self.matrix = None
        self.color = None
        self.transparency = 0.0


class LateLoaded:
    """A pointer to a segment with shapes, exact geometry or metadata."""

    __slots__ = ("segment", "kind")

    def __init__(self, segment, kind):
        self.segment = segment
        self.kind = kind


class Scene:
    """The scene graph: nodes, attributes and properties by number."""

    def __init__(self, file):
        self.file = file
        self.major = file.major
        body = file.segment(file.scene)
        self.nodes = {}
        self.attributes = {}
        self.unknown = 0
        self.root = None
        for kind, base, number, reader, end in file.elements(body):
            if kind in (MATERIAL, TRANSFORM):
                self.attributes[number] = self._attribute(kind, reader,
                                                           end)
            elif base in (0, 1, 2):
                node = self._node(kind, base, number, reader)
                self.nodes[number] = node
                if self.root is None:
                    self.root = node
            elif base != 3:
                self.unknown += 1
            if reader.at > end:
                raise JTError("a record of the scene graph is damaged")
        if self.root is None:
            raise JTError("the file has no scene graph")
        middle = file.after_elements(body)
        atoms = {}
        for kind, _base, number, reader, end in file.elements(body, middle):
            atoms[number] = self._atom(kind, reader)
            if reader.at > end:
                raise JTError("a property of the scene graph is damaged")
        self._properties(
            Reader(body, file.order, file.after_elements(body, middle)),
            atoms)

    # -- pieces of records ---------------------------------------------------

    def _version(self, reader):
        """The version field that JT 9 and later put before each part."""
        if self.major >= 10:
            return reader.u8()
        if self.major == 9:
            return reader.i16()
        return 1

    def _list(self, reader):
        count = reader.i32()
        if count < 0 or count > COUNT_LIMIT:
            raise JTError("a list of %d entries in the scene graph" % count)
        return list(reader.many("i", count))

    def _node(self, kind, base, number, reader):
        node = Node(kind, number)
        self._version(reader)
        node.ignored = bool(reader.u32() & 1)
        node.attributes = self._list(reader)
        if kind == INSTANCE:
            self._version(reader)
            node.children = [reader.i32()]
        elif base == 1 or kind in GROUPS:
            self._version(reader)
            node.children = self._list(reader)
        if kind == PARTITION:
            if self.major >= 10:
                reader.u8()
            reader.i32()
            node.file_name = reader.text()
            node.box = reader.many("f", 6)
        return node

    def _attribute(self, kind, reader, end):
        result = Attribute(kind)
        self._version(reader)
        state = reader.u8()
        result.final = bool(state & 1)
        result.forced = bool(state & 2)
        result.ignored = bool(state & 4)
        reader.u32()
        if self.major >= 10:
            reader.u32()
        self._version(reader)
        if kind == TRANSFORM:
            mask = reader.u16()
            values = [1.0 if i % 5 == 0 else 0.0 for i in range(16)]
            stored = [i for i in range(16) if mask & (0x8000 >> i)]
            # The reference shows single precision; JT 10.5 files hold double
            # precision.  The length of the record tells them apart.
            wide = end - reader.at >= 8 * len(stored)
            for i, value in zip(stored, reader.many(
                    "d" if wide else "f", len(stored))):
                values[i] = value
            result.matrix = tuple(values)
        else:
            reader.u16()
            reader.many("f", 4)
            red, green, blue, alpha = reader.many("f", 4)
            result.color = tuple(min(max(x, 0.0), 1.0)
                                 for x in (red, green, blue))
            result.transparency = min(max(1.0 - alpha, 0.0), 1.0)
        return result

    def _atom(self, kind, reader):
        self._version(reader)
        reader.u32()
        if kind not in (STRING_ATOM, INTEGER_ATOM, FLOAT_ATOM, DATE_ATOM,
                        LATE_LOADED_ATOM):
            return None
        self._version(reader)
        if kind == STRING_ATOM:
            return reader.text()
        if kind == INTEGER_ATOM:
            return reader.i32()
        if kind == FLOAT_ATOM:
            return reader.f32()
        if kind == DATE_ATOM:
            year, month, day, hour, minute, second = reader.many("h", 6)
            return "%04d-%02d-%02d %02d:%02d:%02d" % (
                year, month + 1, day, hour, minute, second)
        return LateLoaded(reader.guid(), reader.i32())

    def _properties(self, reader, atoms):
        if reader.left() < 6:
            return
        reader.i16()
        for _ in range(reader.i32()):
            owner = self.nodes.get(reader.i32())
            while True:
                key = reader.i32()
                if key == 0:
                    break
                value = atoms.get(reader.i32())
                name = atoms.get(key)
                if owner is not None and name is not None:
                    owner.properties[str(name)] = value
