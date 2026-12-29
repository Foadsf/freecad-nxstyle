# SPDX-License-Identifier: LGPL-2.1-or-later
"""Small Parasolid, NX and JT files made byte by byte from the published formats, for the tests.

Everything here shows one block whose size the caller gives, so that volume, area and
box are known without any CAD system.  The writers know the formats, not the readers:
the Parasolid records follow the XT Format Reference, the JT ones the JT references
8.1, 9.5 and 10.  Real files are in ``tests/data/nx``; both kinds are needed, as a
mistake about the format could be made the same way in a writer and in a reader.
"""

import lzma
import struct
import uuid
import zlib

# ---------------------------------------------------------------- Parasolid XT

#: Fields of schema 13006 as the reference lists them: name and type code.
_GEOMETRY = "node_id:d attributes:p owner:p next:p previous:p geometric_owner:p sense:c "
FIELDS = {
    12: "highest_id:d attributes:p chains:p surface:p curve:p point:p key:p res_size:f res_linear:f ref_instance:p next:p "
        "previous:p state:u owner:p body_type:u nom_geom:u shell:p boundary_surface:p boundary_curve:p boundary_point:p "
        "region:p edge:p vertex:p",
    13: "node_id:d attributes:p body:p next:p face:p edge:p vertex:p region:p front_face:p",
    14: "node_id:d attributes:p tolerance:f next:p previous:p loop:p shell:p surface:p sense:c next_on:p previous_on:p "
        "next_front:p previous_front:p front_shell:p",
    15: "node_id:d attributes:p halfedge:p face:p next:p",
    16: "node_id:d attributes:p tolerance:f halfedge:p previous:p next:p curve:p next_on:p previous_on:p owner:p",
    17: "attributes:p loop:p forward:p backward:p vertex:p other:p edge:p curve:p next_at_vx:p sense:c",
    18: "node_id:d attributes:p halfedge:p previous:p next:p point:p tolerance:f owner:p",
    19: "node_id:d attributes:p body:p next:p previous:p shell:p type:c",
    29: "node_id:d attributes:p owner:p next:p previous:p pvec:v",
    30: _GEOMETRY + "pvec:v direction:v",
    50: _GEOMETRY + "pvec:v normal:v x_axis:v",
    79: "string:c*",
    80: "next:p identifier:p type_id:d actions:u8 field_names:p legal_owners:l14 fields:u*",
    81: "node_id:d definition:p owner:p next:p previous:p next_of_type:p previous_of_type:p fields:p*",
    83: "values:f*",
}
_NULL = -3.14158e13


