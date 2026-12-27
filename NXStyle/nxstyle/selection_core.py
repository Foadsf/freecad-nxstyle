# SPDX-License-Identifier: LGPL-2.1-or-later
"""Selection rules that need no FreeCAD: occurrence paths, the selection scope, collectors, curve chains
and the choice QuickPick and select-through make.

A pick is named the way FreeCAD's selection names it: a top-level object and a dotted sub-name, e.g.
``Asm`` + ``UnitB.Box.Face6``. The path ``("Asm", "UnitB", "Box")`` is the occurrence: two links to the
same part look alike in the graphics window but have different paths, which is what keeps a pick on
one of them from landing on its sibling.
"""

import math

SCOPES = [
    ("Entire Assembly", "assembly"),
    ("Within Work Part and Components", "work_part_and_components"),
    ("Within Work Part Only", "work_part_only"),
]
SCOPE_LABELS = {key: label for label, key in SCOPES}

RULES = [("Single Curve", "single"), ("Tangent Curves", "tangent"), ("Connected Curves", "connected")]
# NX's face Selection Intent rules. Rib Faces is listed so the dialog can name it as not
# offered (a rib is a Pad here; its faces carry no mark the B-rep can tell from a boss),
# never as a live control that silently does Single Face.
FACE_RULES = [("Single Face", "single"), ("Tangent Faces", "tangent"), ("Boss Faces", "boss"),
              ("Pocket Faces", "pocket"), ("Blend Faces", "blend"), ("Rib Faces", "rib")]
FACE_RULE_LABELS = {key: label for label, key in FACE_RULES}
FACE_RULES_NOT_OFFERED = {
    "rib": ("Rib Faces is not offered: a rib here is a Pad, and the host B-rep carries no mark "
            "telling its faces from a boss's; use Boss Faces for a prismatic rib"),
}
# NX snap-point intent for point picks. The labels are the Point dialog's own types where
# those already existed (primitive_core.POINT_TYPES), so the Top Border Bar and a dialog's
# Type list name the same thing the same way.
SNAP_POINTS = [("Inferred Point", "inferred"), ("End Point", "endpoint"), ("Mid Point", "midpoint"),
               ("Arc/Ellipse/Sphere Center", "center"), ("Intersection Point", "intersection"),
               ("Quadrant Point", "quadrant"), ("Existing Point", "existing"),
               ("Point on Curve/Edge", "on_curve"), ("Point on Face", "on_face")]
SNAP_LABELS = {key: label for label, key in SNAP_POINTS}
SNAP_KEYS = {label: key for label, key in SNAP_POINTS}
# What the host cannot honour, named wherever snap intent is offered.
SNAP_NOT_OFFERED = [
    "Snap Point in FreeCAD's own datum-point and Measure dialogs (they own their picks; "
    "NXStyle cannot read or redirect them)",
    "Cursor Location and Control Point (no host preselection point to snap from)",
    "a snapped point as a general selection (FreeCAD selection names elements, not free points; "
    "snap intent applies in NXStyle point steps)",
]
# the Selection bar's curve rule for a section (Extrude, Revolve): NX's default, Inferred Curves, takes a sketch's
# curves all together when one of them is picked
SECTION_RULES = [("Inferred Curves", "inferred")] + RULES
TANGENT_TOL_DEG = 0.5          # two curves meeting closer than this to a straight continuation are tangent

NOUNS = {"edge": "an edge", "face": "a face", "vertex": "a point", "curve": "a curve", "body": "a solid body",
         "sketch": "a sketch", "datum": "a datum", "feature": "a feature", "object": "a whole object"}


def plain(sub):
    """A sub-name without FreeCAD's mapped element names (topological naming):
    'Round.;Edge10;:M;FLT;:H12dc:7,E.Edge7' -> 'Round.Edge7'."""
    parts = (sub or "").split(".")
    if len(parts) > 1 and parts[-1].startswith(";"):
        return sub              # a mapped name with no plain one after it: leave it to FreeCAD
    return ".".join(p for p in parts if not p.startswith(";"))


def split(top, sub):
    """('Asm', 'UnitB.Box.Face6') -> (('Asm', 'UnitB', 'Box'), 'Face6'); a whole object has element ''."""
    parts = plain(sub).split(".")
    return (top,) + tuple(p for p in parts[:-1] if p), parts[-1]


