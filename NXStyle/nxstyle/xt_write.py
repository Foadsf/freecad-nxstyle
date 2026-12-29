# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parasolid XT files from boundary representations (no FreeCAD).

Follows the published "Parasolid XT Format Reference", with the record layout of schema
13006: a file that names this schema needs no description of its records, and every
later Parasolid reads it.  Where the reference is silent, NIST's NX parts decided: the
curve on a face of a tolerant edge runs along the fin in all 1060 cases there, and all
vertices of such edges carry a tolerance.

All lengths are metres.  ``brep_export`` makes the input from FreeCAD shapes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
import textwrap

from . import xt_schema

SCHEMA = "SCH_1300000_13006"
MODELLER = ": TRANSMIT FILE created by modeller version 1300000"
SIZE_BOX, RESOLUTION = 1000.0, 1e-8
_NULL_DOUBLE = -3.14158e13

(ASSEMBLY, INSTANCE, BODY, SHELL, FACE, LOOP, EDGE, FIN, VERTEX, REGION) = range(10, 20)
POINT, LINE, CIRCLE, ELLIPSE = 29, 30, 31, 32
PLANE, CYLINDER, CONE, SPHERE, TORUS, SWEPT = 50, 51, 52, 53, 54, 67
B_SURFACE, NURBS_SURF, B_CURVE, NURBS_CURVE = 124, 126, 134, 136
TRIMMED, SP_CURVE, OWNER = 133, 137, 141
_NO_NODE_ID = {ASSEMBLY, BODY, FIN}


class XTWriteError(ValueError):
    """The model breaks a rule of the format; the text says which."""


# ------------------------------------------------------------------ the model that is written

@dataclass(eq=False)
class Spline:
    """A B-spline curve; ``poles`` hold 2 or 3 coordinates, and w after them when it is rational (not multiplied in)."""

    degree: int
    poles: list
    knots: list                 # distinct
    mults: list
    rational: bool = False
    closed: bool = False        # closed and smooth there: written as periodic


@dataclass(eq=False)
class Curve:
    kind: int                   # LINE, CIRCLE, ELLIPSE or B_CURVE
    values: dict = field(default_factory=dict)      # the fields of the record
    spline: Spline | None = None


@dataclass(eq=False)
class Grid:
    """A B-spline surface; ``rows[i][j]`` belongs to the i-th u and the j-th v pole."""

    u_degree: int
    v_degree: int
    rows: list
    u_knots: list
    u_mults: list
    v_knots: list
    v_mults: list
    rational: bool = False
    u_closed: bool = False
    v_closed: bool = False


@dataclass(eq=False)
class Surface:
    kind: int
    values: dict = field(default_factory=dict)
    grid: Grid | None = None
    section: Curve | None = None        # of a SWEPT surface


@dataclass(eq=False)
class Vertex:
    point: tuple
    tolerance: float | None = None


@dataclass(eq=False)
class Edge:
    """From ``start`` to ``end`` along the curve; a ring has no vertices; with a tolerance it has no curve."""

    curve: Curve | None
    start: Vertex | None = None
    end: Vertex | None = None
    tolerance: float | None = None
    span: tuple | None = None           # parameters of start and end on the curve


@dataclass(eq=False)
class Fin:
    """The use of an edge by a face, which lies on its left."""

    edge: Edge
    forward: bool
    flat: Spline | None = None          # tolerant edges: along the fin, in the parameters of the surface
    ends: tuple | None = None           # and its two ends in space


@dataclass(eq=False)
class Face:
    surface: Surface
    natural: bool                       # the outside is where the surface's own normal points
    loops: list = field(default_factory=list)       # lists of fins, or a single Vertex
    color: tuple | None = None


@dataclass(eq=False)
class Body:
    """``shells[0]`` is the outer skin of a solid, the others its voids; a sheet has shells of faces."""

    kind: str                           # "solid" or "sheet"
    shells: list
    name: str = ""
    density: float | None = None        # kg/m3