def block_records(size, at=(0.0, 0.0, 0.0), colors=()):
    """The records of a solid block, ``size`` and ``at`` in millimetres: ``[(type, number, {field: value})]``.

    ``colors`` are up to six (r, g, b) for its sides: -x, +x, -y, +y, -z, +z.
    """
    size, at = [v / 1000.0 for v in size], [v / 1000.0 for v in at]
    numbers = iter(range(1, 1000))
    body, outside, inside, front, back = (next(numbers) for _ in range(5))
    corners = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
    vertex = {c: (next(numbers), next(numbers)) for c in corners}        # vertex, point
    # corners of each side in the order that keeps the material on the left, seen from outside
    sides = [((-1, 0, 0), [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0)]), ((1, 0, 0), [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
             ((0, -1, 0), [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)]), ((0, 1, 0), [(0, 1, 0), (0, 1, 1), (1, 1, 1), (1, 1, 0)]),
             ((0, 0, -1), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 0, 0)]), ((0, 0, 1), [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)])]
    face = [(next(numbers), next(numbers), next(numbers)) for _ in sides]        # face, loop, plane
    fin = {}
    for s, (_n, ring) in enumerate(sides):
        for i, start in enumerate(ring):
            fin[start, ring[(i + 1) % 4]] = (next(numbers), s, i)
    edges = {frozenset(k): (next(numbers), next(numbers), k) for k in fin if k == tuple(sorted(k))}

    def place(corner):
        return tuple(a + c * s for a, c, s in zip(at, corner, size))

    def chain(items, i):
        return {"next": items[i + 1] if i + 1 < len(items) else 0, "previous": items[i - 1] if i else 0}

    vertices, points = [v for v, _p in vertex.values()], [p for _v, p in vertex.values()]
    faces, planes = [f for f, _l, _p in face], [p for _f, _l, p in face]
    edge_numbers, lines = [e for e, _c, _k in edges.values()], [c for _e, c, _k in edges.values()]
    out = [(12, body, {"highest_id": 200, "surface": planes[0], "curve": lines[0], "point": points[0], "res_size": 1000.0,
                       "res_linear": 1e-8, "state": 1, "body_type": 1, "nom_geom": 1, "shell": back, "region": outside,
                       "edge": edge_numbers[0], "vertex": vertices[0]}),
           (19, outside, {"body": body, "next": inside, "shell": front, "type": "V"}),
           (19, inside, {"body": body, "previous": outside, "shell": back, "type": "S"}),
           (13, front, {"body": body, "region": outside, "front_face": faces[0]}),
           (13, back, {"body": body, "region": inside, "face": faces[0]})]
    for i, (corner, (number, point)) in enumerate(vertex.items()):
        ends = next(f for (_a, b), (f, _s, _i) in fin.items() if b == corner)
        out.append((18, number, {"halfedge": ends, "point": point, "tolerance": None, "owner": body, **chain(vertices, i)}))
        out.append((29, point, {"owner": number, "pvec": place(corner), **chain(points, i)}))
    for s, (normal, ring) in enumerate(sides):
        number, loop, plane = face[s]
        ahead = chain(faces, s)
        fins = [fin[ring[i], ring[(i + 1) % 4]][0] for i in range(4)]
        out.append((14, number, {"tolerance": None, "loop": loop, "shell": back, "surface": plane, "sense": "+",
                                 "next_front": ahead["next"], "previous_front": ahead["previous"], "front_shell": front, **ahead}))
        out.append((15, loop, {"halfedge": fins[0], "face": number}))
        x_axis = (0.0, 1.0, 0.0) if normal[0] else (1.0, 0.0, 0.0)
        out.append((50, plane, {"owner": number, "sense": "+", "pvec": place(ring[0]), "normal": tuple(map(float, normal)),
                                "x_axis": x_axis, **chain(planes, s)}))
        for i in range(4):
            here = (ring[i], ring[(i + 1) % 4])
            edge, _line, first = edges[frozenset(here)]
            out.append((17, fins[i], {"loop": loop, "forward": fins[(i + 1) % 4], "backward": fins[i - 1],
                                      "vertex": vertex[here[1]][0], "other": fin[here[1], here[0]][0], "edge": edge,
                                      "sense": "+" if here == first else "-"}))
    for i, (number, line, (start, end)) in enumerate(edges.values()):
        along = tuple(float(b - a) for a, b in zip(start, end))
        out.append((16, number, {"tolerance": None, "halfedge": fin[start, end][0], "curve": line, "owner": body,
                                 **chain(edge_numbers, i)}))
        out.append((30, line, {"owner": number, "sense": "+", "pvec": place(start), "direction": along, **chain(lines, i)}))
    if colors:
        name, definition = next(numbers), next(numbers)
        out.append((79, name, {"string": "SDL/TYSA_COLOUR"}))
        out.append((80, definition, {"identifier": name, "type_id": 8001, "actions": [0] * 8, "legal_owners": [False] * 14,
                                     "fields": [2]}))
        for side, color in enumerate(colors):
            attribute, values = next(numbers), next(numbers)
            out.append((81, attribute, {"definition": definition, "owner": faces[side], "fields": [values]}))
            out.append((83, values, {"values": list(color)}))
            next(v for k, n, v in out if n == faces[side])["attributes"] = attribute
    return [(kind, number, {"node_id": number, **values}) for kind, number, values in out]


