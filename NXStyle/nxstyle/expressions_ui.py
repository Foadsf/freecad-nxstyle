# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX's Expressions dialog (Ctrl+E): the Block UI list over the Expressions sheet.

NX lists a part's expressions -- name, formula, value, unit/type -- and edits them in
the dialog; OK/Apply commit, Cancel leaves the part as it was. Here the storage stays
the Spreadsheet named Expressions (expressions_host), so '=Expressions.name' keeps
working and the sheet remains openable as a spreadsheet. Edits are staged in the table
and committed as one undo step; validation asks the host (trial-apply and abort), so a
unit mismatch, a circular definition, a name that is a unit symbol, or a link to an
unsaved part is refused with the reason before OK, never after a broken recompute.

Also in the dialog, as NX has them near expressions: interpart links (an expression
whose formula reads another open part's Expressions sheet), the driven dimensions
with their p-names, and suppression by expression. What the host cannot do is listed
in the dialog as not offered (expressions_core.NOT_OFFERED), never a dead control.

Original layout and wording only; no Siemens assets, icons or text are copied.
"""

import FreeCAD as App
import FreeCADGui as Gui

from . import expressions_core as core, expressions_host as host, selection_core, selection_filter as sf, theme
from .block_ui import BlockDialog
from .qt import Qt, QtCore, QtWidgets, dialog_button, esc_cancels

HISTORY = []                     # one dict per ended dialog (read by the self-test/replay)
_current = {"panel": None}


def current():
    """The open Expressions panel, or None."""
    return _current["panel"]


def _table_style():
    t = theme.TOKENS
    return (f"QTableWidget {{ background: {t['panel']}; color: {t['text']};"
            f" gridline-color: {t['line-faint']}; border: 1px solid {t['line']}; }}"
            f"QHeaderView::section {{ background: {t['panel-alt']}; color: {t['muted']};"
            f" border: none; border-bottom: 1px solid {t['line']}; padding: 3px 6px;"
            " font-weight: bold; }"
            f"QTableWidget::item:selected {{ background: {t['tint2']}; color: {t['text']}; }}")


class ExpressionsPanel:
    """The Expressions task panel and its staged-edit session."""

    def __init__(self, doc, sheet):
        self.doc, self.sheet = doc, sheet
        self.name = "Expressions"
        self.open = False
        self.error = None
        self.esc = None
        self._filling = False
        self._dirty = False
        dlg = BlockDialog(self.name)
        self.dialog = dlg
        self.form = dlg

        section = dlg.add_section("Expressions")
        self.search = QtWidgets.QLineEdit()
        self.search.setObjectName("nxExprSearch")
        self.search.setPlaceholderText("Search name or formula")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        section.add_row("Search", self.search)

        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setObjectName("nxExprTable")
        self.table.setHorizontalHeaderLabels(["Name", "Formula", "Value", "Unit / Type"])
        self.table.setStyleSheet(_table_style())
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        for col, mode in enumerate((QtWidgets.QHeaderView.ResizeToContents,
                                    QtWidgets.QHeaderView.Stretch,
                                    QtWidgets.QHeaderView.ResizeToContents,
                                    QtWidgets.QHeaderView.ResizeToContents)):
            header.setSectionResizeMode(col, mode)
        self.table.setMinimumHeight(180)
        self.table.itemChanged.connect(self._edited)
        self.table.itemSelectionChanged.connect(self._selection_changed)
        section.add_widget(self.table)

        buttons = QtWidgets.QHBoxLayout()
        self.new_button = QtWidgets.QPushButton("New Expression")
        self.new_button.setObjectName("nxExprNew")
        self.new_button.clicked.connect(self.new_expression)
        self.delete_button = QtWidgets.QPushButton("Delete")
        self.delete_button.setObjectName("nxExprDelete")
        self.delete_button.clicked.connect(self.delete_selected)
        buttons.addWidget(self.new_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        holder = QtWidgets.QWidget()
        holder.setLayout(buttons)
        section.add_widget(holder)
        hint = QtWidgets.QLabel(
            "Edit Name or Formula in place (renaming rewrites every reference). "
            f"A dimension uses a name as ={sheet.Name}.name. "
            "Units are the host's: '40 mm', '1 in', '90 deg', a plain number, or True/False.")
        hint.setObjectName("nxExprHint")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {theme.TOKENS['muted']};")
        section.add_widget(hint)

        section = dlg.add_section("Interpart Expressions", collapsed=True)
        self.link_combo = QtWidgets.QComboBox()
        self.link_combo.setObjectName("nxExprLink")
        self.link_combo.setAccessibleName("Expression in another part")
        section.add_row("Link From", self.link_combo)
        self.link_button = QtWidgets.QPushButton("Create Linked Expression")
        self.link_button.setObjectName("nxExprLinkCreate")
        self.link_button.clicked.connect(self.create_linked)
        section.add_widget(self.link_button)

        section = dlg.add_section("Driven Dimensions", collapsed=True)
        self.driven = QtWidgets.QListWidget()
        self.driven.setObjectName("nxExprDriven")
        self.driven.setMaximumHeight(110)
        section.add_widget(self.driven)

        section = dlg.add_section("Suppression by Expression", collapsed=True)
        self.suppress_feature = QtWidgets.QComboBox()
        self.suppress_feature.setObjectName("nxExprSuppressFeature")
        self.suppress_feature.setAccessibleName("Feature")
        self.suppress_feature.currentIndexChanged.connect(lambda _i: self._suppress_refresh())
        section.add_row("Feature", self.suppress_feature)
        self.suppress_expr = QtWidgets.QComboBox()
        self.suppress_expr.setObjectName("nxExprSuppressExpr")
        self.suppress_expr.setAccessibleName("Expression")
        section.add_row("Driven By", self.suppress_expr)
        row = QtWidgets.QHBoxLayout()
        self.bind_button = QtWidgets.QPushButton("Bind Suppression")
        self.bind_button.setObjectName("nxExprBind")
        self.bind_button.clicked.connect(self.bind_suppression)
        self.unbind_button = QtWidgets.QPushButton("Unbind")
        self.unbind_button.setObjectName("nxExprUnbind")
        self.unbind_button.clicked.connect(self.unbind_suppression)
        row.addWidget(self.bind_button)
        row.addWidget(self.unbind_button)
        row.addStretch(1)
        holder = QtWidgets.QWidget()
        holder.setLayout(row)
        section.add_widget(holder)
        self.suppress_state = QtWidgets.QLabel()
        self.suppress_state.setObjectName("nxExprSuppressState")
        self.suppress_state.setWordWrap(True)
        section.add_widget(self.suppress_state)

        section = dlg.add_section("Settings", collapsed=True)
        self.sheet_button = QtWidgets.QPushButton("Open Spreadsheet")
        self.sheet_button.setObjectName("nxExprOpenSheet")
        self.sheet_button.setToolTip("The same expressions as a FreeCAD spreadsheet grid")
        self.sheet_button.clicked.connect(self.open_sheet)
        section.add_widget(self.sheet_button)

        dlg.finish(note=core.not_offered_note())
        self.timer = QtCore.QTimer()
        self.timer.setSingleShot(True)
        self.timer.setInterval(350)
        self.timer.timeout.connect(self._validate)
        self.reload()

    # ------------------------------------------------------------ staged rows
    def staged(self):
        rows = []
        for r in range(self.table.rowCount()):
            name_item, formula_item = self.table.item(r, 0), self.table.item(r, 1)
            rows.append({"name": name_item.text().strip(),
                         "formula": formula_item.text().strip(),
                         "cell": name_item.data(Qt.UserRole)})
        return rows

    def reload(self):
        """Refill the table (and the side sections) from the sheet; staging resets."""
        self._filling = True
        try:
            rows = host.read_rows(self.sheet)
            self.table.setRowCount(0)
            for row in rows:
                self._append_row(row["name"], row["formula"], row["value"], row["unit"],
                                 row["cell"])
            self._fill_links()
            self._fill_driven()
            self._fill_suppression()
        finally:
            self._filling = False
        self._dirty = False
        self._filter(self.search.text())
        self._selection_changed()
        self._validate()

    def _append_row(self, name, formula, value="", unit="", cell=None):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for col, text in enumerate((name, formula, value, unit)):
            item = QtWidgets.QTableWidgetItem(text)
            if col >= 2:
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, col, item)
        self.table.item(r, 0).setData(Qt.UserRole, cell)
        return r

    def _fill_links(self):
        self.link_combo.clear()
        for label, sheet_name, names, saved in host.other_part_expressions(self.doc):
            for name in names:
                text = f"{label} : {name}" + ("" if saved else " (part not saved)")
                self.link_combo.addItem(text, (label, sheet_name, name, saved))
        self.link_button.setEnabled(self.link_combo.count() > 0)
        if not self.link_combo.count():
            self.link_combo.addItem("No other open part has expressions", None)

    def _fill_driven(self):
        self.driven.clear()
        bindings = host.driven_bindings(self.doc, self.sheet)
        for row in core.driven_dimensions(bindings):
            self.driven.addItem(f"{row['p']}  {row['object']}.{row['property']}  =  "
                                f"{row['expression']}")
        if not bindings:
            self.driven.addItem("No dimension is driven by an expression yet")

    def _fill_suppression(self):
        current = self.suppress_feature.currentData()
        self.suppress_feature.blockSignals(True)
        self.suppress_feature.clear()
        for obj, binding in host.suppressible_features(self.doc):
            self.suppress_feature.addItem(obj.Label, obj.Name)
        i = self.suppress_feature.findData(current)
        self.suppress_feature.setCurrentIndex(i if i >= 0 else 0)
        self.suppress_feature.blockSignals(False)
        self._suppress_refresh()

    def _suppress_refresh(self):
        names = [r["name"] for r in self.staged()] if self.table.rowCount() else \
            [r["name"] for r in host.read_rows(self.sheet)]
        chosen = self.suppress_expr.currentData()
        self.suppress_expr.blockSignals(True)
        self.suppress_expr.clear()
        for name in names:
            self.suppress_expr.addItem(name, name)
        i = self.suppress_expr.findData(chosen)
        self.suppress_expr.setCurrentIndex(i if i >= 0 else 0)
        self.suppress_expr.blockSignals(False)
        feature = self._suppress_feature_obj()
        binding = None
        if feature is not None:
            for prop, expr in getattr(feature, "ExpressionEngine", []) or []:
                if prop == "Suppressed":
                    binding = expr
        self.suppress_state.setText(
            f"{feature.Label} is suppressed by expression: {binding}" if binding and feature
            else "Not driven by an expression. A numeric flag works: 1 suppresses, 0 does not."
            if feature else "No suppressible feature in this part.")
        self.bind_button.setEnabled(feature is not None and bool(names))
        self.unbind_button.setEnabled(binding is not None)

    def _suppress_feature_obj(self):
        name = self.suppress_feature.currentData()
        return self.doc.getObject(name) if name else None

    # ------------------------------------------------------------ editing
    def new_expression(self, name="", formula=""):
        self._filling = True
        try:
            if not name:
                taken = {r["name"] for r in self.staged()}
                n = 1
                while f"expression{n}" in taken:
                    n += 1
                name, formula = f"expression{n}", formula or "10 mm"
            r = self._append_row(name, formula)
        finally:
            self._filling = False
        self.table.setCurrentCell(r, 0)
        self.table.editItem(self.table.item(r, 0))
        self._dirty = True
        self._schedule_validate()
        return r

    def delete_selected(self):
        r = self.table.currentRow()
        if r < 0:
            return False
        self._filling = True
        try:
            self.table.removeRow(r)
        finally:
            self._filling = False
        self._dirty = True
        self._selection_changed()
        self._schedule_validate()
        return True

    def create_linked(self):
        data = self.link_combo.currentData()
        if not data:
            return False
        label, sheet_name, name, saved = data
        taken = {r["name"] for r in self.staged()}
        local, n = name, 2
        while local in taken:
            local = f"{name}_{n}"
            n += 1
        self._filling = True
        try:
            r = self._append_row(local, f"<<{label}>>#{sheet_name}.{name}")
        finally:
            self._filling = False
        self.table.setCurrentCell(r, 0)
        self._dirty = True
        self._schedule_validate()
        if not saved:
            self.dialog.set_status(
                "error", f"Linked part {label!r} must be saved first; the host refuses "
                         "interpart links to an unsaved document")
        return True

    def open_sheet(self):
        try:
            import SpreadsheetGui  # noqa: F401
        except ImportError:
            pass
        view = getattr(self.sheet, "ViewObject", None)
        if view is not None:
            view.doubleClicked()

    def bind_suppression(self):
        feature = self._suppress_feature_obj()
        name = self.suppress_expr.currentData()
        if feature is None or not name:
            return False
        if self._dirty:
            self.dialog.set_status("error", "Apply the expression changes first, then bind "
                                            "suppression to a committed expression")
            return False
        ok, problems = host.set_suppression_expression(
            self.doc, feature, f"{self.sheet.Name}.{name}")
        self._after_suppression(ok, problems, f"{feature.Label} suppression is now driven "
                                              f"by {name}")
        return ok

    def unbind_suppression(self):
        feature = self._suppress_feature_obj()
        if feature is None:
            return False
        ok, problems = host.set_suppression_expression(self.doc, feature, None)
        self._after_suppression(ok, problems,
                                f"{feature.Label} suppression is manual again")
        return ok

    def _after_suppression(self, ok, problems, done_text):
        self._fill_driven()
        self._suppress_refresh()
        if ok:
            self.dialog.set_status("ok", done_text)
        else:
            self.dialog.set_status("error", "; ".join(problems))

    def _edited(self, _item):
        if self._filling:
            return
        self._dirty = True
        self._schedule_validate()

    def _selection_changed(self):
        self.delete_button.setEnabled(self.table.currentRow() >= 0)

    def _filter(self, text):
        keep = {r["name"] for r in core.filter_rows(self.staged(), text)} \
            if self.table.rowCount() else set()
        for r in range(self.table.rowCount()):
            name = self.table.item(r, 0).text().strip()
            formula = self.table.item(r, 1).text()
            q = (text or "").strip().lower()
            self.table.setRowHidden(r, bool(q) and name not in keep
                                    and q not in formula.lower())

    def _schedule_validate(self):
        self.timer.start()

    def _validate(self):
        """Host verdict on the staged set; OK/Apply follow it, values preview from it."""
        if self.doc.Name not in App.listDocuments():
            return
        staged = self.staged()
        problems, values = host.trial(self.doc, self.sheet, staged)
        self.error = "; ".join(problems) if problems else None
        if values:
            self._filling = True
            try:
                for r in range(self.table.rowCount()):
                    name = self.table.item(r, 0).text().strip()
                    if name in values:
                        self.table.item(r, 2).setText(values[name][0])
                        self.table.item(r, 3).setText(values[name][1])
            finally:
                self._filling = False
        self._suppress_refresh()
        if self.error:
            self.dialog.set_status("error", self.error)
        elif self._dirty:
            self.dialog.set_status("ok", "Ready: OK or Apply commits one undo step; "
                                         "Cancel leaves the part unchanged")
        else:
            self.dialog.set_status("ok", f"{len(staged)} expression"
                                         f"{'s' if len(staged) != 1 else ''} in this part")
        for which in (QtWidgets.QDialogButtonBox.Ok, QtWidgets.QDialogButtonBox.Apply):
            button = dialog_button(which, self.form)
            if button is not None:
                button.setEnabled(self.error is None)
                button.setToolTip(self.error or "")

    def cue_text(self):
        if not self.open:
            return ""
        if self.error:
            return selection_core.cue_for("Expressions", "edit", error=self.error)
        return selection_core.cue_for("Expressions", "edit")

    # ------------------------------------------------------------ life cycle
    def begin(self):
        self.open = True
        sf.manager().activate_command("Expressions")
        sf.manager().push_cue(self.cue_text)
        self.esc = _EscFilter(self)
        QtWidgets.QApplication.instance().installEventFilter(self.esc)
        _current["panel"] = self
        self._validate()

    def getStandardButtons(self):
        return BlockDialog.standard_buttons(apply=True)

    def clicked(self, button):
        if BlockDialog.is_apply(button):
            self.apply()

    def apply(self):
        """NX's Apply: commit the staged set as one undo step and stay in the dialog."""
        ok, problems = host.apply_rows(self.doc, self.sheet, self.staged())
        if not ok:
            self.error = "; ".join(problems)
            self.dialog.set_status("error", self.error)
            return False
        self.reload()
        self.dialog.set_status("ok", "Applied (one undo step). Keep editing, or OK/Cancel.")
        return True

    def accept(self):
        if not self.open:
            return True
        if self._dirty or self.error:
            ok, problems = host.apply_rows(self.doc, self.sheet, self.staged())
            if not ok:
                self.error = "; ".join(problems)
                self.dialog.set_status("error", self.error)
                return False
        self._end("committed")
        return True

    def reject(self):
        if self.open:
            self._end("cancelled")
        return True

    def cancel(self):
        if self.open:
            own = _own_dialog_open(self)
            self.reject()
            if own and Gui.Control.activeDialog():
                Gui.Control.closeDialog()

    def _end(self, outcome, note=""):
        self.open = False
        sf.manager().pop_cue(self.cue_text)
        sf.manager().deactivate_command("Expressions")
        self.timer.stop()
        if self.esc is not None:
            QtWidgets.QApplication.instance().removeEventFilter(self.esc)
            self.esc = None
        if _current["panel"] is self:
            _current["panel"] = None
        HISTORY.append({"command": "Expressions", "outcome": outcome,
                        "expressions": [r["name"] for r in host.read_rows(self.sheet)]
                        if self.doc.Name in App.listDocuments() else [],
                        "note": note})
        del HISTORY[:-50]
        try:
            Gui.updateCommands()
        except Exception:
            pass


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
    """Esc cancels the dialog, as in NX (same rule as the feature panels)."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel

    def eventFilter(self, obj, ev):
        if ev.type() not in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress):
            return False
        if ev.key() != Qt.Key_Escape or not self.panel.open:
            return False
        if QtWidgets.QApplication.activePopupWidget() is not None:
            return False
        if QtWidgets.QApplication.activeModalWidget() is not None:
            return False
        # in the table, Esc first abandons the cell edit; the dialog stays
        if self.panel.table.state() == QtWidgets.QAbstractItemView.EditingState:
            return False
        if not esc_cancels(obj, roots=(getattr(self.panel, "form", None),)):
            return False
        if ev.type() == QtCore.QEvent.ShortcutOverride:
            ev.accept()
        else:
            QtCore.QTimer.singleShot(0, self.panel.cancel)
        return True


def start(doc=None, sheet=None):
    """Open the Expressions dialog on the active part (creating its sheet if needed)."""
    doc = doc or App.ActiveDocument
    if doc is None or Gui.Control.activeDialog():
        return None
    sheet = sheet or host.ensure_sheet(doc)
    panel = ExpressionsPanel(doc, sheet)
    Gui.Control.showDialog(panel)
    panel.begin()
    return panel
