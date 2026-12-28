# SPDX-License-Identifier: LGPL-2.1-or-later
"""Siemens NX and Unigraphics .prt files as exchange components (no FreeCAD).

The live bodies are in the Parasolid stream called a partition.  Parts without one
(Unigraphics, and some later parts) keep each body in a transmit stream.  Where there
is a partition, transmit streams hold earlier tool bodies and are left alone.
"""

from __future__ import annotations

import math
import os
import re
from xml.etree import ElementTree

from . import nx_container, nx_structure, xt_core, xt_read
from .exchange_files import Folder
from .exchange_model import Component, ExchangeError, IDENTITY, Result, matrix

MODEL = "UG_PART/UG_PART"
MAX_PARTS = 5000
MAX_DEPTH = 32
_PRT_NAME = re.compile(rb"[\x20-\x7e\xa0-\xff]{1,255}?\.prt", re.I)


def read(path: str) -> Result:
    name = os.path.splitext(os.path.basename(path))[0]
    result = Result(Component(name), "Siemens NX part")
    folder = Folder(os.path.dirname(os.path.abspath(path)), ".prt")
    result.root = _part(path, result, folder, {}, ())
    if not result.bodies and not result.root.children:
        raise ExchangeError(_nothing(result))
    return result


def _nothing(result) -> str:
    if result.missing:
        return "Nothing in this NX part could be read: " + "; ".join(result.missing) + "."
    return ("This NX part holds no solid or sheet body. It may be a drawing, an assembly of an older NX release or a part "
            "with sketches only." + "".join(f" {n}." for n in result.notes))


def _load(path: str):
    try:
        with open(path, "rb") as file:
            return nx_container.open_container(file.read())
    except OSError as err:
        raise ExchangeError(f"{os.path.basename(path)} cannot be opened: {err.strerror}.") from err
    except nx_container.ContainerError as err:
        raise ExchangeError(f"{os.path.basename(path)}: {err}.") from err


def _part(path: str, result: Result, folder: Folder, done: dict, above: tuple) -> Component:
    key = os.path.normcase(os.path.abspath(path))
    if key in above:
        raise ExchangeError(f"The assembly contains itself through {os.path.basename(path)}.")
    if key in done:
        return done[key]
    if len(done) >= MAX_PARTS or len(above) >= MAX_DEPTH:
        raise ExchangeError(f"The assembly is larger than {MAX_PARTS} parts or deeper than {MAX_DEPTH} levels.")
    name = os.path.splitext(os.path.basename(path))[0]
    box = _load(path)
    model = box.read(MODEL)
    if not model:
        raise ExchangeError(f"{name}: the container holds no NX model (no stream {MODEL}).")
    out = _bodies(model, name, result)
    if not above:
        result.version = _version(model, box)
    out.source = path
    out.name = name
    out.attributes.update(_attributes(box.read("part/attrs")))
    done[key] = out
    result.files.append(path)
    if box.names("pmi/") or box.names("images/model_views/MBD"):
        result.pmi.append(name)
    if box.names("images/drawings/"):
        result.note(f"{name} has drawing sheets, which are not read")
    try:
        items = nx_structure.occurrences(box.read("FastLoad/Structure"))
    except nx_structure.StructureError as err:
        items = []
        result.miss(f"{name}: its component tree ({err})")
    if items:
        _children(out, items, result, folder, done, (*above, key))
    elif "FastLoad/Structure" not in box.streams:
        others = _references(box, name)
        if others:
            result.miss(f"{name}: components, if it is an assembly. It refers to {', '.join(others[:8])}"
                        f"{' and more' if len(others) > 8 else ''}, but this release of NX keeps their placement in a form "
                        "that is not known here")
    return out


