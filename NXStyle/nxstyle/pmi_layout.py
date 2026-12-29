# SPDX-License-Identifier: LGPL-2.1-or-later
"""Automatic placement of PMI in an annotation plane (no FreeCAD needed).

ASME Y14.41 and ISO 16792 put a model's annotations in annotation planes, laid out as on a drawing (ISO 129-1,
ASME Y14.5): clear of the part and of each other, leaders that do not cross, linear dimensions with extension lines
and the shortest nearest the part, a feature control frame under the size it controls and the datum feature symbol
hanging from that. This module does the layout in the plane's own coordinates: (r, u), screen right and screen up,
in millimetres. pmi_ui.py makes the items from the model's faces and draws the result.

An item is one of
- Callout: a label with a leader to a feature; the callouts of one feature are stacked and share a leader;
- Linear: a dimension between two points along a direction, its line in a lane outside the part;
- Angular: a dimension between two rays, its arc outside the part.
Labels the user placed are obstacles (Fixed): they stay, and the automatic ones keep clear of them.
"""

import math
from dataclasses import dataclass, field

GAP = 0.35              # clear space between labels, in label heights
SHOULDER = 0.7          # the horizontal part of a leader at its label
MARGIN = 1.1            # from the part to the first lane or label
ARROW = (0.5, 0.17)     # arrowhead length and half width
OVERSHOOT = 0.25        # an extension line runs this far past its dimension line
CLEAR = 0.2             # and starts this far from the part


# ------------------------------------------------------------------ small vector helpers
def add(a, b, k=1.0):
    return (a[0] + b[0] * k, a[1] + b[1] * k)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def unit(a):
    n = math.hypot(*a)
    return (a[0] / n, a[1] / n) if n > 1e-12 else (0.0, 0.0)


def crossing(a, b, c, d, eps=1e-9):
    """Whether the segments ab and cd cross at a point inside both (touching ends do not count)."""
    r, s, q = sub(b, a), sub(d, c), sub(c, a)
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12:
        return False
    t = (q[0] * s[1] - q[1] * s[0]) / den
    w = (q[0] * r[1] - q[1] * r[0]) / den
    return eps < t < 1 - eps and eps < w < 1 - eps


def hits(a, b, rect):
    """Whether the segment ab passes through rect (r0, u0, r1, u1), its border excluded."""
    t0, t1 = 0.0, 1.0
    d = sub(b, a)
    for i in (0, 1):
        lo, hi = rect[i] + 1e-9, rect[i + 2] - 1e-9
        if abs(d[i]) < 1e-12:
            if not lo < a[i] < hi:
                return False
            continue
        x, y = (lo - a[i]) / d[i], (hi - a[i]) / d[i]
        t0, t1 = max(t0, min(x, y)), min(t1, max(x, y))
        if t0 >= t1:
            return False
    return True


def overlap(p, q):
    return p[0] < q[2] - 1e-9 and q[0] < p[2] - 1e-9 and p[1] < q[3] - 1e-9 and q[1] < p[3] - 1e-9


def apart(p, q, gap=0.0):
    """Whether two convex outlines (a line: two points) stay at least gap from each other, across one of their edges."""
    for poly in (p, q):
        for i in range(len(poly)):
            e = sub(poly[(i + 1) % len(poly)], poly[i])
            size = math.hypot(*e)
            if size < 1e-12:
                continue
            n = (-e[1] / size, e[0] / size)
            one, two = [dot(c, n) for c in p], [dot(c, n) for c in q]
            if min(two) - max(one) >= gap - 1e-9 or min(one) - max(two) >= gap - 1e-9:
                return True
    return False


def outline(rect):
    return (rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3])


def rect_at(centre, size):
    return (centre[0] - size[0] / 2, centre[1] - size[1] / 2, centre[0] + size[0] / 2, centre[1] + size[1] / 2)


