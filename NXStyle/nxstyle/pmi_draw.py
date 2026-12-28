# SPDX-License-Identifier: LGPL-2.1-or-later
"""PMI in annotation planes: which plane a PMI lies in, where automatic labels go, and what is drawn.

pmi_layout.py lays labels out in a plane's own coordinates; this module makes its items from the referenced faces,
writes the places back to the PMI objects (LabelOffset, StackedUnder) and gives pmi_ui.PMIView the lines, arrows and
label of one PMI. A PMI displayed in a straight model view lies in that view's plane. One displayed in all views gets the
Front, Top or Right plane, whichever shows its feature: a length needs a plane it lies in, a hole reads best along
its axis. So does one in an oblique model view (Isometric).
"""

import math
from dataclasses import replace

import FreeCAD as App

from . import gdt, pmi_layout as pl, pmi_views, refs

HEIGHT_SHARE = 0.065            # a one-row label's height, as a share of the model's diagonal
STEM = 0.75                     # datum symbol hanging from another label: triangle and stem, in label heights
PLANES = ("Front", "Top", "Right")
_busy = {"arranging": False, "held": 0}


# ------------------------------------------------------------------ the plane
class Plane:
    """An annotation plane's axes: r (screen right), u (screen up), n (towards the viewer)."""

    def __init__(self, direction, up):
        r, u, n = pmi_views.frame(tuple(direction), tuple(up))
        self.r, self.u, self.n = App.Vector(*r), App.Vector(*u), App.Vector(*n)
        self.key = tuple(round(c, 5) for v in (r, u) for c in v)

    def flat(self, p):
        return (p.dot(self.r), p.dot(self.u))

    def depth(self, p):
        return p.dot(self.n)

    def point(self, q, depth):
        return self.r * q[0] + self.u * q[1] + self.n * depth


def plane_of(obj):
    from . import pmi_ui
    return Plane(*pmi_ui.view_of(obj))


def label_height(doc):
    """The height on the model (mm) of a one-row label: the PMI folder's Label Height, or from the model's size."""
    from . import pmi_ui
    g = doc.getObject("PMI")
    chosen = float(getattr(g, "LabelHeight", 0.0) or 0.0) if g is not None else 0.0
    if chosen > 0:
        return chosen
    bb = pmi_ui.solids_box(doc)
    return float(f"{max(bb.DiagonalLength if bb else 0.0, 5.0) * HEIGHT_SHARE:.2g}")


# ------------------------------------------------------------------ what a face looks like in the plane
def outline(shape):
    """Points along a shape's edges (the vertices of a face without edges)."""
    pts = []
    for e in shape.Edges:
        try:
            pts += e.discretize(24)
        except Exception:
            pts += [v.Point for v in e.Vertexes]
    return pts or [v.Point for v in shape.Vertexes]


def _span(values):
    values = list(values)
    return (min(values), max(values)) if values else (0.0, 0.0)


def _round_attach(shape, plane, box):
    """A cylinder or a circle: ({side: Attach}, depth or None, 'arrow'), or None when it is seen obliquely."""
    c, d = refs.cylinder_axis(shape)
    face = shape.ShapeType == "Face"
    radius = shape.Surface.Radius if face else shape.Curve.Radius
    pts = outline(shape)
    lo, hi = _span((p - c).dot(d) for p in pts)
    hole = refs.feature_type(shape) == "hole"
    u0, u1 = shape.ParameterRange[:2] if face else (shape.FirstParameter, shape.LastParameter)
    if u1 - u0 < math.radians(350):                  # a fillet, a slot's end: the middle of what there is of it
        if face:
            v0, v1 = shape.ParameterRange[2:]
            p = shape.valueAt((u0 + u1) / 2, (v0 + v1) / 2)
        else:
            p = shape.valueAt((u0 + u1) / 2)
        out = (p - c) - d * (p - c).dot(d)
        if hole:
            out = out * -1
        flat = pl.unit((out.dot(plane.r), out.dot(plane.u)))
        a = pl.Attach(plane.flat(p), flat if flat != (0.0, 0.0) else None)
        sides = ("left", "right") if abs(flat[0]) < 0.35 else ("right",) if flat[0] > 0 else ("left",)
        return {s: a for s in sides}, plane.depth(p), "arrow"
    along = abs(d.dot(plane.n))
    if along > 0.99:                                 # seen as a circle: radially to the rim nearest the viewer
        a = pl.Attach(plane.flat(c), None, radius)
        return {"left": a, "right": a}, max(plane.depth(c + d * t) for t in (lo, hi)), "arrow"
    if along > 0.3:
        return None
    axis = pl.unit((d.dot(plane.r), d.dot(plane.u)))
    e = pl.across(axis)
    if hole or not face:                             # its wall is inside the part: the rim of its open end
        ends = []
        for t, way in ((lo, -1.0), (hi, 1.0)):
            q, w = plane.flat(c + d * t), (axis[0] * way, axis[1] * way)
            edge = max(pl.dot((box[i], box[j]), w) for i in (0, 2) for j in (1, 3))
            ends.append((round(edge - pl.dot(q, w), 6), -w[1], -w[0], q, w))
        _, _, _, q, normal = min(ends)
        near, far = (pl.add(q, e, -radius), normal), (pl.add(q, e, radius), normal)
    else:
        q, s, t = (plane.flat(c + d * v) for v in ((lo + hi) / 2, lo, hi))
        near, far = ((pl.add(q, e, k * radius), (k * e[0], k * e[1]), 0.0,
                      (pl.add(s, e, k * radius), pl.add(t, e, k * radius))) for k in (-1, 1))
    if abs(e[0]) > 0.35:
        return {"left": pl.Attach(*near), "right": pl.Attach(*far)}, plane.depth(c), "arrow"
    return {"left": pl.Attach(*far), "right": pl.Attach(*far)}, plane.depth(c), "arrow"      # its upper outline