def _values(kind, values, write):
    """The fields of a record in order; ``write(code, value)`` writes one."""
    for name, code in (f.split(":") for f in FIELDS[kind].split()):
        item = values.get(name)
        if len(code) == 1:
            yield write(code, item)
        else:
            yield from (write(code[0], v) for v in item)


def _length(kind, values):
    """The number of values in the last field, for the records where that differs."""
    name, code = FIELDS[kind].split()[-1].split(":")
    return len(values[name]) if code.endswith("*") else None


_MODELLER = ": TRANSMIT FILE created by modeller version 3300171"
_BARE = "SCH_1300000_13006"              # a file of Parasolid 13, which describes nothing itself
_DESCRIBED = "SCH_3300171_33103_13006"   # a later one, where each first record says how it differs


def xt_binary(records, described=False, guise=""):
    """Neutral binary.  With ``described`` the vertex records get a field that the base schema does not have."""
    schema = (_DESCRIBED if described else _BARE).encode()
    modeller = _MODELLER.replace("FILE", f"FILE ({guise})" if guise else "FILE").encode()

    def pointer(number):
        quotient, rest = divmod(number, 32767)
        return struct.pack(">h", rest + 1) if not quotient else struct.pack(">hh", -(rest + 1), quotient)

    def value(code, item):
        if code == "p":
            return pointer(item or 0)
        if code == "v":
            return struct.pack(">3d", *item)
        if code == "f":
            return struct.pack(">d", _NULL if item is None else item)
        if code == "c":
            return (item or "+").encode()
        if code == "l":
            return bytes([bool(item)])
        return struct.pack({"d": ">i", "u": ">B"}[code], item or 0)

    out = [b"PS\0\0", struct.pack(">H", len(modeller)), modeller, struct.pack(">i", len(schema)), schema]
    if described:
        out.append(struct.pack(">H", 200))
    out.append(struct.pack(">i", 0))
    seen = set()
    for kind, number, values in records:
        fields = [f.split(":") for f in FIELDS[kind].split()]
        out.append(struct.pack(">H", kind))
        if described and kind not in seen:
            if kind == 18:                   # copy every field, then add a whole number called "extra"
                out.append(bytes([len(fields) + 1]) + b"C" * len(fields) + b"A" + b"\5extra" + struct.pack(">H", 0)
                           + pointer(0) + b"\1d" + b"Z")
            else:
                out.append(b"\xff")
        seen.add(kind)
        length = _length(kind, values)
        out.append((b"" if length is None else struct.pack(">i", length)) + pointer(number))
        out += _values(kind, values, value)
        if described and kind == 18:
            out.append(struct.pack(">i", 7))
    return b"".join(out) + struct.pack(">H", 1) + pointer(0)


def xt_text(records):
    """Text with the readable header, broken into lines of at most 80 characters."""
    def value(code, item):
        if code == "p":
            return f"{item or 0} "
        if code == "v":
            return "".join(f"{v!r} " for v in item)
        if code == "f":
            return "?" if item is None else f"{item!r} "
        if code == "c":
            return item or "+"
        if code == "l":
            return "T" if item else "F"
        return f"{item or 0} "

    body = f"T{len(_MODELLER)} {_MODELLER}{len(_BARE)} {_BARE}0 "
    for kind, number, values in records:
        length = _length(kind, values)
        body += f"{kind} " + ("" if length is None else f"{length} ") + f"{number} " + "".join(_values(kind, values, value))
    body += "1 0 "
    lines = []
    while body:
        cut = min(80, len(body))
        while cut < len(body) and cut > 1 and (body[cut - 1] == " " or body[cut] == " "):
            cut -= 1
        lines.append(body[:cut])
        body = body[cut:]
    head = ("**ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz**************************\n"
            "**PARASOLID !\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~0123456789**************************\n"
            "**PART1;\nMC=test;\nFORMAT=text;\nGUISE=transmit;\nKEY=block;\n**PART2;\n"
            f"SCH={_BARE};\nUSFLD_SIZE=0;\n**PART3;\n"
            "**END_OF_HEADER*****************************************************************\n")
    return (head + "\n".join(lines) + "\n").encode()


