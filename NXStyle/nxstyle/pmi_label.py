# SPDX-License-Identifier: LGPL-2.1-or-later
"""A PMI label as geometry in its annotation plane: lettering, frames and symbols as faces, readable from both sides.

The label is made of the elements svg_shapes.py reads from gdt.py's symbols, and of the dimension's or note's text.
Letters are the font's outlines, meshed once each. Strokes are thin faces, so the side seen from behind can be left
out as a whole (a line has no back). See svg_shapes.py for why a label is not a picture.
"""

import math

import FreeCAD as App

from . import gdt, theme
from .qt import QtGui

FACE = "DejaVu Sans"
EM = 100                        # pixel size the outlines are taken at
LIFT = 0.0015                   # each layer lies this much (in label heights) in front of the one below it
_glyphs = {}


def font(pixels):
    f = QtGui.QFont(FACE)
    f.setPixelSize(max(1, int(round(pixels))))
    return f


def text_width(text, size=gdt.TEXT):
    """Width of a line of text of a lettering size, in the same unit."""
    if not App.GuiUp:
        return gdt.text_width(text)
    return QtGui.QFontMetricsF(font(EM)).horizontalAdvance(text) * size / EM


def glyph(ch):
    """The triangles of a letter, [(x, y) * 3], and its advance, for a lettering size of EM."""
    if ch not in _glyphs:
        import Part
        path = QtGui.QPainterPath()
        path.addText(0.0, 0.0, font(EM), ch)
        wires = []
        for poly in path.toSubpathPolygons():
            pts = [App.Vector(p.x(), -p.y(), 0.0) for p in poly]
            pts = [p for i, p in enumerate(pts) if i == 0 or (p - pts[i - 1]).Length > 1e-3]
            if len(pts) > 1 and (pts[0] - pts[-1]).Length > 1e-3:
                pts.append(pts[0])
            if len(pts) > 3:
                wires.append(Part.makePolygon(pts))
        triangles = []
        if wires:
            for face in Part.makeFace(wires, "Part::FaceMakerBullseye").Faces:
                points, facets = face.tessellate(1.0)
                for a, b, c in facets:
                    triangles.append(_ccw([(points[i].x, points[i].y) for i in (a, b, c)]))
        _glyphs[ch] = triangles, QtGui.QFontMetricsF(font(EM)).horizontalAdvance(ch)
    return _glyphs[ch]


def _ccw(t):
    (ax, ay), (bx, by), (cx, cy) = t
    return t if (bx - ax) * (cy - ay) - (by - ay) * (cx - ax) >= 0 else [t[0], t[2], t[1]]


def _text(e):
    s = e["size"] / EM
    x = e["at"][0] - {"middle": 0.5, "end": 1.0}.get(e["anchor"], 0.0) * text_width(e["text"], e["size"])
    y, out = e["at"][1], []
    for ch in e["text"]:
        triangles, advance = glyph(ch)
        out += [[(x + px * s, y + py * s) for px, py in t] for t in triangles]
        x += advance * s
    return out