# ------------------------------------------------------------------ the items
@dataclass
class Attach:
    """Where a leader may end. point: that point; normal: the free side (out of the material), None on a face seen
    from the front; radius: a circle about point, met radially; edge: the ends of the face or outline the point is
    on, when the plane shows it as a straight line; blocked: something taller
    of the part stands between the point and this side."""
    point: tuple
    normal: tuple = None
    radius: float = 0.0
    edge: tuple = None
    blocked: bool = False

    def start(self, towards):
        if self.radius <= 0:
            return self.point
        d = unit(sub(towards, self.point))
        return add(self.point, d if d != (0.0, 0.0) else (1.0, 0.0), self.radius)


@dataclass
class Callout:
    key: str
    size: tuple                                  # label width and height
    attach: dict                                 # "left" / "right": the Attach for a label on that side
    feature: object = None                       # callouts of one feature are stacked
    rank: int = 1                                # order in the stack: the size 0, frames 1, the datum symbol 2
    underline: bool = False                      # text: its leader runs on under it as a reference line (ISO 129-1)
    stands: bool = False                         # a datum symbol: it can stand straight on its face, without a leader


@dataclass
class Linear:
    key: str
    size: tuple
    a: tuple                                     # the two measured points
    b: tuple
    axis: tuple                                  # unit direction it is measured along
    reach_a: tuple = (0.0, 0.0)                  # the extent of the measured face at a, and at b, across the axis:
    reach_b: tuple = (0.0, 0.0)                  # (lowest, highest) coordinate along across(axis)


@dataclass
class Angular:
    key: str
    size: tuple
    apex: tuple
    rays: tuple                                  # two unit directions that enclose the angle


@dataclass
class Fixed:
    """A label the user placed: its box, and the lines drawn for it."""
    rect: tuple
    lines: list = field(default_factory=list)


@dataclass
class Placed:
    at: tuple                                    # a callout: the end of its leader; a dimension, a datum symbol that
    host: str = None                             # stands on its face: the centre. host: the callout it hangs under
    side: str = ""


def across(axis):
    """The direction across a dimension's axis: right for a vertical one, up for a level one."""
    d = unit(axis)
    e = (d[1], -d[0])
    return e if e[0] > 1e-9 or (abs(e[0]) <= 1e-9 and e[1] > 0) else (-e[0], -e[1])


# ------------------------------------------------------------------ geometry both the layout and the drawing use
def knee(at, side, h):
    """The bend of a leader: a short horizontal shoulder at the label."""
    return (at[0] + (SHOULDER * h if side == "left" else -SHOULDER * h), at[1])


def leader(attach, at, side, h, size=None):
    """[start on the feature, knee, end at the label]; with size, the reference line under a text of that size."""
    if size is not None:
        at = (at[0], at[1] - size[1] / 2)
    k = knee(at, side, h)
    end = at if size is None else (at[0] + (-size[0] if side == "left" else size[0]), at[1])
    return [attach.start(k), k, end]


def callout_rect(at, size, side):
    r0 = at[0] - size[0] if side == "left" else at[0]
    return (r0, at[1] - size[1] / 2, r0 + size[0], at[1] + size[1] / 2)


def linear_lines(item, at, h):
    """What a linear dimension is drawn with: (extension lines, dimension line pieces, arrows as (tip, direction)).
    The dimension line runs through at, along the axis; the text box interrupts it."""
    d = unit(item.axis)
    e = across(d)
    lane = dot(at, e)
    sa, sb = dot(item.a, d), dot(item.b, d)
    if sa > sb:
        (sa, ra), (sb, rb) = (sb, item.reach_b), (sa, item.reach_a)
    else:
        ra, rb = item.reach_a, item.reach_b

    def pt(s, t):
        return add((d[0] * s, d[1] * s), e, t)
    ext = []
    for s, (lo, hi) in ((sa, ra), (sb, rb)):
        near = min(max(lane, lo), hi)
        way = lane - near
        if abs(way) > CLEAR * h:
            sign = math.copysign(1.0, way)
            ext.append((pt(s, near + sign * CLEAR * h), pt(s, lane + sign * OVERSHOOT * h)))
    half = abs(d[0]) * item.size[0] / 2 + abs(d[1]) * item.size[1] / 2 + 0.12 * h
    st = dot(at, d)
    inside = sb - sa >= 2 * half + 2 * ARROW[0] * h
    line, arrows = [], []
    if sa + half <= st <= sb - half and inside:
        line = [(pt(sa, lane), pt(st - half, lane)), (pt(st + half, lane), pt(sb, lane))]
        arrows = [(pt(sa, lane), (-d[0], -d[1])), (pt(sb, lane), d)]
    else:
        # no room between the arrows: they point inwards from outside, and the line runs on to the text
        tail = 1.6 * ARROW[0] * h
        lo, hi = sa - tail, sb + tail
        if st >= sb:
            hi = max(hi, st - half)
        elif st <= sa:
            lo = min(lo, st + half)
        line = [(pt(lo, lane), pt(hi, lane))]
        arrows = [(pt(sa, lane), d), (pt(sb, lane), (-d[0], -d[1]))]
    return ext, line, arrows


