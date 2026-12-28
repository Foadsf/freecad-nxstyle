# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Block UI kit: the reusable dialog pattern every NX command interior is built from.

NX's Block UI dialogs (gap analysis §1) share one anatomy: a titled dialog of collapsible
sections; selection collectors marked with a red asterisk while required input is missing and
a green check when satisfied, the active collector highlighted as the one taking the next pick;
direction and limits blocks; a Settings section (preview among them); an error/warning area;
and OK / Apply / Cancel with OK disabled while the input cannot build. Extrude/Revolve
(controller.CommandBox), the primitives and Thread each hand-rolled pieces of this; this kit
generalises them so Hole (tranche 1) and the later modelling interiors (tranche 2) share one
implementation instead of growing a fifth copy.

This module imports Qt only, never FreeCAD: a panel built on it is testable offscreen with the
host mocked, like the existing *_qt suites. The one host touch is LengthField, which uses
FreeCAD's quantity field when the host provides it (typed inches convert, decimals are kept by
precise_input) and falls back to a plain spin box elsewhere.

Original layout and wording only; no Siemens assets, icons or text are copied. Where NX's exact
block order or naming is not documented in the gap analysis sources, the kit follows the
conventions the existing NXStyle dialogs already established.
"""

from .qt import Qt, QtCore, QtGui, QtWidgets

ACTIVE_STYLE = "background-color: #FBE7A1; border-radius: 3px;"
STYLE = {"error": "color: #B00020;", "warning": "color: #8A5A00;", "ok": "color: #0B6E79;",
         "info": "color: #5F6B76;"}
MARK_OK = "✔"          # collector satisfied (NX: green check)
MARK_REQUIRED = "✱"    # collector still needs input (NX: red asterisk)


def _int(enum):
    try:
        return int(enum)
    except TypeError:
        return enum.value


class BlockSection(QtWidgets.QGroupBox):
    """One collapsible section of a Block UI dialog ('Type', 'Dimensions', 'Settings', ...).

    NX sections collapse from their header; the body hides, the title stays. Rows are added
    with add_row(label, widget) (form layout) or add_widget for full-width blocks.
    """

    def __init__(self, title, parent=None, collapsed=False):
        super().__init__(title, parent)
        self.setObjectName("nxBlockSection_" + "".join(c if c.isalnum() else "_" for c in title))
        self.setCheckable(True)
        self.setChecked(not collapsed)
        self._body = QtWidgets.QWidget(self)
        self._form = QtWidgets.QFormLayout(self._body)
        self._form.setContentsMargins(0, 0, 0, 0)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 2, 6, 6)
        lay.addWidget(self._body)
        self.toggled.connect(self._body.setVisible)
        self._body.setVisible(not collapsed)

    @property
    def collapsed(self):
        return not self.isChecked()

    def set_collapsed(self, on):
        self.setChecked(not on)

    def add_row(self, label, widget):
        self._form.addRow(label, widget)
        return widget

    def add_widget(self, widget):
        self._form.addRow(widget)
        return widget

    def set_row_visible(self, widget, visible):
        widget.setVisible(visible)
        label = self._form.labelForField(widget)
        if label is not None:
            label.setVisible(visible)


class SelectionBlock(QtWidgets.QFrame):
    """A selection collector block: '✱ Specify Point (0)' until satisfied, then '✔ ... (n)'.

    The block that is active (highlighted) is the one the next graphics pick goes to; clicking
    its button makes it active, as in NX. An optional intent/rule combo (Curve Rule and kin)
    sits beside the status. Items and the latest refusal are shown under the status line.
    """

    activated = QtCore.Signal(object)      # the block, when its button is clicked
    rule_changed = QtCore.Signal(object)   # the rule key, when the dropdown changes
    removed = QtCore.Signal(object)        # the row numbers taken out of the list (Delete, or its menu)

    def __init__(self, key, label, parent=None, minimum=1, rules=None, rule_label="Rule",
                 rules_not_offered=None):
        super().__init__(parent)
        self.key, self.label, self.minimum = key, label, minimum
        self.setObjectName(f"nxBlock_{key}")
        self._items = []
        self._problem = ""
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        row = QtWidgets.QHBoxLayout()
        self.mark = QtWidgets.QLabel(MARK_REQUIRED, self)
        self.mark.setObjectName(f"{key}Mark")
        self.button = QtWidgets.QToolButton(self)
        self.button.setObjectName(f"{key}Select")
        self.button.setText(label)
        self.button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.button.setAutoRaise(True)
        self.button.setToolTip("Make this the step that takes the next pick in the graphics window")
        self.button.clicked.connect(lambda: self.activated.emit(self))
        self.count = QtWidgets.QLabel("(0)", self)
        self.count.setObjectName(f"{key}Count")
        row.addWidget(self.mark)
        row.addWidget(self.button)
        row.addWidget(self.count)
        row.addStretch(1)
        self.rule = None
        if rules:
            self.rule = QtWidgets.QComboBox(self)
            self.rule.setObjectName(f"{key}Rule")
            self.rule.setAccessibleName(rule_label)
            self.rule.setToolTip(rule_label)
            for text, value in rules:
                self.rule.addItem(text, value)
            # A rule the host cannot honour is shown greyed with its reason, never as a
            # live control that silently behaves as another rule.
            for value, reason in (rules_not_offered or {}).items():
                i = self.rule.findData(value)
                if i >= 0:
                    self.rule.setItemData(i, reason, Qt.ToolTipRole)
                    item = self.rule.model().item(i) if hasattr(self.rule.model(), "item") else None
                    if item is not None:
                        item.setEnabled(False)
            self.rule.currentIndexChanged.connect(
                lambda _i: self.rule_changed.emit(self.rule_key()))
            row.addWidget(self.rule)
        lay.addLayout(row)
        self.items_list = QtWidgets.QListWidget(self)
        self.items_list.setObjectName(f"{key}Items")
        self.items_list.setMaximumHeight(90)
        self.items_list.setVisible(False)
        self.items_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.items_list.setToolTip("Delete takes the marked items out of the selection")
        self.items_list.setContextMenuPolicy(Qt.ActionsContextMenu)
        action = QtGui.QAction if hasattr(QtGui, "QAction") else QtWidgets.QAction
        for text, key, everything in (("Remove", "Del", False), ("Remove All", "", True)):
            act = action(text, self.items_list)
            if key:
                act.setShortcut(QtGui.QKeySequence(key))
                act.setShortcutContext(Qt.WidgetShortcut)
            act.triggered.connect(lambda _on=False, a=everything: self.remove_items(a))
            self.items_list.addAction(act)
        lay.addWidget(self.items_list)
        self.message = QtWidgets.QLabel(self)
        self.message.setObjectName(f"{key}Message")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        self.refresh()

    @property
    def valid(self):
        return len(self._items) >= self.minimum and not self._problem

    def set_items(self, labels, problem=""):
        self._items = list(labels)
        self._problem = problem or ""
        self.refresh()

    def set_problem(self, problem):
        self._problem = problem or ""
        self.refresh()

    def set_active(self, on):
        self.setStyleSheet(f"#{self.objectName()} {{ {ACTIVE_STYLE} }}" if on else "")

    def remove_items(self, everything=False):
        rows = range(self.items_list.count()) if everything else \
            {self.items_list.row(i) for i in self.items_list.selectedItems()}
        if rows:
            self.removed.emit(set(rows))

    def rule_key(self):
        return self.rule.currentData() if self.rule is not None else None

    def set_rule(self, value):
        if self.rule is not None:
            i = self.rule.findData(value)
            if i >= 0:
                self.rule.setCurrentIndex(i)

    def refresh(self):
        ok = self.valid
        self.mark.setText(MARK_OK if ok else MARK_REQUIRED)
        self.mark.setStyleSheet("color: #1B7F3A; font-weight: bold;" if ok
                                else "color: #C62828; font-weight: bold;")
        self.mark.setToolTip("Enough selected" if ok else (self._problem or f"{self.label} is required"))
        self.count.setText(f"({len(self._items)})")
        self.items_list.clear()
        for label in self._items:
            self.items_list.addItem(label)
        self.items_list.setVisible(bool(self._items))
        self.message.setText(self._problem)
        self.message.setStyleSheet(STYLE["error"] if self._problem else STYLE["info"])
        self.message.setVisible(bool(self._problem))


class DirectionBlock(QtWidgets.QWidget):
    """NX's direction block: a Specify Vector choice and Reverse Direction.

    Options are (label, value) pairs; the value is whatever the command needs (a vector key,
    'normal'/'reversed', ...). Reverse is a toggle, remembered with the dialog's values.
    """

    changed = QtCore.Signal()

    def __init__(self, options, parent=None, label="Specify Vector"):
        super().__init__(parent)
        self.setObjectName("nxDirectionBlock")
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        caption = QtWidgets.QLabel(label, self)
        row.addWidget(caption)
        self.combo = QtWidgets.QComboBox(self)
        self.combo.setObjectName("nxDirection")
        self.combo.setAccessibleName(label)
        for text, value in options:
            self.combo.addItem(text, value)
        self.combo.activated.connect(lambda _i: self.changed.emit())
        row.addWidget(self.combo, 1)
        if len(options) < 2:            # nothing to choose: only Reverse Direction is shown
            caption.hide()
            self.combo.hide()
        self.reverse = QtWidgets.QToolButton(self)
        self.reverse.setObjectName("nxReverseDirection")
        self.reverse.setText("Reverse Direction")
        self.reverse.setCheckable(True)
        self.reverse.toggled.connect(lambda _on: self.changed.emit())
        row.addWidget(self.reverse)

    def value(self):
        return self.combo.currentData()

    def set_value(self, value):
        i = self.combo.findData(value)
        if i >= 0:
            self.combo.setCurrentIndex(i)
        return i >= 0

    def reversed(self):
        return self.reverse.isChecked()

    def set_reversed(self, on):
        self.reverse.setChecked(bool(on))


class LimitsBlock(QtWidgets.QWidget):
    """NX's limits block in its common form: an extent choice plus the value it needs.

    kinds are (label, key, needs_value): 'Dimension' with a length, 'Through All' without.
    The value field hides for kinds that take none, as NX greys the fields a limit type
    does not use.
    """

    changed = QtCore.Signal()

    def __init__(self, kinds, parent=None, label="Depth", value_label="Depth"):
        super().__init__(parent)
        self.setObjectName("nxLimitsBlock")
        self._needs = {key: needs for _text, key, needs in kinds}
        form = QtWidgets.QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.kind = QtWidgets.QComboBox(self)
        self.kind.setObjectName("nxLimitKind")
        self.kind.setAccessibleName(label)
        for text, key, _needs in kinds:
            self.kind.addItem(text, key)
        self.kind.activated.connect(lambda _i: self._kind_changed())
        form.addRow(label, self.kind)
        self.value = LengthField("nxLimitValue", minimum=0.0, parent=self)
        form.addRow(value_label, self.value)
        self._form, self._value_label = value_label, form.labelForField(self.value)
        self._kind_changed(emit=False)

    def _kind_changed(self, emit=True):
        needs = self._needs.get(self.kind.currentData(), True)
        self.value.setVisible(needs)
        if self._value_label is not None:
            self._value_label.setVisible(needs)
        if emit:
            self.changed.emit()

    def kind_key(self):
        return self.kind.currentData()

    def set_kind(self, key):
        i = self.kind.findData(key)
        if i >= 0:
            self.kind.setCurrentIndex(i)
            self._kind_changed(emit=False)
        return i >= 0


class LengthField(QtWidgets.QWidget):
    """A length in millimetres: FreeCAD's quantity field on the host, a spin box off it.

    value_mm()/set_value_mm() are the whole interface, so panels and tests do not care which
    widget is inside. On the host the field is Gui::QuantitySpinBox (typed inches convert;
    precise_input keeps the decimals the user typed, as the primitive dialogs do).
    """

    changed = QtCore.Signal()

    def __init__(self, name, minimum=-1e7, maximum=1e7, parent=None, unit="mm"):
        super().__init__(parent)
        self.setObjectName(name)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._host = self._make_host_field(name, minimum, maximum, unit)
        if self._host is not None:
            self._spin = None
            lay.addWidget(self._host)
            try:
                self._host.valueChanged.connect(lambda _v: self.changed.emit())
            except Exception:
                pass
        else:
            self._spin = QtWidgets.QDoubleSpinBox(self)
            self._spin.setObjectName(name + "Spin")
            self._spin.setRange(float(minimum), float(maximum))
            self._spin.setDecimals(4)
            self._spin.setSuffix(" " + unit)
            self._spin.valueChanged.connect(lambda _v: self.changed.emit())
            lay.addWidget(self._spin)

    @staticmethod
    def _make_host_field(name, minimum, maximum, unit):
        try:
            import FreeCADGui as Gui
            w = Gui.UiLoader().createWidget("Gui::QuantitySpinBox")
        except Exception:
            return None
        if w is None:
            return None
        w.setObjectName(name)
        w.setProperty("unit", unit)
        w.setProperty("minimum", float(minimum))
        w.setProperty("maximum", float(maximum))
        return w

    def value_mm(self):
        if self._spin is not None:
            return float(self._spin.value())
        v = self._host.property("rawValue")
        return float(v) if isinstance(v, (int, float)) else None

    def set_value_mm(self, value):
        value = float(value)
        if self._spin is not None:
            self._spin.setValue(value)
            return
        try:
            import FreeCAD as App
            from . import precise_input
            from .quantity_core import decimals_needed
            q = App.Units.Quantity(value, App.Units.Length)
            need = min(max(decimals_needed(value), precise_input.preference_decimals()),
                       precise_input.RESTORE_DECIMALS)
            precise_input.show_with(self._host, q, need)
        except Exception:
            self._host.setProperty("rawValue", value)


class AngleField(QtWidgets.QDoubleSpinBox):
    """An angle in degrees (drill point, countersink, taper)."""

    def __init__(self, name, minimum=0.0, maximum=180.0, parent=None):
        super().__init__(parent)
        self.setObjectName(name)
        self.setRange(float(minimum), float(maximum))
        self.setDecimals(2)
        self.setSuffix(" °")


class StatusLine(QtWidgets.QLabel):
    """The dialog's error/warning/ready line; OK follows it (see BlockDialog.set_status)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("nxStatus")
        self.setWordWrap(True)
        self.kind = "info"

    def show(self, kind, text):
        self.kind = kind
        self.setText(text)
        self.setStyleSheet(STYLE.get(kind, STYLE["info"]))