# ---------------------------------------------------------------- NX containers

def splmsstr(streams):
    """The container of later NX releases, with half of its directory at the end as NX does it."""
    names = list(streams)
    first, second = names[:1], names[1:]

    def directory(items, places):
        return b"".join(struct.pack("<I", len(n) + 6) + b"/Root/" + n.encode() + struct.pack("<QQ", *places.get(n, (0, 0)))
                        for n in items)

    at = 0x23 + len(directory(first, {}))
    places, body = {}, b""
    for name in names:
        places[name] = (at + len(body), len(streams[name]))
        body += streams[name]
    end = at + len(body)
    head = b"SPLMSSTR" + bytes([6]) + bytes(8) + struct.pack("<Q", end) + b"HEADER" + struct.pack("<I", len(first))
    return (head + directory(first, places) + body + b"FOOTER" + struct.pack("<I", len(second)) + directory(second, places))


def nx_part(partition, **streams):
    """A part file: its Parasolid partition as a zlib block among other bytes, and more streams by name."""
    model = b"\0\1model" * 5 + zlib.compress(partition) + b"\0" * 9
    return splmsstr({"UG_PART/UG_PART": model, **{k.replace("__", "/"): v for k, v in streams.items()}})


# ---------------------------------------------------------------- JT

_TAIL = "-2ac8-11d1-9b6b-0080c7bb5997"
PARTITION, GROUP, INSTANCE, TRI_STRIP, TRANSFORM, MATERIAL, STRING, SHAPE_LOD = (
    uuid.UUID(n + _TAIL) for n in ("10dd103e", "10dd101b", "10dd102a", "10dd1077", "10dd1083", "10dd1030", "10dd106e", "10dd10ab"))
PART = uuid.UUID("ce357244-38fb-11d1-a506-006097bdc6e1")
META = uuid.UUID("ce357245-38fb-11d1-a506-006097bdc6e1")
LATE = uuid.UUID("e0b05be5-fbbd-11d1-a3a7-00aa00d10954")
XT_BREP = uuid.UUID("873a70e0-2ac9-11d1-9b6b-0080c7bb5997")
_END = struct.pack("<i", 16) + b"\xff" * 16

#: A block as the walk over its mesh meets it: the corners of each side by number, and where they are.
QUADS = [(0, 1, 2, 3), (3, 2, 4, 5), (3, 5, 6, 0), (5, 4, 7, 6), (6, 7, 1, 0), (7, 4, 2, 1)]
CORNERS = [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0), (1, 1, 1), (1, 1, 0), (1, 0, 0), (1, 0, 1)]


def _guid(name):
    return struct.pack("<IHH", *name.fields[:3]) + name.bytes[8:]


def _mix(a, b, c):
    m = 0xFFFFFFFF
    for right_1, left, right_2 in ((13, 8, 13), (12, 16, 5), (3, 10, 15)):
        a = (a - b - c & m) ^ c >> right_1
        b = (b - c - a & m) ^ (a << left & m)
        c = (c - a - b & m) ^ b >> right_2
    return a, b, c


def hash32(words, seed=0):
    """The hash of the JT references (R. Jenkins, public domain), on 32-bit words."""
    m = 0xFFFFFFFF
    words = [w & m for w in words]
    a = b = 0x9E3779B9
    c, rest = seed, list(words)
    while len(rest) >= 3:
        a, b, c = _mix(a + rest[0] & m, b + rest[1] & m, c + rest[2] & m)
        rest = rest[3:]
    rest += [0, 0]
    return _mix(a + rest[0] & m, b + rest[1] & m, c + len(words) & m)[2]


