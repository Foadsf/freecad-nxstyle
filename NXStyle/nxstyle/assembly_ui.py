# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly Navigator + Constraint Navigator.

Tranche 6. One Resource Bar dock with NX's two assembly panels: the Assembly
Navigator (components with Quantity, computed DOF, suppressed/work/displayed
indication, occurrence attributes; MB3 Make Work Part / Open Part / Suppress /
Replace Component / Pattern Component) and the Constraint Navigator
(constraints by NX name with satisfied/conflicting/redundant/suppressed/
broken status and reasons; click highlights the constraint and its
components; MB3 Suppress/Delete/Edit). DOF is labelled computed: the host
solver exposes none, and its success return is not trusted (assembly_core).

Decisions are assembly_core's, host writes are assembly_host's; the adapter is
injectable for the Qt tests. The dialogs are assembly_constraint_ui and
assembly_ops_ui.
"""

from . import assembly_core as core, config, theme
from .qt import Qt, QtCore, QtWidgets, exec_dialog, exec_menu

RED = "#C62828"
AMBER = "#8A5A00"
GREY = "#8A9199"
GREEN = "#1B7F3A"
STATUS_TEXT = {"satisfied": "Satisfied", "conflicting": "Conflicting",
               "redundant": "Redundant", "suppressed": "Suppressed",
               "broken": "Broken link", "unknown": "Unknown"}
STATUS_COLOR = {"satisfied": GREEN, "conflicting": RED, "redundant": AMBER,
                "suppressed": GREY, "broken": RED, "unknown": GREY}


def _style_tree(tree):
    t = theme.TOKENS
    tree.setStyleSheet(
        f"QTreeWidget {{ background: {t['panel']}; color: {t['text']}; border: none; }}"
        f"QHeaderView::section {{ background: {t['panel-alt']}; color: {t['muted']};"
        f" border: none; border-bottom: 1px solid {t['line']}; padding: 3px 6px;"
        " font-weight: bold; }"
        f"QTreeWidget::item:selected {{ background: {t['tint2']}; color: {t['text']}; }}")


class _HostAdapter:
    """The real FreeCAD host behind the navigator (tests inject a fake)."""

    def __init__(self):
        self.work_part = None

    def _doc_asm(self):
        import FreeCAD as App
        from . import assembly_host as host
        doc = App.ActiveDocument
        return doc, host.active_assembly(doc) if doc is not None else None

    def diagnose(self):
        from . import assembly_host as host
        doc, asm = self._doc_asm()
        if doc is None or asm is None:
            return None
        data = host.diagnose(doc, asm)
        data["displayed_part"] = doc.Label
        data["work_part"] = getattr(asm, "NXWorkPart", None) or self.work_part
        data["assembly_label"] = asm.Label
        return data

    def select(self, names):
        import FreeCAD as App
        import FreeCADGui as Gui
        doc = App.ActiveDocument
        Gui.Selection.clearSelection()
        for name in names or []:
            if doc is not None and doc.getObject(name) is not None:
                Gui.Selection.addSelection(doc.Name, name)

    def selected_names(self):
        import FreeCADGui as Gui
        return [s.ObjectName for s in Gui.Selection.getSelectionEx("", 0)]

    def _obj(self, name):
        doc, _asm = self._doc_asm()
        return doc, doc.getObject(name) if doc is not None else None

    def suppress_constraint(self, name, on):
        from . import assembly_host as host
        doc, joint = self._obj(name)
        return host.set_joint_suppressed(doc, joint, on)

    def delete_constraint(self, name):
        from . import assembly_host as host
        doc, joint = self._obj(name)
        return host.delete_joint(doc, joint)

    def edit_constraint(self, name, value):
        from . import assembly_host as host
        doc, joint = self._obj(name)
        if host.joint_type(joint) == "Angle":
            return host.edit_joint(doc, joint, angle=value)
        return host.edit_joint(doc, joint, distance=value)

    def suppress_component(self, name, on):
        from . import assembly_host as host
        doc, comp = self._obj(name)
        return host.set_component_suppressed(doc, comp, on)

    def make_work_part(self, name):
        doc, asm = self._doc_asm()
        comp = doc.getObject(name) if doc is not None else None
        if comp is None:
            return False, ["component is gone"]
        self.work_part = name
        if "NXWorkPart" not in (asm.PropertiesList or []):
            asm.addProperty("App::PropertyString", "NXWorkPart", "Assembly",
                            "NX work part (the component being edited in context)")
        asm.NXWorkPart = name
        self.select([name])
        return True, [f"Work part: {comp.Label} (displayed part stays {doc.Label})"]

    def open_part(self, name):
        import FreeCADGui as Gui
        _doc, comp = self._obj(name)
        linked = getattr(comp, "LinkedObject", None) if comp is not None else None
        if linked is None:
            return False, ["this component has no linked part document to open"]
        Gui.setActiveDocument(linked.Document.Name)
        return True, [f"Opened {linked.Document.Label}"]

    def pattern_component(self, name):
        from . import assembly_constraint_ui
        return self._panel(assembly_constraint_ui.pattern_component, name)

    def replace_component(self, name):
        from . import assembly_ops_ui
        return self._panel(assembly_ops_ui.replace_component, name)

    def reference_set(self, name):
        from . import assembly_ops_ui
        return self._panel(assembly_ops_ui.reference_set, name)

    def _panel(self, start, name):
        _doc, comp = self._obj(name)
        if comp is None:
            return False, ["component is gone"]
        return (True, []) if start(comp) is not None else (False, ["finish the open dialog first"])

    def confirm(self, title, text):
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, title, text,
                                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No)
        return exec_dialog(box) == QtWidgets.QMessageBox.Yes

    def prompt_value(self, title, label, value):
        return QtWidgets.QInputDialog.getDouble(None, title, label, value, -1e6, 1e6, 3)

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


class AssemblyNavigator(QtWidgets.QWidget):
    """Assembly Navigator + Constraint Navigator dock content."""

    def __init__(self, parent=None, adapter=None):
        super().__init__(parent)
        self.setObjectName("NXAssemblyNavigator")
        self.adapter = adapter or _HostAdapter()
        self.data = None
        self._signature = None
        self._syncing = False
        self._comp_items = {}
        self._constraint_items = {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.status = QtWidgets.QLabel(self)
        self.status.setObjectName("nxAsmStatus")
        self.status.setWordWrap(True)
        self.status.setContentsMargins(6, 3, 6, 3)
        lay.addWidget(self.status)
        self.split = QtWidgets.QSplitter(Qt.Vertical, self)
        self.split.setChildrenCollapsible(False)
        # The trees and panels scroll in a short window: their minimum height would otherwise be the whole
        # window's, so the ribbon could neither fit nor minimise at 1366x768.
        scroll = QtWidgets.QScrollArea(self)
        scroll.setObjectName("nxAsmScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(self.split)
        lay.addWidget(scroll, 1)

        self.comp_tree = QtWidgets.QTreeWidget(self)
        self.comp_tree.setObjectName("nxAssemblyTree")
        self.comp_tree.setHeaderLabels(
            ["Component", "Qty", "DOF (computed)", "Status"])
        self.comp_tree.setRootIsDecorated(False)
        self.comp_tree.setMinimumHeight(110)
        self.comp_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.comp_tree.customContextMenuRequested.connect(
            lambda pos: self._menu(self.comp_tree, pos, self.component_actions))
        self.comp_tree.itemSelectionChanged.connect(self._component_selected)
        _style_tree(self.comp_tree)
        self.split.addWidget(self._titled("Assembly Navigator", self.comp_tree))

        self.constraint_tree = QtWidgets.QTreeWidget(self)
        self.constraint_tree.setObjectName("nxConstraintTree")
        self.constraint_tree.setHeaderLabels(
            ["Constraint", "Type", "Status", "Components"])
        self.constraint_tree.setRootIsDecorated(False)
        self.constraint_tree.setMinimumHeight(110)
        self.constraint_tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.constraint_tree.customContextMenuRequested.connect(
            lambda pos: self._menu(self.constraint_tree, pos, self.constraint_actions))
        self.constraint_tree.itemSelectionChanged.connect(self._constraint_selected)
        _style_tree(self.constraint_tree)
        self.split.addWidget(self._titled("Constraint Navigator", self.constraint_tree))

        self.diagnostics = QtWidgets.QLabel(self)
        self.diagnostics.setObjectName("nxAsmDiagnostics")
        self.diagnostics.setWordWrap(True)
        self.diagnostics.setContentsMargins(6, 3, 6, 3)
        self.diagnostics.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        diag_scroll = QtWidgets.QScrollArea(self)
        diag_scroll.setWidgetResizable(True)
        diag_scroll.setWidget(self.diagnostics)
        diag_scroll.setMinimumHeight(64)
        self.split.addWidget(self._titled("Diagnostics", diag_scroll))

        note = self.note = QtWidgets.QLabel(core.not_offered_note(), self)
        note.setObjectName("nxAsmNotOffered")
        note.setWordWrap(True)
        note.setContentsMargins(6, 3, 6, 3)
        note.setStyleSheet(f"color: {theme.TOKENS['muted']};")
        from .navigator_ui import _Section
        self.note_section = _Section("Not Offered", note, self, open_=False)
        self.split.addWidget(self.note_section)
        self.split.setStretchFactor(0, 2)
        self.split.setStretchFactor(1, 2)
        self.split.setStretchFactor(2, 1)

        self._observer = None
        try:
            self._observer = self.adapter.observe(self._host_selection_changed)
        except Exception:
            self._observer = None
        self.destroyed.connect(lambda *_: self.adapter.unobserve(self._observer)
                               if self._observer is not None else None)
        self.refresh()

    def restyle(self):
        """Re-apply the theme colours (light/dark switch reaches the navigator)."""
        _style_tree(self.comp_tree)
        _style_tree(self.constraint_tree)
        for header in getattr(self, "_headers", []):
            header.setStyleSheet(
                f"background: {theme.TOKENS['strip']}; color: {theme.TOKENS['text']};"
                " font-weight: bold;")
        if getattr(self, "note", None) is not None:
            self.note.setStyleSheet(f"color: {theme.TOKENS['muted']};")
        self.refresh()

    def _titled(self, title, widget):
        holder = QtWidgets.QWidget(self)
        lay = QtWidgets.QVBoxLayout(holder)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        header = QtWidgets.QLabel(title, holder)
        self._headers = getattr(self, "_headers", []) + [header]
        header.setContentsMargins(6, 3, 6, 3)
        header.setStyleSheet(
            f"background: {theme.TOKENS['strip']}; color: {theme.TOKENS['text']};"
            " font-weight: bold;")
        lay.addWidget(header)
        lay.addWidget(widget, 1)
        return holder

    # ------------------------------------------------------------ building
    def refresh(self):
        """Rebuild only when the assembly changed: the shell calls this every
        300 ms, and a rebuild loses the selection, scroll and messages."""
        data = self.adapter.diagnose()
        signature = repr(data)
        if signature == self._signature:
            return
        self._signature = signature
        self.data = data
        trees = (self.comp_tree, self.constraint_tree)
        kept = [(self._selected(tree), tree.verticalScrollBar().value())
                for tree in trees]
        self._syncing = True
        try:
            self.comp_tree.clear()
            self.constraint_tree.clear()
            self._comp_items, self._constraint_items = {}, {}
            if not self.data:
                self.status.setText("No assembly open: create or open an assembly "
                                    "to see its components and constraints")
                self.diagnostics.setText("")
                return
            work = self.data.get("work_part")
            for row in self.data["components"]:
                marks = []
                if row["name"] == work:
                    marks.append("work part")
                if row["suppressed"]:
                    marks.append("suppressed")
                if row["patterned"]:
                    marks.append(f"pattern x{row['instances']}")
                if row.get("reference_set"):
                    marks.append(f"set: {row['reference_set']}")
                if row.get("occurrence"):
                    marks.append(", ".join(f"{k[12:]}: {v}" for k, v
                                           in row["occurrence"].items() if v))
                item = QtWidgets.QTreeWidgetItem(self.comp_tree, [
                    row["label"], str(row["quantity"]),
                    core.dof_text(row["dof"]), "; ".join(marks)])
                item.setData(0, Qt.UserRole, row["name"])
                item.setToolTip(0, f"{row['source_label']} ({row['type_id']})"
                                + ("; work part" if row["name"] == work else ""))
                if row["suppressed"]:
                    font = item.font(0)
                    font.setStrikeOut(True)
                    item.setFont(0, font)
                    item.setForeground(0, QtGuiBrush(GREY))
                if row["name"] == work:
                    font = item.font(0)
                    font.setBold(True)
                    item.setFont(0, font)
                self._comp_items[row["name"]] = item
            problems = []
            for row in self.data["constraints"]:
                item = QtWidgets.QTreeWidgetItem(self.constraint_tree, [
                    row["label"], row["nx_name"], STATUS_TEXT[row["status"]],
                    ", ".join(row["component_labels"])])
                item.setData(0, Qt.UserRole, row["name"])
                item.setForeground(2, QtGuiBrush(STATUS_COLOR[row["status"]]))
                if row["status"] == "suppressed":
                    font = item.font(0)
                    font.setStrikeOut(True)
                    item.setFont(0, font)
                if row["reason"]:
                    item.setToolTip(0, row["reason"])
                if row["status"] in ("conflicting", "redundant", "broken"):
                    problems.append(f"{row['label']}: {STATUS_TEXT[row['status']]}"
                                    + (f" — {row['reason']}" if row["reason"] else ""))
                self._constraint_items[row["name"]] = item
            free = [r["label"] for r in self.data["components"] if r["dof"]]
            self.status.setText(
                f"Displayed part: {self.data.get('displayed_part', '')}"
                + (f"   Work part: {self._label_of(work)}" if work else "")
                + f"   Components: {len(self.data['components'])}"
                f"   Constraints: {len(self.data['constraints'])}")
            self.diagnostics.setText(
                ("Problems:\n" + "\n".join(problems) + "\n" if problems else
                 "No conflicting, redundant or broken constraints.\n")
                + ("Still free to move: " + ", ".join(free) if free
                   else "Every component is fully constrained (computed)."))
            for tree in (self.comp_tree, self.constraint_tree):
                for col in range(tree.columnCount()):
                    tree.resizeColumnToContents(col)
            for tree, items, (name, scroll) in zip(
                    trees, (self._comp_items, self._constraint_items), kept):
                if name in items:
                    tree.setCurrentItem(items[name])
                tree.verticalScrollBar().setValue(scroll)
        finally:
            self._syncing = False

    def _label_of(self, name):
        for row in (self.data or {}).get("components", []):
            if row["name"] == name:
                return row["label"]
        return name or ""

    # ------------------------------------------------------------ selection
    def _component_selected(self):
        if self._syncing:
            return
        item = self.comp_tree.currentItem()
        if item is not None:
            self.adapter.select([item.data(0, Qt.UserRole)])

    def _constraint_selected(self):
        """Click a constraint: highlight it and its components."""
        if self._syncing or not self.data:
            return
        item = self.constraint_tree.currentItem()
        if item is None:
            return
        name = item.data(0, Qt.UserRole)
        row = next((r for r in self.data["constraints"] if r["name"] == name), None)
        if row is not None:
            self.adapter.select([name] + [c for c in row["components"] if c])
            if row["reason"]:
                self.diagnostics.setText(f"{row['label']}: {row['reason']}")

    def _host_selection_changed(self):
        QtCore.QTimer.singleShot(0, self._sync_selection)

    def _sync_selection(self):
        if self._syncing:
            return
        try:
            names = self.adapter.selected_names()
        except Exception:
            return
        for name in names:
            item = self._comp_items.get(name) or self._constraint_items.get(name)
            if item is not None:
                tree = self.comp_tree if name in self._comp_items \
                    else self.constraint_tree
                if tree.currentItem() is not item:
                    self._syncing = True
                    try:
                        tree.setCurrentItem(item)
                    finally:
                        self._syncing = False
                return

    # ------------------------------------------------------------ actions
    def _selected(self, tree):
        item = tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _row(self, rows, name):
        return next((r for r in rows if r["name"] == name), None)

    def component_actions(self):
        name = self._selected(self.comp_tree)
        row = self._row((self.data or {}).get("components", []), name)
        if row is None:
            return []
        actions = [
            ("Make Work Part", True, "", lambda: self._run(
                self.adapter.make_work_part(name))),
            ("Open Part", True, "", lambda: self._run(
                self.adapter.open_part(name))),
            ("Unsuppress" if row["suppressed"] else "Suppress", True, "",
             lambda: self._run(self.adapter.suppress_component(
                 name, not row["suppressed"]))),
            ("Replace Component…", True, "", lambda: self._run(
                self.adapter.replace_component(name))),
            ("Replace Reference Set…", True, "", lambda: self._run(
                self.adapter.reference_set(name))),
            ("Pattern Component…", True, "", lambda: self._pattern(name)),
        ]
        return actions

    def constraint_actions(self):
        name = self._selected(self.constraint_tree)
        row = self._row((self.data or {}).get("constraints", []), name)
        if row is None:
            return []
        grounded = row["host_type"] == "Grounded"
        editable = row["host_type"] in ("Distance", "Angle")
        return [
            ("Edit…", editable,
             "" if editable else f"{row['nx_name']} has no value to edit here",
             lambda: self._edit_constraint(row)),
            ("Unsuppress" if row["suppressed"] else "Suppress", not grounded,
             "a Fix cannot be suppressed on this host; delete it instead"
             if grounded else "",
             lambda: self._run(self.adapter.suppress_constraint(
                 name, not row["suppressed"]))),
            ("Delete…", True, "", lambda: self._delete_constraint(row)),
        ]

    def _run(self, result):
        ok, problems = result
        self.refresh()
        if problems:
            self.status.setText("; ".join(problems))
        return ok

    def _edit_constraint(self, row):
        value = row["angle"] if row["host_type"] == "Angle" else row["distance"]
        unit = "degrees" if row["host_type"] == "Angle" else "mm"
        new, ok = self.adapter.prompt_value(
            f"Edit {row['nx_name']}", f"Value ({unit}):", value or 0.0)
        if ok:
            self._run(self.adapter.edit_constraint(row["name"], new))

    def _delete_constraint(self, row):
        if self.adapter.confirm("Delete Constraint",
                                f"Delete {row['label']} ({row['nx_name']})?"):
            self._run(self.adapter.delete_constraint(row["name"]))

    def _pattern(self, name):
        starter = getattr(self.adapter, "pattern_component", None)
        if starter is not None:
            self._run(starter(name))

    def _menu(self, tree, pos, actions_fn):
        item = tree.itemAt(pos)
        if item is not None:
            tree.setCurrentItem(item)
        actions = actions_fn()
        if not actions:
            return
        menu = QtWidgets.QMenu(self)
        for label, enabled, reason, run in actions:
            act = menu.addAction(label)
            act.setEnabled(enabled)
            if reason:
                act.setToolTip(reason)
            act.triggered.connect(lambda _c=False, r=run: r())
        exec_menu(menu, tree.viewport().mapToGlobal(pos))


def QtGuiBrush(hex_color):
    from .qt import QtGui
    return QtGui.QBrush(QtGui.QColor(hex_color))


# ------------------------------------------------------------------ command
class _Command:
    MENU = ""
    TIP = ""
    ICON = "assembly_navigator.svg"

    def GetResources(self):
        return {"MenuText": self.MENU, "ToolTip": self.TIP,
                "Pixmap": config.resource("icons", self.ICON)}

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None


class AssemblyNavigatorCommand(_Command):
    MENU = "Assembly Navigator"
    TIP = ("Assembly and Constraint Navigators: components with quantity and "
           "computed DOF, constraints with satisfied/conflicting/redundant "
           "status")

    def Activated(self):
        from . import shell
        instance = shell.instance()
        if instance is not None and getattr(instance, "assembly_navigator_dock",
                                            None) is not None:
            dock = instance.assembly_navigator_dock
            instance._assembly_nav_front = True
            dock.show()
            dock.raise_()
            instance.assembly_navigator.refresh()


COMMANDS = {
    "NXStyle_AssemblyNavigator": AssemblyNavigatorCommand(),
}