def path_text(path, labels=None):
    labels = labels or {}
    return " › ".join(labels.get(n, n) for n in path)


def scope_verdict(path, components, work, mode, labels=None):
    """May a pick at occurrence ``path`` be selected under the selection scope?

    components: for each name in path, True when that object is a component occurrence (a part or a
    link to one); work: the work part's occurrence path, or None for the whole document.
    Returns (ok, reason)."""
    if mode == "assembly" or not work:
        return True, ""
    work = tuple(work)
    where = SCOPE_LABELS.get(mode, mode)
    if tuple(path[:len(work)]) != work:
        # the first name where the paths part is the occurrence the user actually hit
        i = next((k for k, (a, b) in enumerate(zip(path, work)) if a != b), min(len(path), len(work)))
        hit = path[:i + 1]
        return False, (f"{path_text(hit, labels)} is outside the work part {path_text(work, labels)} "
                       f"(Selection Scope: {where})")
    if mode == "work_part_only":
        inner = [n for n, c in zip(path[len(work):], components[len(work):]) if c]
        if inner:
            return False, (f"it belongs to the component {path_text(path[:path.index(inner[0]) + 1], labels)}, "
                           f"not to the work part itself (Selection Scope: {where})")
    return True, ""


class Pick:
    """One selectable thing as a collector sees it."""

    def __init__(self, doc, top, sub, kind, owner="", label=""):
        self.doc, self.top, self.sub, self.kind, self.owner = doc, top, plain(sub), kind, owner
        self.path, self.element = split(top, sub)
        self.label = label or (f"{self.element} of {path_text(self.path)}" if self.element else path_text(self.path))

    @property
    def key(self):
        return (self.doc, self.top, self.sub)

    def __repr__(self):
        return f"Pick({self.top}.{self.sub}, {self.kind})"


class Collector:
    """An NX selection collector: what a command input takes, how many, and why a pick was refused.

    accepts: the kinds it takes ('edge', 'face', ...); minimum/maximum: the count it needs (maximum None:
    no limit); one_owner: every pick must come from the same body (Edge Blend works on one body)."""

    REJECTED_KEPT = 20

    def __init__(self, label, accepts, minimum=1, maximum=None, one_owner=False, command=""):
        self.label, self.accepts, self.minimum, self.maximum = label, tuple(accepts), minimum, maximum
        self.one_owner, self.command = one_owner, command or label
        self.items = []
        self.rejected = []        # (pick label, reason), latest last

    def owner(self):
        return self.items[0].owner if self.items else None

    def verdict(self, pick):
        """(ok, reason) for adding pick; a pick already collected is ok (nothing to add)."""
        if pick.kind not in self.accepts:
            wants = " or ".join(NOUNS.get(k, k) for k in self.accepts)
            return False, f"{self.command} takes {wants}; {pick.label} is {NOUNS.get(pick.kind, pick.kind)}"
        if any(p.key == pick.key for p in self.items):
            return True, ""
        if self.one_owner and self.items and pick.owner != self.owner():
            return False, (f"{self.command} works on one body: {pick.label} is in {pick.owner or '?'}, "
                           f"the collected ones are in {self.owner()}")
        if self.maximum is not None and len(self.items) >= self.maximum:
            return False, f"{self.label} takes at most {self.maximum}"
        return True, ""

    def offer(self, pick):
        """Add pick if it is acceptable; otherwise record why not. Returns (ok, reason)."""
        ok, reason = self.verdict(pick)
        if ok:
            if not any(p.key == pick.key for p in self.items):
                self.items.append(pick)
        else:
            self.reject(pick.label, reason)
        return ok, reason

    def reject(self, label, reason):
        self.rejected.append((label, reason))
        del self.rejected[:-self.REJECTED_KEPT]

    def remove(self, key):
        self.items = [p for p in self.items if p.key != key]

    def clear(self):
        self.items = []

    @property
    def count(self):
        return len(self.items)

    @property
    def valid(self):
        return self.count >= self.minimum and (self.maximum is None or self.count <= self.maximum)

    def status(self):
        """'Select Edge (3)'; NX marks a required, still empty collector."""
        return f"{self.label} ({self.count})"

    def problem(self):
        """Why the collector is not complete, or ''."""
        if self.count < self.minimum:
            need = self.minimum - self.count
            noun = " or ".join(NOUNS.get(k, k).split(" ", 1)[1] for k in self.accepts)
            return f"select {need} more {noun}" if self.count else f"select at least {self.minimum} {noun}"
        if self.maximum is not None and self.count > self.maximum:
            return f"at most {self.maximum}"
        return ""