def hash16(shorts, seed=0):
    m = 0xFFFFFFFF
    a = b = 0x9E3779B9
    c, rest = seed, list(shorts)
    while len(rest) >= 6:
        a, b, c = _mix(a + rest[0] + (rest[1] << 16) & m, b + rest[2] + (rest[3] << 16) & m, c + rest[4] + (rest[5] << 16) & m)
        rest = rest[6:]
    rest += [0] * 6
    return _mix(a + rest[0] + (rest[1] << 16) & m, b + rest[2] + (rest[3] << 16) & m, c + len(shorts) + (rest[4] << 16) & m)[2]


def packet(values, major):
    """Whole numbers without compression."""
    raw = struct.pack(f"<{len(values)}I", *(v & 0xFFFFFFFF for v in values))
    if major == 8:
        return struct.pack("<Bi", 0, len(values)) + raw
    if not values:
        return struct.pack("<i", 0)
    return struct.pack("<iBi", len(values), 0, 32 * len(values)) + raw


def _steps(values):
    """Each value after the fourth as the difference to the one before."""
    return [v if i < 4 else v - values[i - 1] for i, v in enumerate(values)]


def _mesh(size, at, major):
    places = [tuple(a + c * s for a, c, s in zip(at, corner, size)) for corner in CORNERS]
    if major == 8:
        points = [places[i] for a, b, c, d in QUADS for i in (a, b, d, c)]          # one strip for each side
        starts = [4 * i for i in range(7)]
        steps = [v if i < 4 else v - 2 * starts[i - 1] + starts[i - 2] for i, v in enumerate(starts)]
        raw = struct.pack(f"<{3 * len(points)}f", *(v for p in points for v in p))
        packed = zlib.compress(raw)
        return struct.pack("<h3B4B", 1, 0, 0, 0, 0, 0, 0, 0) + packet(steps, 8) + struct.pack("<ii", len(raw), len(packed)) + packed
    degrees = [[], [], [], [3] * 7, [3], [], [], []]
    lists = degrees + [[4] * 6, [0] * 6]
    seed = 0
    for part in lists:
        seed = hash32(part, seed)
    seed = hash16([0] * 6, seed)
    masks = 8 + (1 if major >= 10 else 2)
    for _ in range(masks + 3):
        seed = hash32([], seed)
    out = b"".join(packet(part, major) for part in lists) + packet([0] * 6, major) + packet([], major) * masks
    out += struct.pack("<i", 0) + packet([], major) * 2 + struct.pack("<I", seed)
    out += struct.pack("<Q4sii", 2, bytes(4), 8, 8)
    out += struct.pack("<iB", 8, 3) + struct.pack("<ffB", 0.0, 0.0, 0) * 3
    seed = 0
    for axis in range(3):
        raw = struct.unpack("<8I", struct.pack("<8f", *(p[axis] for p in places)))
        seed = hash32(raw, seed)
        if major >= 10:
            out += packet(_steps(raw), major)
        else:
            out += packet(_steps([v >> 23 for v in raw]), major) + packet(_steps([v & 0x7FFFFF for v in raw]), major)
    return out + struct.pack("<I", seed)


def _shape(size, at, major):
    mesh = _mesh(size, at, major)
    if major == 8:
        body = _guid(SHAPE_LOD) + b"\4" + struct.pack("<hii", 1, 0, 0) + struct.pack("<h", 1) + mesh
    else:
        version = b"\1" if major >= 10 else b"\1\0"
        body = _guid(SHAPE_LOD) + b"\4" + struct.pack("<i", 0) + version * 2 + struct.pack("<Q", 2)
        inner = version + bytes(4) + version + mesh
        if major >= 10:
            body += struct.pack("<i", 21 + len(inner)) + _guid(SHAPE_LOD) + b"\4" + struct.pack("<i", 0)
        body += inner
    return struct.pack("<i", len(body)) + body + _END


