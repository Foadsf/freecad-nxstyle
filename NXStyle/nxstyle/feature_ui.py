# SPDX-License-Identifier: LGPL-2.1-or-later
"""The shared session behind the NX modelling interiors (tranche 2).

Hole (tranche 1) proved the pattern: a Block UI dialog (block_ui) over a PartDesign feature,
the preview feature living in one open transaction so OK (or MB2) commits one undo step,
Apply commits and stays for another, Cancel/Esc leaves nothing, Edit Parameters reopens the
same dialog with the feature's current values, and anything the running FreeCAD refuses is
named in the status line. Edge Blend, Chamfer, Draft, Shell, Pattern, Mirror and Rib share
that session here instead of growing a copy each; a command supplies its collectors, its
dialog rows, and the mapping onto its feature (its *_core module).

Collectors are NX's: the active collector (highlighted) takes the next pick, a pick the
command cannot use is refused with the reason in the dialog, edge collectors take the Curve
Rule (Single/Tangent/Connected, Tangent by default for Edge Blend as in NX). Commands open
command-then-select, as NX does; a usable preselection is taken into the collectors.

Original layout and wording only; no Siemens assets, icons or text are copied.
"""

import time

import FreeCAD as App
import FreeCADGui as Gui

from . import selection_core, selection_filter as sf
from .block_ui import BlockDialog, SelectionBlock
from .qt import QtCore, QtWidgets, dialog_button, esc_cancels

HISTORY = []                     # one dict per ended command (read by the self-test/replay)
_remembered = {}                 # command name -> values NX keeps for the next open
_current = {"panel": None}
# The preview follows once the values have been still this long, as in FreeCAD's own dialogs. A count or a pitch half
# typed can be a very different part: 19 overlapping pockets took 10 s and 0.8 GB, the wanted pattern 0.4 s.
SETTLE_S = 0.5


def current():
    """The open modelling-interior panel, or None."""
    return _current["panel"]


def body_of(obj):
    if obj is None:
        return None
    try:
        if obj.isDerivedFrom("PartDesign::Body"):
            return obj
        group = obj.getParentGeoFeatureGroup()
    except Exception:
        return None
    return group if group is not None and group.isDerivedFrom("PartDesign::Body") else None


def solid_tip(body):
    tip = getattr(body, "Tip", None) if body is not None else None
    shape = getattr(tip, "Shape", None)
    if tip is not None and shape is not None and not shape.isNull() and shape.Solids:
        return tip
    return None


class Pick:
    """One collected item: the FreeCAD object behind it and the element picked on it."""

    def __init__(self, doc, top, sub, leaf, element, kind, body, label):
        self.doc, self.top, self.sub = doc, top, sub
        self.leaf, self.element, self.kind, self.body, self.label = leaf, element, kind, body, label
        self.owner = body.Name if body is not None else ""
        self.through_link = None

    @property
    def key(self):
        return (self.doc, self.top, self.sub, id(self.leaf), self.element)

    def __repr__(self):
        return f"Pick({self.label}, {self.kind})"


def make_pick(doc_name, obj, sub=""):
    """A Pick for an existing object/sub-name (Edit Parameters, preselection), or None."""
    if obj is None:
        return None
    sub = selection_core.plain(sub or "")
    leaf, element = obj, sub
    if sub and "." in sub:
        try:
            leaf = obj.getSubObject(sub.rsplit(".", 1)[0] + ".", 1) or obj
            element = sub.rsplit(".", 1)[-1]
        except Exception:
            leaf, element = obj, sub
    kind = sf.element_kind(leaf, element)
    body = body_of(leaf)
    where = getattr(leaf, "Label", getattr(leaf, "Name", "?"))
    label = f"{element} of {where}" if element else where
    return Pick(doc_name, getattr(obj, "Name", ""), sub, leaf, element, kind, body, label)


