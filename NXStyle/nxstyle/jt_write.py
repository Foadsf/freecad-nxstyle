# SPDX-License-Identifier: LGPL-2.1-or-later
"""JT 8.1 files with triangles and exact Parasolid geometry (no FreeCAD).

Written from Siemens' published "JT File Format Reference" version 8.1; see the notice in
``jt_core``.  Version 8.1 is written because later versions describe triangles as a coded
mesh topology only, while this one also allows plain strips, stored without loss.  Readers
of later versions read it.

Every part becomes what the reference calls the convention: part, range LOD, group, shapes.
All lengths are millimetres; the exact geometry is in metres, as Parasolid has it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import struct
import uuid
import zlib

from . import jt_core as J

VERSION = "8.1"
_ATOM = 0x40000000              # the state real files give every property
_END = struct.pack("<i", 16) + b"\xff" * 16
PARASOLID = (13, 0)             # the release whose schema ``xt_write`` uses


class JTWriteError(ValueError):
    pass


@dataclass(eq=False)
class Shape:
    """Triangles of one colour: three points and three normals for each, one after the other."""

    points: list
    normals: list
    color: tuple | None = None


@dataclass(eq=False)
class Part:
    name: str
    shapes: list
    xt: bytes | None = None     # the exact bodies as neutral binary
    area: float = 0.0
    chordal: float = 0.0        # how far the triangles may be from the surface, mm
    angular: float = 0.0        # degrees
    properties: dict = field(default_factory=dict)


@dataclass(eq=False)
class Assembly:
    name: str
    children: list = field(default_factory=list)    # (Part or Assembly, 4x4 row-major matrix in mm, name)
    properties: dict = field(default_factory=dict)


def data(root, file_name: str) -> bytes:
    """The bytes of a file that holds ``root``."""
    return _Writer(file_name).run(root)


def _guid(name: uuid.UUID) -> bytes:
    return struct.pack("<IHH", *name.fields[:3]) + name.bytes[8:]


def _string(text: str) -> bytes:
    raw = text.encode("utf-16-le", "replace")
    return struct.pack("<i", len(raw) // 2) + raw


def _record(kind: uuid.UUID, base: int, content: bytes) -> bytes:
    body = _guid(kind) + bytes([base]) + content
    return struct.pack("<i", len(body)) + body


class _Extent:
    """What a node says about all that hangs below it."""

    def __init__(self) -> None:
        self.low, self.high = [math.inf] * 3, [-math.inf] * 3
        self.vertices = self.polygons = self.area = 0
        self.nodes = 1

    def point(self, p) -> None:
        self.low = [min(a, b) for a, b in zip(self.low, p)]
        self.high = [max(a, b) for a, b in zip(self.high, p)]

    def take(self, other, matrix=None) -> None:
        self.vertices += other.vertices
        self.polygons += other.polygons
        self.nodes += other.nodes
        self.area += other.area
        if other.low[0] > other.high[0]:
            return
        for i in range(8):
            p = [(other.high if i >> k & 1 else other.low)[k] for k in range(3)]
            if matrix:
                p = [sum(matrix[4 * r + c] * p[c] for c in range(3)) + matrix[4 * r + 3] for r in range(3)]
            self.point(p)

    def box(self) -> bytes:
        if self.low[0] > self.high[0]:
            return bytes(24)
        return struct.pack("<6f", *self.low, *self.high)

    def counts(self, nodes: int | None = None) -> bytes:
        nodes = self.nodes if nodes is None else nodes
        return struct.pack("<6i", self.vertices, self.vertices, nodes, nodes, self.polygons, self.polygons)


class _Writer:
    def __init__(self, file_name: str) -> None:
        self.file_name = file_name
        self.nodes: list = []
        self.attributes: list = []
        self.atoms: list = []
        self.owned: dict = {}           # node -> [(key, value)]
        self.texts: dict = {}           # equal strings are one atom
        self.materials: dict = {}
        self.done: dict = {}            # id(part) -> (node, extent)
        self.segments: list = []
        self.count = 0

    def _number(self) -> int:
        self.count += 1
        return self.count

    # ---- the scene graph
    def run(self, root) -> bytes:
        # the partition is node 0 and the first record; what it says about its content comes last
        child, extent = self._item(root)
        whole = _Extent()
        whole.take(extent)
        content = self._group(0, [child]) + struct.pack("<i", 1) + _string(self.file_name) + whole.box() \
            + struct.pack("<f", whole.area) + whole.counts() + whole.box()
        self.nodes.append(_record(J.PARTITION, 1, content))
        scene = b"".join(reversed(self.nodes)) + b"".join(self.attributes) + _END + b"".join(self.atoms) + _END
        scene += struct.pack("<hi", 1, len(self.owned))
        for node, pairs in self.owned.items():
            scene += struct.pack("<i", node) + b"".join(struct.pack("<ii", *p) for p in pairs) + bytes(4)
        first = self._segment(J.LSG, scene)
        return self._file(first)

    def _item(self, item):
        if id(item) not in self.done:
            self.done[id(item)] = self._assembly(item) if isinstance(item, Assembly) else self._part(item)
        return self.done[id(item)]

    @staticmethod
    def _base(number, attributes=()) -> bytes:
        return struct.pack("<iIi", number, 0, len(attributes)) + struct.pack(f"<{len(attributes)}i", *attributes)

    def _group(self, number, children, attributes=()) -> bytes:
        return self._base(number, attributes) + struct.pack("<i", len(children)) + struct.pack(f"<{len(children)}i", *children)

    def _describe(self, node, name, properties) -> None:
        self._own(node, "JT_PROP_MEASUREMENT_UNITS", "Millimeters")
        self._own(node, "JT_PROP_NAME", f"{name};0;0:")
        for key, value in properties.items():
            self._own(node, key, value)

    @staticmethod
    def _user(properties) -> dict:
        """Names of the user's own attributes end in two colons, as in the files of the CAD translators."""
        return {key if key.startswith(("JT_", "CAD_")) or key.endswith("::") else f"{key}::": value for key, value in properties.items()}

    def _assembly(self, item: Assembly):
        number, extent = self._number(), _Extent()
        instances = []
        for child, matrix, name in item.children:
            node, below = self._item(child)
            extent.take(below, matrix)
            extent.nodes += 1
            place = self._transform(matrix)
            instance = self._number()
            self.nodes.append(_record(J.INSTANCE, 0, self._base(instance, place) + struct.pack("<i", node)))
            self._own(instance, "JT_PROP_NAME", f"{_plain(name)}{'.asm' if isinstance(child, Assembly) else '.part'};0;{len(instances) + 1}:")
            instances.append(instance)
        self.nodes.append(_record(J.META_DATA, 1, self._group(number, instances) + struct.pack("<h", 1)))
        self._describe(number, _plain(item.name) + ".asm", self._user(item.properties))
        return number, extent

    def _part(self, item: Part):
        number, lod, group = self._number(), self._number(), self._number()
        extent = _Extent()
        shapes = []
        for shape in item.shapes:
            node, below = self._shape(shape)
            shapes.append(node)
            extent.take(below)
        extent.nodes += 2
        extent.area = item.area or extent.area
        self.nodes.append(_record(J.GROUP, 1, self._group(group, shapes)))
        # two reserved fields, no limits, and the point the distance to the eye is measured from
        middle = [(a + b) / 2 if a <= b else 0.0 for a, b in zip(extent.low, extent.high)]
        self.nodes.append(_record(J.RANGE_LOD, 1, self._group(lod, [group]) + struct.pack("<iii3f", 0, 0, 0, *middle)))
        self.nodes.append(_record(J.PART, 1, self._group(number, [lod]) + struct.pack("<hhi", 1, 1, 0)))
        properties = {"JT_PROP_ORIGINATING_BREPTYPE": "XTBrep" if item.xt else "None"}
        if item.chordal:
            properties.update({"Chordal::": f"{item.chordal:.6f}", "Angular::": f"{item.angular:.6f}"})
        self._describe(number, _plain(item.name) + ".part", {**self._user(item.properties), **properties})
        if item.xt:
            body = _record(J.XT_ELEMENT, 9, struct.pack("<4i", 1, *PARASOLID, len(item.xt)) + item.xt) + _END
            self._late(number, "JT_LLPROP_XTBREP", self._segment(J.XT_BREP, body), J.XT_BREP)
        return number, extent

    def _shape(self, shape: Shape):
        if not shape.points or len(shape.points) % 3 or len(shape.points) != len(shape.normals):
            raise JTWriteError("a shape without triangles, or with points and normals that do not match")
        number, extent = self._number(), _Extent()
        for p in shape.points:
            extent.point(p)
        extent.vertices, extent.polygons = len(shape.points), len(shape.points) // 3
        extent.area = sum(_area(*shape.points[i:i + 3]) for i in range(0, len(shape.points), 3))
        # memory unknown (0), no loss (0.0), one normal for each vertex, no texture, no colours, no quantization
        self.nodes.append(_record(J.TRI_STRIP_SHAPE, 2, self._base(number, self._material(shape.color)) + extent.box() + extent.box()
                                  + struct.pack("<f", extent.area) + extent.counts(1) + struct.pack("<if3i4B", 0, 0.0, 1, 0, 0, 0, 0, 0, 0)))
        raw = struct.pack(f"<{6 * len(shape.points)}f", *(v for p, n in zip(shape.points, shape.normals) for v in (*n, *p)))
        packed = zlib.compress(raw, 6)
        starts = range(0, len(shape.points) + 1, 3)
        # every value but the first four is stored as its difference from what a steady step would give
        steps = [v if i < 4 else 0 for i, v in enumerate(starts)]
        mesh = struct.pack("<h3B4B", 1, 1, 0, 0, 0, 0, 0, 0) + struct.pack("<Bi", 0, len(steps)) + struct.pack(f"<{len(steps)}i", *steps) \
            + struct.pack("<ii", len(raw), len(packed)) + packed
        body = _record(J.TRI_STRIP_LOD, 4, struct.pack("<hi4B", 1, 1, 0, 0, 0, 0) + struct.pack("<h", 1) + mesh) + _END
        self._late(number, "JT_LLPROP_SHAPEIMPL", self._segment(7, body), 7)
        return number, extent

    # ---- attributes and properties
    def _material(self, color) -> list:
        if color is None:
            return []
        color = tuple(round(min(1.0, max(0.0, float(c))), 6) for c in color[:3])
        if color not in self.materials:
            number = self.materials[color] = self._number()
            grey = (0.0, 0.0, 0.0, 1.0)
            self.attributes.append(_record(J.MATERIAL, 3, struct.pack("<iBIH", number, 0, 0, 0) + struct.pack(
                "<17f", *(0.2 * c for c in color), 1.0, *color, 1.0, 0.3, 0.3, 0.3, 1.0, *grey, 30.0)))
        return [self.materials[color]]

    def _transform(self, m) -> list:
        """The matrix is stored for row vectors, and only where it differs from the identity."""
        turned = [m[4 * c + r] for r in range(4) for c in range(4)]
        mask, values = 0, []
        for i, v in enumerate(turned):
            if v != (i % 5 == 0):
                mask |= 0x8000 >> i
                values.append(v)
        if not mask:
            return []
        number = self._number()
        self.attributes.append(_record(J.TRANSFORM, 3, struct.pack("<iBIH", number, 0, 0, mask) + struct.pack(f"<{len(values)}f", *values)))
        return [number]

    def _text(self, words: str) -> int:
        if words not in self.texts:
            number = self.texts[words] = self._number()
            self.atoms.append(_record(J.STRING_ATOM, 5, struct.pack("<iI", number, _ATOM) + _string(words)))
        return self.texts[words]

    def _own(self, node: int, key: str, value: str) -> None:
        self.owned.setdefault(node, []).append((self._text(key), self._text(str(value))))

    def _late(self, node: int, key: str, segment: uuid.UUID, kind: int) -> None:
        number = self._number()
        self.atoms.append(_record(J.LATE_LOADED_ATOM, 8, struct.pack("<iI", number, _ATOM) + _guid(segment) + struct.pack("<i", kind)))
        self.owned.setdefault(node, []).append((self._text(key), number))

    # ---- segments
    def _segment(self, kind: int, body: bytes) -> uuid.UUID:
        name = uuid.uuid4()
        if not 6 <= kind <= 16:
            packed = zlib.compress(body, 6)
            body = struct.pack("<IiB", 2, len(packed) + 1, 2) + packed
        self.segments.append((name, kind, body))
        return name

    def _file(self, first: uuid.UUID) -> bytes:
        head = f"Version {VERSION} JT".ljust(75).encode("ascii") + b" \n\r\n "
        at = len(head) + 1 + 4 + 4 + 16
        self.segments.sort(key=lambda s: s[1] != J.LSG)         # the scene first, for readers that stream
        size = 4 + 28 * len(self.segments)
        out, table = [], struct.pack("<i", len(self.segments))
        place = at + size
        for name, kind, body in self.segments:
            length = 24 + len(body)
            table += _guid(name) + struct.pack("<iiI", place, length, kind << 24)
            out.append(_guid(name) + struct.pack("<ii", kind, length) + body)
            place += length
        if place > 0x7FFFFFFF:
            raise JTWriteError("the file would be larger than JT 8.1 allows (2 GB)")
        return head + struct.pack("<Bii", 0, 0, at) + _guid(first) + table + b"".join(out)


def _area(a, b, c) -> float:
    u, v = [q - p for p, q in zip(a, b)], [q - p for p, q in zip(a, c)]
    return math.sqrt((u[1] * v[2] - u[2] * v[1]) ** 2 + (u[2] * v[0] - u[0] * v[2]) ** 2 + (u[0] * v[1] - u[1] * v[0]) ** 2) / 2


def _plain(name: str) -> str:
    """A name without the marks that end it in a JT name."""
    return (name or "Part").replace(";", "_").replace(":", "_")