class BlockDialog(QtWidgets.QWidget):
    """The Block UI dialog shell: sections, a status line, and OK/Apply/Cancel semantics.

    It is a task-panel form (FreeCAD's Gui.Control.showDialog takes an object whose .form is
    this widget, with getStandardButtons/accept/reject/clicked on the panel), and equally a
    plain widget offscreen. The panel owns the session; the dialog owns layout and the rule
    that OK/Apply are enabled exactly when the status is not an error.
    """

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("NXBlockDialog")
        self.setWindowTitle(title)
        self.title = title
        self._lay = QtWidgets.QVBoxLayout(self)
        self.sections = {}
        self.status = StatusLine(self)
        self._status_added = False
        self._buttons = None

    def add_section(self, title, collapsed=False):
        section = BlockSection(title, self, collapsed=collapsed)
        self.sections[title] = section
        self._lay.addWidget(section)
        return section

    def finish(self, note=""):
        """Add the status line (and an optional not-offered note) after the sections."""
        if note:
            label = QtWidgets.QLabel(note, self)
            label.setObjectName("nxNotOffered")
            label.setWordWrap(True)
            label.setStyleSheet(STYLE["info"])
            self._lay.addWidget(label)
        if not self._status_added:
            self._lay.addWidget(self.status)
            self._lay.addStretch(1)
            self._status_added = True
        return self

    def set_status(self, kind, text):
        self.status.show(kind, text)
        self.refresh_buttons()

    def attach_buttons(self, button_box):
        """Wire a QDialogButtonBox (the task panel's, or a test's) to the status rule."""
        self._buttons = button_box
        self.refresh_buttons()
        return button_box

    def refresh_buttons(self):
        if self._buttons is None:
            return
        enabled = self.status.kind != "error"
        for which in (QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Apply):
            button = self._buttons.button(which)
            if button is not None:
                button.setEnabled(enabled)
                button.setToolTip(self.status.text() if not enabled else "")

    @staticmethod
    def standard_buttons(apply=True):
        """FreeCAD task-panel button mask: OK/Cancel, plus Apply for a creating command."""
        buttons = QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
        if apply:
            buttons = buttons | QtWidgets.QDialogButtonBox.Apply
        return _int(buttons)

    @staticmethod
    def is_apply(button):
        return _int(button) == _int(QtWidgets.QDialogButtonBox.Apply)