def resolve_pick(doc, obj, sub):
    """A Pick from a selection triple, through the selection manager's resolver when it can."""
    try:
        r = sf.Resolved(doc, obj, sub)
        pick = Pick(r.doc, r.top, r.sub, r.leaf, r.element, r.kind, r.body, r.label)
        pick.through_link = r.through_link
        return pick
    except Exception:
        doc_obj = App.getDocument(doc) if isinstance(doc, str) and doc in App.listDocuments() else doc
        top = doc_obj.getObject(obj) if doc_obj is not None and isinstance(obj, str) else obj
        return make_pick(getattr(doc_obj, "Name", doc), top, sub)


def selection_picks():
    """The current selection as picks, in selection order."""
    out = []
    for s in Gui.Selection.getSelectionEx("", 0):
        for sub in (s.SubElementNames or [""]):
            pick = resolve_pick(s.DocumentName, s.ObjectName, sub)
            if pick is not None:
                out.append(pick)
    return out


class CollectorSpec:
    """One NX collector: what it takes, how many, and whether picks share one body."""

    def __init__(self, key, label, kinds, minimum=1, maximum=None, rule=False,
                 default_rule="single", one_owner=True, hint=""):
        self.key, self.label, self.kinds = key, label, tuple(kinds)
        self.minimum, self.maximum = minimum, maximum
        self.rule, self.default_rule = rule, default_rule
        self.one_owner, self.hint = one_owner, hint


