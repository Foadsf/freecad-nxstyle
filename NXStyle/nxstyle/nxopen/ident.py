# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's journal identifiers (no FreeCAD needed): the names a recorded journal finds features, faces and edges by.

A feature is ``EXTRUDE(2)``: its type and its number in the part. A sketch's own datum is ``SKETCH(1:1B)``. A
face or an edge carries points that lie on it, and the feature that made it:

    FACE 130 {(60,10,25) EXTRUDE(2)}
    EDGE * 130 * 140 {(120,20,25)(60,20,25)(0,20,25) EXTRUDE(2)}

The numbers after FACE and EDGE are Parasolid's own identifiers, which nothing outside NX can know, so faces and
edges are found by the points: an edge by its two ends and the point between them, a face by one point on it.
"""

import re

_FEATURE = re.compile(r"^\s*(?P<type>[A-Za-z_][A-Za-z0-9_ ./-]*?)\s*\((?P<number>\d+)(?P<inner>:[0-9A-Z:]+)?\)\s*$")
_POINT = re.compile(r"\(\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\)")
_TOPOLOGY = re.compile(r"^\s*(?P<kind>FACE|EDGE)\b(?P<ids>[^{]*)\{(?P<body>.*)\}\s*$", re.S)
_DATUM = re.compile(r"^\s*DATUM_CSYS\((?P<number>\d+)\)\s+(?P<what>[XYZ] axis|XY plane|YZ plane|XZ plane)\s*$")


def feature(text):
    """('EXTRUDE', 2, '') of 'EXTRUDE(2)', ('SKETCH', 1, '1B') of 'SKETCH(1:1B)'; None when it is no feature."""
    m = _FEATURE.match(text or "")
    if not m or m.group("type") in ("FACE", "EDGE"):
        return None
    return m.group("type"), int(m.group("number")), (m.group("inner") or "")[1:]


def topology(text):
    """('EDGE', [(x, y, z), ...], 'EXTRUDE(2)') of a face's or an edge's identifier, else None."""
    m = _TOPOLOGY.match(text or "")
    if not m:
        return None
    body = m.group("body")
    end = 0
    points = []
    while True:                                     # the points come first; the feature's name has brackets too
        p = _POINT.match(body, end)
        if not p:
            break
        points.append(tuple(float(v) for v in p.groups()))
        end = p.end()
    return m.group("kind"), points, body[end:].strip()


def datum(text):
    """(0, 'XY plane') of 'DATUM_CSYS(0) XY plane', else None."""
    m = _DATUM.match(text or "")
    return (int(m.group("number")), m.group("what")) if m else None


def _coordinate(v):
    v = round(v, 10) + 0.0
    text = f"{v:.10f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def write(kind, points, owner):
    """A face's or an edge's identifier as NX writes it, '*' in place of Parasolid's numbers."""
    pts = "".join("(" + ",".join(_coordinate(c) for c in p) + ")" for p in points)
    return f"{kind} * {{{pts} {owner}}}"
