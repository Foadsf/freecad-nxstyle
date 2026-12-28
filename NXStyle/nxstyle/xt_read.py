# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parasolid XT files and streams as exchange components (no FreeCAD)."""

from __future__ import annotations

from . import xt_core, xt_geom, xt_model as M, xt_step
from .exchange_model import Body, Component, ExchangeError, Result, matrix

MM = 1000.0
MAX_DEPTH = 64


def stream_components(stream: xt_core.XTStream, result: Result, name: str) -> list[Component]:
    """The parts a stream presents; what cannot be carried over is named in ``result.missing``."""
    model = M.Model(stream)
    geometry = xt_step.Geometry(model)
    done: dict[int, Component] = {}

    def build(index: int, depth: int = 0) -> Component:
        if depth > MAX_DEPTH:
            raise xt_core.XTDamagedError("the assembly contains itself")
        if index in done:
            return done[index]
        part = model.part(index)
        out = Component(part.name or name, attributes=_plain(part.attributes), color=part.color)
        if part.kind == "assembly":
            for number, (child, place, attributes) in enumerate(part.children, 1):
                item = build(child, depth + 1)
                move = matrix(place.rotation, tuple(v * MM * place.scale for v in place.translation), place.scale)
                label = M.Part(0, "", attributes).name
                out.children.append((item, move, label or f"{item.name} {number}"))
        else:
            got = _body(model, geometry, part, result, part.name or name)
            if got:
                out.bodies.append(got)
        done[index] = out
        return out

    return [build(i) for i in model.roots()]


def _body(model, geometry, part, result, name) -> Body | None:
    node = model.nodes[part.index]
    facets = model.facet_data(node)
    if facets:
        result.miss(f"{name}: {', '.join(f.replace('_', ' ') for f in facets)} data (convergent or lattice geometry)")
    if part.kind == "wire":
        result.miss(f"{name}: a wire body (curves without faces)")
        return None
    writer = xt_step.Writer(geometry)
    try:
        text = writer.body(node)
    except (xt_step.NotCovered, xt_core.XTError, xt_geom.GeometryError) as err:
        result.miss(f"{name}: {err}")
        return None
    except (KeyError, TypeError, IndexError, ZeroDivisionError, OverflowError) as err:
        result.miss(f"{name}: damaged records ({type(err).__name__})")
        return None
    if model.has_wires(node):
        result.miss(f"{name}: loose edges beside its faces")
    tolerance = max((n.get("tolerance") or 0.0 for n in model.nodes.values() if n.kind in (M.EDGE, M.VERTEX)), default=0.0)
    colors = [M.rgb(model.attributes(face)) for face in writer.faces]
    corners = [tuple(v * MM for v in model.at(v)) for v in writer.vertices]
    face_corners = [_corners(model, face) for face in writer.faces] if any(colors) else []
    return Body(name=name, kind="solid" if "SOLID_BREP" in text or "BREP_WITH_VOIDS" in text else "sheet", step=text,
                faces=len(writer.faces), face_colors=colors if any(colors) else [], face_corners=face_corners, color=part.color,
                transparency=_translucency(part.attributes), layer=part.layer, density=part.density,
                tolerance=tolerance * MM, corners=corners)


def _corners(model, face) -> list:
    """The corners around a face, by which it can be told from the others."""
    out = {}
    for loop in model.chain(face["loop"], "next", M.LOOP) if face["loop"] else ():
        for fin in model.fins(loop):
            if fin.get("vertex"):
                out[fin["vertex"]] = tuple(v * MM for v in model.at(model.nodes[fin["vertex"]]))
    return list(out.values())


def _translucency(attributes) -> float:
    for item in attributes.get("SDL/TYSA_TRANSLUCENCY") or ():
        if isinstance(item, list) and item and isinstance(item[0], float) and 0.0 <= item[0] <= 1.0:
            return item[0]
    return 0.0


def _plain(attributes) -> dict:
    """Attributes with a text or a single number, as text; the system's own are left out."""
    out = {}
    for key, values in attributes.items():
        if key.startswith(("SDL/", "UG", "NX/", "ATOM_ID", "body_id", "JT_", "XT_", "MONIKER/")):
            continue
        for value in values:
            if isinstance(value, str) and value.strip("\0 "):
                out[key] = value.strip("\0 ")
            elif isinstance(value, list) and len(value) == 1:
                out[key] = str(value[0])
    return out


def gather(components: list[Component], name: str) -> Component:
    """One root for the parts of a file: a part with several bodies stays one part."""
    if len(components) == 1:
        return components[0]
    if any(c.is_assembly for c in components):
        from .exchange_model import IDENTITY
        return Component(name, children=[(c, IDENTITY, c.name) for c in components])
    out = Component(name)
    for number, c in enumerate(components, 1):
        for body in c.bodies:
            if body.name == name:
                body.name = f"{name} {number}"
            out.bodies.append(body)
        out.attributes.update(c.attributes)
    return out


def read(data: bytes, name: str) -> Result:
    """A Parasolid text or binary transmit file."""
    try:
        stream = xt_core.decode(data)
        result = Result(Component(name), "Parasolid XT", f"{stream.version}, {stream.encoding}")
        parts = stream_components(stream, result, name)
    except xt_core.XTError as err:
        raise ExchangeError(f"The Parasolid file cannot be read: {err}.") from err
    result.root = gather(parts, name)
    result.root.name = result.root.name or name
    return result