class FeaturePanel:
    """A modelling command's task panel and session. Subclasses supply the command.

    Hooks: collectors(), build_form(dlg), load(params), values(), setup_feature(feature,
    picks, params), apply_params(feature, params, picks) -> skipped, params_from_feature,
    picks_from_feature, extra_problems(params, picks), result_warnings(...).
    """

    NAME = "Feature"
    CORE = None                  # the *_core module (DEFAULTS, validate, NOT_OFFERED)
    FEATURE_TYPE = None          # PartDesign type created in the body, unless create_feature
    FEATURE_NAME = None          # object name for the created feature (default: NAME, no spaces)
    APPLY_CLEARS = ()            # collector keys emptied after Apply (None: all)
    EDITABLE_TYPES = ()

    def __init__(self, feature=None, initial=None, context=None):
        self.edit = feature is not None
        self.context = context or {}
        self.doc = feature.Document if feature is not None else App.ActiveDocument
        self.name = ("Edit " + self.NAME) if self.edit else self.NAME
        self.feature_name = feature.Name if feature is not None else None
        self.open = False
        self.error = None
        self.warnings = []
        self.skipped = []
        self.transaction = None
        self.token = None
        self.timer = None
        self.esc = None
        self.state = None
        self.waiting = (None, 0.0)       # (values not previewed yet, since when)
        self.committed = []
        self.visibility = {}
        self.busy = False
        self.undo_names = list(self.doc.UndoNames) if self.doc is not None else []
        self.specs = {spec.key: spec for spec in self.collectors()}
        self.picks = {key: [] for key in self.specs}
        self.refused = {key: "" for key in self.specs}
        self.active = next(iter(self.specs), None)
        self.before = [(s.DocumentName, s.ObjectName, sub)
                       for s in Gui.Selection.getSelectionEx("", 0)
                       for sub in (s.SubElementNames or [""])]
        self.unwanted = []      # preselected items no collector takes: deselected when the panel opens
        dlg = BlockDialog(self.name)
        self.dialog = dlg
        self.form = dlg
        self.blocks = {}
        self.build_form(dlg)
        settings = dlg.add_section("Settings", collapsed=True)
        self.preview = QtWidgets.QCheckBox("Preview")
        self.preview.setObjectName("nxPreview")
        self.preview.setChecked(True)
        self.preview.toggled.connect(lambda _on: self._chosen())
        settings.add_widget(self.preview)
        dlg.finish(note=self.not_offered_note())
        if self.edit:
            for key, picks in (self.picks_from_feature(feature) or {}).items():
                if key in self.picks:
                    self.picks[key] = list(picks)
            self._load(self.params_from_feature(feature))
        else:
            self._distribute(initial if initial is not None else selection_picks())
            self._load(self.CORE.merged(remembered=_remembered.get(self.NAME)))
        self._advance()
        self._refresh_blocks()
        self.layer = sf.Layer(self.NAME, verdict=self.verdict, alive=lambda: self.open)

    # ------------------------------------------------------------ subclass hooks
    def collectors(self):
        return []

    def build_form(self, dlg):
        raise NotImplementedError

    def load(self, params):
        pass

    def values(self):
        return {}

    def setup_feature(self, feature, picks, params):
        pass

    def apply_params(self, feature, params, picks):
        return []

    def params_from_feature(self, feature):
        return dict(self.CORE.DEFAULTS)

    def picks_from_feature(self, feature):
        return {}

    def extra_problems(self, params, picks):
        return []

    def result_warnings(self, feature, params, picks):
        return []

    def create_feature(self, body, params, picks):
        return body.newObject(self.FEATURE_TYPE, self.FEATURE_NAME or self.NAME.replace(" ", ""))

    def result(self):
        return self.feature()

    def not_offered_note(self):
        from .feature_core import not_offered_note
        return not_offered_note(getattr(self.CORE, "NOT_OFFERED", []))

    # ------------------------------------------------------------ collectors
    def collector_block(self, section, key):
        """The SelectionBlock widget for a collector, placed in a dialog section."""
        spec = self.specs[key]
        rules = selection_core.RULES if spec.rule else None
        block = SelectionBlock(key, spec.label, minimum=spec.minimum, rules=rules,
                               rule_label="Curve Rule")
        if spec.hint:
            block.setToolTip(spec.hint)
        if spec.rule:
            block.set_rule(spec.default_rule)
            block.rule.activated.connect(lambda _i: self._changed())
        block.activated.connect(lambda _b, k=key: self.activate(k))
        self.blocks[key] = block
        section.add_widget(block)
        return block

    def activate(self, key):
        if key in self.specs:
            self.active = key
            self._refresh_blocks()

    def _advance(self):
        """The active collector moves to the first unsatisfied one, as NX steps do."""
        for key, spec in self.specs.items():
            if len(self.picks[key]) < spec.minimum:
                self.active = key
                return

    def _distribute(self, picks):
        for pick in picks or []:
            placed = False
            for key, spec in self.specs.items():
                if pick.kind in spec.kinds and not self._pick_problem(key, pick):
                    if not any(p.key == pick.key for p in self.picks[key]):
                        self.picks[key].append(pick)
                    placed = True
                    break
            if not placed and self.specs:
                key = self.active or next(iter(self.specs))
                _ok, why = self._verdict_for(key, pick)
                self.refused[key] = f"Refused {pick.label}: {why}"
                self.unwanted.append((pick.doc, pick.top, pick.sub))

    def _pick_problem(self, key, pick):
        ok, why = self._verdict_for(key, pick)
        return "" if ok else why

    def _verdict_for(self, key, pick):
        spec = self.specs[key]
        if pick.kind not in spec.kinds:
            wants = " or ".join(selection_core.NOUNS.get(k, k) for k in spec.kinds)
            return False, (f"{self.NAME} takes {wants} for {spec.label}; "
                           f"{pick.label} is {selection_core.NOUNS.get(pick.kind, pick.kind)}")
        if getattr(pick, "through_link", None) is not None:
            return False, (f"{self.NAME} changes the part itself; {pick.label} is seen through "
                           f"the component {pick.through_link.Label}: open that part to change it")
        if spec.one_owner and self.picks[key] and pick.owner != self.picks[key][0].owner:
            return False, (f"{self.NAME} works on one body: {pick.label} is in "
                           f"{pick.owner or '?'}, the collected ones are in {self.picks[key][0].owner}")
        if spec.maximum is not None and len(self.picks[key]) >= spec.maximum \
                and not any(p.key == pick.key for p in self.picks[key]):
            return False, f"{spec.label} takes at most {spec.maximum}"
        return True, ""

    def _gate_refused(self, pick, reason):
        """The gate stopped a pick before it reached addSelection: the dialog still says why."""
        if self.open and self.active is not None:
            meant = self._under_pointer(pick)
            if meant is not None:
                sf.manager().forget_rejection()
                QtCore.QTimer.singleShot(0, lambda: self.open and Gui.Selection.addSelection(*meant))
                return
            self.refused[self.active] = f"Refused {pick.label}: {reason}"
            self._refresh_blocks()

    def _under_pointer(self, refused):
        """What was clicked, when FreeCAD handed over its owner instead. FreeCAD answers a click on a face of a
        feature that is selected already with the whole body around it, so a feature could not be mirrored
        through its own face. (doc, object, sub) of the element under the pointer if the active collector takes
        it, else None."""
        try:
            pre = Gui.Selection.getPreselection()
            sub = pre.SubElementNames[0]
        except Exception:
            return None
        plain = selection_core.plain(sub)
        if (pre.DocumentName, pre.ObjectName) != (refused.doc, refused.top) or plain == refused.sub \
                or not plain.startswith(refused.sub):
            return None
        if not any((p.doc, p.top) == (refused.doc, refused.top) and not p.element and p.sub
                   and plain.startswith(p.sub) for picks in self.picks.values() for p in picks):
            return None                     # nothing that holds it is selected: the owner itself was picked
        pick = resolve_pick(pre.DocumentName, pre.ObjectName, sub)
        return (pre.DocumentName, pre.ObjectName, sub) if pick is not None and self.verdict(pick)[0] else None

    def verdict(self, pick):
        """The selection gate while the panel is open: the active collector's verdict."""
        if self.active is None:
            return False, f"{self.NAME} takes no picks; finish or cancel the dialog to pick"
        return self._verdict_for(self.active, pick)

    def addSelection(self, doc, obj, sub, _pnt=None):
        if self.busy or not self.open or self.active is None:
            return
        pick = resolve_pick(doc, obj, sub)
        if pick is None:
            return
        key = self.active
        ok, why = self._verdict_for(key, pick)
        if not ok:
            self.refused[key] = f"Refused {pick.label}: {why}"
            self.busy = True
            try:
                QtCore.QTimer.singleShot(0, lambda: self._unselect(doc, obj, sub))
            finally:
                self.busy = False
            self._refresh_blocks()
            return
        self.refused[key] = ""
        spec = self.specs[key]
        subs = [sub]
        if spec.rule and pick.kind == "edge":
            from .collector_ui import chain_subs
            subs = chain_subs(_ChainPick(pick), self.blocks[key].rule_key()) \
                if key in self.blocks else [sub]
        self.busy = True
        try:
            for s in subs:
                p = pick if s == sub else resolve_pick(doc, obj, s)
                if p is None or self._pick_problem(key, p):
                    continue
                if not any(q.key == p.key for q in self.picks[key]):
                    self.picks[key].append(p)
                if s != sub:
                    Gui.Selection.addSelection(doc, obj, s)
        finally:
            self.busy = False
        if spec.maximum is not None and len(self.picks[key]) >= spec.maximum:
            self._advance()
        self._chosen()

    def removeSelection(self, doc, obj, sub):
        if self.busy or not self.open:
            return
        plain = selection_core.plain(sub)
        changed = False
        for key in self.picks:
            before = len(self.picks[key])
            self.picks[key] = [p for p in self.picks[key]
                               if not (p.doc == doc and p.top == obj and p.sub == plain)]
            changed = changed or len(self.picks[key]) != before
        if changed:
            self._chosen()

    def clearSelection(self, doc):
        pass        # a cleared selection is no deselection (FreeCAD clears on a plain click)

    @staticmethod
    def _unselect(doc, obj, sub):
        try:
            Gui.Selection.removeSelection(App.getDocument(doc).getObject(obj), sub)
        except Exception:
            pass

    def _refresh_blocks(self):
        for key, block in self.blocks.items():
            spec = self.specs[key]
            problem = self.refused.get(key, "")
            if not problem and len(self.picks[key]) < spec.minimum:
                problem = f"{spec.label} is required"
            block.set_items([p.label for p in self.picks[key]], problem)
            block.set_active(key == self.active and self.open)

    # ------------------------------------------------------------ values
    def _load(self, params):
        params = self.CORE.merged(params)
        if "preview" in params:
            self.preview.setChecked(bool(params["preview"]))
        self.load(params)

    def _params(self):
        params = dict(self.values())
        params["preview"] = self.preview.isChecked()
        return self.CORE.merged(params)

    def _changed(self):
        self._refresh_blocks()
        self._poll()

    def _chosen(self):
        """A pick or a choice that is complete at once, unlike a number being typed: previewed right away."""
        self._changed()
        self._poll(force=True)

    # ------------------------------------------------------------ build / preview
    def feature(self):
        try:
            return self.doc.getObject(self.feature_name) if self.feature_name else None
        except Exception:
            return None

    def body(self):
        f = self.feature()
        if f is not None and body_of(f) is not None:
            return body_of(f)
        for picks in self.picks.values():
            for pick in picks:
                if pick.body is not None:
                    return pick.body
                if pick.leaf is not None and pick.leaf.isDerivedFrom("PartDesign::Body"):
                    return pick.leaf
        sketch = self.context.get("sketch")
        return body_of(sketch) if sketch is not None else None

    def _ensure_feature(self, params):
        f = self.feature()
        if f is not None:
            return f
        body = self.body()
        if body is None:
            raise ValueError(f"{self.NAME} needs a body: select geometry in one first")
        prev = solid_tip(body)
        if prev is not None and getattr(prev, "ViewObject", None) is not None:
            self.visibility.setdefault(prev.Name, prev.ViewObject.Visibility)
        f = self.create_feature(body, params, self.picks)
        self.feature_name = f.Name
        if not self.edit and body_of(f) is body and getattr(body, "Tip", None) is not f:
            body.Tip = f   # Transformed features (Pattern/Mirror) get no tip from newObject
        return f

    def _problems(self, params):
        problems = list(self.CORE.validate(params))
        for key, spec in self.specs.items():
            if len(self.picks[key]) < spec.minimum:
                problems.append(f"{spec.label} is required")
        problems += list(self.extra_problems(params, self.picks))
        return problems

    def _poll(self, force=False):
        if not self.open:
            return
        try:
            dialog = bool(Gui.Control.activeDialog())
        except Exception:
            dialog = False
        if not dialog or self.doc is None or self.doc.Name not in App.listDocuments():
            self._end("cancelled", "the dialog or the document closed", abort=True)
            return
        params = self._params()
        key = repr((sorted((k, repr(v)) for k, v in params.items()),
                    {k: [p.key for p in v] for k, v in self.picks.items()}))
        if key == self.state and not force:
            return
        problems = self._problems(params)
        if not force:
            now = time.monotonic()
            if key != self.waiting[0]:
                self.waiting = key, now
            if now - self.waiting[1] < SETTLE_S:
                self.error = "; ".join(problems) if problems else None
                self._show()
                return
        self.state = key
        self.error = "; ".join(problems) if problems else None
        self.skipped = []
        self.warnings = []
        if self.error is None:
            try:
                f = self._ensure_feature(params)
                self.setup_feature(f, self.picks, params)
                self.skipped = self.apply_params(f, params, self.picks)
                self.doc.recompute()
                result = self.result() or f
                if not result.isValid():
                    self.error = (f"FreeCAD cannot build it: "
                                  f"{result.getStatusString() or 'invalid parameters'}")
                else:
                    self.warnings = list(self.result_warnings(result, params, self.picks))
                view = getattr(result, "ViewObject", None)
                if view is not None:
                    view.Visibility = bool(params.get("preview", True))
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
        self._refresh_blocks()
        self._show()

    def _show(self):
        warnings = [f"{name}: {why}" for name, why in self.skipped] + list(self.warnings)
        if self.error:
            kind, text = "error", self.error
        elif warnings:
            kind, text = "warning", "; ".join(warnings)
        else:
            kind, text = "ok", f"{self.NAME}: ready (OK or MB2 commits one undo step)"
        self.dialog.set_status(kind, text)
        for which in (QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Apply):
            button = dialog_button(which, self.form)
            if button is not None:
                try:
                    button.setEnabled(self.error is None)
                    button.setToolTip(self.error or "")
                except RuntimeError:
                    pass   # Qt deleted that button box (shell settling); next poll finds the real one

    # ------------------------------------------------------------ life cycle
    def begin(self):
        self.open = True
        self.esc = _EscFilter(self)
        QtWidgets.QApplication.instance().installEventFilter(self.esc)
        self.token = sf.manager().push(self.layer, own_dialog=True)
        Gui.Selection.addObserver(self)
        self.busy = True        # the selection then shows what the collectors hold
        try:
            for item in self.unwanted:
                self._unselect(*item)
        finally:
            self.busy = False
        self.undo_names = list(self.doc.UndoNames)
        App.setActiveTransaction(self.name, True)
        self.transaction = App.getActiveTransaction()
        self.timer = QtCore.QTimer()
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        sf.manager().listeners.append(self._gate_refused)
        _current["panel"] = self
        self._refresh_blocks()
        self._poll(force=True)

    def getStandardButtons(self):
        return BlockDialog.standard_buttons(apply=not self.edit)

    def clicked(self, button):
        if BlockDialog.is_apply(button):
            self.apply()

    def accept(self):
        if not self.open:
            return True
        self._poll(force=True)
        if self.error is not None:
            self._show()
            return False
        if not self._commit():
            self._show()
            return False
        self._end("committed")
        return True

    def reject(self):
        if self.open:
            self._end("cancelled", abort=True)
        return True

    def cancel(self):
        if self.open:
            own = _own_dialog_open(self)
            self.reject()
            if own and Gui.Control.activeDialog():
                Gui.Control.closeDialog()

    def apply(self):
        """NX's Apply: commit this feature and stay in the dialog for another."""
        self._poll(force=True)
        if self.error is not None or not self.open:
            self._show()
            return False
        if not self._commit():
            self._show()
            return False
        self._record("committed")
        self.feature_name = None
        self.state = None
        self.visibility = {}
        clear = self.APPLY_CLEARS if self.APPLY_CLEARS is not None else tuple(self.specs)
        for key in clear:
            self.picks[key] = []
            self.refused[key] = ""
        self.busy = True
        try:
            Gui.Selection.clearSelection()
        finally:
            self.busy = False
        self._advance()
        self.undo_names = list(self.doc.UndoNames)
        App.setActiveTransaction(self.name, True)
        self.transaction = App.getActiveTransaction()
        self._refresh_blocks()
        self._poll(force=True)
        return True

    def _own_transaction(self):
        try:
            active = App.getActiveTransaction()
        except Exception:
            return False
        return active is not None and self.transaction is not None and active == self.transaction

    def _commit(self):
        if not self._own_transaction():
            self.error = "another transaction is active; nothing was committed"
            return False
        App.closeActiveTransaction(False)
        self.transaction = None
        result = self.result()
        if result is not None:
            self.committed.append(result)
            view = getattr(result, "ViewObject", None)
            if view is not None:
                view.Visibility = True
        _remembered[self.NAME] = self._params()
        return True

    def _end(self, outcome, note="", abort=False):
        if not self.open:
            return
        if abort:
            try:
                for name, shown in self.visibility.items():
                    o = self.doc.getObject(name)
                    if o is not None and getattr(o, "ViewObject", None) is not None:
                        o.ViewObject.Visibility = shown
                if self._own_transaction():
                    App.closeActiveTransaction(True)
                    self.transaction = None
                elif App.getActiveTransaction() is not None:
                    note = (note + "; " if note else "") + "another transaction is active; left alone"
                if self.doc.Name in App.listDocuments():
                    self.doc.recompute()
                # the selection the command was started from comes back, as NX leaves it
                self.busy = True
                try:
                    Gui.Selection.clearSelection()
                    for doc, obj, sub in self.before:
                        try:
                            Gui.Selection.addSelection(doc, obj, sub)
                        except Exception:
                            pass
                finally:
                    self.busy = False
            except Exception as e:
                note = (note + "; " if note else "") + f"abort failed: {e}"
        self.open = False
        if self.timer is not None:
            self.timer.stop()
        if self.esc is not None:
            QtWidgets.QApplication.instance().removeEventFilter(self.esc)
            self.esc = None
        try:
            Gui.Selection.removeObserver(self)
        except Exception:
            pass
        if self._gate_refused in sf.manager().listeners:
            sf.manager().listeners.remove(self._gate_refused)
        sf.manager().pop(self.token)
        if _current["panel"] is self:
            _current["panel"] = None
        self._record(outcome, note)
        QtCore.QTimer.singleShot(0, _update_commands)

    def _record(self, outcome, note=""):
        from .command_core import undo_steps_added
        doc_open = self.doc is not None and self.doc.Name in App.listDocuments()
        result = self.result() if doc_open and outcome == "committed" else None
        HISTORY.append({"command": self.NAME, "edit": self.edit, "outcome": outcome,
                        "feature": result.Name if result is not None else None,
                        "undo_steps": undo_steps_added(self.undo_names, self.doc.UndoNames)
                        if doc_open else None,
                        "error": self.error,
                        "warnings": [f"{n}: {w}" for n, w in self.skipped] + list(self.warnings),
                        "note": note})
        del HISTORY[:-50]