@dataclass(eq=False)
class Assembly:
    name: str
    children: list = field(default_factory=list)    # (Body or Assembly, 4x4 row-major matrix in metres, name)


# ------------------------------------------------------------------ records

class _File:
    """Numbered records with every field of their layout."""

    def __init__(self) -> None:
        self.layouts = xt_schema.base_layouts()
        self.nodes: list = []               # index - 1 -> (kind, values)

    def add(self, kind: int, **values) -> int:
        fields = {f.name for f in self.layouts[kind][1]}
        if values.keys() - fields:
            raise AssertionError(f"{self.layouts[kind][0]} has no field {values.keys() - fields}")
        self.nodes.append((kind, values))
        return len(self.nodes)

    def set(self, index: int, **values) -> None:
        self.nodes[index - 1][1].update(values)

    def get(self, index: int, name: str):
        return self.nodes[index - 1][1].get(name)

    def chain(self, items: list, after="next", before="previous") -> int:
        """Link records in both directions; returns the head."""
        for one, two in zip(items, items[1:]):
            self.set(one, **{after: two})
            if before:
                self.set(two, **{before: one})
        return items[0] if items else 0

    def ring(self, items: list, after: str, before: str | None = None) -> None:
        for one, two in zip(items, [*items[1:], items[0]]):
            self.set(one, **{after: two})
            if before:
                self.set(two, **{before: one})

    def __iter__(self):
        """(kind, index, length of the variable field or None, [(code, value or list)])."""
        for index, (kind, values) in enumerate(self.nodes, 1):
            length, out = None, []
            for f in self.layouts[kind][1]:
                got = values.get(f.name)
                if f.elements == 0:
                    out.append((f.kind, got))
                    continue
                got = list(got or ())
                if f.elements == 1:
                    length = len(got)
                elif len(got) != f.elements:
                    if got:
                        raise AssertionError(f"{f.name} needs {f.elements} values")
                    got = [None] * f.elements
                out += [(f.kind, v) for v in got]
            yield kind, index, length, out


def binary(root) -> bytes:
    """Neutral binary: what stands in JT files, and in .x_b files."""
    ints = {"d": ">i", "n": ">h", "u": ">B", "t": ">i", "w": ">H"}

    def pointer(number):
        high, low = divmod(number, 32767)
        return struct.pack(">h", low + 1) if not high else struct.pack(">hh", -(low + 1), high)

    def write(code, value):
        if code == "p":
            return pointer(value or 0)
        if code == "f":
            return struct.pack(">d", _NULL_DOUBLE if value is None else value)
        if code in "vh":
            return struct.pack(">3d", *(value or (_NULL_DOUBLE,) * 3))
        if code == "i":
            return struct.pack(">2d", *(value or (_NULL_DOUBLE,) * 2))
        if code == "c":
            return (value or "?").encode("latin-1")
        if code == "l":
            return bytes([bool(value)])
        return struct.pack(ints[code], value or 0)

    modeller, schema = MODELLER.encode(), SCHEMA.encode()
    out = [b"PS\0\0", struct.pack(">H", len(modeller)), modeller, struct.pack(">i", len(schema)), schema, struct.pack(">i", 0)]
    for kind, index, length, values in _records(root):
        out.append(struct.pack(">H", kind) + (b"" if length is None else struct.pack(">i", length)) + pointer(index))
        out += [write(c, v) for c, v in values]
    return b"".join(out) + struct.pack(">H", 1) + pointer(0)


