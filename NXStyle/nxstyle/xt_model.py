# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parts, instances and attributes in a decoded Parasolid XT stream (no FreeCAD)."""

from __future__ import annotations

from dataclasses import dataclass, field

from .xt_core import Node, XTDamagedError, XTStream

ASSEMBLY, INSTANCE, BODY, SHELL, FACE, LOOP, EDGE, FIN, VERTEX, REGION = range(10, 20)
POINT = 29
LINE, CIRCLE, ELLIPSE, INTERSECTION, CHART, LIMIT = 30, 31, 32, 38, 40, 41
PLANE, CYLINDER, CONE, SPHERE, TORUS, BLENDED_EDGE, BLEND_BOUND, OFFSET, SWEPT, SPUN = 50, 51, 52, 53, 54, 56, 59, 60, 67, 68
LIST_BLOCK, ATTRIBUTE, GROUP, MEMBER, TRANSFORM, WORLD = 74, 81, 90, 91, 100, 101
PE_SURF, B_SURFACE, PE_CURVE, TRIMMED, B_CURVE, SP_CURVE = 120, 124, 130, 133, 134, 137

KINDS = {1: "solid", 2: "wire", 3: "sheet", 6: "general"}
MAX_DEPTH = 64


@dataclass
class Placement:
    """``x' = (rotation . x + translation) * scale``; metres."""

    rotation: tuple = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0)
    translation: tuple = (0.0, 0.0, 0.0)
    scale: float = 1.0


@dataclass
class Part:
    """A body or an assembly of the stream."""

    index: int
    kind: str                                    # solid, wire, sheet, general or assembly
    attributes: dict = field(default_factory=dict)
    children: list = field(default_factory=list)  # of an assembly: (part index, Placement, attributes)

    @property
    def name(self) -> str:
        for key in ("SDL/TYSA_UNAME", "SDL/TYSA_NAME"):
            text = _text(self.attributes.get(key))
            if text:
                return text
        return ""

    @property
    def color(self):
        return rgb(self.attributes)

    @property
    def layer(self):
        for item in self.attributes.get("SDL/TYSA_LAYER") or ():
            if isinstance(item, list) and len(item) == 1 and isinstance(item[0], int):
                return item[0]
        return None

    @property
    def density(self):
        """kg/m3, when the file states it in a unit that says so."""
        got = self.attributes.get("SDL/TYSA_DENSITY") or ()
        value = next((v[0] for v in got if isinstance(v, list) and v and isinstance(v[0], float)), None)
        return value


def _text(values) -> str:
    for item in values or ():
        if isinstance(item, str) and item.strip("\0 "):
            return item.strip("\0 ")
    return ""


def rgb(attributes):
    for item in attributes.get("SDL/TYSA_COLOUR") or ():
        if isinstance(item, list) and len(item) >= 3 and all(isinstance(c, float) and 0 <= c <= 1 for c in item[:3]):
            return tuple(item[:3])
    return None