def linear_rect(item, at):
    return rect_at(at, item.size)


def arc_points(apex, radius, a0, a1, n=24):
    return [(apex[0] + radius * math.cos(a0 + (a1 - a0) * i / n), apex[1] + radius * math.sin(a0 + (a1 - a0) * i / n))
            for i in range(n + 1)]


def angular_lines(item, at, h):
    """(arc pieces as point lists, the two extension rays from apex, arrows as (tip, direction)) of an angle."""
    radius = max(math.hypot(*sub(at, item.apex)), 1e-6)
    a0, a1 = (math.atan2(r[1], r[0]) for r in item.rays)
    turn = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi          # the shorter way round
    pieces, run = [], []
    box = rect_at(at, (item.size[0] + 0.24 * h, item.size[1] + 0.24 * h))
    for p in arc_points(item.apex, radius, a0, a0 + turn, 64):
        if box[0] < p[0] < box[2] and box[1] < p[1] < box[3]:     # the text interrupts the arc
            if len(run) > 1:
                pieces.append(run)
            run = []
        else:
            run.append(p)
    if len(run) > 1:
        pieces.append(run)
    way = math.copysign(1.0, turn)
    ends = []
    for a, s in ((a0, -way), (a0 + turn, way)):
        tip = (item.apex[0] + radius * math.cos(a), item.apex[1] + radius * math.sin(a))
        ends.append((tip, (-math.sin(a) * s, math.cos(a) * s)))
    rays = [(item.apex, add(item.apex, unit(r), radius + OVERSHOOT * h)) for r in item.rays]
    return pieces, rays, ends


def arrow_points(tip, direction, h):
    """The three corners of a closed arrowhead that points along direction."""
    d = unit(direction)
    back = add(tip, d, -ARROW[0] * h)
    n = (-d[1], d[0])
    return [tip, add(back, n, ARROW[1] * h), add(back, n, -ARROW[1] * h)]


def datum_triangle(tip, normal, h):
    """The filled triangle of a datum feature symbol: its base on the feature at tip, its apex along normal."""
    n = unit(normal)
    t = (-n[1], n[0])
    w = 0.25 * h
    return [add(tip, t, w), add(tip, t, -w), add(tip, n, 0.42 * h)]


def standing(attach, at, h):
    """Where a datum symbol at at stands on its face: the foot straight below it, or None when it is not above the
    face or too near it for the triangle and stem."""
    if attach.edge is None or attach.normal is None:
        return None
    p, q = attach.edge
    way, whole = unit(sub(q, p)), math.hypot(*sub(q, p))
    s = dot(sub(at, p), way)
    if not -1e-6 <= s <= whole + 1e-6 or dot(sub(at, p), attach.normal) < 0.9 * h:
        return None
    return add(p, way, s)


