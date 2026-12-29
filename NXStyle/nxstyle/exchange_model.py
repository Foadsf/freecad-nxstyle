# SPDX-License-Identifier: LGPL-2.1-or-later
"""What the readers of NX, Parasolid, JT and PLM XML files hand over (no FreeCAD).

A ``Result`` holds one tree of ``Component`` items.  ``missing`` lists in plain words
everything that the file holds and that was not read, so that no reader can present a
part of a file as the whole of it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


class ExchangeError(Exception):
    """The file cannot be opened; the text says why, for the person who tries."""


@dataclass
class Body:
    """One body: exact geometry as STEP text, or facets when the file holds nothing better."""

    name: str = ""
    kind: str = "solid"                     # solid, sheet, or facets
    step: str = ""
    faces: int = 0                          # faces in the STEP text
    face_colors: list = field(default_factory=list)   # (r, g, b) or None per face, in STEP order
    face_corners: list = field(default_factory=list)  # for bodies with face_colors: the corners of each face, mm
    points: list = field(default_factory=list)        # facets: millimetres
    triangles: list = field(default_factory=list)     # facets: index triples
    color: tuple | None = None
    transparency: float = 0.0
    layer: int | None = None
    density: float | None = None            # kg/m3
    tolerance: float = 0.0                  # the largest edge tolerance the file itself states, mm
    matrix: tuple | None = None             # a mirror or scale to apply to the geometry of the STEP text
    corners: list = field(default_factory=list)       # positions of the vertices of exact geometry, mm


@dataclass
class Component:
    """A part or an assembly; ``children`` are ``(Component, 4x4 row-major matrix in mm, instance name)``."""

    name: str
    bodies: list = field(default_factory=list)
    children: list = field(default_factory=list)
    attributes: dict = field(default_factory=dict)
    source: str = ""                        # file it came from
    color: tuple | None = None
    unit: float | None = None               # millimetres in one unit of the file, when the file says

    @property
    def is_assembly(self) -> bool:
        return bool(self.children)

    def walk(self, seen=None):
        """Every distinct component below and including this one."""
        seen = set() if seen is None else seen
        if id(self) in seen:
            return
        seen.add(id(self))
        yield self
        for child, _matrix, _name in self.children:
            yield from child.walk(seen)


@dataclass
class Result:
    root: Component
    format: str                             # "Siemens NX part", "Parasolid XT", "JT", "PLM XML"
    version: str = ""
    missing: list = field(default_factory=list)       # geometry or parts that were not read
    notes: list = field(default_factory=list)         # other things worth knowing
    files: list = field(default_factory=list)
    pmi: list = field(default_factory=list)           # parts whose dimensions, tolerances and views were left out

    def finish(self) -> Result:
        """Put into words what counts for the file as a whole; for the reader the user called, once."""
        self.root = share(self.root)
        facets = sum(b.kind == "facets" for b in self.bodies)
        if facets:
            total = len(self.bodies)
            which = "the body is" if total == 1 else f"{'all' if facets == total else f'{facets} of'} {total} bodies are"
            self.note(f"{which} facets "
                      "(triangles), an approximation; the file has no exact geometry that could be used for them")
        names = sorted(set(self.pmi))
        if names:
            more = f" and {len(names) - 5} more" if len(names) > 5 else ""
            self.note(f"PMI (dimensions, tolerances, notes or views) is in the file and is not read: {', '.join(names[:5])}{more}")
        return self

    def merge(self, other: Result) -> None:
        """Take over what another file adds to this one."""
        self.files += [f for f in other.files if f not in self.files]
        self.pmi += other.pmi
        for text in other.missing:
            self.miss(text)
        for text in other.notes:
            self.note(text)

    def miss(self, text: str) -> None:
        if text not in self.missing:
            self.missing.append(text)

    def note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    @property
    def bodies(self) -> list:
        """Every distinct body once, however often it is used."""
        found = {id(b): b for c in self.root.walk() for b in c.bodies}
        return list(found.values())


def share(component: Component, known: dict | None = None, done: dict | None = None) -> Component:
    """The same tree with equal components made one, so that they can become instances of one part.

    Some writers repeat a part once for each place it is used, with the same bodies below.
    """
    known = {} if known is None else known
    done = {} if done is None else done
    if id(component) not in done:
        component.children = [(share(c, known, done), m, n) for c, m, n in component.children]
        key = (component.name, component.source, tuple(id(b) for b in component.bodies),
               tuple((id(c), m, n) for c, m, n in component.children))
        done[id(component)] = known.setdefault(key, component) if component.bodies or component.children else component
    return done[id(component)]


def matrix(rotation, translation, scale: float = 1.0) -> tuple:
    """Row-major 4x4 from a row-major rotation, a translation in mm and a scale."""
    r = [v * scale for v in rotation]
    return (r[0], r[1], r[2], translation[0], r[3], r[4], r[5], translation[1],
            r[6], r[7], r[8], translation[2], 0.0, 0.0, 0.0, 1.0)


def multiply(a, b) -> tuple:
    return tuple(sum(a[4 * i + k] * b[4 * k + j] for k in range(4)) for i in range(4) for j in range(4))


def is_rigid(m, slack: float = 1e-6) -> bool:
    """Whether a matrix only turns and moves; a mirror or a scale is not a placement in FreeCAD."""
    rows = [m[0:3], m[4:7], m[8:11]]
    for i in range(3):
        for j in range(3):
            if abs(sum(x * y for x, y in zip(rows[i], rows[j])) - (i == j)) > slack:
                return False
    a, b, c = rows
    return (a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])) > 0