class JT:
    """A JT file in the making.  Nodes are numbered from 0, the root, in the order they are added."""

    def __init__(self, version):
        self.name, self.major = version, int(version.split(".")[0])
        self.nodes, self.attributes, self.atoms, self.owned, self.segments = [], [], [], {}, []
        self.count = 0

    def _number(self):
        self.count += 1
        return self.count

    def _version(self):
        return b"" if self.major == 8 else b"\1" if self.major >= 10 else b"\1\0"

    def _record(self, kind, base, number, content):
        body = _guid(kind) + bytes([base]) + struct.pack("<i", number) + content
        return struct.pack("<i", len(body)) + body

    def _state(self, kind, content):
        number = self._number()
        head = self._version() + struct.pack("<BI", 0, 0) + (bytes(4) if self.major >= 10 else b"") + self._version()
        self.attributes.append(self._record(kind, 3, number, head + content))
        return number

    def move(self, rows):
        """A placement as four rows: the three axes and the origin."""
        flat = [v for row, last in zip(rows, (0.0, 0.0, 0.0, 1.0)) for v in (*row, last)]
        return self._state(TRANSFORM, struct.pack("<H", 0xFFFF) + struct.pack("<16d" if self.major >= 10 else "<16f", *flat))

    def color(self, red, green, blue):
        return self._state(MATERIAL, struct.pack("<H12f", 0, 0, 0, 0, 1, red, green, blue, 1, 0, 0, 0, 1) + struct.pack("<f", 1))

    def text(self, words):
        number = self._number()
        content = self._version() + bytes(4) + self._version() + struct.pack("<i", len(words)) + words.encode("utf-16-le")
        self.atoms.append(self._record(STRING, 5, number, content))
        return number

    def late(self, segment, kind):
        number = self._number()
        content = self._version() + bytes(4) + self._version() + _guid(segment) + struct.pack("<iii", kind, 0, 1)
        self.atoms.append(self._record(LATE, 8, number, content))
        return number

    def node(self, kind, number, children=(), attributes=(), **texts):
        head = self._version() + struct.pack("<Ii", 0, len(attributes)) + struct.pack(f"<{len(attributes)}i", *attributes)
        if kind == INSTANCE:
            head += self._version() + struct.pack("<i", children[0])
        elif kind != TRI_STRIP:
            head += self._version() + struct.pack("<i", len(children)) + struct.pack(f"<{len(children)}i", *children)
        if kind == PARTITION:
            head += (b"\0" if self.major >= 10 else b"") + struct.pack("<ii6f", 0, 0, 0, 0, 0, 0, 0, 0)
        self.nodes.append(self._record(kind, 2 if kind == TRI_STRIP else 1 if kind != INSTANCE else 0, number, head))
        for key, value in texts.items():
            self.owned.setdefault(number, []).append((self.text(key), self.text(value)))

    def segment(self, kind, body):
        name = uuid.uuid5(uuid.NAMESPACE_OID, f"{self.name}/{len(self.segments)}/{kind}")
        self.segments.append((name, kind, body))
        return name

    def part(self, number, size, at=(0.0, 0.0, 0.0), xt=None, **texts):
        """A part with one shape below it, node ``number + 1``, and perhaps exact geometry."""
        self.node(PART, number, [number + 1], **texts)
        self.node(TRI_STRIP, number + 1)
        shape = self.segment(6, _shape(size, at, self.major))
        self.owned.setdefault(number + 1, []).append((self.text("JT_LLPROP_SHAPEIMPL"), self.late(shape, 6)))
        if xt is not None:
            if self.major == 8:
                head = struct.pack("<iii", 1, 13, 0)
            elif self.major == 9:
                head = struct.pack("<iiiii", 0, 1, 13, 0, 0)
            else:
                head = struct.pack("<iBBiiiB", 0, 1, 0, 13, 0, 0, 0)
            body = _guid(XT_BREP) + b"\4" + head + struct.pack("<i", len(xt)) + xt
            brep = self.segment(17, struct.pack("<i", len(body)) + body + _END)
            self.owned.setdefault(number, []).append((self.text("JT_LLPROP_XTBREP"), self.late(brep, 17)))

    def data(self):
        scene = b"".join(self.nodes + self.attributes) + _END + b"".join(self.atoms) + _END
        scene += struct.pack("<hi", 1, len(self.owned))
        for number, pairs in self.owned.items():
            scene += struct.pack("<i", number) + b"".join(struct.pack("<ii", *p) for p in pairs) + bytes(4)
        root = self.segment(1, scene)
        head = f"Version {self.name} JT  made by a test".ljust(80).encode() + bytes(5)
        size = len(head) + (8 if self.major >= 10 else 4) + 16 + 4 * (self.major < 10)
        body, table = b"", struct.pack("<i", len(self.segments))
        for name, kind, content in self.segments:
            if kind == 6:
                stored = content
            elif self.major >= 10:
                packed = lzma.compress(content, format=lzma.FORMAT_XZ)
                stored = struct.pack("<iiB", 3, len(packed) + 1, 3) + packed
            else:
                packed = zlib.compress(content)
                stored = struct.pack("<iiB", 2, len(packed) + 1, 2) + packed
            table += _guid(name) + struct.pack("<QII" if self.major >= 10 else "<iII", size + len(body), 24 + len(stored), kind << 24)
            body += _guid(name) + struct.pack("<ii", kind, 24 + len(stored)) + stored
        start = struct.pack("<Q" if self.major >= 10 else "<i", size + len(body)) + _guid(root) + bytes(4) * (self.major < 10)
        self.segments.pop()
        return head + start + body + table


