# SPDX-License-Identifier: LGPL-2.1-or-later
"""Exact bodies of the exchange readers as FreeCAD shapes, checked before anyone sees them.

The geometry comes from the file, written out as STEP and read by OpenCASCADE.  Nothing is
sewn, patched or replaced by a simpler shape here.  What OpenCASCADE makes of it is checked
against what the file says, and every difference is put into words.
"""

from __future__ import annotations

import os
import tempfile

import FreeCAD as App
import Part

from .exchange_model import Body, ExchangeError, is_rigid

#: Edges that had to be widened beyond this many millimetres are reported.
WIDE = 0.01


def shape(body: Body):
    """(shape, [remarks]) of a solid or sheet; ``ExchangeError`` when nothing usable came out."""
    handle, path = tempfile.mkstemp(suffix=".step", prefix="nxstyle_")
    try:
        with os.fdopen(handle, "w", encoding="ascii", errors="replace", newline="\n") as file:
            file.write(body.step)
        got = Part.Shape()
        try:
            got.read(path)
        except Exception as err:
            raise ExchangeError(f"OpenCASCADE could not build it ({err})") from err
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if got.isNull() or not got.Faces:
        raise ExchangeError("OpenCASCADE could not build any face of it")
    if body.matrix:
        got = _transformed(got, body.matrix)
    if body.kind == "solid":
        if not got.Solids:
            raise ExchangeError("OpenCASCADE could not close its faces into a solid")
        got = got.Solids[0] if len(got.Solids) == 1 else Part.Compound(got.Solids)
        if got.Volume < 0:
            got.reverse()
    elif len(got.Shells) == 1:
        got = got.Shells[0]
    return got, _remarks(body, got)


def _transformed(got, m):
    """The shape under a mirror or a scale; exact surfaces stay what they are wherever that is possible."""
    matrix = App.Matrix(*m)
    size = abs(matrix.determinant()) ** (1.0 / 3.0)
    if size < 1e-9:
        raise ExchangeError("its placement flattens it")
    even = [v / size if i % 4 != 3 else v for i, v in enumerate(m[:12])] + [0.0, 0.0, 0.0, 1.0]
    mirrored = matrix.determinant() < 0
    if mirrored:
        even = [-v if i % 4 == 0 and i < 12 else v for i, v in enumerate(even)]
    if not is_rigid(even, 1e-4):
        return got.transformGeometry(matrix)
    if abs(size - 1.0) > 1e-9:
        got = got.scaled(size)
    if mirrored:
        got = got.mirror(App.Vector(), App.Vector(1, 0, 0))
    got = got.copy()
    got.transformShape(App.Matrix(*even), True)
    return got


def _remarks(body: Body, got) -> list[str]:
    out = []
    if not got.isValid():
        out.append("OpenCASCADE finds errors in its geometry; check it before you build on it")
    if len(got.Faces) < body.faces:
        out.append(f"{body.faces - len(got.Faces)} of its {body.faces} faces are missing")
    if body.kind == "solid" and not all(s.isClosed() for s in got.Shells):
        out.append("its surface is not closed")
    gap = got.getTolerance(1)
    if gap > max(WIDE, 2 * body.tolerance):
        out.append(f"some of its faces meet only within {gap:.2g} mm")
    if body.corners:
        box = App.BoundBox(got.BoundBox)
        box.enlarge(1e-3 + 1e-6 * box.DiagonalLength + 2 * max(gap, body.tolerance))
        if not all(box.isInside(App.Vector(*p)) for p in body.corners):
            out.append("it does not cover all the corners the file gives it")
    return out


def mesh(body: Body):
    """The facets of a body as a FreeCAD mesh; points at the same place become one."""
    import Mesh

    number, points, triangles = {}, [], []
    for p in body.points:
        key = tuple(round(v, 7) for v in p)
        if key not in number:
            number[key] = len(points)
            points.append(p)
    index = [number[tuple(round(v, 7) for v in p)] for p in body.points]
    for a, b, c in body.triangles:
        a, b, c = index[a], index[b], index[c]
        if a != b and b != c and c != a:
            triangles.append((a, b, c))
    if not triangles:
        raise ExchangeError("it has no triangles")
    return Mesh.Mesh(([App.Vector(*p) for p in points], triangles))