def text(root, key: str = "part") -> bytes:
    """Text with the readable header."""
    def number(value):
        if value != value or value in (float("inf"), float("-inf")):
            raise XTWriteError("a number of the model is not finite")
        short = repr(float(value))          # the shortest text that gives the same number again
        return f"{short[:-2] if short.endswith('.0') else short} "

    def write(code, value):
        if code == "f":
            return "?" if value is None else number(value)
        if code in "vh":
            return "?" if value is None else "".join(number(v) for v in value)
        if code == "i":
            return "??" if value is None else "".join(number(v) for v in value)
        if code == "c":
            return {"\\": "\\\\", "\0": "\\0", "\n": "\\n", "\r": "\\r"}.get(value, value or "?")
        if code == "l":
            return "T" if value else "F"
        return f"{value or 0} "

    out = [f"T{len(MODELLER)} {MODELLER}{len(SCHEMA)} {SCHEMA}0 "]
    for kind, index, length, values in _records(root):
        out.append(f"{kind} " + ("" if length is None else f"{length} ") + f"{index} " + "".join(write(c, v) for c, v in values))
    body = "".join(out) + "1 0 "
    lines, at = [], 0
    while at < len(body):
        end = min(at + 80, len(body))
        while end < len(body) and end > at + 1 and body[end - 1] == " ":
            end -= 1                        # as Parasolid does it: a blank starts the next line, as many programs drop one at an end
        lines.append(body[at:end])
        at = end
    return (header(key, "text") + "\n".join(lines) + "\n").encode("latin-1", "replace")


def header(key: str, form: str) -> str:
    """The readable part; it names no computer, no user and no folder."""
    plain = "".join(c if c.isascii() and (c.isalnum() or c in "_- ") else "_" for c in key)[:60] or "part"
    return textwrap.dedent(f"""\
        **ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz**************************
        **PARASOLID !"#$%&'()*+,-./:;<=>?@[\\]^_`{{|}}~0123456789**************************
        **PART1;
        MC=unspecified;
        MC_MODEL=unspecified;
        MC_ID=unspecified;
        OS=unspecified;
        OS_RELEASE=unspecified;
        FRU=nxstyle;
        APPL=freecad;
        SITE=unspecified;
        USER=unspecified;
        FORMAT={form};
        GUISE=transmit;
        KEY={plain.replace(' ', '^_')};
        FILE=unspecified;
        **PART2;
        SCH={SCHEMA};
        USFLD_SIZE=0;
        **PART3;
        **END_OF_HEADER*****************************************************************
        """)


def _records(root):
    file = _File()
    parts = root if isinstance(root, list) else [root]
    if not parts:
        raise XTWriteError("there is nothing to write")
    if len(parts) > 1:
        # several parts beside each other: a list of them is the first record
        head = file.add(74, n_entries=len(parts))
        writer = _Parts(file)
        file.set(head, entries=[writer.part(p) for p in parts])
    else:
        _Parts(file).part(parts[0])
    return file


# ------------------------------------------------------------------ parts

class _Parts:
    def __init__(self, file: _File) -> None:
        self.file = file
        self.done: dict = {}            # id(part) -> index
        self.uses: dict = {}            # index of a part -> its instances
        self.definitions: dict = {}     # attribute definitions are shared by the whole file

    def part(self, item) -> int:
        if id(item) not in self.done:
            if isinstance(item, Assembly):
                self._assembly(item)
            else:
                index = _Body(self, item).index
                self.done[id(item)] = index
        return self.done[id(item)]

    def _assembly(self, item: Assembly) -> None:
        file = self.file
        index = file.add(ASSEMBLY, res_size=SIZE_BOX, res_linear=RESOLUTION, state=1, type=1)
        self.done[id(item)] = index
        attributes = _Attributes(self, index)
        ids = iter(range(1, 1 << 30))
        if item.name:
            attributes.name(index, item.name)
        instances = []
        for child, matrix, name in item.children:
            made = file.add(INSTANCE, node_id=next(ids), type=1, assembly=index)
            m = matrix
            file.set(made, transform=file.add(
                100, node_id=next(ids), owner=made, scale=1.0, translation_vector=(m[3], m[7], m[11]),
                flag=(any(m[i] for i in (3, 7, 11)) * 1 + any(abs(m[i] - (i % 5 == 0)) > 1e-14 for i in range(11) if i % 4 != 3) * 2),
                rotation_matrix=[m[0], m[1], m[2], m[4], m[5], m[6], m[8], m[9], m[10]]))
            if name:
                attributes.name(made, name)
            instances.append((made, child))
        for made, child in instances:
            part = self.part(child)
            file.set(made, part=part)
            self.uses.setdefault(part, []).append(made)
            chain = self.uses[part]
            file.set(part, ref_instance=chain[0])
            if len(chain) > 1:
                file.chain(chain[-2:], "next_of_part", "prev_of_part")
        file.set(index, sub_instance=file.chain([i for i, _c in instances], "next_in_part", "prev_in_part"))
        last = attributes.finish(ids)
        file.set(index, highest_node_id=last)


