# SPDX-License-Identifier: LGPL-2.1-or-later
"""The symbols of gdt.py as shapes for the 3D view (no FreeCAD needed).

gdt.py writes its frames and symbols as small SVG pictures. The graphics window draws them as lines, faces and text
in the annotation plane, not as pictures: they stay sharp at any zoom, and they need no OpenGL texture. (Coin asks
the driver for its version each time it makes a texture and does not expect the empty answer that Intel's driver
sometimes gives: measured with FreeCAD 1.1.4, which then stopped with an access violation.)

shapes(svg) reads the elements gdt.py uses: rect, circle, path, text, and groups moved or scaled. Everything comes
back in the drawing order, y upwards from the picture's lower left corner.
"""

import math
import re
import xml.etree.ElementTree as ET

NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
TOKEN = re.compile(r"([MmLlHhVvCcQqAaZz])|([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
ARGS = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4, "A": 7, "Z": 0}


def _curve(points, n=12):
    """A Bézier curve of any degree, sampled (its first point left out)."""
    out = []
    for i in range(1, n + 1):
        t, p = i / n, list(points)
        while len(p) > 1:
            p = [((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(p, p[1:])]
        out.append(p[0])
    return out


def _arc(p, rx, ry, turn, large, sweep, q, step=math.radians(10)):
    """An SVG elliptical arc, sampled (its first point left out); SVG 1.1 appendix F.6."""
    rx, ry = abs(rx), abs(ry)
    if p == q:
        return []
    if rx < 1e-12 or ry < 1e-12:
        return [q]
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    dx, dy = (p[0] - q[0]) / 2, (p[1] - q[1]) / 2
    x, y = c * dx + s * dy, -s * dx + c * dy
    k = x * x / (rx * rx) + y * y / (ry * ry)
    if k > 1:
        rx, ry = rx * math.sqrt(k), ry * math.sqrt(k)
    den = rx * rx * y * y + ry * ry * x * x
    m = math.sqrt(max(0.0, (rx * rx * ry * ry - den) / den)) * (-1 if bool(large) == bool(sweep) else 1)
    cx, cy = m * rx * y / ry, -m * ry * x / rx
    ox, oy = c * cx - s * cy + (p[0] + q[0]) / 2, s * cx + c * cy + (p[1] + q[1]) / 2
    a0 = math.atan2((y - cy) / ry, (x - cx) / rx)
    a1 = math.atan2((-y - cy) / ry, (-x - cx) / rx)
    d = a1 - a0
    if sweep and d < 0:
        d += 2 * math.pi
    elif not sweep and d > 0:
        d -= 2 * math.pi
    n = max(2, math.ceil(abs(d) / step))
    out = []
    for i in range(1, n + 1):
        a = a0 + d * i / n
        u, v = rx * math.cos(a), ry * math.sin(a)
        out.append((ox + c * u - s * v, oy + s * u + c * v))
    return out


def path(d):
    """[(points, closed)] of an SVG path's subpaths."""
    out, pts = [], []
    at = start = (0.0, 0.0)
    cmd, nums, closed = None, [], False
    tokens = TOKEN.findall(d)
    i = 0

    def finish(is_closed):
        if len(pts) > 1:
            out.append((list(pts), is_closed))
    while i < len(tokens):
        letter, number = tokens[i]
        if letter:
            cmd = letter
            i += 1
            if cmd in "Zz":
                finish(True)
                pts, at, closed = [], start, True
                continue
        elif cmd is None or cmd in "Zz":
            raise ValueError(f"a number without a command in {d!r}")
        n = ARGS[cmd.upper()]
        nums = [float(t[1]) for t in tokens[i:i + n]]
        if len(nums) < n or any(not t[1] for t in tokens[i:i + n]):
            raise ValueError(f"{cmd} needs {n} numbers in {d!r}")
        i += n
        rel = cmd.islower()
        base = at if rel else (0.0, 0.0)
        up = cmd.upper()
        if up == "M":
            finish(False)
            at = start = (base[0] + nums[0], base[1] + nums[1])
            pts, closed = [at], False
            cmd = "l" if rel else "L"            # further pairs are lines
            continue
        if closed or not pts:
            pts, closed = [at], False
        if up == "H":
            new = [(nums[0] + base[0], at[1])]
        elif up == "V":
            new = [(at[0], nums[0] + base[1])]
        elif up == "A":
            new = _arc(at, *nums[:3], nums[3], nums[4], (nums[5] + base[0], nums[6] + base[1]))
        else:
            ends = [(nums[k] + base[0], nums[k + 1] + base[1]) for k in range(0, n, 2)]
            new = ends if up == "L" else _curve([at] + ends)
        pts += new
        at = pts[-1]
    finish(False)
    return out


def _transform(text):
    """[(scale x, scale y, move x, move y)] of a transform attribute, the innermost last."""
    out = []
    for name, args in re.findall(r"(\w+)\(([^)]*)\)", text or ""):
        v = [float(n) for n in NUMBER.findall(args)]
        if name == "translate":
            out.append((1.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0))
        elif name == "scale":
            out.append((v[0], v[1] if len(v) > 1 else v[0], 0.0, 0.0))
        else:
            raise ValueError(f"transform {name}")
    return out


def shapes(svg):
    """The SVG's elements in drawing order, as dicts: {"kind": "area", "points", "colour"} a filled outline,
    {"kind": "line", "points"} a stroke (closed ones repeat their first point), and {"kind": "text", "at" (baseline),
    "size", "anchor", "text"}. Millimetres, y up from the lower edge."""
    root = ET.fromstring(svg)
    height = float(root.get("viewBox").split()[3])
    out = []

    def walk(node, chain):
        tag = node.tag.split("}")[-1]
        chain = chain + _transform(node.get("transform"))

        def put(p):
            x, y = p
            for sx, sy, mx, my in reversed(chain):
                x, y = x * sx + mx, y * sy + my
            return (x, height - y)
        if tag in ("svg", "g"):
            for child in node:
                walk(child, chain)
            return
        number = {k: float(NUMBER.match(node.get(k)).group()) for k in ("x", "y", "width", "height", "cx", "cy", "r")
                  if node.get(k)}
        if tag == "text":
            out.append({"kind": "text", "at": put((number.get("x", 0.0), number.get("y", 0.0))),
                        "size": float(NUMBER.match(node.get("font-size")).group()),
                        "anchor": node.get("text-anchor", "start"), "text": "".join(node.itertext())})
            return
        if tag == "rect":
            x, y, w, h = (number.get(k, 0.0) for k in ("x", "y", "width", "height"))
            parts = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        elif tag == "circle":
            parts = [([(number.get("cx", 0.0) + number["r"] * math.cos(a), number.get("cy", 0.0) + number["r"] * math.sin(a))
                       for a in (2 * math.pi * i / 36 for i in range(36))], True)]
        elif tag == "path":
            parts = path(node.get("d"))
        else:
            raise ValueError(f"<{tag}> is not drawn in the graphics window")
        fill, stroke = node.get("fill", "black"), node.get("stroke", "none")
        for pts, closed in parts:
            q = [put(p) for p in pts]
            if fill != "none" and closed:
                out.append({"kind": "area", "points": q, "colour": fill})
            if stroke != "none":
                out.append({"kind": "line", "points": q + q[:1] if closed else q})
    walk(root, [])
    return out