def _flat_attach(shape, plane):
    """A planar face: an arrow on its edge when it is seen edge-on, a dot on it when it faces the viewer."""
    nrm = refs.plane_normal(shape)
    pts = [plane.flat(p) for p in outline(shape)]
    (r0, r1), (u0, u1) = _span(p[0] for p in pts), _span(p[1] for p in pts)
    if abs(nrm.dot(plane.n)) < 0.05:
        n2 = pl.unit((nrm.dot(plane.r), nrm.dot(plane.u)))
        if abs(n2[1]) > 0.94:                        # a level face: near its end on the label's side
            u = (u0 + u1) / 2
            inset, edge = 0.12 * (r1 - r0), ((r0, u), (r1, u))
            return {"left": pl.Attach((r0 + inset, u), n2, 0.0, edge),
                    "right": pl.Attach((r1 - inset, u), n2, 0.0, edge)}, None, "arrow"
        t = (-n2[1], n2[0])
        s0, s1 = _span(pl.dot(p, t) for p in pts)
        off = pl.dot(pts[0], n2)
        edge = tuple(pl.add((n2[0] * off, n2[1] * off), t, s) for s in (s0, s1))
        a = pl.Attach(((r0 + r1) / 2, (u0 + u1) / 2), n2, 0.0, edge)
        return {"right" if n2[0] > 0 else "left": a}, None, "arrow"
    here = refs.anchor(shape)
    out = {}
    for side in ("left", "right"):
        out[side] = pl.Attach(_inside(shape, plane, nrm, (r0, u0, r1, u1), side) or plane.flat(here), None)
    return out, plane.depth(here), "dot"


def _inside(shape, plane, nrm, box, side):
    """A point of a planar face near its border on one side, so the leader does not run across the part."""
    c = shape.CenterOfMass
    for share in (0.07, 0.12, 0.2, 0.3, 0.4):
        r = box[0] + share * (box[2] - box[0]) if side == "left" else box[2] - share * (box[2] - box[0])
        for up in (0.5, 0.65, 0.35, 0.8, 0.2):
            q = (r, box[1] + up * (box[3] - box[1]))
            base = plane.point(q, 0.0)
            p = base + plane.n * ((c - base).dot(nrm) / plane.n.dot(nrm))
            try:
                if shape.isInside(p, 1e-6, True):
                    return q
            except Exception:
                return None
    return None


def attach(obj, shapes, plane, box):
    """({side: Attach}, depth of the attachment or None for the label's own, 'arrow' or 'dot')."""
    here = App.Vector(obj.Anchor)
    dot = {"left": pl.Attach(plane.flat(here)), "right": pl.Attach(plane.flat(here))}, plane.depth(here), "dot"
    if obj.PMIType == "Datum Target" or not shapes:
        return dot
    kind = refs.surface_kind(shapes[0])
    found = None
    if kind in ("cylinder", "circle"):
        found = _round_attach(shapes[0], plane, box)
    elif kind == "plane":
        found = _flat_attach(shapes[0], plane)
    elif shapes[0].ShapeType == "Edge":
        return dot[0], dot[1], "arrow"
    return found or dot


