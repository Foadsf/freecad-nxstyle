# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's Hole command: the Block UI dialog (block_ui) over PartDesign::Hole.

Placement is the sketch the command was started from — its non-construction circles/arcs are
the hole centres, validated before the dialog opens (commands.hole_problem, issue #78). The
dialog edits form (simple/counterbore/countersink/counterdrill/tapered), diameter, depth
extent, drill point, thread, direction and preview; the preview feature lives in one open
transaction, so OK (or MB2) commits one undo step, Apply commits and stays for another hole,
and Cancel/Esc leaves nothing. Edit Parameters reopens the same dialog on an existing Hole
with its current values. Parameter mapping and validation are hole_core's, testable headless.

NX options with no PartDesign equivalent are listed in the dialog as not offered
(hole_core.NOT_OFFERED), never shown as dead controls. A property or enum value the running
FreeCAD refuses is named in the status line instead of being silently dropped.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import hole_core as core, selection_core, selection_filter as sf
from .block_ui import (AngleField, BlockDialog, DirectionBlock, LengthField, LimitsBlock,
                       SelectionBlock)
from .qt import QtCore, QtWidgets, dialog_button, esc_cancels

HISTORY = []                     # one dict per ended command (read by the self-test/replay)
_remembered = {}                 # values NX keeps for the next time the dialog opens
_current = {"panel": None}


def current():
    """The open Hole panel, or None."""
    return _current["panel"]


def editable(obj):
    return core.editable(obj)


def _int(enum):
    try:
        return int(enum)
    except TypeError:
        return enum.value


def _body_of(obj):
    if obj is None:
        return None
    if obj.isDerivedFrom("PartDesign::Body"):
        return obj
    try:
        group = obj.getParentGeoFeatureGroup()
    except Exception:
        return None
    return group if group is not None and group.isDerivedFrom("PartDesign::Body") else None


def centres_of(sketch):
    """Labels of the sketch points, circles and arcs whose centres are the hole positions."""
    out = []
    for i, geo in enumerate(getattr(sketch, "Geometry", []) or []):
        try:
            construction = bool(sketch.getConstruction(i))
        except Exception:
            construction = False
        if construction:
            continue
        if geo.TypeId in ("Part::GeomCircle", "Part::GeomArcOfCircle"):
            centre = getattr(geo, "Center", None)
            where = f" at {centre.x:g}, {centre.y:g}" if centre is not None else ""
            out.append(f"Centre {len(out) + 1}{where} ({sketch.Label})")
        elif geo.TypeId == "Part::GeomPoint":
            x, y = getattr(geo, "X", None), getattr(geo, "Y", None)
            where = f" at {x:g}, {y:g}" if x is not None and y is not None else ""
            out.append(f"Centre {len(out) + 1}{where} ({sketch.Label})")
    return out


class HolePanel:
    """The Hole task panel and its session: the preview feature in an open transaction."""

    def __init__(self, sketch=None, feature=None):
        self.edit = feature is not None
        self.doc = feature.Document if feature is not None else sketch.Document
        self.sketch = sketch if sketch is not None else self._profile_of(feature)
        self.name = "Edit Hole" if self.edit else "Hole"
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
        self.committed = []
        self.visibility = {}
        self.undo_names = list(self.doc.UndoNames) if self.doc is not None else []
        self._form()
        self._load(core.params_from_feature(feature) if self.edit
                   else core.merged(remembered=_remembered))
        self.layer = sf.Layer("Hole", verdict=self.verdict, alive=lambda: self.open)

    @staticmethod
    def _profile_of(feature):
        profile = getattr(feature, "Profile", None)
        if isinstance(profile, (list, tuple)):
            return profile[0] if profile else None
        return profile

    # ------------------------------------------------------------ form
    def _form(self):
        dlg = BlockDialog(self.name)
        self.dialog = dlg
        self.form = dlg

        section = dlg.add_section("Type")
        self.form_combo = QtWidgets.QComboBox()
        self.form_combo.setObjectName("nxHoleForm")
        self.form_combo.setAccessibleName("Form")
        for key, label in core.FORMS:
            self.form_combo.addItem(label, key)
        self.form_combo.activated.connect(lambda _i: self._changed())
        section.add_row("Form", self.form_combo)

        section = dlg.add_section("Placement")
        self.placement = SelectionBlock("placement", "Specify Point", minimum=1)
        self.placement.setToolTip(
            "Hole centres are the sketch's circles/arcs; dimension them in the sketch "
            "(NX places points with location dimensions — see Not offered). Snap Point "
            "does not move a centre: there is no graphics point pick in this dialog")
        section.add_widget(self.placement)

        section = dlg.add_section("Dimensions")
        self.standard_combo = QtWidgets.QComboBox()
        self.standard_combo.setObjectName("nxHoleStandard")
        self.standard_combo.setAccessibleName("Clearance / Drill Standard")
        self.standard_combo.addItem("Custom", "")
        for std_name in core.CLEARANCE_TABLES:
            self.standard_combo.addItem(std_name, std_name)
        self.standard_combo.currentIndexChanged.connect(self._standard_changed)
        section.add_row("Standard", self.standard_combo)
        self.standard_size = QtWidgets.QComboBox()
        self.standard_size.setObjectName("nxHoleStandardSize")
        self.standard_size.setAccessibleName("Standard Size")
        self.standard_size.activated.connect(self._standard_size_picked)
        self._standard_size_row = section.add_row("Screw / Drill Size", self.standard_size)
        self.diameter = LengthField("nxHoleDiameter", minimum=0.0)
        section.add_row("Diameter", self.diameter)
        self.limits = LimitsBlock([(label, key, key == "dimension")
                                   for key, label in core.DEPTH_TYPES],
                                  label="Depth", value_label="Depth")
        section.add_widget(self.limits)
        self.drill_point = QtWidgets.QComboBox()
        self.drill_point.setObjectName("nxDrillPoint")
        self.drill_point.setAccessibleName("Drill Point")
        for key, label in core.DRILL_POINTS:
            self.drill_point.addItem(label, key)
        self.drill_point.activated.connect(lambda _i: self._changed())
        section.add_row("Drill Point", self.drill_point)
        self.tip_angle = AngleField("nxTipAngle")
        section.add_row("Tip Angle", self.tip_angle)
        self.cut_diameter = LengthField("nxCutDiameter", minimum=0.0)
        self._cut_diameter_row = section.add_row("Counterbore Diameter", self.cut_diameter)
        self.cut_depth = LengthField("nxCutDepth", minimum=0.0)
        self._cut_depth_row = section.add_row("Counterbore Depth", self.cut_depth)
        self.countersink_angle = AngleField("nxCountersinkAngle")
        section.add_row("Countersink Angle", self.countersink_angle)
        self.tapered_angle = AngleField("nxTaperedAngle", minimum=-89.99, maximum=89.99)
        section.add_row("Taper Angle", self.tapered_angle)
        self._dim_section = section

        section = dlg.add_section("Thread")
        self.threaded = QtWidgets.QCheckBox("Threaded")
        self.threaded.setObjectName("nxThreaded")
        self.threaded.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.threaded)
        self.thread_fields = {}
        for key, label in (("thread_type", "Thread Type"), ("thread_size", "Thread Size"),
                           ("thread_class", "Thread Class"), ("thread_fit", "Thread Fit")):
            combo = QtWidgets.QComboBox()
            combo.setObjectName("nx" + "".join(w.title() for w in key.split("_")))
            combo.setAccessibleName(label)
            combo.activated.connect(lambda _i: self._changed())
            section.add_row(label, combo)
            self.thread_fields[key] = combo
        self.model_thread = QtWidgets.QCheckBox("Model Thread")
        self.model_thread.setObjectName("nxModelThread")
        self.model_thread.setToolTip("Cut the real thread helix; off records the thread only")
        self.model_thread.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.model_thread)
        self._thread_section = section

        section = dlg.add_section("Direction")
        self.direction = DirectionBlock([("Normal", "normal")], label="Specify Vector")
        self.direction.setToolTip("The hole axis is the sketch normal; Reverse Direction drills the other way")
        self.direction.changed.connect(self._changed)
        section.add_widget(self.direction)

        section = dlg.add_section("Settings", collapsed=True)
        self.preview = QtWidgets.QCheckBox("Preview")
        self.preview.setObjectName("nxPreview")
        self.preview.setChecked(True)
        self.preview.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.preview)
        self.drill_for_depth = QtWidgets.QCheckBox("Depth to Drill Tip")
        self.drill_for_depth.setObjectName("nxDrillForDepth")
        self.drill_for_depth.setToolTip("Off: Depth ends at the drill shoulder, as in NX")
        self.drill_for_depth.toggled.connect(lambda _on: self._changed())
        section.add_widget(self.drill_for_depth)

        dlg.finish(note=core.not_offered_note())
        for field in (self.diameter, self.cut_diameter, self.cut_depth):
            field.changed.connect(self._changed)
        self.limits.changed.connect(self._changed)
        self.limits.value.changed.connect(self._changed)
        for field in (self.tip_angle, self.countersink_angle, self.tapered_angle):
            field.valueChanged.connect(lambda _v: self._changed())

    # ------------------------------------------------------------ values
    def _load(self, p):
        self.form_combo.setCurrentIndex(max(self.form_combo.findData(p["form"]), 0))
        self.diameter.set_value_mm(p["diameter"])
        self.limits.set_kind(p["depth_type"])
        self.limits.value.set_value_mm(p["depth"])
        self.drill_point.setCurrentIndex(max(self.drill_point.findData(p["drill_point"]), 0))
        self.tip_angle.setValue(p["tip_angle"])
        self.cut_diameter.set_value_mm(p["cut_diameter"])
        self.cut_depth.set_value_mm(p["cut_depth"])
        self.countersink_angle.setValue(p["countersink_angle"])
        self.tapered_angle.setValue(p["tapered_angle"])
        self._cut_type = p.get("cut_type")
        if p["form"] == "standard":
            self.form_combo.addItem(f"{self._cut_type} (standard cut, kept)", "standard")
            self.form_combo.setCurrentIndex(self.form_combo.count() - 1)
        # the thread the Diameter field already belongs to (Edit Parameters keeps its value)
        self._thread_key = ((p.get("thread_type"), p.get("thread_size"))
                            if self.edit and p["threaded"] else None)
        self.threaded.setChecked(bool(p["threaded"]))
        self.model_thread.setChecked(bool(p["model_thread"]))
        self.direction.set_reversed(bool(p["reversed"]))
        self.preview.setChecked(bool(p.get("preview", True)))
        self.drill_for_depth.setChecked(bool(p["drill_for_depth"]))
        self._thread_wanted = {k: p.get(k) for k in self.thread_fields}
        self._refresh_rows()

    def values(self):
        p = {
            "form": self.form_combo.currentData(),
            "cut_type": (self._cut_type if self.form_combo.currentData() in ("standard", "tapered")
                         else None),
            "diameter": self.diameter.value_mm(),
            "depth_type": self.limits.kind_key(),
            "depth": self.limits.value.value_mm(),
            "drill_point": self.drill_point.currentData(),
            "tip_angle": float(self.tip_angle.value()),
            "drill_for_depth": self.drill_for_depth.isChecked(),
            "cut_diameter": self.cut_diameter.value_mm(),
            "cut_depth": self.cut_depth.value_mm(),
            "countersink_angle": float(self.countersink_angle.value()),
            "tapered_angle": float(self.tapered_angle.value()),
            "threaded": self.threaded.isChecked(),
            "model_thread": self.model_thread.isChecked(),
            "reversed": self.direction.reversed(),
            "preview": self.preview.isChecked(),
        }
        for key, combo in self.thread_fields.items():
            p[key] = combo.currentData() or None
        return p

    def _refresh_rows(self):
        form = self.form_combo.currentData()
        section = self._dim_section
        cut = form in ("counterbore", "countersink", "counterdrill")
        section.set_row_visible(self.cut_diameter, cut)
        if cut:
            label = section._form.labelForField(self.cut_diameter)
            if label is not None:
                label.setText(f"{core.FORM_LABELS[form]} Diameter")
        section.set_row_visible(self.cut_depth, form in ("counterbore", "counterdrill"))
        if form in ("counterbore", "counterdrill"):
            label = section._form.labelForField(self.cut_depth)
            if label is not None:
                label.setText(f"{core.FORM_LABELS[form]} Depth")
        section.set_row_visible(self.countersink_angle, form == "countersink")
        section.set_row_visible(self.tapered_angle, form == "tapered")
        angled = self.drill_point.currentData() == "angled"
        section.set_row_visible(self.tip_angle, angled)
        has_std = bool(self.standard_combo.currentData())
        section.set_row_visible(self.standard_size, has_std)
        threaded = self.threaded.isChecked()
        for combo in self.thread_fields.values():
            combo.setEnabled(threaded)
        self.model_thread.setEnabled(threaded)
        centres = centres_of(self.sketch) if self.sketch is not None else []
        self.placement.set_items(centres, "" if centres else
                                 "no circle or arc in the sketch gives Hole an axis")

    def _standard_changed(self, _index=0):
        std = self.standard_combo.currentData()
        self.standard_size.blockSignals(True)
        self.standard_size.clear()
        if std and std in core.CLEARANCE_TABLES:
            for sz, dia in core.CLEARANCE_TABLES[std].items():
                self.standard_size.addItem(f"{sz} ({dia:g} mm)", sz)
        self.standard_size.blockSignals(False)
        self._refresh_rows()
        if std and self.standard_size.count():
            self._standard_size_picked(0)

    def _standard_size_picked(self, _index=0):
        std = self.standard_combo.currentData()
        sz = self.standard_size.currentData()
        dia = core.clearance_diameter(std, sz) if std and sz else None
        if dia is not None:
            self.diameter.set_value_mm(dia)
            self._changed()

    def _changed(self):
        self._refresh_rows()
        self._poll(force=True)

    # ------------------------------------------------------------ selection gate
    def verdict(self, pick):
        return False, "Hole takes its centres from the sketch; finish or cancel the dialog to pick"

    def addSelection(self, doc, obj, sub, pnt=None):
        pass

    def removeSelection(self, doc, obj, sub):
        pass

    def clearSelection(self, doc):
        pass

    # ------------------------------------------------------------ build / preview
    def feature(self):
        try:
            return self.doc.getObject(self.feature_name) if self.feature_name else None
        except Exception:
            return None

    def _ensure_feature(self):
        f = self.feature()
        if f is not None:
            return f
        body = _body_of(self.sketch)
        if body is None:
            raise ValueError("the hole sketch is not in a Body")
        prev = getattr(body, "Tip", None)
        if prev is not None and getattr(prev, "ViewObject", None) is not None:
            self.visibility.setdefault(prev.Name, prev.ViewObject.Visibility)
        f = body.newObject("PartDesign::Hole", "Hole")
        f.Profile = self.sketch
        self.feature_name = f.Name
        return f

    def _fill_thread_choices(self, feature):
        """Thread Type/Size/Class/Fit choices are the host feature's own enumerations."""
        wanted = getattr(self, "_thread_wanted", {})
        for key, combo in self.thread_fields.items():
            prop = {"thread_type": "ThreadType", "thread_size": "ThreadSize",
                    "thread_class": "ThreadClass", "thread_fit": "ThreadFit"}[key]
            values = core._enumerations(feature, prop) or []
            # the user's choice, else the loaded/remembered one, else what the host settled on
            candidates = (combo.currentData(), wanted.get(key), getattr(feature, prop, None))
            current = next((c for c in candidates if c not in core.NO_CHOICE and c in values), None)
            combo.blockSignals(True)
            combo.clear()
            for v in values:
                combo.addItem(str(v), v)
            i = combo.findData(current)
            combo.setCurrentIndex(i if i >= 0 else 0)
            combo.blockSignals(False)

    def _prepare_thread(self, f):
        """Put the thread on the feature first: the host's size and class lists, and the hole
        diameter, follow Threaded and Thread Type."""
        wanted = self._thread_wanted
        chosen = (self.thread_fields["thread_type"].currentData(), wanted.get("thread_type"),
                  getattr(f, "ThreadType", None), core.default_thread_type(f))
        kind = next((c for c in chosen if c not in core.NO_CHOICE), None)
        if not getattr(f, "Threaded", False):
            diameter = self.diameter.value_mm()
            if diameter and diameter > 0:      # the host picks the size nearest a written Diameter
                f.Diameter = float(diameter)
            f.Threaded = True
        if kind is not None and getattr(f, "ThreadType", None) != kind:
            f.ThreadType = kind
        self._fill_thread_choices(f)
        size = self.thread_fields["thread_size"].currentData()
        if size in core.NO_CHOICE or (kind, size) == self._thread_key:
            return
        if getattr(f, "ThreadSize", None) != size:
            f.ThreadSize = size
        self.doc.recompute()
        diameter = core._num(getattr(f, "Diameter", None))
        if diameter:
            self.diameter.blockSignals(True)
            self.diameter.set_value_mm(diameter)
            self.diameter.blockSignals(False)
        self._thread_key = (kind, size)

    def _poll(self, force=False):
        if not self.open:
            return
        try:
            dialog = bool(Gui.Control.activeDialog())
        except Exception:
            dialog = False
        if not dialog or self.doc.Name not in App.listDocuments():
            self._end("cancelled", "the dialog or the document closed", abort=True)
            return
        p = self.values()
        key = repr(sorted((k, repr(v)) for k, v in p.items()))
        if key == self.state and not force:
            return
        self.skipped = []
        centres = centres_of(self.sketch or _NoSketch)
        failed = None
        if p["threaded"] and centres:
            try:
                self._prepare_thread(self._ensure_feature())
            except Exception as e:
                failed = f"{type(e).__name__}: {e}"
            p = self.values()
        self.state = repr(sorted((k, repr(v)) for k, v in p.items()))
        problems = core.validate(p)
        if not centres:
            problems = problems + ["no point, circle or arc in the sketch gives Hole an axis"]
        self.error = failed or ("; ".join(problems) if problems else None)
        if self.error is None:
            try:
                f = self._ensure_feature()
                self._fill_thread_choices(f)
                p = self.values()          # thread choices may have settled on host values
                self.state = repr(sorted((k, repr(v)) for k, v in p.items()))
                self.skipped = core.apply_to_feature(f, p)
                self.doc.recompute()
                if not f.isValid():
                    self.error = f"FreeCAD cannot build it: {f.getStatusString() or 'invalid parameters'}"
                view = getattr(f, "ViewObject", None)
                if view is not None:
                    view.Visibility = bool(p["preview"])
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
        self._show()

    def _show(self):
        self.warnings = [f"{name}: {why}" for name, why in self.skipped]
        if self.error:
            kind, text = "error", self.error
        elif self.warnings:
            kind, text = "warning", "; ".join(self.warnings)
        else:
            kind, text = "ok", "Hole: ready (OK or MB2 commits one undo step)"
        self.dialog.set_status(kind, text)
        for which in (QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Apply):
            button = dialog_button(which, self.form)
            if button is not None:
                button.setEnabled(self.error is None)
                button.setToolTip(self.error or "")

    def cue_text(self):
        if not self.open:
            return ""
        centres = centres_of(self.sketch) if self.sketch is not None else []
        if not centres:
            return selection_core.cue_for("Hole", "placement", 0, 1)
        if self.error:
            return selection_core.cue_for("Hole", "placement", len(centres), 1,
                                          error=self.error)
        return selection_core.cue_for("Hole", "placement", len(centres), 1, ready=True)

    # ------------------------------------------------------------ life cycle
    def begin(self):
        self.open = True
        sf.manager().activate_command("Hole")
        sf.manager().push_cue(self.cue_text)
        self.esc = _EscFilter(self)
        QtWidgets.QApplication.instance().installEventFilter(self.esc)
        self.token = sf.manager().push(self.layer, own_dialog=True)
        Gui.Selection.addObserver(self)
        self.undo_names = list(self.doc.UndoNames)
        App.setActiveTransaction(self.name, True)
        self.transaction = App.getActiveTransaction()
        self.timer = QtCore.QTimer()
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._poll)
        self.timer.start()
        _current["panel"] = self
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
        """NX's Apply: commit this hole and stay in the dialog for another."""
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
        self.undo_names = list(self.doc.UndoNames)
        App.setActiveTransaction(self.name, True)
        self.transaction = App.getActiveTransaction()
        self._poll(force=True)
        if self.error is None:
            self.dialog.set_status(
                "warning", "Applied. The centres are the same sketch circles: change the "
                           "parameters for another hole there, or Cancel — OK would add a "
                           "second hole at the same centres")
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
        f = self.feature()
        if f is not None:
            self.committed.append(f)
            view = getattr(f, "ViewObject", None)
            if view is not None:
                view.Visibility = True
        _remembered.clear()
        values = self.values()
        values.pop("cut_type")                     # belongs to the edited hole, not the next one
        if values["form"] == "standard":
            values.pop("form")
        _remembered.update(values)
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
            except Exception as e:
                note = (note + "; " if note else "") + f"abort failed: {e}"
        self.open = False
        sf.manager().pop_cue(self.cue_text)
        sf.manager().deactivate_command("Hole")
        if self.timer is not None:
            self.timer.stop()
        if self.esc is not None:
            QtWidgets.QApplication.instance().removeEventFilter(self.esc)
            self.esc = None
        try:
            Gui.Selection.removeObserver(self)
        except Exception:
            pass
        sf.manager().pop(self.token)
        if _current["panel"] is self:
            _current["panel"] = None
        self._record(outcome, note)
        QtCore.QTimer.singleShot(0, _update_commands)

    def _record(self, outcome, note=""):
        from .command_core import undo_steps_added
        doc_open = self.doc.Name in App.listDocuments()
        f = self.feature() if doc_open and outcome == "committed" else None
        HISTORY.append({"command": "Hole", "edit": self.edit, "outcome": outcome,
                        "form": self.form_combo.currentData(),
                        "feature": f.Name if f is not None else None,
                        "undo_steps": undo_steps_added(self.undo_names, self.doc.UndoNames)
                        if doc_open else None,
                        "error": self.error, "warnings": list(self.warnings), "note": note})
        del HISTORY[:-50]


class _NoSketch:
    Geometry = []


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
    """Esc cancels the command, as in NX (same rule as the primitive panels)."""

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


def start(sketch=None, feature=None):
    """Open the Hole dialog on a validated sketch, or on an existing Hole (Edit Parameters)."""
    doc = feature.Document if feature is not None else (sketch.Document if sketch is not None else None)
    if doc is None or Gui.Control.activeDialog():
        return None
    try:
        import PartDesignGui  # noqa: F401  (view providers for the PartDesign objects)
    except ImportError:
        pass
    panel = HolePanel(sketch=sketch, feature=feature)
    Gui.Control.showDialog(panel)
    try:
        panel.begin()
    except Exception as e:
        import traceback
        App.Console.PrintError(f"NXStyle: Hole could not start: {e}\n{traceback.format_exc()}")
        panel.error = f"Hole could not start: {type(e).__name__}: {e}"
        own = _own_dialog_open(panel)
        panel._end("failed", panel.error, abort=True)
        if own:
            Gui.Control.closeDialog()
        return None
    return panel