class _Attributes:
    """The attributes of one part, by Parasolid's own definitions."""

    # name: number, what happens on rotate ... change, who may have it, types of the fields (2 real, 3 text)
    KNOWN = {
        "SDL/TYSA_COLOUR": (8001, (0, 0, 0, 0, 3, 5, 0, 0), (4, 6), (2,)),
        "SDL/TYSA_DENSITY": (8004, (0, 0, 0, 0, 3, 5, 0, 0), (2,), (2, 3)),
        "SDL/TYSA_NAME": (8017, (0, 0, 0, 0, 0, 0, 0, 0), tuple(range(13)), (3,)),
    }

    def __init__(self, parts: _Parts, part: int) -> None:
        self.parts, self.file, self.part = parts, parts.file, part
        self.made: dict = {}            # name of the definition -> attributes
        self.last: dict = {}            # owner -> its last attribute

    def _definition(self, name: str) -> int:
        known = self.parts.definitions
        if name not in known:
            number, actions, owners, fields = self.KNOWN[name]
            ident = self.file.add(79, string=name)
            known[name] = self.file.add(80, identifier=ident, type_id=number, actions=actions, fields=fields,
                                        legal_owners=[i in owners for i in range(14)])
        return known[name]

    def _add(self, name: str, owner: int, fields: list) -> None:
        index = self.file.add(81, definition=self._definition(name), owner=owner, fields=fields)
        if owner in self.last:
            self.file.chain([self.last[owner], index])
        else:
            self.file.set(owner, attributes_groups=index)
        self.last[owner] = index
        self.made.setdefault(name, []).append(index)

    def name(self, owner: int, words: str) -> None:
        self._add("SDL/TYSA_NAME", owner, [self.file.add(84, values=words.encode("latin-1", "replace").decode("latin-1"))])

    def color(self, owner: int, rgb) -> None:
        self._add("SDL/TYSA_COLOUR", owner, [self.file.add(83, values=[min(1.0, max(0.0, float(c))) for c in rgb[:3]])])

    def density(self, owner: int, value: float) -> None:
        self._add("SDL/TYSA_DENSITY", owner, [self.file.add(83, values=[float(value)]), self.file.add(84, values="KG/CU M ")])

    def finish(self, ids) -> int:
        """Link the attributes of each kind and list them in the part; returns the highest number given."""
        file = self.file
        last = 0
        for items in self.made.values():
            file.chain(items, "next_of_type", "previous_of_type")
            for index in items:
                last = next(ids)
                file.set(index, node_id=last)
        heads = [items[0] for items in self.made.values()]
        if heads:
            block = file.add(74, n_entries=len(heads), entries=heads + [0] * (20 - len(heads)))
            file.set(self.part, attribute_chains=file.add(
                70, owner=self.part, list_type=4, list_length=len(heads), block_length=20, size_of_entry=4, list_block=block,
                finger_block=block, finger_index=1, notransmit=True))
            return last
        return next(ids) - 1


