# SPDX-License-Identifier: LGPL-2.1-or-later
"""NXStyle's own Part Navigator: the Resource Bar panel NX users live in.

Tranche 3 of the NX parity programme. Until now the Part Navigator was FreeCAD's
Model tree renamed (or, with --nxt, FreeCAD-Nxt's panel); this is NXStyle's own:
a Body's history in timeline order with NX's Name/Type/Status columns, the current
(tip) marker, suppressed features struck through, failed features red with their
error, a rollback bar, Dependencies and Details panels under the tree, drag-reorder
of features, and the MB3 menu NX has (Edit Parameters, Suppress/Unsuppress, Make
Current, Rename, Delete with a dependents warning). Selection syncs both ways with
the graphics window. FreeCAD's Model tree stays available as the FreeCAD Tree tab;
with --nxt the Nxt panel keeps the Part Navigator role and this dock is not built.

Decisions and host operations are navigator_core's; this module is widgets plus a
thin host adapter (injectable, so the Qt tests drive it with a fake document).
Original layout and wording only; no Siemens assets, icons or text are copied.
"""

from . import navigator_core as core, theme
from .qt import Qt, QtCore, QtGui, QtWidgets, exec_menu

RED = "#C62828"
GREY = "#8A9199"
ROLLBACK = "__rollback__"


class _HostAdapter:
    """The real FreeCAD host behind the navigator (the tests inject a fake)."""

    def active_document(self):
        import FreeCAD as App
        return App.ActiveDocument

    def selection_refusal(self, doc, name):
        try:
            from . import selection_filter as sf
            m = sf.manager()
            if not m.needed():
                return ""
            ok, reason, pick = m.verdict(doc.Name, name, "")
            if ok:
                return ""
            m.note_rejection(pick, reason)
            return f"Cannot select {pick.label}: {reason}"
        except Exception:
            return ""

    def selected_names(self, doc):
        import FreeCADGui as Gui
        names = []
        for s in Gui.Selection.getSelectionEx(doc.Name, 0):
            # a Body feature is selected as the Body with sub-element 'Pad.'
            # (measured on FreeCAD 1.1.4); resolve it to the feature itself
            resolved = s.ObjectName
            for sub in s.SubElementNames or []:
                head = (sub or "").split(".")[0]
                if head and doc.getObject(head) is not None:
                    resolved = head
                    break
            names.append(resolved)
        return names

    def select(self, doc, name):
        import FreeCADGui as Gui
        Gui.Selection.clearSelection()
        if name:
            Gui.Selection.addSelection(doc.Name, name)

    def edit_parameters(self, doc, name):
        import FreeCADGui as Gui
        self.select(doc, name)
        Gui.runCommand("NXStyle_EditParameters")
        return True

    def icon_for(self, obj):
        try:
            return obj.ViewObject.Icon
        except Exception:
            return None

    def confirm(self, title, text):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text,
                                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        return box.exec() == QtWidgets.QMessageBox.Yes if hasattr(box, "exec") \
            else box.exec_() == QtWidgets.QMessageBox.Yes

    def prompt_rename(self, label):
        return QtWidgets.QInputDialog.getText(None, "Rename", "Name:", text=label)

    def observe(self, callback):
        import FreeCADGui as Gui

        class Observer:
            def addSelection(self, *_):
                callback()

            def removeSelection(self, *_):
                callback()

            def setSelection(self, *_):
                callback()

            def clearSelection(self, *_):
                callback()

        observer = Observer()
        Gui.Selection.addObserver(observer)
        return observer

    def unobserve(self, observer):
        try:
            import FreeCADGui as Gui
            Gui.Selection.removeObserver(observer)
        except Exception:
            pass


class _Section(QtWidgets.QWidget):
    """A foldable panel under the tree (Dependencies, Details), as in NX."""

    def __init__(self, title, body, parent=None, open_=True):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.header = QtWidgets.QToolButton(self)
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setChecked(open_)
        self.header.setAutoRaise(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        self.header.toggled.connect(self._set_open)
        lay.addWidget(self.header)
        self.body = body
        lay.addWidget(body, 1)
        self._set_open(open_)

    def _set_open(self, on):
        self.header.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)