# ------------------------------------------------------------------ dimensions as layout items
def linear(obj, shapes, plane, size):
    """The Linear item of a distance or coordinate, or None when its direction does not lie in the plane."""
    a, b = App.Vector(obj.Anchor), App.Vector(obj.Anchor2)
    d3 = b - a
    if d3.Length < 1e-9 or not shapes:
        return None
    d3.normalize()
    if abs(d3.dot(plane.n)) > 0.05:
        return None
    axis = pl.unit((d3.dot(plane.r), d3.dot(plane.u)))
    e = pl.across(axis)
    ends = []
    for i, p in enumerate((a, b)):
        s = p.dot(d3)
        shape = shapes[i] if i < len(shapes) else None
        if shape is None:
            q = plane.flat(App.Vector())             # a coordinate from the model's origin
            ends.append((s, (pl.dot(q, e),) * 2))
            continue
        try:
            s = refs.locate(shape, d3)
        except ValueError:
            pass
        ends.append((s, _span(pl.dot(plane.flat(q), e) for q in outline(shape))))
    return pl.Linear(obj.Name, size, (axis[0] * ends[0][0], axis[1] * ends[0][0]),
                     (axis[0] * ends[1][0], axis[1] * ends[1][0]), axis, ends[0][1], ends[1][1])


def _trace(shape, plane):
    """(point, direction) of a plane, axis or straight edge seen as a line in the plane, or None."""
    kind = refs.surface_kind(shape)
    if kind == "plane":
        nrm = refs.plane_normal(shape)
        if abs(nrm.dot(plane.n)) > 0.05:
            return None
        n2 = pl.unit((nrm.dot(plane.r), nrm.dot(plane.u)))
        return plane.flat(shape.CenterOfMass), (-n2[1], n2[0])
    if kind in ("cylinder", "circle"):
        c, d = refs.cylinder_axis(shape)
        c = shape.CenterOfMass if kind == "cylinder" else c
    elif kind == "line":
        c, d = shape.CenterOfMass, App.Vector(shape.Curve.Direction).normalize()
    else:
        return None
    if abs(d.dot(plane.n)) > 0.05:
        return None
    return plane.flat(c), pl.unit((d.dot(plane.r), d.dot(plane.u)))


def angular(obj, shapes, plane, size):
    """The Angular item of an angle, or None when the two directions do not lie in the plane or are parallel."""
    if len(shapes) < 2:
        return None
    one, two = _trace(shapes[0], plane), _trace(shapes[1], plane)
    if one is None or two is None:
        return None
    (p, d), (q, f) = one, two
    den = d[0] * f[1] - d[1] * f[0]
    if abs(den) < 1e-6:
        return None
    t = ((q[0] - p[0]) * f[1] - (q[1] - p[1]) * f[0]) / den
    apex = pl.add(p, d, t)
    rays = []
    for c, way in ((p, d), (q, f)):
        s = pl.dot(pl.sub(c, apex), way)
        rays.append(way if s >= 0 else (-way[0], -way[1]))
    between = math.degrees(math.acos(max(-1.0, min(1.0, pl.dot(*rays)))))
    if abs(between - float(obj.Nominal)) > 0.01:     # the supplement: turn one side round
        rays[1] = (-rays[1][0], -rays[1][1])
    return pl.Angular(obj.Name, size, apex, tuple(rays))


def shapes_of(obj):
    out = []
    for o, subs in obj.References:
        for s in subs or [""]:
            try:
                out.append(refs.resolve(o, s))
            except Exception:
                return []
    return out


def item(obj, shapes, plane, box, h, stacked=False):
    """The layout item of a PMI in a plane."""
    from . import pmi_ui
    scale = h / gdt.H
    w, tall = pmi_ui.label_units(obj)
    size = (w * scale, tall * scale)
    if obj.PMIType == "Dimension" and pmi_ui.valid(obj):
        found = None
        if obj.DimensionType in ("Distance", "Coordinate"):
            found = linear(obj, shapes, plane, size)
        elif obj.DimensionType == "Angle":
            found = angular(obj, shapes, plane, size)
        if found is not None:
            return found
    if obj.PMIType == "Datum Feature" and stacked:
        size = (size[0], size[1] + STEM * h)
    rank = {"Dimension": 0, "Datum Feature": 3, "Datum Target": 3}.get(obj.PMIType, 1)
    text = pmi_ui.label_text(obj) is not None and not getattr(obj, "Basic", False)
    return pl.Callout(obj.Name, size, attach(obj, shapes, plane, box)[0], feature_of(obj), rank, text,
                      obj.PMIType == "Datum Feature" and not stacked)