# ------------------------------------------------------------------ the layout
def lanes(items, box, h, margin, side_of, beyond=1):
    """Places linear dimensions of one direction: the shortest nearest the part, chained ones in one lane.
    side_of: +1 or -1, the side of the part across the axis; beyond: the end of a short dimension its text goes past,
    +1 the upper or right one. Returns {key: text centre} and the outermost edge."""
    out, taken = {}, []                           # taken: per lane, the (from, to) stretches along the axis
    if not items:
        return out, None
    d = unit(items[0].axis)
    e = across(d)
    corners = [(box[i], box[j]) for i in (0, 2) for j in (1, 3)]
    edge = max(dot(c, e) * side_of for c in corners)
    pos = edge + margin
    lane_at, lane_half = [], []

    def spans(it):
        s = sorted((dot(it.a, d), dot(it.b, d)))
        half = abs(d[0]) * it.size[0] / 2 + abs(d[1]) * it.size[1] / 2 + 0.12 * h
        if s[1] - s[0] >= 2 * half + 2 * ARROW[0] * h:
            return s[0], s[1], (s[0] + s[1]) / 2
        tail = 1.6 * ARROW[0] * h
        if beyond > 0:
            return s[0] - tail, s[1] + tail + 2 * half, s[1] + tail + half
        return s[0] - tail - 2 * half, s[1] + tail, s[0] - tail - half
    for it in sorted(items, key=lambda i: (abs(dot(sub(i.b, i.a), d)), i.key)):
        lo, hi, text = spans(it)
        half = (abs(e[0]) * it.size[0] + abs(e[1]) * it.size[1]) / 2
        for i, stretches in enumerate(taken):
            if i == len(taken) - 1 and all(hi <= a + 1e-6 or lo >= b - 1e-6 for a, b in stretches):
                break
        else:
            taken.append([])
            i = len(taken) - 1
            pos = pos + half if i == 0 else lane_at[-1] + lane_half[-1] + GAP * h + half
            lane_at.append(pos)
            lane_half.append(half)
        taken[i].append((lo, hi))
        lane_half[i] = max(lane_half[i], half)
        centre = add((d[0] * text, d[1] * text), e, lane_at[i] * side_of)
        out[it.key] = centre
    return out, lane_at[-1] + lane_half[-1]