class _NavTree(QtWidgets.QTreeWidget):
    """The timeline tree: drag a feature to reorder, drag the rollback bar to move it."""

    dropped = QtCore.Signal(str, str, bool)      # moved name, target name, after?
    rename_key = QtCore.Signal()
    delete_key = QtCore.Signal()

    def dropEvent(self, event):
        moved = self.currentItem()
        target = self.itemAt(event.position().toPoint()
                             if hasattr(event, "position") else event.pos())
        if moved is not None and target is not None and moved is not target:
            rect = self.visualItemRect(target)
            pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
            after = pos.y() > rect.center().y()
            self.dropped.emit(moved.data(0, Qt.UserRole) or "",
                              target.data(0, Qt.UserRole) or "", after)
        event.ignore()                           # the host decides; refresh redraws

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F2:
            self.rename_key.emit()
            return
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_key.emit()
            return
        super().keyPressEvent(event)


class PartNavigator(QtWidgets.QWidget):
    """The Part Navigator dock's content."""

    def __init__(self, parent=None, adapter=None):
        super().__init__(parent)
        self.setObjectName("NXPartNavigator")
        self.adapter = adapter or _HostAdapter()
        self._refused = None            # (row, host selection) of a row the Type Filter refused
        self.doc = None
        self._signature = None
        self._panels = None
        self._syncing = False
        self._items = {}                         # object name -> tree item
        self._bodies = {}                        # feature name -> body name
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.status = QtWidgets.QLabel(self)
        self.status.setObjectName("nxNavStatus")
        self.status.setWordWrap(True)
        self.status.setContentsMargins(6, 3, 6, 3)
        lay.addWidget(self.status)
        self.split = QtWidgets.QSplitter(Qt.Vertical, self)
        self.split.setChildrenCollapsible(False)
        # The tree and its panels scroll in a short window: their minimum height would otherwise be the whole
        # window's (tabbed docks share it), so the ribbon could neither fit nor minimise at 1366x768.
        scroll = QtWidgets.QScrollArea(self)
        scroll.setObjectName("nxNavScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(self.split)
        lay.addWidget(scroll, 1)

        self.tree = _NavTree(self)
        self.tree.setObjectName("nxNavTree")
        self.tree.setHeaderLabels(["Name", "Type", "Status"])
        self.tree.setRootIsDecorated(True)
        self.tree.setDragEnabled(True)
        self.tree.setAcceptDrops(True)
        self.tree.setDropIndicatorShown(True)
        self.tree.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.dropped.connect(self.handle_drop)
        self.tree.rename_key.connect(self.rename_selected)
        self.tree.delete_key.connect(self.delete_selected)
        self.restyle()
        self.split.addWidget(self.tree)

        self.deps = QtWidgets.QTreeWidget(self)
        self.deps.setObjectName("nxNavDependencies")
        self.deps.setHeaderLabels(["Feature", "Relation"])
        self.deps.itemDoubleClicked.connect(self._dep_double_clicked)
        self.dep_section = _Section("Dependencies", self.deps, self)
        self.split.addWidget(self.dep_section)

        self.details = QtWidgets.QTreeWidget(self)
        self.details.setObjectName("nxNavDetails")
        self.details.setHeaderLabels(["Parameter", "Value", "Expression"])
        self.details.setRootIsDecorated(False)
        self.det_section = _Section("Details", self.details, self)
        self.split.addWidget(self.det_section)

        note = QtWidgets.QLabel(core.not_offered_note(), self)
        note.setObjectName("nxNavNotOffered")
        note.setWordWrap(True)
        note.setContentsMargins(6, 3, 6, 3)
        self.note = note
        note.setStyleSheet(f"color: {theme.TOKENS['muted']};")
        self.note_section = _Section("Not Offered", note, self, open_=False)
        self.split.addWidget(self.note_section)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 1)
        self.split.setStretchFactor(2, 1)

        self._observer = None
        try:
            self._observer = self.adapter.observe(self._host_selection_changed)
        except Exception:
            self._observer = None
        self.destroyed.connect(lambda *_: self.adapter.unobserve(self._observer)
                               if self._observer is not None else None)
        self.refresh(force=True)

    # ------------------------------------------------------------ building
    def restyle(self):
        """Re-apply the theme colours (light/dark switch reaches the navigator)."""
        t = theme.TOKENS
        style = (f"QTreeWidget {{ background: {t['panel']}; color: {t['text']}; border: none; }}"
                 f"QHeaderView::section {{ background: {t['panel-alt']}; color: {t['muted']};"
                 f" border: none; border-bottom: 1px solid {t['line']}; padding: 3px 6px;"
                 " font-weight: bold; }"
                 f"QTreeWidget::item:selected {{ background: {t['tint2']}; color: {t['text']}; }}")
        for tree in (self.tree, getattr(self, "deps", None), getattr(self, "details", None)):
            if tree is not None:
                tree.setStyleSheet(style)
        if getattr(self, "note", None) is not None:
            self.note.setStyleSheet(f"color: {t['muted']};")
        if getattr(self, "deps", None) is not None:   # not during construction
            self.refresh(force=True)

    def refresh(self, force=False):
        doc = self.adapter.active_document()
        signature = self._signature_of(doc)
        if not force and signature == self._signature:
            # a picked rollback bar has no host selection to follow: leave it
            if not (self._selected_name() or "").startswith(ROLLBACK):
                self._sync_selection()
            if self._panel_key() != self._panels:
                self._fill_panels()
            return
        self._signature = signature
        self.doc = doc
        selected = self._selected_name()
        self._syncing = True
        try:
            self.tree.clear()
            self._items, self._bodies = {}, {}
            if doc is None:
                self.status.setText("No part open")
                self.deps.clear()
                self.details.clear()
                return
            bodies = core.bodies(doc)
            suppressed = failed = 0
            for body in bodies:
                root = QtWidgets.QTreeWidgetItem(self.tree, [body.Label, "Body", ""])
                root.setData(0, Qt.UserRole, body.Name)
                self._items[body.Name] = root
                tip = getattr(body, "Tip", None)
                if tip is None:
                    self._rollback_item(root, body)
                for row in core.timeline_rows(body):
                    item = self._row_item(root, body, row)
                    suppressed += bool(row["suppressed"])
                    failed += bool(row["failed"])
                    if row["current"]:
                        self._rollback_item(root, body)
                root.setExpanded(True)
            others = core.other_objects(doc)
            if others:
                root = QtWidgets.QTreeWidgetItem(self.tree, ["Other Objects", "", ""])
                root.setData(0, Qt.UserRole, "")
                for obj in others:
                    item = QtWidgets.QTreeWidgetItem(
                        root, [obj.Label, core.type_name(obj),
                               "Failed" if core.has_error(obj) else ""])
                    item.setData(0, Qt.UserRole, obj.Name)
                    self._items[obj.Name] = item
                root.setExpanded(True)
            if not bodies and not others:
                self.tree.addTopLevelItem(QtWidgets.QTreeWidgetItem(
                    ["No body yet: create one to start the history", "", ""]))
            bits = [f"Work part: {doc.Label}"]
            if suppressed:
                bits.append(f"Suppressed: {suppressed}")
            if failed:
                bits.append(f"Failed: {failed}")
            self.status.setText("   ".join(bits))
            self.tree.resizeColumnToContents(0)
            self.tree.resizeColumnToContents(1)
        finally:
            self._syncing = False
        if selected and selected in self._items:
            self._syncing = True
            try:
                self.tree.setCurrentItem(self._items[selected])
            finally:
                self._syncing = False
        self._sync_selection()
        self._fill_panels()

    def _signature_of(self, doc):
        if doc is None:
            return None
        parts = [doc.Name, doc.Label]
        for body in core.bodies(doc):
            tip = getattr(body, "Tip", None)
            parts.append((body.Name, body.Label, tip.Name if tip else None,
                          tuple((r["name"], r["label"], r["status"], r["suppressed"],
                                 r["failed"]) for r in core.timeline_rows(body))))
        parts.append(tuple((o.Name, o.Label) for o in core.other_objects(doc)))
        return repr(parts)

    def _rollback_item(self, root, body):
        item = QtWidgets.QTreeWidgetItem(root, ["Rollback bar", "", "Make Current moves it"])
        item.setData(0, Qt.UserRole, ROLLBACK + body.Name)
        # selectable, or Qt never starts a drag on it
        item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
        accent = QtGui.QColor(theme.TOKENS["accent"])
        for col in range(3):
            item.setBackground(col, QtGui.QBrush(QtGui.QColor(theme.TOKENS["tint2"])))
            item.setForeground(col, QtGui.QBrush(accent))
        f = item.font(0)
        f.setBold(True)
        item.setFont(0, f)
        item.setToolTip(0, "Features below the bar are rolled back. Drag the bar onto a "
                           "feature, or MB3 a feature and choose Make Current.")
        return item

    def _row_item(self, root, body, row):
        status_text = {"current": "● Current", "failed": "Failed",
                       "suppressed": "Suppressed", "rolled-back": "Rolled back",
                       "": ""}[row["status"]]
        if row["current"] and row["suppressed"]:
            status_text = "● Current, suppressed"
        if row["current"] and row["failed"]:
            status_text = "● Current, failed"
        item = QtWidgets.QTreeWidgetItem(root, [row["label"], row["type"], status_text])
        item.setData(0, Qt.UserRole, row["name"])
        self._items[row["name"]] = item
        self._bodies[row["name"]] = body.Name
        obj = self.doc.getObject(row["name"]) if self.doc is not None else None
        icon = self.adapter.icon_for(obj) if obj is not None else None
        if icon is not None and not icon.isNull():
            item.setIcon(0, icon)
        if row["suppressed"]:
            f = item.font(0)
            f.setStrikeOut(True)
            item.setFont(0, f)
            item.setForeground(0, QtGui.QBrush(QtGui.QColor(GREY)))
            item.setToolTip(0, "Suppressed (MB3: Unsuppress)"
                            + (f"; driven by {row['suppression_binding']}"
                               if row["suppression_binding"] else ""))
        if row["failed"]:
            item.setForeground(0, QtGui.QBrush(QtGui.QColor(RED)))
            item.setForeground(2, QtGui.QBrush(QtGui.QColor(RED)))
            item.setToolTip(0, f"Error: {row['error'] or 'the feature failed to update'}")
        if row["rolled_back"]:
            item.setForeground(0, QtGui.QBrush(QtGui.QColor(GREY)))
            item.setToolTip(0, "Below the rollback bar (MB3: Make Current)")
        if row["current"]:
            f = item.font(0)
            f.setBold(True)
            item.setFont(0, f)
        return item

    # ------------------------------------------------------------ selection
    def _selected_name(self):
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _tree_selected(self):
        if self._syncing or self.doc is None:
            return
        name = self._selected_name()
        self._refused = None
        if name and not name.startswith(ROLLBACK):
            refusal = self._selection_refusal(name)
            if refusal:
                # The Type Filter (or the collecting command) refuses this row too, as it refuses
                # the same pick in the graphics window: say why on the cue line and pick nothing.
                # The row stays current, so its MB3 menu (Suppress, Rename, Delete) is still there.
                self.status.setText(refusal)
                self._refused = (name, self._host_names())
                self._fill_panels()
                return
            self.adapter.select(self.doc, name)
        self._fill_panels()

    def _selection_refusal(self, name):
        """Why selecting navigator row name is refused (Type Filter / scope / the open command's
        collector), or ''. The adapter judges; one without a selection gate refuses nothing."""
        judge = getattr(self.adapter, "selection_refusal", None)
        return judge(self.doc, name) if judge is not None else ""

    def _host_selection_changed(self):
        QtCore.QTimer.singleShot(0, self._sync_selection)

    def _host_names(self):
        try:
            return tuple(self.adapter.selected_names(self.doc))
        except Exception:
            return None

    def _sync_selection(self):
        if self.doc is None or self._syncing:
            return
        names = self._host_names()
        if names is None:
            return
        if self._refused == (self._selected_name(), names):
            return                                  # nothing new picked since that row was refused
        name = next((n for n in names if n in self._items), None)
        if name and self._selected_name() != name:
            self._syncing = True
            try:
                self.tree.setCurrentItem(self._items[name])
            finally:
                self._syncing = False
            self._fill_panels()

    def _selected_obj(self):
        name = self._selected_name()
        if not name or name.startswith(ROLLBACK) or self.doc is None:
            return None
        return self.doc.getObject(name)

    def _body_of_selected(self):
        name = self._selected_name()
        body_name = self._bodies.get(name)
        if body_name and self.doc is not None:
            return self.doc.getObject(body_name)
        obj = self._selected_obj()
        return obj if obj is not None and core.kind_of(obj) == "body" else None

    # ------------------------------------------------------------ panels
    def _panel_key(self):
        """What Dependencies and Details show, so a changed value redraws them."""
        obj = self._selected_obj()
        if obj is None:
            return None
        return repr((obj.Name, core.detail_rows(obj), core.dependencies(obj)))

    def _fill_panels(self):
        self._panels = self._panel_key()
        obj = self._selected_obj()
        self.deps.clear()
        self.details.clear()
        if obj is None:
            self.deps.addTopLevelItem(QtWidgets.QTreeWidgetItem(["Select a feature"]))
            self.details.addTopLevelItem(QtWidgets.QTreeWidgetItem(["Select a feature"]))
            return
        parents, children = core.dependencies(obj)
        root = QtWidgets.QTreeWidgetItem(self.deps, [obj.Label, core.type_name(obj)])
        root.setData(0, Qt.UserRole, obj.Name)
        for title, rows in (("Parents", parents), ("Children", children)):
            group = QtWidgets.QTreeWidgetItem(root, [f"{title} ({len(rows)})", ""])
            for row in rows:
                item = QtWidgets.QTreeWidgetItem(group, [row["label"], row["type"]])
                item.setData(0, Qt.UserRole, row["name"])
            group.setExpanded(True)
        root.setExpanded(True)
        for param, value, expr in core.detail_rows(obj):
            self.details.addTopLevelItem(QtWidgets.QTreeWidgetItem([param, value, expr]))
        if not self.details.topLevelItemCount():
            self.details.addTopLevelItem(QtWidgets.QTreeWidgetItem(["No parameters"]))
        self.deps.resizeColumnToContents(0)
        self.details.resizeColumnToContents(0)

    def _dep_double_clicked(self, item, _col=0):
        name = item.data(0, Qt.UserRole)
        if name and self.doc is not None:
            refusal = self._selection_refusal(name)
            if refusal:
                self.status.setText(refusal)
                return
            self.adapter.select(self.doc, name)
            if name in self._items:
                self.tree.setCurrentItem(self._items[name])

    # ------------------------------------------------------------ actions
    def _double_clicked(self, item, _col=0):
        name = item.data(0, Qt.UserRole)
        if not name or name.startswith(ROLLBACK) or self.doc is None:
            return
        obj = self.doc.getObject(name)
        if obj is not None and core.kind_of(obj) in ("feature", "sketch", "datum"):
            self.adapter.edit_parameters(self.doc, name)

    def handle_drop(self, moved, target, after):
        """Drag-reorder a feature, or drag the rollback bar onto a feature."""
        if self.doc is None or not moved or not target:
            return False, "nothing to move"
        if moved.startswith(ROLLBACK):
            body = self.doc.getObject(moved[len(ROLLBACK):])
            feature = self.doc.getObject(target)
            if body is None or feature is None or core.kind_of(feature) != "feature":
                return False, "drop the rollback bar on a feature"
            ok, problems = core.make_current(self.doc, body, feature)
            self.refresh(force=True)
            return ok, "; ".join(problems)
        body_name = self._bodies.get(moved)
        if body_name is None or self._bodies.get(target) != body_name:
            return False, "features reorder within their own Body"
        body = self.doc.getObject(body_name)
        order, problem = core.plan_move(core.timeline_rows(body), moved, target, after)
        if order is None:
            if problem:
                self.status.setText(problem)
            return False, problem
        ok, problems = core.apply_reorder(self.doc, body, order)
        if not ok:
            self.status.setText("; ".join(problems))
        self.refresh(force=True)
        return ok, "; ".join(problems)

    def make_current_selected(self):
        body, obj = self._body_of_selected(), self._selected_obj()
        if body is None or obj is None or core.kind_of(obj) != "feature":
            return False
        ok, problems = core.make_current(self.doc, body, obj)
        if not ok:
            self.status.setText("; ".join(problems))
        self.refresh(force=True)
        return ok

    def edit_with_rollback_selected(self):
        body, obj = self._body_of_selected(), self._selected_obj()
        if body is None or obj is None or core.kind_of(obj) != "feature":
            return False
        ok, problems = core.begin_edit_with_rollback(self.doc, body, obj)
        if not ok:
            self.status.setText("; ".join(problems))
            return False
        self.refresh(force=True)
        self.status.setText(f"Rolled back to {obj.Label}; use Restore Rollback Tip when done")
        self.adapter.edit_parameters(self.doc, obj.Name)
        return True

    def restore_rollback_selected(self):
        body = self._body_of_selected()
        if body is None and self.doc is not None:
            bs = core.bodies(self.doc)
            body = bs[0] if bs else None
        if body is None:
            return False
        ok, problems = core.finish_edit_with_rollback(self.doc, body)
        if not ok:
            self.status.setText("; ".join(problems))
        else:
            self.status.setText(f"Restored {body.Label} to final Tip")
        self.refresh(force=True)
        return ok

    def toggle_suppress_selected(self):
        obj = self._selected_obj()
        if obj is None:
            return False
        ok, problems = core.toggle_suppress(self.doc, obj)
        if not ok:
            self.status.setText("; ".join(problems))
        self.refresh(force=True)
        return ok

    def rename_selected(self):
        obj = self._selected_obj()
        if obj is None:
            return False
        text, accepted = self.adapter.prompt_rename(obj.Label)
        if not accepted:
            return False
        ok, problems = core.rename(self.doc, obj, text)
        if not ok:
            self.status.setText("; ".join(problems))
        self.refresh(force=True)
        return ok

    def delete_selected(self):
        body, obj = self._body_of_selected(), self._selected_obj()
        if body is None or obj is None or core.kind_of(obj) != "feature":
            return False
        dependents = core.delete_dependents(body, obj)
        text = f"Delete {obj.Label}? Its sketch is kept."
        if dependents:
            text += ("\n\nThese objects depend on it and may fail:\n"
                     + "\n".join(f"  {d['label']} ({d['type']})" for d in dependents))
        if not self.adapter.confirm("Delete Feature", text):
            return False
        ok, problems = core.delete_feature(self.doc, body, obj)
        if problems:
            self.status.setText("; ".join(problems))
        self.refresh(force=True)
        return ok

    def context_actions(self):
        """[(label, enabled, reason, callable)] for the selected row (MB3 menu)."""
        obj, body = self._selected_obj(), self._body_of_selected()
        if obj is None:
            return []
        kind = core.kind_of(obj)
        actions = []
        editable = kind in ("feature", "sketch", "datum")
        actions.append(("Edit Parameters", editable,
                        "" if editable else "only features, sketches and datums edit here",
                        lambda: self.adapter.edit_parameters(self.doc, obj.Name)))
        if kind == "feature":
            tip = getattr(body, "Tip", None) if body is not None else None
            actions.append(("Edit with Rollback", tip is not obj,
                            "already at the current feature" if tip is obj else "",
                            self.edit_with_rollback_selected))
            if core.rollback_pending(self.doc, body):
                actions.append(("Restore Rollback Tip", True, "", self.restore_rollback_selected))
            binding = core.suppression_binding(obj)
            label = "Unsuppress" if core.is_suppressed(obj) else "Suppress"
            actions.append((label, binding is None,
                            f"driven by expression {binding}" if binding else "",
                            self.toggle_suppress_selected))
            actions.append(("Make Current", tip is not obj,
                            "already the current feature" if tip is obj else "",
                            self.make_current_selected))
        actions.append(("Rename", True, "", self.rename_selected))
        if kind == "feature":
            actions.append(("Delete…", True, "", self.delete_selected))
        return actions

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is not None:
            self.tree.setCurrentItem(item)
        actions = self.context_actions()
        if not actions:
            return
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        for label, enabled, reason, run in actions:
            act = menu.addAction(label)
            act.setEnabled(enabled)
            if reason:
                act.setToolTip(reason)
            act.triggered.connect(lambda _checked=False, r=run: r())
        exec_menu(menu, self.tree.viewport().mapToGlobal(pos))
