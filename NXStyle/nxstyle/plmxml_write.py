# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLM XML product structure (no FreeCAD): the tree and the placements, with a JT file for each part.

The elements are those of Siemens' published schema that the sample files use: a part names
its components (``instanceRefs``), a component names its part (``partRef``) and carries a
matrix for row vectors in metres, and a part refers to the file with its shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from datetime import datetime
from xml.etree import ElementTree as ET

NAMESPACE = "http://www.plmxml.org/Schemas/PLMXMLSchema"
MM = 1000.0


@dataclass(eq=False)
class Node:
    """A part with the name of its file, or an assembly with children as (Node, 4x4 row-major matrix in mm, name)."""

    name: str
    file: str = ""
    box: tuple | None = None            # (min x, y, z, max x, y, z) in mm
    children: list = field(default_factory=list)
    properties: dict = field(default_factory=dict)


def data(root: Node) -> bytes:
    now = datetime.now()
    top = ET.Element("PLMXML", {"xmlns": NAMESPACE, "schemaVersion": "6", "date": f"{now:%Y-%m-%d}", "time": f"{now:%H:%M:%S}",
                                "author": "FreeCAD NX-Style"})
    product = ET.SubElement(top, "ProductDef", {"id": "id1"})
    graph = ET.SubElement(product, "InstanceGraph", {"id": "id2"})
    count = 2
    done: dict = {}

    def number(kind="id") -> str:
        nonlocal count
        count += 1
        return f"{kind}{count}"

    def place(node, matrix, name) -> str:
        ident = number("inst")
        entry = ET.SubElement(graph, "Instance", {"id": ident, "name": clean(name), "partRef": "#" + part(node)})
        rows = [matrix[4 * c + r] for r in range(4) for c in range(4)]
        # row vectors: the translation is the last row, in metres
        rows[12:15] = [v / MM for v in rows[12:15]]
        ET.SubElement(entry, "Transform", {"id": number()}).text = " ".join(_number(v) for v in rows)
        return ident

    def part(node) -> str:
        if id(node) in done:
            return done[id(node)]
        ident = done[id(node)] = number()
        entry = ET.Element("Part", {"id": ident, "name": clean(node.name), "type": "assembly" if node.children else "solid"})
        if node.children:
            entry.set("instanceRefs", " ".join(place(*child) for child in node.children))
        graph.append(entry)
        if node.properties:
            data_ = ET.SubElement(entry, "UserData", {"id": number()})
            for key, value in node.properties.items():
                ET.SubElement(data_, "UserValue", {"value": clean(value), "title": clean(key)})
        if node.box:
            ET.SubElement(entry, "Bound", {"id": number(), "values": " ".join(_number(v / MM) for v in node.box)})
        if node.file:
            ET.SubElement(entry, "Representation", {"id": number(), "format": "JT", "location": node.file})
        return ident

    identity = tuple(float(i % 5 == 0) for i in range(16))
    graph.set("rootRefs", place(root, identity, root.name))
    ET.indent(top, " ")
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(top, encoding="utf-8") + b"\n"


def _number(value) -> str:
    """The shortest text that gives the same number again."""
    text = repr(float(value) + 0.0)
    return text[:-2] if text.endswith(".0") else text


def clean(text) -> str:
    """Text without the control characters that XML cannot hold."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]", " ", str(text))