def spread(wanted, sizes, gap):
    """Centres from top to bottom, as near the wanted ones as non-overlapping boxes allow (pool adjacent violators)."""
    n = len(wanted)
    offs = [0.0]
    for i in range(1, n):
        offs.append(offs[-1] + (sizes[i - 1] + sizes[i]) / 2 + gap)
    blocks = []                                   # [sum, count] of wanted + offs, which must not increase
    for i in range(n):
        blocks.append([wanted[i] + offs[i], 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] < blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out = []
    for s, c in blocks:
        out += [s / c] * c
    return [out[i] - offs[i] for i in range(n)]


class _Stack:
    def __init__(self, items):
        self.items = sorted(items, key=lambda c: (c.rank, c.key))
        self.w = max(c.size[0] for c in items)
        self.h = sum(c.size[1] for c in items)
        self.attach = self.items[0].attach
        self.first = self.items[0].size[1]
        self.text = self.items[0].size if self.items[0].underline else None

    def sides(self):
        return [s for s in ("left", "right") if s in self.attach]


def _columns(order, columns, h, nudge):
    """[(stack, side, leader end)] for a side assignment: order = {side: [stacks, top first]}; nudge: how far each
    stack is wanted above the place beside its feature."""
    out = []
    for side, stacks in order.items():
        if not stacks:
            continue
        wanted = []
        for s in stacks:
            a = s.attach[side]
            lift = (a.normal[1] if a.normal else 0.0) * 1.2 * h + nudge[id(s)]
            wanted.append(a.point[1] + lift - (s.h - s.first) / 2)       # the leader meets the first label
        for s, c in zip(stacks, spread(wanted, [s.h for s in stacks], GAP * h)):
            out.append((s, side, (columns[side], c + s.h / 2 - s.first / 2)))
    return out


class _Cost:
    """What is wrong with a layout: crossings and overlaps count far more than leader length. What one stack costs in
    one place, and two stacks each in theirs, is worked out once: the search tries hundreds of layouts that differ in
    one or two stacks."""

    def __init__(self, h, lines, rects, box, shun=None, beside=()):
        self.h, self.lines, self.rects, self.box, self.shun, self.beside = h, lines, rects, box, shun, beside
        self.one, self.two = {}, {}

    def __call__(self, placed):
        h, keys = self.h, []
        cost, sides = 0.0, {"left": 0.0, "right": 0.0}
        for s, side, at in placed:
            key = (id(s), side, round(at[1], 4))
            if key not in self.one:
                self.one[key] = self.alone(s, side, at)
            keys.append(key)
            cost += self.one[key][0]
            sides[side] += s.h + GAP * h
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                pair = (a, b) if a < b else (b, a)
                if pair not in self.two:
                    self.two[pair] = self.together(self.one[a], self.one[b])
                cost += self.two[pair]
        # two level columns read better than one long one
        over = max(0.0, max(sides.values()) - (self.box[3] - self.box[1]) - 3 * h)
        return cost + 1.5 * over / h + 0.15 * abs(sides["left"] - sides["right"]) / h

    def alone(self, s, side, at):
        """(cost, leader, label box) of a stack."""
        h, box = self.h, self.box
        a = s.attach[side]
        pts = leader(a, at, side, h, s.text)
        legs = [(pts[0], pts[1]), (pts[1], pts[2])]
        top = at[1] + s.first / 2
        label = (at[0] - s.w, top - s.h, at[0], top) if side == "left" else (at[0], top - s.h, at[0] + s.w, top)
        way = sub(pts[1], pts[0])
        cost = math.hypot(*way) / h + 0.6 * abs(way[1]) / h + (30 if side == self.shun else 0)
        cost += 25 if a.blocked else 0
        if a.normal is not None:
            free = dot(unit(way), a.normal)
            if free < 0.05:
                cost += 60 * (1.05 - free)                                # it would run through the part
        elif a.radius <= 0 or box[0] < a.point[0] < box[2]:
            # over the face to the label: the shorter way out is the better one
            cost += abs(pts[0][0] - (box[0] if side == "left" else box[2])) / h
        cost += 90 * sum(crossing(*p, *q) for p in legs for q in self.lines)
        for b in self.rects:
            cost += 100 * sum(hits(*p, b) for p in legs) + 200 * overlap(label, b)
        cost += 40 * sum(hits(*q, label) for q in self.lines)
        for b in self.beside:
            cost += 45 * (not apart(outline(label), b)) + 40 * any(not apart(p, b, 0.3 * h) for p in legs)
        return cost, legs, label

    @staticmethod
    def together(one, two):
        _, legs, label = one
        _, others, other = two
        return 100 * sum(crossing(*p, *q) for p in legs for q in others) + 200 * overlap(label, other) + \
            100 * sum(hits(*p, other) for p in legs) + 100 * sum(hits(*q, label) for q in others)


def _stand(it, box, h, rects, beside=()):
    """(centre, foot, side of the part) for a datum symbol that stands on its face, clear of rects and of the outlines
    beside; None without room."""
    reach = 0.75 * h
    for a in it.attach.values():
        if a.edge is None or a.normal is None or max(abs(c) for c in a.normal) < 0.94:
            continue
        p, q = a.edge
        level = abs(a.normal[1]) > 0.94
        outer = {True: box[3] if a.normal[1] > 0 else box[1], False: box[2] if a.normal[0] > 0 else box[0]}[level]
        if abs(outer - p[1 if level else 0]) > 1e-3 * (box[2] - box[0] + box[3] - box[1]):
            continue                                              # a face further in: there is no room beside it
        long = math.hypot(*sub(q, p)) > 3 * it.size[0 if level else 1]
        size = it.size[1 if level else 0]
        for share in (0.2, 0.8, 0.5, 0.35, 0.65) if long else (0.5,):
            foot = add(p, sub(q, p), share)
            at = add(foot, a.normal, reach + size / 2)
            room = rect_at(at, (it.size[0] + 0.3 * h, it.size[1] + 0.3 * h))
            if not any(overlap(room, r) for r in rects) and all(apart(outline(room), b) for b in beside):
                side = ("up" if a.normal[1] > 0 else "down") if level else ("right" if a.normal[0] > 0 else "left")
                return at, foot, side
    return None


def arrange(items, box, h, margins=None, first=("right", "down"), fixed=(), beyond=1, shun=None, beside=()):
    """Lay the items out round box (r0, u0, r1, u1), the part in the annotation plane. h: a one-row label's height;
    margins: {"left", "right", "up", "down": clear space}, at least MARGIN * h; first: the sides linear dimensions
    take when both are as good; beyond: see lanes(); shun: a side callouts avoid; beside: the outlines the labels of
    the other planes seem to have in an oblique view, kept clear of where there is a choice. Returns {key: Placed}."""
    room = {s: max(MARGIN * h, (margins or {}).get(s, 0.0)) for s in ("left", "right", "up", "down")}
    out = {}
    lines, rects = [], []
    for f in fixed:
        lines += f.lines
        rects.append(f.rect)
    groups = {}
    for it in items:
        if isinstance(it, Callout):
            groups.setdefault(("f", it.feature) if it.feature is not None else ("k", it.key), []).append(it)
    for name, members in sorted(groups.items(), key=lambda kv: kv[1][0].key):
        if len(members) == 1 and members[0].stands:
            found = _stand(members[0], box, h, rects, beside) or _stand(members[0], box, h, rects)
            if found is not None:
                at, foot, side = found
                out[members[0].key] = Placed(at, side="stands")
                rects.append(rect_at(at, members[0].size))
                lines.append((foot, at))
                room[side] = max(room[side], (1.0 if side in ("up", "down") else 0.75) * h + members[0].size[0] + GAP * h)
                del groups[name]
    linear = [i for i in items if isinstance(i, Linear)]
    outer = {"left": box[0] - room["left"], "right": box[2] + room["right"]}
    ways = {}
    for it in linear:
        d = across(it.axis)
        ways.setdefault((round(d[0], 4), round(d[1], 4)), []).append(it)
    for e, group in sorted(ways.items()):
        # the side of the part the measured faces reach out to: short extension lines that do not cross it
        def far(sign):
            edge = max(dot((box[i], box[j]), e) * sign for i in (0, 2) for j in (1, 3))
            return sum(edge - max(x * sign for x in reach) for it in group for reach in (it.reach_a, it.reach_b))
        upright = abs(e[0]) > 0.5
        way = 1 if first[0 if upright else 1] in ("right", "up") else -1
        sign = way if far(way) <= far(-way) + 0.2 * h * len(group) else -way
        where = ("right" if sign > 0 else "left") if upright else ("up" if sign > 0 else "down")
        centres, edge = lanes(group, box, h, room[where], sign, beyond)
        for it in group:
            at = centres[it.key]
            out[it.key] = Placed(at, side="lane")
            ext, dim, _ = linear_lines(it, at, h)
            lines += ext + dim
            rects.append(linear_rect(it, at))
        if upright:
            outer[where] = edge * sign + math.copysign(GAP * h, sign)
    for it in items:
        if isinstance(it, Angular):
            at = _angle_at(it, box, h)
            out[it.key] = Placed(at, side="lane")
            pieces, rays, _ = angular_lines(it, at, h)
            lines += [(p[i], p[i + 1]) for p in pieces for i in range(len(p) - 1)]
            rects.append(rect_at(at, it.size))
    stacks = [_Stack(g) for _, g in sorted(groups.items(), key=lambda kv: kv[1][0].key)]
    if stacks:
        shoulder = SHOULDER * h
        columns = {"left": outer["left"] - shoulder, "right": outer["right"] + shoulder}
        for s, side, at in _best(stacks, columns, h, lines, rects, box, shun, beside):
            top = at[1] + s.first / 2
            for n, c in enumerate(s.items):
                out[c.key] = Placed((at[0], top - c.size[1] / 2), None if n == 0 else s.items[0].key, side)
                top -= c.size[1]
    return out


def _angle_at(item, box, h):
    """An angle's text: on its bisector, just outside the part."""
    mid = unit(add(unit(item.rays[0]), unit(item.rays[1])))
    grown = (box[0] - item.size[0] / 2 - 0.6 * h, box[1] - item.size[1] / 2 - 0.6 * h,
             box[2] + item.size[0] / 2 + 0.6 * h, box[3] + item.size[1] / 2 + 0.6 * h)
    best = None
    for way in (1.0, -1.0):                       # the angle itself, or the one opposite it
        t = 2.5 * h
        while t < 100 * h:
            p = add(item.apex, mid, way * t)
            if not (grown[0] < p[0] < grown[2] and grown[1] < p[1] < grown[3]):
                break
            t += 0.25 * h
        if best is None or t < best[0] - 1e-6:
            best = (t, p)
    return best[1]


def _best(stacks, columns, h, lines, rects, box, shun=None, beside=()):
    """Assign each stack a side and an order: from the obvious one, improved while a move helps."""
    mid = (box[0] + box[2]) / 2

    def first_side(s):
        sides = s.sides()
        if len(sides) == 1:
            return sides[0]
        if shun in sides:
            return "left" if shun == "right" else "right"
        return "left" if s.attach["left"].point[0] + s.attach["right"].point[0] <= 2 * mid + 1e-6 else "right"
    order = {"left": [], "right": []}
    for s in stacks:
        order[first_side(s)].append(s)
    for side in order:
        order[side].sort(key=lambda s: -s.attach[side].point[1])
    nudge = {id(s): 0.0 for s in stacks}
    cost = _Cost(h, lines, rects, box, shun, beside)

    def score(o, n):
        return cost(_columns(o, columns, h, n))
    best = score(order, nudge)
    for _ in range(4 * len(stacks) + 8):
        moves = []
        for side, other in (("left", "right"), ("right", "left")):
            for i, s in enumerate(order[side]):
                if other in s.attach:
                    for j in range(len(order[other]) + 1):
                        turned = {side: order[side][:i] + order[side][i + 1:],
                                  other: order[other][:j] + [s] + order[other][j:]}
                        moves += [(turned, {**nudge, id(s): k * h}) for k in (0, -3, 3)]
                for j in range(i + 1, len(order[side])):
                    swapped = list(order[side])
                    swapped[i], swapped[j] = swapped[j], swapped[i]
                    moves.append(({side: swapped, other: order[other]}, nudge))
                # up or down past a label or a dimension that is in the way
                moves += [(order, {**nudge, id(s): k * h}) for k in (-6, -4.5, -3, -1.5, 0, 1.5, 3, 4.5, 6)
                          if k * h != nudge[id(s)]]
        top = None
        for o, n in moves:
            c = score(o, n)
            if c < best - 1e-6 and (top is None or c < top[0] - 1e-6):
                top = (c, o, n)
        if top is None:
            break
        best, order, nudge = top
    return _columns(order, columns, h, nudge)


def problems(items, placed, h, fixed=()):
    """What a drafter would send back, as text: labels on each other or on the part's leaders, crossing leaders.
    For tests and the replay; an empty list is a clean layout."""
    out = []
    by_key = {i.key: i for i in items}
    rects, legs = {}, {}
    for k, p in placed.items():
        it = by_key[k]
        if p.side == "stands":
            rects[k] = rect_at(p.at, it.size)
        elif isinstance(it, Callout):
            rects[k] = callout_rect(p.at, it.size, p.side)
            if p.host is None:
                pts = leader(it.attach[p.side], p.at, p.side, h, it.size if it.underline else None)
                legs[k] = [(pts[0], pts[1]), (pts[1], pts[2])]
        else:
            rects[k] = rect_at(p.at, it.size)
            if isinstance(it, Linear):
                ext, dim, _ = linear_lines(it, p.at, h)
                legs[k] = ext + dim
    for i, f in enumerate(fixed):
        rects[f"fixed {i}"], legs[f"fixed {i}"] = f.rect, list(f.lines)
    keys = sorted(rects)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if overlap(rects[a], rects[b]):
                out.append(f"labels {a} and {b} overlap")
            both_linear = isinstance(by_key.get(a), Linear) and isinstance(by_key.get(b), Linear)
            if not both_linear and any(crossing(*p, *q) for p in legs.get(a, ()) for q in legs.get(b, ())):
                out.append(f"the lines of {a} and {b} cross")
        for b in keys:
            if a != b and any(hits(*p, rects[b]) for p in legs.get(a, ())):
                out.append(f"a line of {a} runs through label {b}")
    return out