def _stroke(points, width):
    out = []
    for a, b in zip(points, points[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy)
        if n < 1e-9:
            continue
        ux, uy = dx / n * width / 2, dy / n * width / 2
        q = [(a[0] - ux + uy, a[1] - uy - ux), (b[0] + ux + uy, b[1] + uy - ux),
             (b[0] + ux - uy, b[1] + uy + ux), (a[0] - ux - uy, a[1] - uy + ux)]
        out += [_ccw([q[0], q[1], q[2]]), _ccw([q[0], q[2], q[3]])]
    return out


def triangles(element):
    """The triangles of one element."""
    if element["kind"] == "text":
        return _text(element)
    if element["kind"] == "line":
        return _stroke(element["points"], element.get("width", gdt.STROKE))
    p = element["points"]                       # rectangles, circles, arrowheads: convex
    return [_ccw([p[0], p[i], p[i + 1]]) for i in range(1, len(p) - 1)]


def text_elements(lines, width, frame=None, colour="ink"):
    """The elements of a label that is text; frame: the colour of a box round it (a basic dimension, an error)."""
    height = gdt.H * len(lines)
    out = []
    if frame:
        i = gdt.STROKE / 2
        box = [(i, i), (width - i, i), (width - i, height - i), (i, height - i)]
        out += [{"kind": "area", "points": box, "colour": "white"},
                {"kind": "line", "points": box + box[:1], "colour": frame}]
    for i, t in enumerate(lines):
        base = height - gdt.H * i - (gdt.H / 2 + gdt.TEXT / 2 - 0.3)
        out.append({"kind": "text", "at": (width / 2, base), "size": gdt.TEXT, "anchor": "middle", "text": t,
                    "colour": colour})
    return out


def balloon(number, x, height):
    """The characteristic number in a circle whose column starts at x."""
    d = gdt.H * 0.86
    c = (x + d / 2 + 0.2, height - gdt.H / 2)
    ring = [(c[0] + d / 2 * math.cos(a), c[1] + d / 2 * math.sin(a)) for a in (2 * math.pi * i / 36 for i in range(36))]
    size = gdt.TEXT * (1.1 if number < 10 else 0.85)
    return [{"kind": "area", "points": ring, "colour": "panel"},
            {"kind": "line", "points": ring + ring[:1], "colour": "accent", "width": 0.5},
            {"kind": "text", "at": (c[0], c[1] - size * 0.36), "size": size, "anchor": "middle", "text": str(number),
             "colour": "accent"}]


def shifted(elements, dx):
    out = []
    for e in elements:
        e = dict(e)
        if "at" in e:
            e["at"] = (e["at"][0] + dx, e["at"][1])
        else:
            e["points"] = [(x + dx, y) for x, y in e["points"]]
        out.append(e)
    return out


def ink():
    """Black, or a light grey where the graphics window has a dark background."""
    from .prefs import VIEW
    p = App.ParamGet(VIEW)
    names = ("BackgroundColor",) if p.GetBool("Simple", False) else ("BackgroundColor2", "BackgroundColor3")
    light = 0.0
    for n in names:
        c = p.GetUnsigned(n, 0xE8ECF0FF)
        light += (0.3 * (c >> 24 & 255) + 0.59 * (c >> 16 & 255) + 0.11 * (c >> 8 & 255)) / 255 / len(names)
    return (0.05, 0.05, 0.05) if light > 0.4 else (0.92, 0.94, 0.96)


def rgb(name):
    if name == "ink":
        return ink()
    if name in ("accent", "panel"):
        name = theme.color(name)
    c = QtGui.QColor(name)
    return (c.redF(), c.greenF(), c.blueF())


def node(elements, width, height, r, u, n, centre, scale):
    """The scene graph node of a label: its elements in the plane of r and u about centre, for a viewer on the side
    of n, and once more, turned round, for one on the other side. scale: millimetres per label unit."""
    from pivy import coin
    root = coin.SoSeparator()
    hints = coin.SoShapeHints()
    hints.vertexOrdering = coin.SoShapeHints.COUNTERCLOCKWISE
    hints.shapeType = coin.SoShapeHints.SOLID              # a face is drawn on its front only
    flat = coin.SoLightModel()
    flat.model = coin.SoLightModel.BASE_COLOR
    root += [hints, flat]
    flat_shapes = [(e.get("colour", "black"), triangles(e)) for e in elements]
    for side in (1.0, -1.0):
        x, z = r * (side * scale), n * (side * LIFT * gdt.H * scale)
        y = u * scale
        o = centre - x * (width / 2) - y * (height / 2)
        for layer, (colour, faces) in enumerate(flat_shapes):
            if not faces:
                continue
            base = o + z * (layer + 1)
            pts = []
            for t in faces:
                for px, py in t:
                    pts.append((base.x + x.x * px + y.x * py, base.y + x.y * px + y.y * py,
                                base.z + x.z * px + y.z * py))
            col = coin.SoBaseColor()
            col.rgb = rgb(colour)
            coords = coin.SoCoordinate3()
            coords.point.setValues(0, len(pts), pts)
            shape = coin.SoFaceSet()
            shape.numVertices.setValues(0, len(faces), [3] * len(faces))
            root += [col, coords, shape]
    return root
