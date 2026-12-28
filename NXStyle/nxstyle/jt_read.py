# SPDX-License-Identifier: LGPL-2.1-or-later
"""JT files as exchange components (no FreeCAD).

A part of a JT file always has facets and may have exact Parasolid geometry as well.
The exact geometry is used where it is there and can be proved to belong to the part:
its own scale must agree with the unit of the file, and it must lie within the facets.
Otherwise the facets are used, and the result says so.  See :mod:`jt_core` for the
documents this follows and the notice that belongs with them.
"""

from __future__ import annotations

import os
import re
from typing import NamedTuple

from . import jt_core as J, jt_mesh, xt_core, xt_model, xt_read
from .exchange_files import Folder
from .exchange_model import Body, Component, ExchangeError, IDENTITY, Result, multiply

#: Units the reference allows for JT_PROP_MEASUREMENT_UNITS, in millimetres.
UNITS = {"millimeters": 1.0, "centimeters": 10.0, "meters": 1000.0, "inches": 25.4, "feet": 304.8, "yards": 914.4,
         "micrometers": 0.001, "decimeters": 100.0, "kilometers": 1e6, "mils": 0.0254, "miles": 1609344.0,
         "millimetres": 1.0, "centimetres": 10.0, "metres": 1000.0}
MAX_PARTS = 5000
MAX_DEPTH = 64
_NAME = re.compile(r"^(.*)\.(?:part|asm)(?:;[^;]*;[^;]*:?.*)?$", re.S | re.I)
_SHAPES = {J.TRI_STRIP_SHAPE, J.POLYGON_SHAPE}
_CURVES = {J.POLYLINE_SHAPE, J.POINT_SHAPE}
_ITEMS = {J.INSTANCE, J.META_DATA, J.PART}


def read(path: str) -> Result:
    name = os.path.splitext(os.path.basename(path))[0]
    result = Result(Component(name), "JT")
    folder = Folder(os.path.dirname(os.path.abspath(path)), ".jt")
    reader = _Files(result, folder)
    try:
        result.root = reader.file(path, 0)
    except J.JTError as err:
        raise ExchangeError(f"The JT file cannot be read: {err}.") from err
    result.version = reader.version
    if not result.bodies:
        raise ExchangeError("No surface or solid could be read from this JT file"
                            + (": " + "; ".join(result.missing) if result.missing else
                               ". It may hold curves, notes or an empty structure only") + ".")
    return result


class _Files:
    """The opened JT files of one assembly."""

    def __init__(self, result: Result, folder: Folder) -> None:
        self.result, self.folder = result, folder
        self.version, self.done, self.open = "", {}, []

    def file(self, path: str, depth: int) -> Component:
        key = os.path.normcase(os.path.abspath(path))
        if key in self.open:
            raise ExchangeError(f"The assembly contains itself through {os.path.basename(path)}.")
        if key in self.done:
            return self.done[key]
        if len(self.done) >= MAX_PARTS:
            raise ExchangeError(f"The assembly has more than {MAX_PARTS} files.")
        try:
            with open(path, "rb") as stream:
                data = stream.read()
        except OSError as err:
            raise ExchangeError(f"{os.path.basename(path)} cannot be opened: {err.strerror}.") from err
        self.open.append(key)
        try:
            opened = J.File(data)
            self.version = self.version or "JT %d.%d" % opened.version
            out = _Tree(self, opened, os.path.splitext(os.path.basename(path))[0], depth).root()
        finally:
            self.open.pop()
        out.source = path
        self.done[key] = out
        self.result.files.append(path)
        return out


