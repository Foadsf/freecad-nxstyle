# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX selection: the Type Filter, Selection Scope, Selection Intent rules, snap-point intent,
the per-command cue line, and the gates commands put up while they collect.

FreeCAD has one selection gate at a time, and whoever installs one replaces the last. The gate manager
keeps NX's layers instead: the global filter (Type Filter and Selection Scope) underneath, the gates of
running commands on top. Only the top layer is in force; when a command ends its layer is popped and the
one underneath comes back. Changing the Type Filter while a command collects changes the global layer
only, and while one of FreeCAD's own dialogs is open (they put up gates of their own, which NXStyle
cannot read) the change waits until the dialog closes. Every refusal says why: the reason goes to the
cue line and to the collector of the command that asked.
"""

import time

import FreeCAD as App
import FreeCADGui as Gui

from . import selection_core as core
from .qt import Qt, QtWidgets

# (label, key) in NX's order; only kinds FreeCAD can tell apart are offered
TYPES = [
    ("No Selection Filter", None),
    ("Curve", "curve"),
    ("Datums", "datum"),
    ("Edge", "edge"),
    ("Face", "face"),
    ("Feature", "feature"),
    ("Point", "vertex"),
    ("Sketch", "sketch"),
    ("Solid Body", "body"),
]
TYPE_LABELS = {key: label for label, key in TYPES}


def _leaf(obj, sub):
    """Resolve 'Body' + 'Pad.Face3' to (Pad, 'Face3')."""
    element = sub.split(".")[-1] if sub else ""
    leaf = obj
    if sub and "." in sub:
        try:
            found = obj.getSubObject(sub, 1)
            if found is not None:
                leaf = found
        except Exception:
            pass
    return leaf, element


def _is_datum(o):
    return (o.isDerivedFrom("Part::Datum") or o.TypeId in ("App::Plane", "App::Line", "App::Point", "App::Origin"))


def type_ok(kind, obj, sub):
    """Does the pick obj + sub match one Type Filter kind?"""
    leaf, element = _leaf(obj, sub or "")
    k = kind
    if k == "face":
        return element.startswith("Face")
    if k == "edge":
        return element.startswith("Edge")
    if k == "vertex":
        return element.startswith("Vertex") or leaf.TypeId == "PartDesign::Point"
    if k == "curve":
        if element.startswith("Edge"):
            return True
        shape = getattr(leaf, "Shape", None)
        return bool(shape is not None and not shape.isNull() and shape.Edges and not shape.Faces)
    if k == "sketch":
        return leaf.isDerivedFrom("Sketcher::SketchObject") or obj.isDerivedFrom("Sketcher::SketchObject")
    if k == "datum":
        return _is_datum(leaf) or _is_datum(obj)
    if k == "feature":
        return leaf.isDerivedFrom("PartDesign::Feature") or leaf.isDerivedFrom("Part::Feature")
    if k == "body":
        if obj.isDerivedFrom("PartDesign::Body") or leaf.isDerivedFrom("PartDesign::Body"):
            return True
        shape = getattr(leaf, "Shape", None)
        return bool(shape is not None and not shape.isNull() and shape.Solids)
    return True


class TypeGate:
    """A plain FreeCAD gate for one Type Filter kind (or several)."""

    def __init__(self, kind):
        self.kinds = core.normalize_type_kinds(kind)

    def allow(self, doc, obj, sub):
        return not self.kinds or any(type_ok(k, obj, sub) for k in self.kinds)


# ------------------------------------------------------------------ picks
def _obj(doc, obj):
    if isinstance(obj, str):
        d = App.getDocument(doc) if isinstance(doc, str) else doc
        return d.getObject(obj)
    return obj


def is_component(o):
    """A component occurrence in NX terms: a part container, or a link to anything."""
    return o is not None and (o.isDerivedFrom("App::Part") or o.isDerivedFrom("App::Link"))


def element_kind(leaf, element):
    if element.startswith("Face"):
        return "face"
    if element.startswith("Edge"):
        return "edge"
    if element.startswith("Vertex"):
        return "vertex"
    if leaf is None:
        return "object"
    if leaf.isDerivedFrom("Sketcher::SketchObject"):
        return "sketch"
    if _is_datum(leaf):
        return "datum"
    if leaf.isDerivedFrom("PartDesign::Body"):
        return "body"
    if leaf.isDerivedFrom("PartDesign::Feature") or leaf.isDerivedFrom("Part::Feature"):
        return "feature"
    return "object"


def body_of(o):
    """The PartDesign Body o is (in), or None."""
    if o is None:
        return None
    if o.isDerivedFrom("PartDesign::Body"):
        return o
    try:
        p = o.getParentGeoFeatureGroup()
    except Exception:
        return None
    return p if p is not None and p.isDerivedFrom("PartDesign::Body") else None


class Resolved(core.Pick):
    """A Pick with the FreeCAD objects behind it."""

    def __init__(self, doc, obj, sub):
        top = _obj(doc, obj)
        docname = doc if isinstance(doc, str) else doc.Name
        sub = core.plain(sub)
        path, element = core.split(top.Name, sub)
        objs = [top]
        for i in range(1, len(path)):
            try:
                objs.append(top.getSubObject(".".join(path[1:i + 1]) + ".", 1))
            except Exception:
                objs.append(None)
        self.objects = objs
        self.components = tuple(is_component(o) for o in objs)
        self.labels = {n: (o.Label if o is not None else n) for n, o in zip(path, objs)}
        self.leaf, _ = _leaf(top, sub or "")
        self.body = body_of(self.leaf)
        kind = element_kind(self.leaf, element)
        where = core.path_text(path, self.labels)
        super().__init__(docname, top.Name, sub, kind, self.body.Name if self.body is not None else "",
                         f"{element} of {where}" if element else where)
        self.top_obj = top
        self.through_link = next((o for o in objs[1:-1] if o is not None and o.isDerivedFrom("App::Link")), None)


def work_part():
    """The work part's occurrence path (FreeCAD's active part, wherever it was activated), or None."""
    try:
        raw = Gui.ActiveDocument.ActiveView.getActiveObject("part", False)
    except Exception:
        return None
    if not raw:
        return None
    obj, parent, sub = raw if isinstance(raw, tuple) else (raw, None, "")
    if obj is None:
        return None
    if parent is not None and sub:
        return core.split(parent.Name, sub)[0]
    chain = [obj]
    p = obj.getParentGeoFeatureGroup()
    while p is not None and len(chain) < 64:
        chain.insert(0, p)
        p = p.getParentGeoFeatureGroup()
    return tuple(o.Name for o in chain)


def work_part_text():
    path = work_part()
    if not path:
        return ""
    try:
        doc = App.ActiveDocument
        top = doc.getObject(path[0])
        labels = {path[0]: top.Label}
        for i in range(1, len(path)):
            o = top.getSubObject(".".join(path[1:i + 1]) + ".", 1)
            labels[path[i]] = o.Label if o is not None else path[i]
        return core.path_text(path, labels)
    except Exception:
        return core.path_text(path)


def foreign_dialog():
    """A task dialog is open that NXStyle did not claim as its own collector's
    (FreeCAD's own may hold a gate). Panels claim theirs in push(own_dialog=True);
    an unclaimed dialog is treated as foreign however many NX tasks are stacked."""
    try:
        return bool(Gui.Control.activeDialog()) and not manager().own_dialogs
    except Exception:
        return False


# ------------------------------------------------------------- the manager
class Layer:
    def __init__(self, owner, verdict=None, kinds=None, alive=None):
        self.owner, self.kinds, self.alive = owner, kinds, alive
        self._verdict = verdict

    def verdict(self, pick):
        if self._verdict is not None:
            return self._verdict(pick)
        if self.kinds and pick.kind not in self.kinds:
            return False, f"{self.owner} takes {' or '.join(core.NOUNS.get(k, k) for k in self.kinds)}"
        return True, ""


class NxGate:
    """The one gate NXStyle installs; it asks the manager."""

    def allow(self, doc, obj, sub):
        try:
            ok, reason, pick = manager().verdict(doc, obj, sub)
        except Exception as e:      # never block selection because of a bug here
            App.Console.PrintWarning(f"NXStyle selection gate: {e}\n")
            return True
        if not ok:
            manager().note_rejection(pick, reason)
        return ok


class GateManager:
    REASON_SHOWN_S = 4.0

    def __init__(self):
        self._global_kinds = ()             # Type Filter kinds combined (NX lets kinds combine)
        self.scope = "assembly"             # Selection Scope key
        self.curve_rule = "inferred"        # Curve Rule key (selection_core.SECTION_RULES) for sections
        self.face_rule = "single"           # Face Rule key (selection_core.FACE_RULES)
        self.snap_point = "inferred"        # Snap Point key (selection_core.SNAP_POINTS)
        self.rule_listeners = []            # f(rule) when the curve rule changes
        self.face_rule_listeners = []       # f(rule) when the face rule changes
        self.snap_listeners = []            # f(key) when the snap point changes
        self.intent_memory = {}
        self._intent_touched = set()   # rules the user set on the Top Border Bar
        self.active_command = None          # command whose collectors are taking picks, if any
        self._idle_rules = {}               # curve/face rules to restore when it ends
        self.cue_providers = []             # f() -> cue text, top last (the open command)
        self.intent_note = ""               # why the last intent expansion added nothing
        self._intent_busy = False
        self._intent_observer = None
        self.tasks = []                     # [(token, Layer)], top last
        self.own_dialogs = 0                # task dialogs NXStyle panels claimed as theirs
        self._own_tokens = set()            # tokens pushed with own_dialog=True
        self.gate = NxGate()
        self.installed = False
        self.deferred = False               # a global change waits for a FreeCAD dialog to close
        self._dialog = False
        self._next = 1
        self.rejections = []                # (time, pick label, reason, key), latest last
        self.listeners = []                 # f(pick, reason) for each new refusal
        self.history = []                   # what install() did, for tests: "task:Edge Blend", "global", "none"

    @property
    def global_kinds(self):
        return self._global_kinds

    @global_kinds.setter
    def global_kinds(self, kinds):
        self._global_kinds = core.normalize_type_kinds(kinds)

    @property
    def global_kind(self):
        """The single Type Filter kind, or None: kept for callers that predate combining
        kinds. With several kinds combined it is the first of them; global_kinds is truth."""
        return self._global_kinds[0] if self._global_kinds else None

    @global_kind.setter
    def global_kind(self, kind):
        self._global_kinds = core.normalize_type_kinds(kind)

    # -------------------------------------------------------------- verdicts
    def top(self):
        return self.tasks[-1][1] if self.tasks else None

    def needed(self):
        return bool(self.tasks) or bool(self._global_kinds) or self.scope != "assembly"

    def verdict(self, doc, obj, sub, layer="top"):
        """(ok, reason, pick) under the layer in force (or the given one: None = the global layer)."""
        pick = Resolved(doc, obj, sub)
        ok, why = core.scope_verdict(pick.path, pick.components, work_part(), self.scope, pick.labels)
        if not ok:
            return False, why, pick
        layer = self.top() if layer == "top" else layer
        if layer is not None:
            ok, why = layer.verdict(pick)
            return ok, why, pick
        if self._global_kinds and not any(type_ok(k, pick.top_obj, pick.sub)
                                          for k in self._global_kinds):
            return False, core.type_filter_reason(self._global_kinds, pick.label, pick.kind), pick
        return True, "", pick

    def note_rejection(self, pick, reason):
        now = time.monotonic()
        last = self.rejections[-1] if self.rejections else None
        if last is not None and last[3] == pick.key and now - last[0] < 2.0:
            return          # the gate is asked again while the cursor rests on the same thing
        self.rejections.append((now, pick.label, reason, pick.key))
        del self.rejections[:-50]
        for f in list(self.listeners):
            try:
                f(pick, reason)
            except Exception:
                pass

    def recent_rejection(self):
        """'Cannot select Face6 of Asm › UnitB: ...' while it is fresh, else ''."""
        if self.rejections and time.monotonic() - self.rejections[-1][0] < self.REASON_SHOWN_S:
            _, label, reason, _ = self.rejections[-1]
            return f"Cannot select {label}: {reason}"
        return ""

    # -------------------------------------------------------------- the gate
    def install(self):
        if foreign_dialog():
            # FreeCAD's dialog may have a gate of its own up: leave it alone until the dialog closes
            self.deferred = True
            self.history.append("deferred")
            return
        if self.needed():
            # unresolved: the gate gets the top object and the whole occurrence path ('Asm', 'UnitB.Box.Face6');
            # resolved, FreeCAD hands over the leaf ('Box', 'Face6') and the two look-alike links are one
            no_resolve = getattr(getattr(Gui.Selection, "ResolveMode", None), "NoResolve", 0)
            Gui.Selection.addSelectionGate(self.gate, no_resolve)
            self.installed = True
            self.history.append(f"task:{self.top().owner}" if self.tasks else "global")
        else:
            if self.installed:
                Gui.Selection.removeSelectionGate()
            self.installed = False
            self.history.append("none")
        del self.history[:-50]

    def set_global(self, kind=..., scope=..., kinds=...):
        """Change the Type Filter (one kind, several combined, or None) or the Selection Scope.
        A command's own selection rules stay in force: a new Type Filter reaches the gate when
        the command ends. The scope says where picks may come from, for the command too, so
        it applies at once."""
        if kinds is not ...:
            kind = kinds
        if kind is not ...:
            self._global_kinds = core.normalize_type_kinds(kind)
        if scope is not ...:
            self.scope = scope
        if self.tasks:
            return "after the command" if kind is not ... else "now"
        self.deferred = False
        self.install()
        return "after the dialog" if self.deferred else "now"

    def _set_intent(self, attr, listeners, rule, valid, command):
        if rule not in valid:
            return False
        slot = {"curve_rule": "curve", "face_rule": "face", "snap_point": "snap"}[attr]
        if command:
            self.intent_memory.setdefault(command, {})[slot] = rule
        else:
            self._intent_touched.add(slot)
        self._apply_intent(attr, listeners, rule)
        return True

    def _apply_intent(self, attr, listeners, rule):
        if getattr(self, attr) == rule:
            return
        setattr(self, attr, rule)
        for f in list(listeners):
            try:
                f(rule)
            except Exception:
                pass

    def set_curve_rule(self, rule, command=None):
        """The curve rule a collector applies to a picked curve (it does not gate selection).
        Remembered per command when command is given, as NX keeps each dialog's rule."""
        return self._set_intent("curve_rule", self.rule_listeners, rule,
                                {k for _, k in core.SECTION_RULES}, command)

    def set_face_rule(self, rule, command=None):
        """The face Selection Intent rule (Single/Tangent/Boss/Pocket/Blend Faces)."""
        return self._set_intent("face_rule", self.face_rule_listeners, rule,
                                {k for _, k in core.FACE_RULES}, command)

    def set_snap_point(self, key, command=None):
        """The snap-point intent point picks use (End/Mid/Center/Intersection/Quadrant/…)."""
        return self._set_intent("snap_point", self.snap_listeners, key,
                                {k for _, k in core.SNAP_POINTS}, command)

    def remembered_intent(self, command, defaults=None):
        """The intent rules command opens with: its remembered ones first, then a rule
        the user set on the Top Border Bar (opening a dialog must not silently reset
        the intent they just chose), then the command's own defaults (Edge Blend's
        Tangent Curves on first open)."""
        out = {"curve": self.curve_rule, "face": self.face_rule, "snap": self.snap_point}
        memory = self.intent_memory.get(command, {})
        for key, value in (defaults or {}).items():
            if key not in self._intent_touched and key not in memory:
                out[key] = value
        out.update(memory)
        return out

    def activate_command(self, command, defaults=None):
        """A command's collectors start taking picks: the Top Border Bar shows (and edits)
        that command's remembered rules. Returns the rules in force."""
        rules = self.remembered_intent(command, defaults)
        if self.active_command is None:
            self._idle_rules = {"curve_rule": self.curve_rule, "face_rule": self.face_rule}
        self.active_command = command
        # applied, not remembered: memory holds what the user chose for this command. Remembering the rule it
        # merely opened with would override every later choice on the bar (Extrude then took whole sketches).
        self._apply_intent("curve_rule", self.rule_listeners, rules["curve"])
        self._apply_intent("face_rule", self.face_rule_listeners, rules["face"])
        self._apply_intent("snap_point", self.snap_listeners, rules["snap"])
        return rules

    def deactivate_command(self, command):
        """The command ended: general selection gets its own Curve and Face Rule back, not
        the command's (Edge Blend's Tangent Curves would grow ordinary edge picks)."""
        if self.active_command != command:
            return
        self.active_command = None
        idle, self._idle_rules = self._idle_rules, {}
        for attr, listeners in (("curve_rule", self.rule_listeners),
                                ("face_rule", self.face_rule_listeners)):
            if attr in idle:
                self._apply_intent(attr, listeners, idle[attr])

    # -------------------------------------------------------------- cue line
    def push_cue(self, provider):
        if provider not in self.cue_providers:
            self.cue_providers.append(provider)
        return provider

    def pop_cue(self, provider):
        if provider in self.cue_providers:
            self.cue_providers.remove(provider)

    def cue_text(self):
        """The open command's cue text (its active collector step), or '' when none speaks."""
        for provider in reversed(self.cue_providers):
            try:
                text = provider()
            except Exception:
                continue
            if text:
                return text
        return ""

    # ---------------------------------------------- intent in general selection
    def start_intent_observer(self):
        """General selection (no command collecting) honours the Face/Curve Rule too:
        picking one face/edge takes the rule's set. Installed once by the shell."""
        if self._intent_observer is not None:
            return self._intent_observer
        manager_ref = self

        class Observer:
            def addSelection(self, doc, obj, sub, _pnt=None):
                manager_ref._expand_general(doc, obj, sub)

            def removeSelection(self, *_args):
                pass

            def clearSelection(self, *_args):
                pass

        self._intent_observer = Observer()
        Gui.Selection.addObserver(self._intent_observer)
        return self._intent_observer

    def _expand_general(self, doc, obj, sub):
        if self._intent_busy or self.tasks or not sub:
            return
        try:
            if Gui.Control.activeDialog():
                return
        except Exception:
            pass
        try:
            pick = Resolved(doc, obj, sub)
        except Exception:
            return
        subs, note = [], ""
        if pick.kind == "face" and self.face_rule != "single":
            from . import selection_intent
            subs, note = selection_intent.expand_face_pick(pick, self.face_rule)
        elif pick.kind == "edge" and self.curve_rule in ("tangent", "connected"):
            from .collector_ui import chain_subs
            subs = chain_subs(pick, self.curve_rule)
        else:
            return
        self.intent_note = note
        extra = [s for s in subs if s != pick.sub]
        if note:
            self.note_rejection(pick, note)
        if not extra:
            return
        self._intent_busy = True
        try:
            for s in extra:
                # the gate still judges each added element (scope, Type Filter)
                Gui.Selection.addSelection(doc, obj, s)
        finally:
            self._intent_busy = False

    def push(self, layer, own_dialog=False):
        """Stack a command's gate. own_dialog: the open (or about-to-open) task dialog
        is this command's own panel, so installing over it is right; without it, a
        dialog already open is FreeCAD's and the gate waits for it to close (sync)."""
        token = self._next
        self._next += 1
        self.tasks.append((token, layer))
        if own_dialog:
            self.own_dialogs += 1
            self._own_tokens.add(token)
        self.deferred = False
        self.install()
        return token

    def pop(self, token):
        """End a command's gate; the one underneath (the global filter) is back in force.

        The claim on the dialog is released first: if a dialog is still open now it
        may be FreeCAD's underneath (or this panel still closing), so installing
        waits for sync() to see it close instead of replacing its gate."""
        before = len(self.tasks)
        self.tasks = [(t, la) for t, la in self.tasks if t != token]
        if token in self._own_tokens:
            self._own_tokens.discard(token)
            self.own_dialogs = max(0, self.own_dialogs - 1)
        if len(self.tasks) != before:
            self.install()

    def sync(self):
        """Called by the shell's timer: drop the gates of commands whose dialogs are gone, and put the
        global gate back after one of FreeCAD's own dialogs (which removes whatever gate is up when it
        closes) has closed."""
        for token, layer in list(self.tasks):
            if layer.alive is not None and not layer.alive():
                self.pop(token)
        try:
            dialog = bool(Gui.Control.activeDialog())
        except Exception:
            dialog = False
        if self._dialog and not dialog:
            # a dialog closed: a deferred task gate (pushed over FreeCAD's dialog)
            # or the global gate goes up now
            self.deferred = False
            self.install()
        elif self.deferred and not dialog:
            self.deferred = False
            self.install()
        self._dialog = dialog


_manager = None


def manager():
    global _manager
    if _manager is None:
        _manager = GateManager()
    return _manager


# --------------------------------------------------------- ray hits / rows
def rows_at(view, xy, layer="top"):
    """Everything under the point xy (Coin pixel coordinates), nearest first, one row per pick, each
    with the verdict of the layer in force: {'doc','top','sub','label','ok','reason','pick'}."""
    try:
        hits = view.getObjectsInfo(tuple(int(c) for c in xy)) or []
    except Exception:
        hits = []
    raw = _edited_sketch_hits(view, xy)
    for h in hits:
        parent = h.get("ParentObject")
        top = parent.Name if parent is not None and hasattr(parent, "Name") else h.get("Object")
        sub = h.get("SubName") if parent is not None else h.get("Component", "")
        if top:
            raw.append({"doc": h.get("Document") or App.ActiveDocument.Name, "top": top, "sub": sub or ""})
    rows = []
    m = manager()
    for r in core.dedupe(raw):
        try:
            ok, reason, pick = m.verdict(r["doc"], r["top"], r["sub"], layer)
        except Exception:
            continue
        label, sketch = pick.label, False
        leaf = getattr(pick, "leaf", None)
        if leaf is not None and leaf.isDerivedFrom("Sketcher::SketchObject") and pick.element:
            # QuickPick in sketch edit names the sketch element (Line 3, Arc 2
            # (construction), Point of Circle 1), not just Edge3 of the sketch.
            sketch = True
            label = _sketch_row_label(leaf, pick.element) or label
        rows.append(dict(r, label=label, ok=ok, reason=reason, pick=pick, sketch=sketch))
    return rows


def _edited_sketch_hits(view, xy):
    """Rows for the sketch being edited. The host's ray pick returns nothing for the
    edited sketch (Sketcher owns its picking), so QuickPick in sketch edit projects
    the sketch geometry to screen and takes what passes within a few pixels of the
    cursor, nearest first. External geometry is not listed (it is not the sketch's
    own element to select here)."""
    try:
        edited = Gui.ActiveDocument.getInEdit() if Gui.ActiveDocument else None
        sketch = edited.Object if edited is not None else None
        if sketch is None or not sketch.isDerivedFrom("Sketcher::SketchObject"):
            return []
        project = view.getPointOnScreen
        placement = sketch.getGlobalPlacement()
        found = []
        for index, geo in enumerate(list(sketch.Geometry or [])):
            points = []
            if geo.TypeId == "Part::GeomPoint":
                continue                        # listed with the vertices below
            try:
                points = geo.toShape().discretize(Number=24)
            except Exception:
                continue
            screen = []
            for point in points:
                try:
                    screen.append(project(placement.multVec(point)))
                except Exception:
                    continue
            best = None
            for i, (sx, sy) in enumerate(screen):
                dist = ((sx - xy[0]) ** 2 + (sy - xy[1]) ** 2) ** 0.5
                if i + 1 < len(screen):
                    ax, ay = sx, sy
                    bx, by = screen[i + 1]
                    vx, vy = bx - ax, by - ay
                    length2 = vx * vx + vy * vy
                    t = 0.0 if not length2 else max(
                        0.0, min(1.0, ((xy[0] - ax) * vx + (xy[1] - ay) * vy) / length2))
                    dist = min(dist, ((ax + t * vx - xy[0]) ** 2
                                      + (ay + t * vy - xy[1]) ** 2) ** 0.5)
                if best is None or dist < best:
                    best = dist
            if best is not None and best <= 8:
                found.append((best, {"doc": sketch.Document.Name, "top": sketch.Name,
                                     "sub": f"Edge{index + 1}"}))
        points = []
        # end points and centres; external geometry's vertices follow with negative ids
        for vertex in range(3 * len(list(sketch.Geometry or []))):
            try:
                geo_index, position = sketch.getGeoVertexIndex(vertex)
                if geo_index < 0:
                    break
                sx, sy = project(placement.multVec(sketch.getPoint(geo_index, position)))
            except Exception:
                break
            dist = ((sx - xy[0]) ** 2 + (sy - xy[1]) ** 2) ** 0.5
            if dist <= 8:
                points.append((dist, {"doc": sketch.Document.Name, "top": sketch.Name,
                                      "sub": f"Vertex{vertex + 1}"}))
        points.sort(key=lambda item: item[0])
        found.sort(key=lambda item: item[0])
        return [row for _dist, row in points + found]       # points first, as they are small
    except Exception:
        return []


def _sketch_row_label(sketch, element):
    """'Line 3 of Sketch' for a sketch element, or None when the element does not map
    cleanly onto the sketch's geometry list (external geometry, a stale shape)."""
    try:
        geometry = list(sketch.Geometry or [])
        if element.startswith("Edge"):
            index = int(element[4:]) - 1
            if not 0 <= index < len(geometry):
                return None
            geo = geometry[index]
            construction = bool(sketch.getConstruction(index))
            return f"{core.sketch_element_label(geo.TypeId, index, construction, element)} of {sketch.Label}"
        if element.startswith("Vertex"):
            # VertexN counts every geometry endpoint; the sketch itself maps it back
            geo_index, _pos = sketch.getGeoVertexIndex(int(element[6:]) - 1)
            if not 0 <= geo_index < len(geometry):
                return None
            geo = geometry[geo_index]
            return f"{core.sketch_element_label(geo.TypeId, geo_index, False, element)} of {sketch.Label}"
    except Exception:
        return None
    return None


def direct_row(rows):
    """The nearest thing under the pointer, when a command is collecting, takes it, and FreeCAD's own click would
    pass on the body around it instead (selection_core.owner_selected); else None."""
    if manager().top() is None or not rows or not rows[0]["ok"]:
        return None
    selected = [(s.DocumentName, s.ObjectName, sub) for s in Gui.Selection.getSelectionEx("", 0)
                for sub in (s.SubElementNames or [""])]
    return rows[0] if core.owner_selected(rows[0], selected) else None


def select_row(row, clear=None):
    """Select a row the way a click would: replace the selection unless a dialog is collecting."""
    if clear is None:
        try:
            clear = not Gui.Control.activeDialog()
        except Exception:
            clear = True
    if clear:
        Gui.Selection.clearSelection()
    Gui.Selection.addSelection(row["doc"], row["top"], row["sub"])
    return Gui.Selection.isSelected(App.getDocument(row["doc"]).getObject(row["top"]), row["sub"])


# --------------------------------------------------------------- widgets
class TypeFilter(QtWidgets.QToolButton):
    """NX's Type Filter on the Top Border Bar: a dropdown checklist, kinds combine
    (Face + Edge + Point ...). No kind checked is No Selection Filter. The combo-box
    spellings older callers use (setCurrentIndex/findData/currentText) still work and
    mean the single-kind filter they always meant."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXTypeFilter")
        self.setAccessibleName("Type Filter")
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.setMinimumWidth(150)
        menu = QtWidgets.QMenu(self)
        menu.setObjectName("NXTypeFilterMenu")
        menu.setToolTipsVisible(True)
        self._checks = {}
        none_action = menu.addAction("No Selection Filter")
        none_action.setObjectName("NXTypeFilterNone")
        none_action.triggered.connect(lambda: self.set_kinds(()))
        menu.addSeparator()
        for label, key in TYPES[1:]:
            box = QtWidgets.QCheckBox(label, menu)
            box.setObjectName(f"NXTypeFilter_{key}")
            box.setToolTip(f"Allow {label} picks; kinds combine")
            box.toggled.connect(lambda on, k=key: self._toggled(k, on))
            action = QtWidgets.QWidgetAction(menu)
            action.setDefaultWidget(box)
            menu.addAction(action)
            self._checks[key] = box
        self.setMenu(menu)
        self._sync(manager().global_kinds)

    # -- state
    def kinds(self):
        return manager().global_kinds

    def _sync(self, kinds):
        kinds = core.normalize_type_kinds(kinds)
        for key, box in self._checks.items():
            box.blockSignals(True)
            box.setChecked(key in kinds)
            box.blockSignals(False)
        self.setText(core.type_filter_label(kinds))
        self.setToolTip("Type Filter: limit what can be selected, in the graphics window and "
                        "the Part Navigator. Kinds combine; none checked is no filter. "
                        f"Now: {core.type_filter_label(kinds)}")

    def _toggled(self, key, on):
        kinds = set(manager().global_kinds)
        kinds.add(key) if on else kinds.discard(key)
        self.set_kinds(tuple(kinds))

    def set_kinds(self, kinds):
        kinds = core.normalize_type_kinds(kinds)
        when = manager().set_global(kinds=kinds)
        self._sync(kinds)
        _say_when("Type Filter", when)
        return when

    def apply(self, kind):
        return self.set_kinds(kind)

    def reset(self):
        self.set_kinds(())

    # -- combo-box compatibility for older callers (smoke/tutorial replay)
    def currentText(self):
        return core.type_filter_label(manager().global_kinds)

    def currentIndex(self):
        kinds = manager().global_kinds
        if not kinds:
            return 0
        if len(kinds) == 1:
            return self.findData(kinds[0])
        return -1

    def findData(self, kind):
        return next((i for i, (_label, key) in enumerate(TYPES) if key == kind), -1)

    def findText(self, label):
        return next((i for i, (text, _key) in enumerate(TYPES) if text == label), -1)

    def itemData(self, index):
        return TYPES[index][1] if 0 <= index < len(TYPES) else None

    def setCurrentIndex(self, index):
        kind = self.itemData(index)
        self.set_kinds(() if kind is None else (kind,))


class ScopeFilter(QtWidgets.QComboBox):
    """NX's Selection Scope; the work part is FreeCAD's active part (double-click a part or a component
    in the Part Navigator)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXSelectionScope")
        self.setAccessibleName("Selection Scope")
        self.setToolTip("Selection Scope: the whole assembly, or only the work part (FreeCAD's active part; "
                        "double-click a part or component in the Part Navigator to make it the work part)")
        for label, key in core.SCOPES:
            self.addItem(label, key)
        self.setMinimumContentsLength(14)
        self.currentIndexChanged.connect(lambda i: _say_when("Selection Scope",
                                                             manager().set_global(scope=self.itemData(i))))

    def select(self, key):
        i = self.findData(key)
        if i >= 0:
            self.setCurrentIndex(i)


class _RuleCombo(QtWidgets.QComboBox):
    """A Top Border Bar intent picker bound to one manager rule. Changing it while a
    command collects edits that command's remembered rule (and its collector dropdown,
    through the manager listeners); with no command open it sets general selection."""

    OPTIONS = []
    ATTR = ""
    LISTENERS = ""
    SETTER = ""

    def __init__(self, parent=None):
        super().__init__(parent)
        for label, key in self.OPTIONS:
            self.addItem(label, key)
        self.select(getattr(manager(), self.ATTR))
        self.currentIndexChanged.connect(self._changed)
        listeners = getattr(manager(), self.LISTENERS)
        if self.select not in listeners:
            listeners.append(self.select)
        # a rebuilt selection bar must not leave a stale bound method behind
        self.destroyed.connect(lambda *_: listeners.remove(self.select) if self.select in listeners else None)

    def _changed(self, index):
        m = manager()
        getattr(m, self.SETTER)(self.itemData(index), command=m.active_command)

    def select(self, key):
        i = self.findData(key)
        if i >= 0 and i != self.currentIndex():
            blocked = self.blockSignals(True)      # shown, not chosen by the user
            self.setCurrentIndex(i)
            self.blockSignals(blocked)


class CurveRule(_RuleCombo):
    """NX's Curve Rule: what one picked curve adds to a collector (Inferred Curves takes
    the whole sketch in Extrude/Revolve; Single/Tangent/Connected take the curve or chain)."""

    OPTIONS = core.SECTION_RULES
    ATTR = "curve_rule"
    LISTENERS = "rule_listeners"
    SETTER = "set_curve_rule"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXCurveRule")
        self.setAccessibleName("Curve Rule")
        self.setToolTip("Curve Rule: what one pick adds. Inferred Curves takes the whole sketch "
                        "(Extrude, Revolve); Tangent/Connected Curves take the smooth/connected chain")
        self.setMinimumContentsLength(12)


class FaceRule(_RuleCombo):
    """NX's Face Rule (Selection Intent for faces): Single, Tangent, Boss, Pocket or Blend
    Faces. Rib Faces is shown greyed with the reason it is not offered."""

    OPTIONS = core.FACE_RULES
    ATTR = "face_rule"
    LISTENERS = "face_rule_listeners"
    SETTER = "set_face_rule"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXFaceRule")
        self.setAccessibleName("Face Rule")
        self.setToolTip("Face Rule: what one picked face adds — the face alone, its tangent "
                        "faces, or the faces of its boss, pocket or blend. "
                        + core.FACE_RULES_NOT_OFFERED["rib"])
        self.setMinimumContentsLength(12)
        for key, reason in core.FACE_RULES_NOT_OFFERED.items():
            i = self.findData(key)
            if i >= 0:
                self.setItemData(i, reason, Qt.ToolTipRole)
                item = self.model().item(i) if hasattr(self.model(), "item") else None
                if item is not None:
                    item.setEnabled(False)


class SnapPoint(_RuleCombo):
    """NX's Snap Point intent: what a point pick snaps to in NXStyle point steps
    (primitives, Move Object)."""

    OPTIONS = core.SNAP_POINTS
    ATTR = "snap_point"
    LISTENERS = "snap_listeners"
    SETTER = "set_snap_point"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NXSnapPoint")
        self.setAccessibleName("Snap Point")
        self.setToolTip("Snap Point: what a point pick snaps to (End, Mid, Center, Intersection, "
                        "Quadrant, Existing Point). Not offered: "
                        + "; ".join(core.SNAP_NOT_OFFERED))
        self.setMinimumContentsLength(12)


def _say_when(what, when):
    if when == "now":
        return
    msg = (f"{what}: applies when the command ends (its own selection rules are in force)" if when ==
           "after the command" else f"{what}: applies when FreeCAD's dialog closes")
    try:
        Gui.getMainWindow().statusBar().showMessage(msg, 4000)
    except Exception:
        pass