class Model:
    def __init__(self, stream: XTStream) -> None:
        self.stream, self.nodes = stream, stream.nodes

    def node(self, index, *kinds) -> Node:
        got = self.nodes.get(index or 0)
        if got is None:
            raise XTDamagedError(f"record {index} is referred to and missing")
        if kinds and got.kind not in kinds:
            raise XTDamagedError(f"record {index} is a {self.stream.names[got.kind]} where another kind is needed")
        return got

    def chain(self, first, link="next", *kinds) -> list[Node]:
        """The linked records from ``first``; a link to nowhere ends it, a loop is damage."""
        out: list[Node] = []
        seen: set[int] = set()
        at = first or 0
        while at in self.nodes:
            if at in seen:
                raise XTDamagedError(f"the chain of records from {first} runs in a circle")
            seen.add(at)
            got = self.node(at, *kinds)
            out.append(got)
            at = got.get(link) or 0
        return out

    # ------------------------------------------------------------------ attributes
    def attributes(self, owner: Node) -> dict:
        """``{definition name: [field values]}`` of one record, in the file's own names."""
        out: dict = {}
        at, seen = owner.get("attributes_groups") or 0, set()
        while at in self.nodes and at not in seen:
            seen.add(at)
            item = self.nodes[at]
            if item.kind == ATTRIBUTE:
                definition = self.nodes.get(item.get("definition") or 0)
                ident = self.nodes.get(definition.get("identifier") or 0) if definition else None
                if ident is not None:
                    out.setdefault(ident.get("string") or "", [self._values(i) for i in item.get("fields") or ()])
            at = item.get("next") or 0
        return out

    def _values(self, index):
        got = self.nodes.get(index or 0)
        if got is None:
            return None
        values = got.get("values")
        if got.kind == 98 and isinstance(values, list):
            return "".join(chr(c) for c in values if c)
        return values

    # ------------------------------------------------------------------ parts
    def roots(self) -> list[int]:
        """The parts the file presents: the root body or assembly, the parts of a list, or the live bodies."""
        first = self.nodes.get(1)
        if first is None:
            raise XTDamagedError("record 1, the root of the file, is missing")
        if first.kind in (BODY, ASSEMBLY):
            return [1]
        if first.kind == LIST_BLOCK:
            out = []
            for block in self.chain(1, "next_block", LIST_BLOCK):
                out += [i for i in block["entries"] if i in self.nodes]
            return [i for i in out if self.nodes[i].kind in (BODY, ASSEMBLY)]
        if first.kind == WORLD:
            assemblies = [n.index for n in self.chain(first["assembly"], "next", ASSEMBLY)]
            used = {c for a in assemblies for c, _p, _a in self.part(a).children}
            top = [a for a in assemblies if a not in used]
            return top + [n.index for n in self.chain(first["body"], "next", BODY) if n.index not in used]
        raise XTDamagedError(f"the root of the file is a {self.stream.names[first.kind]}, not a part")

    def part(self, index: int) -> Part:
        got = self.node(index, BODY, ASSEMBLY)
        if got.kind == BODY:
            kind = KINDS.get(got["body_type"])
            if kind is None:
                raise XTDamagedError(f"body {index} has the unknown type {got['body_type']}")
            return Part(index, kind, self.attributes(got))
        children = []
        for item in self.chain(got["sub_instance"], "next_in_part", INSTANCE):
            children.append((item["part"], self.placement(item["transform"]), self.attributes(item)))
        return Part(index, "assembly", self.attributes(got), children)

    def placement(self, index) -> Placement:
        if not index or index not in self.nodes:
            return Placement()
        got = self.node(index, TRANSFORM)
        return Placement(tuple(got["rotation_matrix"]), got["translation_vector"], got["scale"] or 1.0)

    # ------------------------------------------------------------------ topology of a body
    def shells(self, body: Node) -> list[tuple[str, int, list[Node]]]:
        """``(kind, region, faces)`` per shell; kind is ``solid`` for the skin of material, else ``sheet``."""
        kind = KINDS.get(body["body_type"], "")
        out = []
        if self.nodes.get(body.get("region") or 0) is None:
            # before regions existed every shell of a solid was the skin of material
            for shell in self.chain(body["shell"], "next", SHELL):
                out.append(("solid" if kind == "solid" else "sheet", 0, self.chain(shell["face"], "next", FACE)))
            return out
        in_solid: set[int] = set()
        regions = self.chain(body["region"], "next", REGION)
        for region in regions:
            if region["type"] == "S":
                for shell in self.chain(region["shell"], "next", SHELL):
                    faces = self.chain(shell["face"], "next", FACE)
                    in_solid.update(f.index for f in faces)
                    out.append(("solid", region.index, faces))
        for region in regions:
            if region["type"] != "S":
                for shell in self.chain(region["shell"], "next", SHELL):
                    faces = [f for f in self.chain(shell["face"], "next", FACE) if f.index not in in_solid]
                    if faces:
                        in_solid.update(f.index for f in faces)
                        out.append(("sheet", region.index, faces))
        return out

    def has_wires(self, body: Node) -> bool:
        return any(shell.get("edge") in self.nodes and "region" in shell.values
                   for region in self.chain(body.get("region"), "next", REGION)
                   for shell in self.chain(region["shell"], "next", SHELL))

    def facet_data(self, body: Node) -> list[str]:
        """Names of facet or lattice content the body carries, which has no exact surface."""
        return [name for name in ("mesh", "polyline", "lattice", "boundary_mesh", "boundary_polyline", "boundary_lattice")
                if self.nodes.get(body.get(name) or 0) is not None]

    def fins(self, loop: Node) -> list[Node]:
        first = loop["halfedge"]
        out: list[Node] = []
        at, seen = first, set()
        while at in self.nodes and at not in seen:
            seen.add(at)
            got = self.node(at, FIN)
            out.append(got)
            at = got["forward"]
        if at != first or not out:
            raise XTDamagedError(f"the edges of loop {loop.index} do not close")
        return out

    def positive(self, fin: Node, edge: Node) -> bool:
        """Whether the fin runs with its edge; old files leave it to the order of the fins."""
        sense = fin.get("sense")
        return sense == "+" if sense is not None else edge["halfedge"] == fin.index

    def ends(self, edge: Node):
        """Start and end vertex of an edge, or ``(None, None)`` for a ring edge."""
        one = self.node(edge["halfedge"], FIN)
        two = self.node(one["other"], FIN)
        if not self.positive(one, edge):
            one, two = two, one
        end, start = self.nodes.get(one["vertex"] or 0), self.nodes.get(two["vertex"] or 0)
        if (start is None) != (end is None):
            raise XTDamagedError(f"edge {edge.index} has a vertex at one end only")
        return start, end

    def at(self, vertex: Node):
        place = self.node(vertex["point"], POINT)["pvec"]
        if place is None:
            raise XTDamagedError(f"vertex {vertex.index} has no position")
        return place