class _Tree:
    """One scene graph turned into components."""

    def __init__(self, files: _Files, file: J.File, name: str, depth: int) -> None:
        self.files, self.file, self.name, self.start = files, file, name, depth
        self.result = files.result
        self.scene = J.Scene(file)
        self.done: dict = {}
        self.exact: dict = {}
        self.units = {1.0, 25.4} | {_stated(node) for node in self.scene.nodes.values()} - {None}

    def root(self) -> Component:
        top = self.scene.root
        out = Component(_name(top) or self.name, unit=_stated(top))
        self._fill(out, top, IDENTITY, Unit(), None, self.start, (), [])
        if len(out.children) == 1 and not out.bodies and out.children[0][1] == IDENTITY:
            only = out.children[0][0]
            only.name = _name(top) or only.name
            only.unit = only.unit or out.unit
            return only
        return out

    # ---- nodes
    def _child(self, number):
        node = self.scene.nodes.get(number)
        if node is None:
            raise J.JTError("the scene graph refers to a node that is not there")
        return node

    def _own(self, node, color, unit):
        """The movement (in millimetres) and the colour a node adds, and the unit of what is below it.

        Some writers put a change of unit into a placement as a scale: a metric part in an inch
        assembly gets 1/25.4.  From there on the numbers are in the new unit, whatever the
        assemblies below say they are in, and the placement itself has no scale.
        """
        move = IDENTITY
        for number in node.attributes:
            item = self.scene.attributes.get(number)
            if item is None or item.ignored:
                continue
            if item.kind == J.TRANSFORM:
                a = item.matrix
                move = multiply(move, tuple(a[4 * j + i] for i in range(4) for j in range(4)))
            elif item.color is not None and not (color and color[2] and not item.forced):
                color = (item.color, item.transparency, item.final)
        if move == IDENTITY:
            return move, color, unit
        move = _millimetres(move, unit.size)
        size = abs(_determinant(move)) ** (1.0 / 3.0)
        if abs(size - 1.0) > 1e-3:
            for other in self.units:
                if abs(size * unit.size / other - 1.0) < 1e-3:
                    return _unscaled(move, size), color, Unit(other, True, True)
        return move, color, unit

    def _component(self, node, unit, color, depth, above, label="") -> tuple[Component, tuple]:
        """What an instance, assembly or part node stands for, and where it puts it."""
        if depth > MAX_DEPTH or node.number in above:
            raise J.JTError("the scene graph contains itself or is deeper than %d levels" % MAX_DEPTH)
        above = (*above, node.number)
        before = unit
        move, color, unit = self._own(node, color, unit)
        label = _name(node) or label
        if node.kind == J.INSTANCE:
            target = self._child(node.children[0])
            if target.kind in _ITEMS or target.kind == J.PARTITION and not target.children:
                out, inner = self._component(target, unit, color, depth + 1, above, label)
                return out, multiply(move, inner)
        if node.kind == J.PARTITION:
            out = self._outside(node, depth)
            size = abs(_determinant(move)) ** (1.0 / 3.0)
            if out.unit and abs(size * before.size / out.unit - 1.0) < 1e-3:
                move = _unscaled(move, size)
            return out, move
        key = (node.number, unit, color)
        if key not in self.done:
            if len(self.done) >= MAX_PARTS * 4:
                raise ExchangeError(f"The assembly has more than {MAX_PARTS * 4} different items.")
            out = Component(label, attributes=_attributes(node), color=color[0] if color else None, unit=unit.below(node).size)
            self.done[key] = out
            shapes: list = []
            self._fill(out, node, IDENTITY, unit, color, depth, above, shapes, own=False)
            self._bodies(out, node, unit.below(node), shapes)
        return self.done[key], move

    def _outside(self, node, depth) -> Component:
        path = self.files.folder.find(node.file_name)
        label = re.split(r"[\\/]", node.file_name)[-1] or "without a name"
        if path is None:
            self.result.miss(f"component {label}: this file is not in the folder of the assembly")
            return Component(_name(node) or label)
        try:
            return self.files.file(path, depth + 1)
        except J.JTError as err:
            self.result.miss(f"component {label}: {err}")
            return Component(_name(node) or label)

    def _fill(self, out, node, move, unit, color, depth, above, shapes, own=True) -> None:
        """Put everything below a node into a component; groups themselves leave no trace."""
        if depth > MAX_DEPTH:
            raise J.JTError("the scene graph is deeper than %d levels" % MAX_DEPTH)
        if own:
            step, color, unit = self._own(node, color, unit)
            move = multiply(move, step)
        unit = unit.below(node)
        numbers = node.children
        if node.kind in (J.LOD, J.RANGE_LOD):
            numbers = numbers[:1]           # the finest of several forms of the same thing
        for number in numbers:
            child = self._child(number)
            if child.ignored or child.properties.get("__PLM_PS_Hidden"):
                self._hidden(child)
                continue
            if child.kind in _SHAPES or child.kind in _CURVES:
                step, own_color, own_unit = self._own(child, color, unit)
                shapes.append((child, multiply(move, step), own_color, own_unit.size))
            elif child.kind in _ITEMS or child.kind == J.PARTITION and not child.children:
                item, step = self._component(child, unit, color, depth + 1, above)
                if not item.bodies and not item.children:
                    continue
                place = multiply(move, step)
                if (place == IDENTITY and not item.children and not out.children
                        and (child.properties.get("SUBNODE") in ("1", 1) or not item.name
                             or item.name in (out.name, out.name + "_SOLIDS") and len(numbers) == 1)):
                    # a piece of the component itself, such as its bodies in one group
                    out.bodies += item.bodies
                    out.color = out.color or item.color
                    for key, value in item.attributes.items():
                        out.attributes.setdefault(key, value)
                    continue
                label = _name(child) or item.name
                item.name = item.name or label
                out.children.append((item, place, _numbered(out, label or "Component")))
            elif child.kind in J.GROUPS or child.children:
                if child.number in above:
                    raise J.JTError("the scene graph contains itself")
                self._fill(out, child, move, unit, color, depth + 1, (*above, child.number), shapes)
        if own and shapes and node is self.scene.root:
            self._bodies(out, node, unit, shapes)

    def _hidden(self, node) -> None:
        if node.properties.get("JT_PROP_NAME"):
            self.result.note(f"{_name(node)} is marked as hidden in the file and was left out")

    # ---- geometry
    def _bodies(self, out, node, unit, shapes) -> None:
        name = out.name = out.name or self.name
        if not unit.known and shapes:
            self.result.note("the file does not state its unit; millimetres were assumed")
        if "JT_LLPROP_PMI" in node.properties and node.properties.get("JT_PMI_CONTENT_HINT") not in (
                "none", "EmptyModelViews", "WireFrame"):
            self.result.pmi.append(name)
        facets = self._facets(name, shapes)
        exact, reason = self._exact(node, name, unit.size, facets, shapes[0][2] if shapes else None)
        if exact:
            out.bodies += exact
            return
        if facets:
            out.bodies += facets
            if reason:
                self.result.miss(f"{name}: its exact geometry ({reason}); facets were taken instead")
        elif reason:
            self.result.miss(f"{name}: {reason}")

    def _facets(self, name, shapes) -> list[Body]:
        """The facets of a part, one body for each colour, in millimetres."""
        found: dict = {}
        curves = 0
        for node, move, color, scale in shapes:
            if node.kind in _CURVES:
                curves += 1
                continue
            pointer = node.properties.get("JT_LLPROP_SHAPEIMPL")
            if not isinstance(pointer, J.LateLoaded):
                self.result.miss(f"{name}: a shape without data")
                continue
            try:
                got = jt_mesh.shape(self.file, pointer.segment)
            except J.JTError as err:
                self.result.miss(f"{name}: facets ({err})")
                continue
            if not got or not got[1]:
                continue
            points, triangles = got
            body = found.setdefault(color, Body(name=name, kind="facets", color=color[0] if color else None,
                                                transparency=color[1] if color else 0.0))
            first = len(body.points)
            a = move
            if a == IDENTITY:
                body.points += [(x * scale, y * scale, z * scale) for x, y, z in points]
            else:
                body.points += [tuple((a[i] * x + a[i + 1] * y + a[i + 2] * z) * scale + a[i + 3] for i in (0, 4, 8))
                                for x, y, z in points]
            turned = _determinant(a) < 0
            body.triangles += [(p + first, r + first, q + first) if turned else (p + first, q + first, r + first)
                               for p, q, r in triangles]
        if curves:
            self.result.note(f"{name} has {curves} shapes that are curves or points only, which are not read")
        out = list(found.values())
        if len(out) > 1:
            for number, body in enumerate(out, 1):
                body.name = f"{name} {number}"
        return out

    def _exact(self, node, name, scale, facets, color) -> tuple[list[Body], str]:
        """The Parasolid bodies of a part, or why there are none."""
        pointer = node.properties.get("JT_LLPROP_XTBREP")
        if not isinstance(pointer, J.LateLoaded):
            if any(isinstance(v, J.LateLoaded) and v.kind in (J.JT_BREP, J.ULP) for v in node.properties.values()):
                self.result.note(f"{name} has exact geometry in a form of JT's own (JT B-rep or ULP), which is not read")
            return [], ""
        notes = Result(Component(name), "")
        try:
            stream, wanted = self._parasolid(pointer.segment, node)
            model_parts = xt_read.stream_components(stream, notes, name)
        except (J.JTError, xt_core.XTError) as err:
            return [], str(err)
        parts = model_parts if wanted is None else [model_parts[i] for i in wanted if i < len(model_parts)]
        bodies = [body for part in parts for body in part.bodies]
        if notes.missing or not bodies or any(p.children for p in parts):
            return [], "; ".join(notes.missing) or "it holds no body"
        stated = _scale(stream)
        if stated is not None and abs(stated * 1000.0 / scale - 1.0) > 1e-3:
            return [], "its scale does not agree with the unit of the file"
        if not _inside(bodies, facets):
            return [], "it does not lie where the facets of the part are"
        for body in bodies:
            if body.color is None and color:
                body.color, body.transparency = color[0], body.transparency or color[1]
        return bodies, ""

    def _parasolid(self, segment, node):
        """(stream, None) or, for a part that shares a stream, (stream, numbers of its bodies)."""
        for kind, _base, _number, reader, end in self.file.elements(self.file.segment(segment)):
            if kind != J.XT_ELEMENT:
                continue
            if self.file.major == 8:
                reader.at -= 4              # only the scene graph of JT 8 numbers its records
            if self.file.major >= 10:
                reader.u8()
                if reader.u8():
                    return self._shared(node, self._identifiers(reader))
                reader.raw(4 * 3 + 1)
            else:
                reader.i32()
                reader.raw(4 * (3 if self.file.major == 9 else 2))
            return xt_core.decode(reader.raw(min(reader.i32(), end - reader.at)), whole=False), None
        raise J.JTError("its segment is empty")

    @staticmethod
    def _identifiers(reader) -> list:
        count = reader.u32()
        values = jt_mesh.packet_9(reader, 0, 10)
        if len(values) != count:
            raise J.JTError("the list of its bodies is damaged")
        return values

    def _shared(self, node, wanted):
        pointer = node.properties.get("JT_LLPROP_MULTIXTBREP")
        if not isinstance(pointer, J.LateLoaded):
            raise J.JTError("the segment with its bodies is missing")
        if pointer.segment not in self.exact:
            body = self.file.segment(pointer.segment)
            for _kind, _base, _number, reader, end in self.file.elements(body):
                reader.raw(1 + 4 * 3 + 1)
                names = self._identifiers(reader)
                self.exact[pointer.segment] = names, xt_core.decode(
                    reader.raw(min(reader.i32(), end - reader.at)), whole=False)
                break
            else:
                raise J.JTError("the segment with its bodies is empty")
        names, stream = self.exact[pointer.segment]
        try:
            return stream, [names.index(name) for name in wanted]
        except ValueError:
            raise J.JTError("its bodies are not in the segment they should be in") from None