def _children(out, items, result, folder, done, above) -> None:
    count: dict = {}
    result.note("the positions of components are taken as millimetres. That is proved for a metric assembly only; "
                "check one distance if the assembly was made in inches")
    for item in items:
        count[item.part] = count.get(item.part, 0) + 1
        path = folder.find(item.part)
        if path is None:
            result.miss(f"component {item.part}: {item.part}.prt is not in the folder of the assembly")
            continue
        try:
            child = _part(path, result, folder, done, above)
        except ExchangeError as err:
            if "contains itself" in str(err) or "larger than" in str(err):
                raise
            result.miss(f"component {item.part}: {err}")
            continue
        x, y = _square(item.x_axis, item.y_axis)
        z = (x[1] * y[2] - x[2] * y[1], x[2] * y[0] - x[0] * y[2], x[0] * y[1] - x[1] * y[0])
        place = matrix((x[0], y[0], z[0], x[1], y[1], z[1], x[2], y[2], z[2]), item.origin)
        out.children.append((child, place, f"{child.name} {count[item.part]}"))


def _square(x, y):
    """Two axes of length one at right angles; NX keeps some of them to six digits only."""
    size = math.sqrt(sum(v * v for v in x))
    x = tuple(v / size for v in x)
    along = sum(a * b for a, b in zip(x, y))
    y = tuple(b - along * a for a, b in zip(x, y))
    size = math.sqrt(sum(v * v for v in y))
    return x, tuple(v / size for v in y)


def _bodies(model: bytes, name: str, result: Result) -> Component:
    """All live bodies of one part file."""
    try:
        blocks = nx_container.parasolid_blocks(model)
    except nx_container.ContainerError as err:
        result.miss(f"{name}: {err}")
        return Component(name)
    live = [b for guise, b in blocks if guise == "partition"] or [b for guise, b in blocks if guise == "transmit"]
    parts = []
    for block in live:
        try:
            parts += xt_read.stream_components(xt_core.decode(block, whole=False), result, name)
        except xt_core.XTError as err:
            result.miss(f"{name}: {err}")
    if any(c.is_assembly for c in parts):
        return Component(name, children=[(c, IDENTITY, c.name) for c in parts])
    return xt_read.gather(parts, name) if parts else Component(name)


def _version(model: bytes, box) -> str:
    found = re.search(rb"SCH_(\d{6,7})_", model)
    release = ""
    if not found:
        try:
            blocks = nx_container.parasolid_blocks(model)
        except nx_container.ContainerError:
            blocks = []                     # already told as missing geometry
        for _guise, block in blocks[:1]:
            found = re.search(rb"SCH_(\d{6,7})_", block[:400])
    if found:
        number = int(found.group(1))
        release = f"Parasolid {number // 100000}.{number // 1000 % 100}, "
    return f"{release}{'OLE' if box.kind == 'OLE' else 'SPLMSSTR'} container"


def _references(box, name: str) -> list[str]:
    """Names of other parts the file refers to; symbols of notes and the part itself are left out."""
    out = []
    for raw in _PRT_NAME.findall(box.read("UG_PART/ExternalReferences")):
        text = re.split(r"[\\/]", raw.decode("latin-1"))[-1].strip()
        if text.lower().endswith(".sym.prt") or text in out or text.lower() == f"{name}.prt".lower():
            continue
        out.append(text)
    # the first reference is the part itself, under the name it was first saved with
    return out if len(out) > 1 else []


def _attributes(data: bytes) -> dict:
    """The part's own attributes as NX lists them."""
    if not data or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return {}
    try:
        tree = ElementTree.fromstring(data.strip(b"\0 \r\n"))
    except (ElementTree.ParseError, ValueError):
        return {}
    out = {}
    for item in tree.iter("Attribute"):
        title = item.get("utf8title") or item.get("title") or ""
        value = item.get("utf8value") or item.get("value") or ""
        if item.get("owner", "part") == "part" and title and value and len(out) < 500 and not title.startswith(
                ("NX_Reference", "NX_Component", "NX_Arrangement", "NX_MaterialM")):
            out.setdefault(title, value)
    return out