def feature_of(obj):
    """What a callout belongs to: the first face it is attached to (None: it is never stacked)."""
    if obj.PMIType in ("Datum Target", "Note", "Weld", "Edge Condition", "Surface Texture"):
        return None
    if obj.PMIType == "Dimension" and obj.DimensionType not in ("Diameter", "Radius"):
        return None
    for o, subs in obj.References:
        return o.Name, (subs or [""])[0]
    return None


def host_of(obj):
    """The PMI this label hangs under, while both are there and in one plane."""
    host = getattr(obj, "StackedUnder", None)
    if host is None or getattr(host, "PMIType", None) is None:
        return None
    return host if plane_of(host).key == plane_of(obj).key else None


# ------------------------------------------------------------------ the part as the plane sees it
def flat_box(doc, plane):
    """(r0, u0, r1, u1) of the document's solids in the plane, and their depth range."""
    from . import pmi_ui
    square = all(max(abs(c) for c in v) > 1 - 1e-6 for v in (plane.r, plane.u))
    pts = []
    if not square:                                   # turned: the box's corners reach far past a round part
        for s in pmi_ui.solids(doc):
            if len(s.Edges) > 1500:
                pts = []
                break
            pts += outline(s)
    if not pts:
        bb = pmi_ui.solids_box(doc)
        if bb is None:
            return None
        pts = [App.Vector(*c) for c in pmi_ui._corners(bb)]
    flat = [plane.flat(p) for p in pts]
    (r0, r1), (u0, u1) = _span(p[0] for p in flat), _span(p[1] for p in flat)
    return (r0, u0, r1, u1), _span(plane.depth(p) for p in pts)


def choose_plane(shapes_by_obj, box, camera=None, used=()):
    """Front, Top or Right for PMI on one feature that are displayed in all views. camera: the view direction, or
    None; used: the planes other PMI are in already, which are preferred."""
    best = None
    centre = box.Center if box is not None else App.Vector()
    size = max(box.DiagonalLength, 1e-6) if box is not None else 1.0
    for i, name in enumerate(PLANES):
        plane = Plane(*pmi_views.STANDARD[name])
        score = -0.1 * i + (0.6 if name in used else 0.0)
        if camera is not None and abs(camera.dot(plane.n)) < 0.15:
            score -= 6.0                             # edge-on now: the label could not be read
        for obj, shapes in shapes_by_obj:
            if not shapes:
                continue
            if obj.PMIType == "Dimension" and obj.DimensionType in ("Distance", "Coordinate"):
                d = App.Vector(obj.Anchor2) - App.Vector(obj.Anchor)
                if d.Length > 1e-9:
                    score += 2.0 if abs(d.normalize().dot(plane.n)) < 0.05 else -8.0
                continue
            if obj.PMIType == "Dimension" and obj.DimensionType == "Angle" and len(shapes) > 1:
                score += 2.0 if all(_trace(s, plane) for s in shapes[:2]) else -8.0
                continue
            kind = refs.surface_kind(shapes[0])
            if kind in ("cylinder", "circle"):
                c, d = refs.cylinder_axis(shapes[0])
                along = abs(d.dot(plane.n))
                if along > 0.99:
                    score += 1.5
                elif along < 0.01:
                    # a turned part is drawn along its axis; elsewhere the rim is not in the plane, and a leader
                    # would run through the material
                    score += 2.0 if _turned(box, c, d, centre, size) else 0.2
            elif kind == "plane":
                score += _flat_score(refs.plane_normal(shapes[0]), plane, name, _square(box, App.Vector(0, 0, 1)))
        if best is None or score > best[0] + 1e-9:
            best = (score, name)
    return best[1]


def _flat_score(normal, plane, name, turned):
    """How well a plane shows a flat face's label, seen from the front right and above. Edge-on is best, where the
    label does not lie over a wall of the part; the upper face of a block reads best in the Top plane, with the holes'
    labels, that of a turned part in the plane of its lengths."""
    facing = normal.dot(plane.n)
    if facing > 0.95:
        return (0.8 if turned else 1.6) if name == "Top" else 1.2
    if abs(facing) > 0.05:
        return 0.0                                   # seen from behind, or obliquely
    if name == "Top":
        return 1.0 if normal.y < -0.5 or normal.x > 0.5 else 1.9
    if normal.z > 0.5:
        return 1.9 if turned else 0.7
    return 1.9


def _square(box, d):
    """Whether a box is as wide as it is deep about a direction, as a turned part's is."""
    if box is None:
        return False
    wide = [length for length, along in zip((box.XLength, box.YLength, box.ZLength), d) if abs(along) < 0.01]
    return len(wide) == 2 and abs(wide[0] - wide[1]) < 0.02 * max(wide)