# ---- small helpers

class Unit(NamedTuple):
    """The unit of the numbers at one place of the scene graph."""

    size: float = 1.0       # in millimetres
    known: bool = False     # the file says so
    scaled: bool = False    # it follows from the scale of a placement, which overrules what nodes state

    def below(self, node) -> Unit:
        stated = _stated(node)
        return self if self.scaled or stated is None else Unit(stated, True)


def _stated(node):
    text = node.properties.get("JT_PROP_MEASUREMENT_UNITS")
    return UNITS.get(str(text).strip().lower()) if text else None


def _name(node) -> str:
    text = next((node.properties[key] for key in ("JT_PROP_NAME", "CAD_PARTNAME::", "Name::")
                 if isinstance(node.properties.get(key), str)), "")
    found = _NAME.match(text)
    return (found.group(1) if found else text).strip()


def _attributes(node) -> dict:
    """What the CAD system wrote for people: the keys that end in two colons."""
    return {key[:-2].strip(): str(value) for key, value in node.properties.items()
            if key.endswith("::") and isinstance(value, (str, int, float)) and str(value).strip()}


def _numbered(out, label) -> str:
    used = {name for _c, _m, name in out.children}
    if label not in used:
        return label
    number = 2
    while f"{label} {number}" in used:
        number += 1
    return f"{label} {number}"