def jt_block(version, size, xt=None, unit="Millimeters", at=(0.0, 0.0, 0.0)):
    """One part of the given size in the unit of the file."""
    file = JT(version)
    file.count = 100
    file.node(PARTITION, 0, [1], JT_PROP_MEASUREMENT_UNITS=unit)
    file.part(1, size, at, xt, JT_PROP_NAME="block.part;0;0:", **{"Finish::": "ground"})
    return file.data()


def jt_assembly(version):
    """An inch assembly that uses an inch block of 1 x 2 x 3 twice, and once a metric one of 10 x 20 x 30.

    The metric part hangs in the inch assembly with a scale of 1/25.4 in its placement, as
    real files have it.
    """
    file = JT(version)
    file.count = 100
    k = 1 / 25.4
    turned = file.move([(0, 1, 0), (-1, 0, 0), (0, 0, 1), (4, 5, 6)])
    metric = file.move([(k, 0, 0), (0, k, 0), (0, 0, k), (10, 0, 0)])
    red = file.color(1.0, 0.0, 0.0)
    file.node(PARTITION, 0, [1], JT_PROP_MEASUREMENT_UNITS="Inches")
    file.node(META, 1, [2, 3, 4], JT_PROP_NAME="machine.asm;0;0:", JT_PROP_MEASUREMENT_UNITS="Inches")
    file.node(INSTANCE, 2, [10], JT_PROP_NAME="plate.part;0;1:")
    file.node(INSTANCE, 3, [10], [turned], JT_PROP_NAME="plate.part;0;2:")
    file.node(INSTANCE, 4, [20], [metric, red], JT_PROP_NAME="pin.part;0;3:")
    file.part(10, (1.0, 2.0, 3.0), JT_PROP_NAME="plate.part;0;1:", JT_PROP_MEASUREMENT_UNITS="Inches")
    file.part(20, (10.0, 20.0, 30.0), JT_PROP_NAME="pin.part;0;3:", JT_PROP_MEASUREMENT_UNITS="Millimeters")
    return file.data()