# ------------------------------------------------------------------ chains
def _angle(a, b):
    """Angle in degrees between two unit vectors."""
    d = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]))
    return math.degrees(math.acos(d))


def chain(edges, seed, rule, tol_deg=TANGENT_TOL_DEG):
    """The edges a curve rule adds from the seed edge.

    edges: {id: (v0, v1, out0, out1)}: the vertex keys at the two ends and, at each end, the unit
    tangent pointing from that vertex into the edge. Two edges meeting at a vertex continue each other
    smoothly when their out-tangents there are opposite.

    single:    the seed alone;
    tangent:   grow through vertices where exactly one other edge continues the chain tangentially
               (within tol_deg); stop where none or several do;
    connected: grow through vertices where exactly one other edge meets the chain (on a solid three
               edges meet at a corner, so the chain stops there).
    Returns the edge ids in order along the chain, the seed included."""
    if rule == "single" or seed not in edges:
        return [seed] if seed in edges else []
    at = {}
    for eid, (v0, v1, _, _) in edges.items():
        at.setdefault(v0, []).append(eid)
        if v1 != v0:
            at.setdefault(v1, []).append(eid)

    def end(eid, v):
        v0, _, o0, o1 = edges[eid]
        return o0 if v == v0 else o1

    def other(eid, v):
        v0, v1, _, _ = edges[eid]
        return v1 if v == v0 else v0

    taken = {seed}

    def walk(v, came):
        out = []
        while True:
            others = [e for e in at.get(v, []) if e != came]
            if rule == "tangent":
                back = tuple(-c for c in end(came, v))
                others = [e for e in others if _angle(back, end(e, v)) <= tol_deg]
            if len(others) != 1 or others[0] in taken:
                return out
            nxt = others[0]
            taken.add(nxt)
            out.append(nxt)
            if edges[nxt][0] == edges[nxt][1]:      # a closed edge: nothing beyond it
                return out
            v, came = other(nxt, v), nxt

    v0, v1, _, _ = edges[seed]
    if v0 == v1:
        return [seed]
    back = walk(v0, seed)
    forward = walk(v1, seed)
    return list(reversed(back)) + [seed] + forward


# ---------------------------------------------------- QuickPick, select-through
def dedupe(hits):
    """Ray hits in depth order -> one row per (document, top object, sub-name), nearest first."""
    seen, rows = set(), []
    for h in hits:
        key = (h["doc"], h["top"], h["sub"])
        if key not in seen:
            seen.add(key)
            rows.append(h)
    return rows


def select_through(rows):
    """With a gate in force: when the nearest row is refused, the nearest allowed one behind it
    (NX selects through what the filter excludes). rows: dicts with 'ok'. Returns a row or None."""
    if not rows or rows[0]["ok"]:
        return None
    return next((r for r in rows if r["ok"]), None)


# ------------------------------------------------------- Type Filter (multi-kind)
TYPE_KINDS = ("curve", "datum", "edge", "face", "feature", "vertex", "sketch", "body")
TYPE_KIND_LABELS = {"curve": "Curve", "datum": "Datums", "edge": "Edge", "face": "Face",
                    "feature": "Feature", "vertex": "Point", "sketch": "Sketch", "body": "Solid Body"}


def normalize_type_kinds(kinds):
    """A Type Filter value as a tuple of kinds in NX order: None/'face'/['edge','face'] all work.
    Unknown kinds are dropped (a stale setting must not wedge selection shut)."""
    if kinds is None:
        return ()
    if isinstance(kinds, str):
        kinds = (kinds,)
    wanted = {k for k in kinds if k in TYPE_KIND_LABELS}
    return tuple(k for k in TYPE_KINDS if k in wanted)


def type_filter_label(kinds):
    """'No Selection Filter', 'Face', 'Face + Edge', 'Face + Edge + Point + Sketch'."""
    kinds = normalize_type_kinds(kinds)
    if not kinds:
        return "No Selection Filter"
    return " + ".join(TYPE_KIND_LABELS[k] for k in kinds)


def type_filter_reason(kinds, pick_label, pick_kind):
    return (f"the Type Filter is {type_filter_label(kinds)}, and {pick_label} is "
            f"{NOUNS.get(pick_kind, pick_kind)}")