def _millimetres(move, scale) -> tuple:
    """The same movement with its translation in millimetres."""
    return tuple(v * scale if i in (3, 7, 11) else v for i, v in enumerate(move))


def _unscaled(move, size) -> tuple:
    return tuple(v / size if i < 12 and i % 4 != 3 else v for i, v in enumerate(move))


def _determinant(a) -> float:
    return (a[0] * (a[5] * a[10] - a[6] * a[9]) - a[1] * (a[4] * a[10] - a[6] * a[8])
            + a[2] * (a[4] * a[9] - a[5] * a[8]))


def _scale(stream):
    """The factor from the file's unit to metres that JT writers attach to a body, if there is one."""
    model = xt_model.Model(stream)
    for index in model.roots():
        for values in model.attributes(model.nodes[index]).get("JT_XT_SCALE", ()):
            if isinstance(values, list) and values and isinstance(values[0], float) and values[0] > 0:
                return values[0]
    return None


def _inside(bodies, facets) -> bool:
    """Whether the vertices of exact bodies lie in the box of the facets, give or take 2 %."""
    points = [p for b in facets for p in b.points]
    corners = [p for b in bodies for p in b.corners]
    if not points or not corners:
        return True
    low = [min(p[i] for p in points) for i in range(3)]
    high = [max(p[i] for p in points) for i in range(3)]
    slack = 0.02 * max(h - l for l, h in zip(low, high)) + 1e-6
    return all(low[i] - slack <= p[i] <= high[i] + slack for p in corners for i in range(3))
