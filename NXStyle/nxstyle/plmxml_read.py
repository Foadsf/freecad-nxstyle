# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLM XML files as exchange components (no FreeCAD).

PLM XML is Siemens' published XML form of product structure.  As it is used for exchange
it holds the tree, the names and the placements, and refers to JT, NX or Parasolid files
for the shapes.  Lengths are metres and a matrix acts on row vectors; both agree with the
JT form of the same assembly in the samples this was checked on.
"""

from __future__ import annotations

import os
import re
from urllib.parse import unquote
from xml.etree import ElementTree

from .exchange_files import Folder
from .exchange_model import Component, ExchangeError, IDENTITY, Result, multiply

MM = 1000.0
MAX_BYTES = 512 << 20
MAX_DEPTH = 64
MAX_ITEMS = 200_000
_INSTANCES = {"Instance", "ProductInstance"}
_PARTS = {"Part", "ProductRevisionView"}
_EXTENSIONS = {"JT": ".jt", "UG": ".prt", "NX": ".prt", "UGNX": ".prt", "XT": ".x_t", "PARASOLID": ".x_t", "X_T": ".x_t",
               "X_B": ".x_b"}


def _local(tag) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def root_name(head: bytes) -> str:
    """The name of the outermost element of an XML file, from its first bytes; empty if this is no XML."""
    text = head.decode("utf-16", "ignore") if head[:2] in (b"\xff\xfe", b"\xfe\xff") else head.decode("latin-1")
    text = text.lstrip("\ufeff\u00ef\u00bb\u00bf \t\r\n")
    if not text.startswith("<"):
        return ""
    text = re.sub(r"<\?.*?\?>|<!--.*?-->", "", text, flags=re.S)
    found = re.search(r"<(?:[\w.-]+:)?([A-Za-z_][\w.-]*)", text)
    return found.group(1) if found else ""


def read(path: str, load) -> Result:
    """``load(path)`` opens a file this one refers to and gives a ``Result``."""
    name = os.path.splitext(os.path.basename(path))[0]
    if os.path.getsize(path) > MAX_BYTES:
        raise ExchangeError(f"This XML file is larger than {MAX_BYTES >> 20} MB.")
    with open(path, "rb") as file:
        data = file.read()
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data.replace(b"\0", b"")):
        raise ExchangeError("This XML file declares entities or a document type, which PLM XML does not use; it is not opened.")
    try:
        tree = ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError) as err:
        raise ExchangeError(f"The XML of this file is damaged: {err}.") from err
    if _local(tree.tag) != "PLMXML":
        raise ExchangeError(f"This is an XML file of another kind (<{_local(tree.tag)}>), not PLM XML.")
    result = Result(Component(name), "PLM XML", f"schema {tree.get('schemaVersion', 'not stated')}, "
                                                f"written by {tree.get('author') or 'an unnamed program'}")
    result.files.append(path)
    result.root = _Document(tree, name, path, result, load).root()
    if not result.bodies:
        raise ExchangeError("No solid, sheet or facets could be read through this PLM XML file"
                            + (": " + "; ".join(result.missing[:12]) if result.missing else
                               ". It holds no product structure with shapes") + ".")
    return result


class _Document:
    def __init__(self, tree, name, path, result, load) -> None:
        self.name, self.path, self.result, self.load = name, path, result, load
        self.folder = os.path.dirname(os.path.abspath(path))
        self.folders: dict = {}
        self.items, self.order = {}, []
        for element in tree.iter():
            ident = element.get("id")
            if ident and ident not in self.items:
                self.items[ident] = element
            if _local(element.tag) in _INSTANCES:
                self.order.append(element)
        if len(self.order) > MAX_ITEMS:
            raise ExchangeError(f"The PLM XML file has more than {MAX_ITEMS} components.")
        self.graphs = [e for e in tree.iter() if _local(e.tag) == "InstanceGraph"]
        self.occurrences = sum(_local(e.tag) == "Occurrence" for e in tree.iter())
        self.done: dict = {}
        self.count = 0

    def root(self) -> Component:
        out = Component(self.name)
        for ident in self._roots():
            element = self.items.get(ident)
            if element is None:
                self.result.miss(f"item {ident}: the file refers to it and does not hold it")
                continue
            if _local(element.tag) in _INSTANCES:
                self._place(out, element, 0, ())
            else:
                out.children.append((self._part(ident, 0, ()), IDENTITY, element.get("name") or ident))
        if self.occurrences:
            self.result.note("the file also describes a view with moved or recoloured items (occurrences), which is not read; "
                             "every part is where the assembly puts it")
        if len(out.children) == 1 and out.children[0][1] == IDENTITY:
            return out.children[0][0]
        return out

    def _roots(self) -> list:
        """What stands at the top: named by the file, or whatever nothing else uses."""
        for graph in self.graphs:
            named = _ids(graph.get("rootRefs"))
            if named:
                return named
        used = {i for e in self.items.values() if _local(e.tag) in _PARTS for i in _ids(e.get("instanceRefs"))}
        used |= {i for e in self.order for i in _ids(e.get("partRef") or e.get("instancedRef"))}
        return [i for i, e in self.items.items()
                if _local(e.tag) in _PARTS | _INSTANCES and i not in used
                and not (_local(e.tag) in _INSTANCES and e.get("parentRef"))]

    def _place(self, out, instance, depth, above) -> None:
        self.count += 1
        if self.count > MAX_ITEMS:
            raise ExchangeError(f"The assembly has more than {MAX_ITEMS} items.")
        target = _ids(instance.get("partRef") or instance.get("instancedRef"))
        label = instance.get("name") or ""
        if not target or target[0] not in self.items:
            self.result.miss(f"component {label or instance.get('id')}: its part is not described in the file")
            return
        child = self._part(target[0], depth + 1, above, label)
        if child.bodies or child.children:
            used = {n for _c, _m, n in out.children}
            label = label or child.name
            number, unique = 2, label
            while unique in used:
                unique = f"{label} {number}"
                number += 1
            out.children.append((child, self._matrix(instance, label), unique))

    def _matrix(self, element, label) -> tuple:
        move = IDENTITY
        for item in element:
            if _local(item.tag) == "Transform":
                try:
                    a = [float(v) for v in (item.text or "").split()]
                except ValueError:
                    a = []
                if len(a) != 16 or not all(abs(v) < 1e9 for v in a) or abs(a[15]) < 1e-9:
                    raise ExchangeError(f"The placement of {label} in this PLM XML file is damaged.")
                columns = [a[4 * j + i] / a[15] for i in range(4) for j in range(4)]
                move = multiply(tuple(v * MM if i in (3, 7, 11) else v for i, v in enumerate(columns)), move)
        return move

    def _part(self, ident, depth, above, label="") -> Component:
        if ident in above or depth > MAX_DEPTH:
            raise ExchangeError("The assembly in this PLM XML file contains itself.")
        if ident in self.done:
            return self.done[ident]
        above = (*above, ident)
        element = self.items[ident]
        out = self.done[ident] = Component(element.get("name") or label or self.name, attributes=_attributes(element))
        for number in _ids(element.get("instanceRefs")):
            instance = self.items.get(number)
            if instance is None:
                self.result.miss(f"{out.name}: component {number} is not described in the file")
            else:
                self._place(out, instance, depth, above)
        for instance in self.order:
            if ident in _ids(instance.get("parentRef")):
                self._place(out, instance, depth, above)
        if not out.children:
            self._shape(out, element)
        return out

    def _shape(self, out, element) -> None:
        """The first representation of a part that can be opened; exact forms come first."""
        found = []
        for item in element.iter():
            if _local(item.tag) in ("Representation", "CompoundRep"):
                place, form = item.get("location") or "", (item.get("format") or "").upper()
                if place:
                    found.append((place, form))
                elif len(item):
                    self.result.note(f"{out.name} has a shape written inside the XML, which is not read")
        found.sort(key=lambda t: _EXTENSIONS.get(t[1], ".jt") == ".jt")
        reasons = []
        for place, form in found:
            plain = re.split(r"[\\/]", unquote(place))[-1]
            extension = os.path.splitext(plain)[1].lower() or _EXTENSIONS.get(form, ".jt")
            path = self.folders.setdefault(extension, Folder(self.folder, extension)).find(plain)
            if path is None:
                reasons.append(f"{plain} is not in the folder of the assembly")
                continue
            if os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.path)):
                reasons.append(f"{plain} is this file itself")
                continue
            try:
                got = self.load(path)
            except ExchangeError as err:
                reasons.append(f"{plain}: {err}")
                continue
            self.result.merge(got)
            out.bodies, out.children, out.color, out.source = got.root.bodies, got.root.children, got.root.color, path
            for key, value in got.root.attributes.items():
                out.attributes.setdefault(key, value)
            return
        if reasons:
            self.result.miss(f"component {out.name}: " + "; ".join(reasons))
        elif not found:
            self.result.note(f"{out.name} has no shape in the file")


def _ids(text) -> list[str]:
    return [item.lstrip("#") for item in (text or "").split()]


def _attributes(element) -> dict:
    out = {}
    for data in element:
        if _local(data.tag) == "UserData" and not (data.get("type") or "").startswith(("__", "Hidden")):
            for value in data:
                title, text = value.get("title"), value.get("value")
                if title and text and len(out) < 500:
                    out.setdefault(title, text)
    return out