# ------------------------------------------------------------ face intent rules
# A face record is plain data, so the rules are testable with fake topology:
#   faces: {id: {"surface": "plane"|"cylinder"|"cone"|"sphere"|"torus"|"other",
#                "normal": outward unit normal (planes), "axis": unit axis (cylinder/cone/torus),
#                "point": a point on the face (its centroid), "radius": float or None,
#                "span_deg": the narrow angular span of a curved face, or None}}
#   adjacency: {id: [(other_id, edge_id, tangent), ...]}  tangent: the two faces meet
#   smoothly along that edge (their outward normals agree along it).
FACE_TOL = 1e-6


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _neighbours(adjacency, fid):
    return adjacency.get(fid, [])


def is_blend_face(faces, adjacency, fid):
    """A rolling-ball face: curved, tangent to at least two neighbours, and spanning less
    than a half-turn in its narrow direction. A boss/hole side is a full (or half) cylinder
    and a pocket wall is a plane, so neither is mistaken for a blend."""
    face = faces.get(fid) or {}
    if face.get("surface") not in ("cylinder", "cone", "sphere", "torus"):
        return False
    span = face.get("span_deg")
    if span is None or span >= 180.0 - 1e-6:
        return False
    tangent = {other for other, _edge, tang in _neighbours(adjacency, fid) if tang and other != fid}
    return len(tangent) >= 2


def _tangent_chain(faces, adjacency, seed, accept):
    """Breadth-first over tangent edges, keeping faces accept() allows (seed always kept)."""
    seen, order, queue = {seed}, [seed], [seed]
    while queue:
        fid = queue.pop(0)
        for other, _edge, tang in _neighbours(adjacency, fid):
            if tang and other not in seen and other in faces and accept(other):
                seen.add(other)
                order.append(other)
                queue.append(other)
    return order


def _side_like(face, normal):
    """A prismatic side wall for a cap with outward normal: a plane roughly perpendicular to
    it (draft allowed), or a cylinder/cone whose axis runs along it."""
    surface = face.get("surface")
    if surface == "plane" and face.get("normal") is not None:
        return abs(_dot(face["normal"], normal)) <= 0.5        # within 30 degrees of perpendicular
    if surface in ("cylinder", "cone") and face.get("axis") is not None:
        return abs(_dot(face["axis"], normal)) >= 0.866        # axis within 30 degrees of the normal
    return False


def _plane_like(face, normal):
    return (face.get("surface") == "plane" and face.get("normal") is not None
            and abs(_dot(face["normal"], normal)) >= 0.866)


def _offset(face, normal):
    return _dot(face["point"], normal)