def _turned(box, c, d, centre, size):
    """Whether an axis is that of a turned part: through the middle of a box that is square about it."""
    off = (centre - c) - d * (centre - c).dot(d)
    return off.Length < 0.03 * size and _square(box, d)


def _camera():
    if not App.GuiUp:
        return None
    import FreeCADGui as Gui
    try:
        return App.Vector(Gui.ActiveDocument.ActiveView.getViewDirection()).normalize()
    except Exception:
        return None


# ------------------------------------------------------------------ arranging
class hold:
    """with hold(doc): PMI created inside are arranged once, at the end."""

    def __init__(self, doc):
        self.doc = doc

    def __enter__(self):
        _busy["held"] += 1

    def __exit__(self, *exc):
        _busy["held"] -= 1
        if exc[0] is None and not _busy["held"]:
            arrange(self.doc)


def arranging():
    return _busy["arranging"]


def arrange(doc, objs=None):
    """Lay out the automatic labels of a document, plane by plane, round the labels the user placed.
    objs: these become automatic first (PMI > Arrange Labels). Returns the names of the PMI laid out."""
    from . import pmi_ui
    if _busy["held"] or _busy["arranging"]:
        return []
    every = [p for p in pmi_ui.all_pmi(doc) if p.PMIType != "Centerline" and "AutoPlaced" in p.PropertiesList]
    _busy["arranging"] = True
    try:
        for p in objs or ():
            if p in every:
                p.AutoPlaced = True
                p.StackedUnder = None
                p.LabelOffset = App.Vector()         # its plane is chosen anew too
        autos = [p for p in every if p.AutoPlaced]
        if not autos:
            return []
        shapes = {p.Name: shapes_of(p) for p in every}
        box3 = pmi_ui.solids_box(doc) or pmi_ui.model_box(autos[0])
        if box3 is None:
            return []
        _assign_planes(autos, every, shapes, box3)
        h = label_height(doc)
        planes = {}
        for p in every:
            planes.setdefault(plane_of(p).key, []).append(p)
        done = []                                    # one plane after the other: the later ones keep clear of the earlier
        for members in sorted(planes.values(), key=_plane_order):
            if any(p.AutoPlaced for p in members):
                _arrange_plane(doc, members, shapes, h, done)
            done += members
        return [p.Name for p in autos]
    finally:
        _busy["arranging"] = False


def _plane_order(members):
    name = str(members[0].AnnotationPlane)
    return PLANES.index(name) if name in PLANES and _own_plane(members[0]) else len(PLANES), plane_of(members[0]).key