class _ChainPick:
    """collector_ui.chain_subs reads .kind/.leaf/.sub/.element; a Pick already has them."""

    def __init__(self, pick):
        self.kind, self.leaf, self.sub, self.element = pick.kind, pick.leaf, pick.sub, pick.element


def _own_dialog_open(panel):
    w = getattr(panel, "form", None)
    while w is not None:
        try:
            if w.objectName() == "Tasks":
                return True
            w = w.parentWidget()
        except RuntimeError:
            return False
    return False


class _EscFilter(QtCore.QObject):
    """Esc cancels the command, as in NX (same rule as the Hole/primitive panels)."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel

    def eventFilter(self, obj, ev):
        if ev.type() not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            return False
        if ev.key() != QtCore.Qt.Key_Escape or not self.panel.open:
            return False
        popup = QtWidgets.QApplication.activePopupWidget()
        if popup is not None and isinstance(obj, QtWidgets.QWidget) and (obj is popup or popup.isAncestorOf(obj)):
            return False
        if QtWidgets.QApplication.activeModalWidget() is not None:
            return False
        if not esc_cancels(obj, roots=(getattr(self.panel, "form", None),)):
            return False
        if ev.type() == QtCore.QEvent.ShortcutOverride:
            ev.accept()
        else:
            QtCore.QTimer.singleShot(0, self.panel.cancel)
        return True


def _update_commands():
    try:
        Gui.updateCommands()
    except Exception:
        pass


def start_panel(panel):
    """Show a FeaturePanel as the task dialog and begin its session; None when it cannot."""
    if panel.doc is None or Gui.Control.activeDialog():
        return None
    try:
        import PartDesignGui  # noqa: F401  (view providers for the PartDesign objects)
    except ImportError:
        pass
    Gui.Control.showDialog(panel)
    try:
        panel.begin()
    except Exception as e:
        import traceback
        App.Console.PrintError(f"NXStyle: {panel.NAME} could not start: {e}\n{traceback.format_exc()}")
        panel.error = f"{panel.NAME} could not start: {type(e).__name__}: {e}"
        own = _own_dialog_open(panel)
        panel._end("failed", panel.error, abort=True)
        if own:
            Gui.Control.closeDialog()
        return None
    return panel


class FeatureCommand:
    """A ribbon command that opens a FeaturePanel (command-then-select, as NX)."""

    def __init__(self, name, tip, pixmap_from, panel_factory):
        self.name, self.tip, self.pixmap_from = name, tip, pixmap_from
        self.panel_factory = panel_factory

    def GetResources(self):
        pix = ""
        try:
            pix = Gui.Command.get(self.pixmap_from).getInfo().get("pixmap", "")
        except Exception:
            pass
        return {"MenuText": self.name, "ToolTip": self.tip, "Pixmap": pix}

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        panel = self.panel_factory()
        if panel is not None:
            start_panel(panel)


def editable(obj, type_ids):
    """obj when Edit Parameters reopens it in an NX dialog of this family, else None."""
    if obj is not None and getattr(obj, "TypeId", None) in type_ids:
        return obj
    return None