def _prismatic_group(faces, adjacency, cap):
    """The boss/pocket group whose cap (boss top / pocket bottom) is the planar face cap, as
    (kind, [face ids]) with kind 'boss' or 'pocket', or None when the topology around cap is
    not a clean prismatic protrusion/recess on a planar base.

    The group is the cap, its side walls and any blend faces between them; the base/opening
    face the walls land on is not part of it. Boss vs pocket is the signed height: a boss cap
    stands proud of its base along the cap's outward normal, a pocket bottom sits below its
    opening. Anything unexplained (a wall pierced by a cross hole, walls landing on two
    different base planes, a slanted base) refuses the whole group rather than guessing."""
    cap_face = faces.get(cap) or {}
    if cap_face.get("surface") != "plane" or cap_face.get("normal") is None:
        return None
    normal = cap_face["normal"]
    cap_offset = _offset(cap_face, normal)
    group, sides, bases, blends = {cap}, set(), set(), set()
    unexplained = []

    def classify(fid, via_tangent):
        """Sort a face met from the cap/blend region: side, base, blend, coplanar cap, other."""
        face = faces[fid]
        if _plane_like(face, normal):
            if abs(_offset(face, normal) - cap_offset) <= 1e-4:
                return "cap"
            return "base"
        if _side_like(face, normal):
            return "side"
        if via_tangent and is_blend_face(faces, adjacency, fid):
            return "blend"
        return "other"

    def expand_blends(start):
        """Take in a tangent-connected blend region; classify what lies beyond it."""
        queue = [start]
        while queue:
            fid = queue.pop(0)
            if fid in blends:
                continue
            blends.add(fid)
            group.add(fid)
            for other, _edge, tang in _neighbours(adjacency, fid):
                if other in group or other == fid:
                    continue
                kind = classify(other, tang)
                if kind == "blend":
                    queue.append(other)
                elif kind == "side":
                    sides.add(other)
                    group.add(other)
                elif kind == "base":
                    bases.add(other)
                elif kind == "cap":
                    pass                    # back to the cap (or a coplanar piece of it)
                else:
                    unexplained.append(other)

    def take_cap_neighbours(fid):
        for other, _edge, tang in _neighbours(adjacency, fid):
            if other in group or other == fid:
                continue
            kind = classify(other, tang)
            if kind == "side":
                sides.add(other)
                group.add(other)
            elif kind == "blend":
                expand_blends(other)
            elif kind == "cap":
                group.add(other)            # a split cap: its boundary counts too
                take_cap_neighbours(other)
            elif kind == "base":
                bases.add(other)
            else:
                unexplained.append(other)

    take_cap_neighbours(cap)
    # Every side wall must land on the base (directly or through a blend), meet only the
    # cap/blends/other walls besides, and span between cap and base.
    for side in list(sides):
        for other, _edge, tang in _neighbours(adjacency, side):
            if other in group or other == side:
                continue
            kind = classify(other, tang)
            if kind == "base":
                bases.add(other)
            elif kind == "blend":
                expand_blends(other)
            elif kind == "side":
                sides.add(other)
                group.add(other)
            else:
                unexplained.append(other)
    if unexplained or not sides or not bases:
        return None
    base_offsets = [_offset(faces[b], normal) for b in bases]
    if max(base_offsets) - min(base_offsets) > 1e-4:
        return None                         # walls land on more than one plane: not one feature
    base_offset = base_offsets[0]
    height = cap_offset - base_offset
    if abs(height) <= 1e-4:
        return None
    # A wall that does not span cap-to-base (the inner wall of a counterbore, say) means
    # this cap is shared by two features; the group would claim both.
    lo, hi = min(cap_offset, base_offset), max(cap_offset, base_offset)
    for side in sides:
        mid = _offset(faces[side], normal)
        if not lo - 1e-4 <= mid <= hi + 1e-4:
            return None
    return ("boss" if height > 0 else "pocket"), sorted(group, key=str)


def face_rule_faces(faces, adjacency, seed, rule):
    """(face ids, note) a face Selection Intent rule takes from the seed face.

    The note is '' when the rule found what it names; otherwise the seed alone comes back
    with the reason, so the cue line can say why nothing was added instead of the pick
    silently behaving as Single Face."""
    if seed not in faces:
        return [], "that face is not on the picked body"
    if rule in (None, "single"):
        return [seed], ""
    if rule == "rib":
        return [seed], FACE_RULES_NOT_OFFERED["rib"]
    if rule == "tangent":
        found = _tangent_chain(faces, adjacency, seed, lambda _fid: True)
        return found, "" if len(found) > 1 else "no face is tangent to the picked face"
    if rule == "blend":
        if not is_blend_face(faces, adjacency, seed):
            return [seed], ("Blend Faces: the picked face is not a blend face (a curved face "
                            "tangent to its neighbours); pick the fillet itself")
        found = _tangent_chain(faces, adjacency, seed,
                               lambda fid: is_blend_face(faces, adjacency, fid))
        return found, ""
    if rule in ("boss", "pocket"):
        # Candidate caps: the seed and the planar faces within two steps of it (a side wall's
        # cap, or the cap beyond a blend). The smallest clean group containing the seed wins,
        # so a boss on a block is the boss, not the whole block read as a boss on its base.
        near = {seed}
        frontier = {seed}
        for _ in range(2):
            frontier = {other for fid in frontier for other, _e, _t in _neighbours(adjacency, fid)}
            near |= frontier
        best = None
        for cap in sorted(near, key=str):
            got = _prismatic_group(faces, adjacency, cap)
            if got is None:
                continue
            kind, group = got
            if kind == rule and seed in group and (best is None or len(group) < len(best)):
                best = group
        if best is not None:
            return best, ""
        word = "boss" if rule == "boss" else "pocket"
        return [seed], (f"{FACE_RULE_LABELS[rule]}: no clean {word} here (a prismatic {word} on a "
                        "planar base is what the host topology can prove); the single face was taken")
    return [seed], f"unknown face rule {rule!r}"