def _beside(plane, level, members, others, h):
    """The outlines in the plane, at depth level, that the labels of other planes seem to have in FreeCAD's isometric and
    trimetric views: a label there would be drawn over them."""
    shown = {v.Name for p in members for v in p.Views or []}
    out = []
    for q in others:
        views = {v.Name for v in q.Views or []}
        s = scene(q, None, h) if _own_plane(q) and (not views or not shown or views & shown) else None
        if s is None:
            continue
        c, (w, tall), there = s["label"], s["size"], s["plane"]
        for name in ("Isometric", "Trimetric"):
            look = App.Vector(*pmi_views.STANDARD[name][0])
            corners = [c + there.r * (x * w / 2) + there.u * (y * tall / 2) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
            out.append(tuple(plane.flat(p + look * ((level - plane.depth(p)) / look.dot(plane.n))) for p in corners))
    return out


def _own_plane(p):
    """Whether a PMI lies in its own annotation plane, not in that of a straight model view."""
    views = p.Views or []
    return not views or not pmi_views.square(tuple(views[0].Direction))


def _assign_planes(autos, every, shapes, box3):
    """An annotation plane for the labels that have no place yet; the others keep theirs, however the view is
    turned meanwhile."""
    camera = _camera()
    groups = {}
    new = [p for p in autos if App.Vector(p.LabelOffset).Length < 1e-9 and _own_plane(p)]
    for p in new:
        groups.setdefault(feature_of(p) or p.Name, []).append(p)
    there = [q for q in every if q not in new and _own_plane(q)]
    used = {str(p.AnnotationPlane) for p in there}
    for members in groups.values():
        # a frame goes where the size of its hole is
        placed = next((q for q in there if feature_of(q) is not None and feature_of(q) == feature_of(members[0])
                       and [v.Name for v in q.Views or []] == [v.Name for v in members[0].Views or []]), None)
        name = str(placed.AnnotationPlane) if placed is not None else \
            choose_plane([(p, shapes[p.Name]) for p in members], box3,
                         App.Vector(members[0].Views[0].Direction).normalize() if members[0].Views else camera, used)
        used.add(name)
        for p in members:
            if str(p.AnnotationPlane) != name:
                p.AnnotationPlane = name


def _arrange_plane(doc, members, shapes, h, others=()):
    plane = plane_of(members[0])
    found = flat_box(doc, plane)
    if found is None:
        return
    box, (back, front) = found
    autos = [p for p in members if p.AutoPlaced]
    placed = [p for p in members if not p.AutoPlaced and App.Vector(p.LabelOffset).Length > 1e-9]
    roots = {feature_of(p): p for p in placed if feature_of(p) is not None and host_of(p) is None}
    counts = {}
    for p in autos:
        counts[feature_of(p)] = counts.get(feature_of(p), 0) + 1
    hanging, items = {}, []
    for p in autos:
        f = feature_of(p)
        if f is not None and f in roots:
            hanging.setdefault(f, []).append(p)
            continue
        items.append(item(p, shapes[p.Name], plane, box, h, stacked=f is not None and counts[f] > 1))
    for f, below in hanging.items():
        _hang(roots[f], below, shapes, plane, box, h)
    fixed = []
    for p in placed + [q for below in hanging.values() for q in below]:
        s = scene(p, shapes[p.Name], h)
        if s is not None:
            c, (w, tall) = plane.flat(s["label"]), s["size"]
            flat = [[plane.flat(q) for q in line] for line in s["lines"]]
            fixed.append(pl.Fixed(pl.rect_at(c, (w, tall)),
                                  [(a[i], a[i + 1]) for a in flat for i in range(len(a) - 1)]))
    if not items:
        return
    seen = _seen(doc, plane)
    for it in items:
        if isinstance(it, pl.Callout):
            it.attach = {s: replace(a, blocked=_blocked(a, s, seen, h)) for s, a in it.attach.items()}
    depths, axes = [], []
    for it, p in ((it, doc.getObject(it.key)) for it in items):
        if isinstance(it, pl.Callout):
            kind = refs.surface_kind(shapes[p.Name][0]) if shapes[p.Name] else ""
            _, depth, how = attach(p, shapes[p.Name], plane, box)
            if depth is None:
                continue
            faces = how == "dot" or any(a.radius > 0 for a in it.attach.values())
            (depths if faces else axes).append(depth) if kind else None
    middle = (front + back) / 2
    level = max(depths) if depths else sorted(axes)[len(axes) // 2] if axes else \
        front if _cornered(items, shapes, plane, front) else middle
    ways, behind = {}, _behind_side(plane)
    if behind and level > middle and not any(_own_plane(p) for p in members):
        ways = {"shun": behind}                      # a straight model view: also shown obliquely, with all PMI
    if any(_own_plane(p) for p in members):
        # Seen obliquely (all views, Isometric), the labels must be clear of the part's depth as well. FreeCAD's
        # isometric and trimetric look from the front right and above: below a Top plane's near and right edges stand
        # the part's walls, so its callouts go left and its level dimensions to the far side. A Front or Right plane on
        # the near face needs little; one through the middle is half hidden close to the part. Their short
        # dimensions are lettered below, away from the Top plane's.
        deep = front - back
        if abs(plane.n.z) > 0.9:
            ways = {"margins": {"right": 1.2 * deep, "down": 1.8 * deep}, "first": ("right", "up"), "shun": "right"}
        elif level > middle + 0.25 * deep:
            ways = {"margins": {behind or "right": 0.3 * deep}, "beyond": -1}
        else:
            ways = {"margins": _hidden_sides(seen, box, level, 0.5 * deep)}
        ways["beside"] = _beside(plane, level, members, others, h)
    result = pl.arrange(items, box, h, fixed=fixed, **ways)
    for key, where in result.items():
        p = doc.getObject(key)
        offset = plane.point(where.at, level) - App.Vector(p.Anchor)
        host = doc.getObject(where.host) if where.host else None
        if p.StackedUnder is not host and p.StackedUnder != host:
            p.StackedUnder = host
        if offset.Length < 1e-9:
            offset = plane.r * 1e-6
        if (App.Vector(p.LabelOffset) - offset).Length > 1e-7:
            p.LabelOffset = offset


def _seen(doc, plane):
    """[(point in the plane, depth)] along the edges of the document's solids; none of a part with very many edges."""
    from . import pmi_ui
    parts = pmi_ui.solids(doc)
    if sum(len(s.Edges) for s in parts) > 600:
        return []
    return [(plane.flat(p), plane.depth(p)) for s in parts for p in outline(s)]


def _behind_side(plane):
    """The side of a plane on which FreeCAD's isometric view shows what lies behind it: right of a Front plane, left
    of a Right one. A label there would be drawn over the part. None for a plane that view sees from the back."""
    look = App.Vector(*pmi_views.STANDARD["Isometric"][0])
    into = look.dot(plane.n)
    if into > -0.1:
        return None
    shift = look.dot(plane.r) / into
    return "right" if shift > 0.1 else "left" if shift < -0.1 else None


def _hidden_sides(seen, box, level, most):
    """How far left, right and below of the part a label at level depth must stay, to be neither behind the part nor
    in front of it in FreeCAD's isometric view, where what lies d nearer or farther seems d further left, right or
    down. A flange's round edge needs little, a shaft's round end its radius. most: when nothing is known of it."""
    need = dict.fromkeys(("left", "right", "down"), 0.0 if seen else most)
    for (r, u), depth in seen:
        off = abs(depth - level)
        for side, inward in (("left", r - box[0]), ("right", box[2] - r), ("down", u - box[1])):
            need[side] = max(need[side], off - inward)
    return need


def _blocked(a, side, seen, h):
    """Whether the part stands higher than a level outline between the point on it and the label's side: the collar
    before a shaft's journal. A leader from there would run across the collar."""
    if a.normal is None or abs(a.normal[1]) < 0.94:
        return False
    out, up = -1 if side == "left" else 1, 1 if a.normal[1] > 0 else -1
    return any((r - a.point[0]) * out > 1e-3 and (u - a.point[1]) * up > 0.2 * h for (r, u), _ in seen)

def _cornered(items, shapes, plane, front):
    """Whether the dimensioned faces reach the part's near side at their ends (a block, not a disc): then the plane can
    lie on that side, with the extension lines starting at the part's corners."""
    for it in items:
        if not isinstance(it, pl.Linear):
            continue
        for shape, reach in zip(shapes[it.key], (it.reach_a, it.reach_b)):
            e = pl.across(it.axis)
            tol = 1e-3 * (reach[1] - reach[0]) + 1e-6
            near = [pl.dot(plane.flat(p), e) for p in outline(shape) if plane.depth(p) > front - 1e-3]
            if not near or max(near) < reach[1] - tol or min(near) > reach[0] + tol:
                return False
    return True


def _hang(root, below, shapes, plane, box, h):
    """Automatic labels of a feature whose first label the user placed hang under that label."""
    s = scene(root, shapes[root.Name], h)
    at = App.Vector(root.Anchor) + App.Vector(root.LabelOffset)
    bottom = plane.flat(at)[1] - s["size"][1] / 2
    for p in sorted(below, key=lambda q: (item(q, shapes[q.Name], plane, box, h).rank, q.Name)):
        it = item(p, shapes[p.Name], plane, box, h, stacked=True)
        where = plane.point((plane.flat(at)[0], bottom - it.size[1] / 2), plane.depth(at))
        bottom -= it.size[1]
        if p.StackedUnder != root:
            p.StackedUnder = root
        p.LabelOffset = where - App.Vector(p.Anchor)


def moved_by_user(obj, before):
    """After the user placed obj's label: it is no longer automatic, it leaves its stack, and the labels that hang
    under it come along. before: where its label was."""
    if "AutoPlaced" not in getattr(obj, "PropertiesList", ()):
        return
    from . import pmi_ui
    travel = App.Vector(obj.Anchor) + App.Vector(obj.LabelOffset) - before
    _busy["arranging"] = True
    try:
        if obj.AutoPlaced:
            obj.AutoPlaced = False
        if obj.StackedUnder is not None:
            obj.StackedUnder = None
        for p in pmi_ui.all_pmi(obj.Document):
            if getattr(p, "StackedUnder", None) == obj:
                p.LabelOffset = App.Vector(p.LabelOffset) + travel
    finally:
        _busy["arranging"] = False


def restore(obj, offset, auto, host):
    """Put a label back where it was, automatic or not (a cancelled drag)."""
    _busy["arranging"] = True
    try:
        obj.LabelOffset = offset
        if "AutoPlaced" in getattr(obj, "PropertiesList", ()):
            obj.AutoPlaced, obj.StackedUnder = auto, host
    finally:
        _busy["arranging"] = False


# ------------------------------------------------------------------ what is drawn
def _side(plane, at, sides):
    """The side of the feature a callout's label is on."""
    mid = sum(a.point[0] for a in sides.values()) / len(sides)
    return "left" if plane.flat(at)[0] < mid else "right"


def _foot(sides, at, h):
    """(Attach, foot) where a datum symbol at at stands straight on its face, or None."""
    for a in sides.values():
        foot = pl.standing(a, at, h)
        if foot is not None:
            return a, foot
    return None


def scene(obj, shapes=None, h=None):
    """What to draw for a PMI, in model coordinates: {"lines": [[points]], "fills": [three corners], "dot": point or
    None, "label": centre, "size": (width, height), "plane": Plane, "side"}; None while it has no place."""
    from . import pmi_ui
    offset = App.Vector(obj.LabelOffset)
    if offset.Length < 1e-9:
        return None
    plane = plane_of(obj)
    shapes = shapes_of(obj) if shapes is None else shapes
    h = h or label_height(obj.Document)
    at3 = App.Vector(obj.Anchor) + offset
    at, depth = plane.flat(at3), plane.depth(at3)
    found = flat_box(obj.Document, plane)
    box = found[0] if found else (at[0], at[1], at[0], at[1])
    host = host_of(obj)
    it = item(obj, shapes, plane, box, h, stacked=host is not None)
    w, tall = pmi_ui.label_units(obj)
    size = (w * h / gdt.H, tall * h / gdt.H)
    lines, fills, dot = [], [], None

    def put(points, d=depth):
        return [plane.point(q, d) for q in points]
    out = {"lines": lines, "fills": fills, "dot": None, "size": size, "plane": plane, "side": ""}
    if isinstance(it, (pl.Linear, pl.Angular)):
        if isinstance(it, pl.Linear):
            ext, line, arrows = pl.linear_lines(it, at, h)
            lines += [put(s) for s in ext + line]
        else:
            pieces, rays, arrows = pl.angular_lines(it, at, h)
            lines += [put(p) for p in pieces]
            for (apex, end), shape in zip(rays, shapes):
                # the extension runs from the feature, not from the apex across empty space
                way = pl.unit(pl.sub(end, apex))
                far = max((pl.dot(pl.sub(plane.flat(p), apex), way) for p in outline(shape)), default=0.0)
                whole = pl.dot(pl.sub(end, apex), way)
                if far < whole:
                    lines.append(put([pl.add(apex, way, max(far, 0.0) + pl.CLEAR * h), end]))
        fills += [put(pl.arrow_points(tip, d, h)) for tip, d in arrows]
        out["label"] = at3
        return out
    sides, start_depth, how = attach(obj, shapes, plane, box)
    side = _side(plane, at3, sides)
    centre = (at[0] + (-size[0] / 2 if side == "left" else size[0] / 2), at[1])
    if host is not None:
        hs = attach(host, shapes_of(host), plane, box)[0]
        side = _side(plane, at3, hs)
        centre = (at[0] + (-size[0] / 2 if side == "left" else size[0] / 2), at[1])
        if obj.PMIType == "Datum Feature":
            top = (centre[0], at[1] + it.size[1] / 2)
            tri = pl.datum_triangle(top, (0.0, -1.0), h)
            centre = (centre[0], centre[1] - STEM * h / 2)
            fills.append(put(tri))
            lines.append(put([tri[2], (centre[0], centre[1] + size[1] / 2)]))
    elif obj.PMIType == "Datum Feature" and _foot(sides, at, h) is not None:
        a, foot = _foot(sides, at, h)
        d = depth if start_depth is None else start_depth
        tri = pl.datum_triangle(foot, a.normal, h)
        fills.append(put(tri, d))
        half = size[1 if abs(a.normal[1]) > 0.7 else 0] / 2
        lines.append([plane.point(tri[2], d), plane.point(pl.add(at, a.normal, -half), depth)])
        centre = at
    else:
        a = sides.get(side) or next(iter(sides.values()))
        pts = pl.leader(a, at, side, h, it.size if it.underline else None)
        start = plane.point(pts[0], depth if start_depth is None else start_depth)
        if obj.PMIType == "Datum Feature" and how == "arrow":
            normal = a.normal or pl.unit(pl.sub(pts[0], a.point))
            tri = pl.datum_triangle(pts[0], normal, h)
            fills.append(put(tri, depth if start_depth is None else start_depth))
            pts, start = [tri[2]] + pts[1:], plane.point(tri[2], depth if start_depth is None else start_depth)
        elif how == "arrow":
            fills.append(put(pl.arrow_points(pts[0], pl.sub(pts[0], pts[1]), h),
                             depth if start_depth is None else start_depth))
        else:
            dot = start
        lines.append([start] + put(pts[1:]))
    out.update(label=plane.point(centre, depth), dot=dot, side=side)
    return out