class _Body:
    """One body: topology first, then the geometry in its chains."""

    def __init__(self, parts: _Parts, body: Body) -> None:
        self.parts, self.file, self.body = parts, parts.file, body
        file = self.file
        solid = body.kind == "solid"
        if not body.shells or not all(body.shells):
            raise XTWriteError("a body without faces")
        self.index = file.add(BODY, res_size=SIZE_BOX, res_linear=RESOLUTION, state=1, nom_geom_state=1, body_type=1 if solid else 3)
        self.surfaces: list = []
        self.curves: list = []
        self.points: list = []
        self.faces: dict = {}
        self.uses: dict = {}            # id(edge) -> (edge, [(fin, index)])
        self.arrivals: dict = {}        # id(vertex) -> (vertex, [index of each fin that ends there])
        self.shared: dict = {}          # index of geometry -> geometric owners
        shells = [self._shell(faces, solid) for faces in body.shells]
        self._edges(solid)
        self._vertices()
        self._regions(shells, solid)
        for ring in self.shared.values():
            file.ring(ring, "next", "previous")
        file.set(self.index, boundary_surface=file.chain(self.surfaces), boundary_curve=file.chain(self.curves),
                 boundary_point=file.chain(self.points))
        # numbers for everything that has one, in the order of the records
        ids = iter(range(1, 1 << 30))
        for index in range(self.index, len(file.nodes) + 1):
            kind, values = file.nodes[index - 1]
            if kind not in _NO_NODE_ID and "node_id" in {f.name for f in file.layouts[kind][1]} and values.get("node_id") is None:
                values["node_id"] = next(ids)
        attributes = _Attributes(parts, self.index)
        if body.name:
            attributes.name(self.index, body.name)
        if body.density:
            attributes.density(self.index, body.density)
        for face, index in self.faces.values():
            if face.color:
                attributes.color(index, face.color)
        file.set(self.index, highest_node_id=attributes.finish(ids))

    # ---- topology
    def _shell(self, faces, solid):
        indices = []
        for face in faces:
            if id(face) in self.faces:
                raise XTWriteError("a face that is used twice")
            index = self.file.add(FACE, sense="+" if face.natural else "-", tolerance=None)
            self.faces[id(face)] = face, index
            self.file.set(index, surface=self._surface(face.surface, index))
            loops = [self._loop(loop, index, face) for loop in face.loops]
            self.file.set(index, loop=self.file.chain(loops, "next", None))
            indices.append(index)
        return indices

    def _loop(self, loop, face_index, face) -> int:
        file = self.file
        index = file.add(LOOP, face=face_index)
        if isinstance(loop, Vertex):
            fin = file.add(FIN, loop=index, sense="+")
            file.set(fin, forward=fin, backward=fin)
            self._arrive(fin, loop)
            file.set(index, halfedge=fin)
            return index
        if not loop:
            raise XTWriteError("a loop without edges")
        fins = []
        for i, fin in enumerate(loop):
            here = fin.edge.end if fin.forward else fin.edge.start
            after = loop[(i + 1) % len(loop)]
            there = after.edge.start if after.forward else after.edge.end
            if here is not there or here is None and len(loop) > 1:
                raise XTWriteError("the edges around a face do not meet")
            number = file.add(FIN, loop=index, sense="+" if fin.forward else "-")
            self.uses.setdefault(id(fin.edge), (fin.edge, []))[1].append((fin, number))
            if here is not None:
                self._arrive(number, here)
            if fin.edge.tolerance is not None:
                file.set(number, curve=self._on_surface(fin, number, file.get(face_index, "surface")))
            fins.append(number)
        file.ring(fins, "forward", "backward")
        file.set(index, halfedge=fins[0])
        return index

    def _arrive(self, fin: int, vertex: Vertex) -> None:
        self.arrivals.setdefault(id(vertex), (vertex, []))[1].append(fin)

    def _edges(self, solid) -> None:
        file = self.file
        made = []
        for edge, uses in self.uses.values():
            forward = [n for f, n in uses if f.forward]
            back = [n for f, n in uses if not f.forward]
            if len(forward) > 1 or len(back) > 1 or solid and len(uses) != 2:
                raise XTWriteError(f"an edge has {len(uses)} faces, or they face different ways; "
                                   f"a {self.body.kind} has {'two' if solid else 'one or two'} that agree")
            index = file.add(EDGE, tolerance=edge.tolerance, owner=self.index)
            for side, vertex in ((forward, edge.end), (back, edge.start)):
                if not side:
                    # An open edge of a sheet has a second fin that belongs to no loop.  The reference keeps
                    # it out of the chain at its vertex; Parasolid's own files have it there.
                    side.append(file.add(FIN, sense="+" if side is forward else "-"))
                    if vertex is not None:
                        self._arrive(side[0], vertex)
            one, two = forward[0], back[0]
            file.set(one, edge=index, other=two)
            file.set(two, edge=index, other=one)
            file.set(index, halfedge=one)
            if edge.tolerance is None:
                file.set(index, curve=self._edge_curve(edge, index))
            elif edge.start is None:
                raise XTWriteError("a tolerant edge without vertices")
            made.append(index)
        file.set(self.index, edge=file.chain(made))

    def _vertices(self) -> None:
        file = self.file
        made = []
        for vertex, fins in self.arrivals.values():
            index = file.add(VERTEX, tolerance=vertex.tolerance, owner=self.index, halfedge=fins[0])
            point = file.add(POINT, owner=index, pvec=tuple(vertex.point))
            self.points.append(point)
            file.set(index, point=point)
            file.chain(fins, "next_at_vx", None)
            for fin in fins:
                file.set(fin, vertex=index)
            made.append(index)

        file.set(self.index, vertex=file.chain(made))

    def _regions(self, shells, solid) -> None:
        """Outside space, the material, and one more space for each void."""
        file = self.file
        outside = file.add(REGION, body=self.index, type="V")
        regions = [outside]
        if not solid:
            made = []
            for faces in shells:
                shell = file.add(SHELL, body=self.index, region=outside, face=faces[0], front_face=faces[0])
                self._own(faces, shell, shell)
                made.append(shell)
            file.set(outside, shell=file.chain(made, "next", None))
            file.set(self.index, shell=made[0], region=outside)
            return
        material = file.add(REGION, body=self.index, type="S")
        regions.append(material)
        inner = []
        for i, faces in enumerate(shells):
            if i == 0:
                space = outside
            else:
                space = file.add(REGION, body=self.index, type="V")
                regions.append(space)
            front = file.add(SHELL, region=space, front_face=faces[0])
            back = file.add(SHELL, body=self.index, region=material, face=faces[0])
            file.set(space, shell=front)
            self._own(faces, back, front)
            inner.append(back)
        file.set(material, shell=file.chain(inner, "next", None))
        file.chain(regions)
        file.set(self.index, shell=inner[0], region=outside)

    def _own(self, faces, back, front) -> None:
        for face in faces:
            self.file.set(face, shell=back, front_shell=front)
        self.file.chain(faces)
        self.file.chain(faces, "next_front", "previous_front")

    # ---- geometry
    def _depend(self, on: int, owner: int) -> None:
        """Geometry that others are defined by names them in a ring."""
        index = self.file.add(OWNER, owner=owner, shared_geometry=on)
        if on not in self.shared:
            self.file.set(on, geometric_owner=index)
        self.shared.setdefault(on, []).append(index)

    def _surface(self, surface: Surface, owner: int) -> int:
        file = self.file
        index = file.add(surface.kind, owner=owner, sense="+", **surface.values)
        self.surfaces.append(index)
        if surface.grid is not None:
            file.set(index, nurbs=self._grid(surface.grid))
        if surface.section is not None:
            section = self._curve(surface.section, self.index)
            file.set(index, section=section)
            self._depend(section, index)
        return index

    def _curve(self, curve: Curve, owner: int) -> int:
        index = self.file.add(curve.kind, owner=owner, sense="+", **curve.values)
        self.curves.append(index)
        if curve.spline is not None:
            self.file.set(index, nurbs=self._spline(curve.spline))
        return index

    def _edge_curve(self, edge: Edge, index: int) -> int:
        """The curve itself, or a trimmed one when a vertex lies on it within a tolerance only."""
        if all(v is None or v.tolerance is None for v in (edge.start, edge.end)):
            return self._curve(edge.curve, index)
        if edge.span is None:
            raise XTWriteError("an edge between tolerant vertices needs its parameters")
        (low, first), (high, last) = edge.span
        trimmed = self.file.add(TRIMMED, owner=index, sense="+", point_1=first, point_2=last, parm_1=low, parm_2=high)
        self.curves.append(trimmed)
        basis = self._curve(edge.curve, self.index)
        self.file.set(trimmed, basis_curve=basis)
        self._depend(basis, trimmed)
        return trimmed

    def _on_surface(self, fin: Fin, number: int, surface: int) -> int:
        file, flat = self.file, fin.flat
        if flat is None or fin.ends is None:
            raise XTWriteError("a tolerant edge needs a curve on each of its faces")
        plain = file.add(B_CURVE, node_id=0, sense="+", nurbs=self._spline(flat))
        curve = file.add(SP_CURVE, owner=self.index, sense="+", surface=surface, b_curve=plain)
        trimmed = file.add(TRIMMED, owner=number, sense="+", basis_curve=curve, point_1=fin.ends[0], point_2=fin.ends[1],
                           parm_1=flat.knots[0], parm_2=flat.knots[-1])
        self.curves += [trimmed, curve]
        self._depend(surface, curve)
        self._depend(curve, trimmed)
        return trimmed

    def _spline(self, s: Spline) -> int:
        file = self.file
        count = len(s.poles)
        if count + s.degree + 1 != sum(s.mults) or len(s.knots) != len(s.mults):
            raise XTWriteError("a B-spline with the wrong number of knots")
        dim = len(s.poles[0])
        return file.add(NURBS_CURVE, degree=s.degree, n_vertices=count, vertex_dim=dim, n_knots=len(s.knots),
                        knot_type=_knot_type(s.degree, s.mults), periodic=s.closed, closed=s.closed, rational=s.rational,
                        curve_form=1, bspline_vertices=file.add(45, vertices=_flat(s.poles, s.rational)),
                        knot_mult=file.add(127, mult=s.mults), knots=file.add(128, knots=s.knots))

    def _grid(self, g: Grid) -> int:
        file = self.file
        rows, columns = len(g.rows), len(g.rows[0])
        if rows + g.u_degree + 1 != sum(g.u_mults) or columns + g.v_degree + 1 != sum(g.v_mults):
            raise XTWriteError("a B-spline surface with the wrong number of knots")
        return file.add(
            NURBS_SURF, u_periodic=g.u_closed, v_periodic=g.v_closed, u_closed=g.u_closed, v_closed=g.v_closed,
            u_degree=g.u_degree, v_degree=g.v_degree, n_u_vertices=rows, n_v_vertices=columns, rational=g.rational,
            u_knot_type=_knot_type(g.u_degree, g.u_mults), v_knot_type=_knot_type(g.v_degree, g.v_mults),
            n_u_knots=len(g.u_knots), n_v_knots=len(g.v_knots), surface_form=1, vertex_dim=len(g.rows[0][0]),
            bspline_vertices=file.add(45, vertices=_flat([p for row in g.rows for p in row], g.rational)),
            u_knot_mult=file.add(127, mult=g.u_mults), v_knot_mult=file.add(127, mult=g.v_mults),
            u_knots=file.add(128, knots=g.u_knots), v_knots=file.add(128, knots=g.v_knots))


def _flat(poles, rational) -> list:
    """Parasolid keeps rational poles multiplied by their weight."""
    if not rational:
        return [v for p in poles for v in p]
    return [v for p in poles for v in (*(x * p[-1] for x in p[:-1]), p[-1])]


def _knot_type(degree: int, mults: list) -> int:
    if mults[0] == mults[-1] == degree + 1:
        return 5 if all(m == degree for m in mults[1:-1]) else 6
    return 2