# ------------------------------------------------------------------ snap points
def snap_choice(candidates, picked):
    """Inferred Point: the candidate (label, point) nearest the picked point, or None.
    candidates are (label, (x, y, z)); ties keep the earlier candidate (endpoints are
    offered before midpoints, so a pick at a corner stays the corner)."""
    best = None
    for label, point in candidates:
        dist = sum((a - b) ** 2 for a, b in zip(point, picked))
        if best is None or dist < best[0] - 1e-12:
            best = (dist, label, point)
    return (best[1], best[2]) if best is not None else None


# ------------------------------------------------------------------ cue line
# Command-specific cue text per collector step, in NX's phrasing style. The shell's cue
# line shows the active step's text and follows the collectors as they fill.
CUE_TEXT = {
    "Edge Blend": {"edges": "Select edge to blend"},
    "Chamfer": {"edges": "Select edge to chamfer"},
    "Draft": {"faces": "Select face to draft",
              "neutral": "Select neutral plane for draft",
              "pull": "Specify pull direction vector (optional; empty uses the neutral plane)"},
    "Shell": {"faces": "Select face to remove (shell opening)"},
    "Pattern Feature": {"originals": "Select feature to pattern",
                        "direction": "Specify direction for the linear pattern",
                        "axis": "Specify axis for the circular pattern"},
    "Mirror Feature": {"originals": "Select feature to mirror",
                       "plane": "Specify mirror plane"},
    "Mirror Body": {"originals": "Select body to mirror",
                    "plane": "Specify mirror plane"},
    "Rib": {"section": "Select closed section sketch for the rib"},
    "Hole": {"placement": "Select point for the hole centre (a sketch circle centre)"},
    "Extrude": {"section": "Select curve for the extrude section"},
    "Revolve": {"section": "Select curve for the revolve section"},
    "Expressions": {"edit": "Edit expression name or formula; OK or Apply commits"},
    "Move Object": {"objects": "Select object to move",
                    "point": "Specify axis point",
                    "from": "Specify from point",
                    "to": "Specify to point"},
}


def cue_for(command, key=None, count=0, minimum=1, ready=False, error=""):
    """The cue line for a command step: the step's own text while it needs picks, a count
    while it can take more, the ready text when the dialog can commit, the error when the
    input cannot build."""
    if error:
        return f"{command}: {error}"
    if ready:
        return f"{command}: ready — OK or MB2 to finish, Esc to cancel"
    text = CUE_TEXT.get(command, {}).get(key)
    if text is None:
        text = f"{command}: select input" if key is None else f"{command}: {key}"
    if count and count >= minimum:
        return f"{text} ({count} selected — select more, or OK)"
    if count:
        return f"{text} ({count} selected)"
    return text


# ------------------------------------------------------------ sketch QuickPick
SKETCH_GEOMETRY_LABELS = {
    "Part::GeomLineSegment": "Line", "Part::GeomLine": "Line",
    "Part::GeomCircle": "Circle", "Part::GeomArcOfCircle": "Arc",
    "Part::GeomEllipse": "Ellipse", "Part::GeomArcOfEllipse": "Elliptical arc",
    "Part::GeomPoint": "Point", "Part::GeomBSplineCurve": "Spline",
    "Part::GeomBezierCurve": "Bezier", "Part::GeomConic": "Conic",
    "Part::GeomHyperbola": "Hyperbola", "Part::GeomParabola": "Parabola",
}


def sketch_element_label(geometry_type, index, construction=False, element=""):
    """'Line 3', 'Arc 2 (construction)', 'Point of Circle 1' for a sketch QuickPick row."""
    name = SKETCH_GEOMETRY_LABELS.get(geometry_type, "Curve")
    if element.startswith("Vertex"):
        return f"Point of {name} {index + 1}"
    return f"{name} {index + 1}" + (" (construction)" if construction else "")


def owner_selected(row, selected):
    """Is what holds the row's element selected as a whole, and the element itself not? FreeCAD answers a click on
    a face of a selected feature with the body around it. selected: [(doc, top, sub)], a whole object's sub empty
    or ending in a dot."""
    here = [plain(sub) for doc, top, sub in selected if (doc, top) == (row["doc"], row["top"])]
    sub = plain(row["sub"])
    return sub not in here and any(sub.startswith(s) for s in here if not s or s.endswith("."))
