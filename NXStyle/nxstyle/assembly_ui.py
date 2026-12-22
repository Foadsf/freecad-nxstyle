# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly Navigator + Constraint Navigator and the assembly dialogs.

Tranche 6. One Resource Bar dock with NX's two assembly panels: the Assembly
Navigator (components with Quantity, computed DOF, suppressed/work/displayed
indication, occurrence attributes; MB3 Make Work Part / Open Part / Suppress /
Replace Component / Pattern Component) and the Constraint Navigator
(constraints by NX name with satisfied/conflicting/redundant/suppressed/
broken status and reasons; click highlights the constraint and its
components; MB3 Suppress/Delete/Edit). DOF is labelled computed: the host
solver exposes none, and its success return is not trusted (assembly_core).

Dialogs: Pattern Component (linear/circular, associative), Touch/Align, Fit
and Center (inference from the picked faces), WAVE Geometry Linker (geometry
type + update behaviour + broken links), Exploded View (distance field,
tracelines, apply/restore, drawing). Block UI sections, theme colours,
original icons/wording only. Decisions are assembly_core's, host writes are
assembly_host's; the adapter is injectable for the Qt tests.
"""

from . import assembly_core as core, config, theme
from .block_ui import BlockSection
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
        doc, asm = self._doc_asm()
        comp = doc.getObject(name) if doc is not None else None
        if comp is None:
            return False, ["component is gone"]
        return _pattern_dialog(doc, asm, comp)

    def replace_component(self, name):
        """Replace with another open part, chosen in a list dialog."""
        import FreeCAD as App
        from . import assembly_host as host
        doc, comp = self._obj(name)
        candidates = []
        for other in App.listDocuments().values():
            for obj in other.Objects:
                if obj is comp or obj.TypeId.startswith("Assembly::"):
                    continue
                if getattr(obj, "Shape", None) is not None:
                    candidates.append(obj)
        if not candidates:
            return False, ["no other part is open to replace with"]
        labels = [f"{o.Document.Label} / {o.Label}" for o in candidates]
        text, ok = QtWidgets.QInputDialog.getItem(
            None, "Replace Component", "New part:", labels, 0, False)
        if not ok:
            return False, []
        return host.replace_component(doc, comp, candidates[labels.index(text)])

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


# ------------------------------------------------------------------ dialogs
class _Dialog(QtWidgets.QDialog):
    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setObjectName("nx" + "".join(c for c in title if c.isalnum()))
        self._lay = QtWidgets.QVBoxLayout(self)
        self.problem = QtWidgets.QLabel(self)
        self.problem.setWordWrap(True)
        self.problem.setStyleSheet(f"color: {RED};")
        self.buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

    def add_section(self, title):
        section = BlockSection(title, self)
        self._lay.addWidget(section)
        return section

    def finish(self, note=""):
        if note:
            label = QtWidgets.QLabel(note, self)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {theme.TOKENS['muted']};")
            self._lay.addWidget(label)
        self._lay.addWidget(self.problem)
        self._lay.addWidget(self.buttons)

    def set_problems(self, problems):
        self.problem.setText("\n".join(problems))
        ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        if ok is not None:
            ok.setEnabled(not problems)


def _spin(name, value, lo=-1e6, hi=1e6, suffix=" mm"):
    spin = QtWidgets.QDoubleSpinBox()
    spin.setObjectName(name)
    spin.setRange(lo, hi)
    spin.setDecimals(3)
    spin.setSuffix(suffix)
    spin.setValue(value)
    return spin


def _vec_fields(prefix, values):
    fields = [_spin(f"{prefix}{axis}", v, suffix="") for axis, v in zip("XYZ", values)]
    holder = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(holder)
    lay.setContentsMargins(0, 0, 0, 0)
    for field in fields:
        lay.addWidget(field)
    return holder, fields


class PatternComponentDialog(_Dialog):
    """NX Pattern Component: linear/circular, count + pitch, associative."""

    def __init__(self, component_label="", params=None, parent=None):
        super().__init__("Pattern Component", parent)
        p = dict(core.PATTERN_DEFAULTS, **(params or {}))
        section = self.add_section("Layout")
        self.layout_combo = QtWidgets.QComboBox(self)
        self.layout_combo.setObjectName("nxPatternComponentLayout")
        for key, text in core.PATTERN_LAYOUTS:
            self.layout_combo.addItem(text, key)
        self.layout_combo.setCurrentIndex(
            max(self.layout_combo.findData(p["layout"]), 0))
        section.add_row("Layout", self.layout_combo)
        section.add_row("Component", QtWidgets.QLabel(component_label or "(selected)"))
        section = self.add_section("Dimensions")
        self.count = QtWidgets.QSpinBox(self)
        self.count.setObjectName("nxPatternComponentCount")
        self.count.setRange(2, 999)
        self.count.setValue(int(p["count"]))
        section.add_row("Count", self.count)
        self.pitch = _spin("nxPatternComponentPitch", p["pitch"])
        section.add_row("Pitch", self.pitch)
        holder, self.direction = _vec_fields("nxPatternDirection", p["direction"])
        section.add_row("Direction", holder)
        self.angle_pitch = _spin("nxPatternComponentAnglePitch", p["angle_pitch"],
                                 suffix=" deg")
        section.add_row("Pitch Angle", self.angle_pitch)
        holder, self.axis = _vec_fields("nxPatternAxis", p["axis"])
        section.add_row("Axis", holder)
        holder, self.center = _vec_fields("nxPatternCenter", p["center"])
        section.add_row("Centre", holder)
        self.finish("Instances are a link array of the component; editing the "
                    "pattern re-places them. Patterning a pattern and following "
                    "a feature pattern are not offered.")
        for widget in (self.layout_combo, self.count, self.pitch, self.angle_pitch,
                       *self.direction, *self.axis, *self.center):
            signal = getattr(widget, "valueChanged", None) \
                or getattr(widget, "currentIndexChanged", None)
            if signal is not None:
                signal.connect(lambda *_: self._validate())
        self._validate()

    def values(self):
        return {"layout": self.layout_combo.currentData(),
                "count": int(self.count.value()), "pitch": self.pitch.value(),
                "direction": tuple(f.value() for f in self.direction),
                "angle_pitch": self.angle_pitch.value(),
                "axis": tuple(f.value() for f in self.axis),
                "center": tuple(f.value() for f in self.center)}

    def _validate(self):
        self.set_problems(core.validate_pattern(self.values()))


class ConstraintDialog(_Dialog):
    """Touch/Align, Fit or Center from the picked faces (inference shown)."""

    TITLES = {"touch": "Touch/Align", "fit": "Fit", "center": "Center"}
    NEEDS = {"touch": 2, "fit": 2, "center": 3}
    HINTS = {
        "touch": "Pick two planar faces. Opposite normals Touch, the same "
                 "normal Aligns; the host joint removes the normal separation "
                 "only, so add Parallel to remove the tilts.",
        "fit": "Pick the pin's cylindrical face and the hole's cylindrical "
               "face. Fit centres the axes (Align Axes); with seat faces it "
               "also seats them, leaving spin only.",
        "center": "Pick the component face to centre, then the two parallel "
                  "boundary faces. Center is a Distance joint at the centred "
                  "offset; re-run it if a boundary moves.",
    }

    def __init__(self, mode, picks=(), note="", parent=None):
        super().__init__(self.TITLES[mode], parent)
        self.mode = mode
        section = self.add_section("Selection")
        self.picks_list = QtWidgets.QListWidget(self)
        self.picks_list.setObjectName("nxConstraintPicks")
        section.add_widget(self.picks_list)
        self.seat = QtWidgets.QCheckBox("Seat faces (touch the shoulders)", self)
        self.seat.setObjectName("nxFitSeat")
        self.seat.setVisible(mode == "fit")
        section.add_widget(self.seat)
        self.note_label = QtWidgets.QLabel(note, self)
        self.note_label.setWordWrap(True)
        section.add_widget(self.note_label)
        self.finish(self.HINTS[mode])
        self.set_picks(picks)

    def set_picks(self, picks):
        self.picks = list(picks)
        self.picks_list.clear()
        for pick in self.picks:
            self.picks_list.addItem(pick)
        need = self.NEEDS[self.mode]
        problems = [] if len(self.picks) >= need else [
            f"pick {need} faces in the graphics window, then reopen "
            f"({len(self.picks)} picked)"]
        self.set_problems(problems)


class WaveLinkerDialog(_Dialog):
    """NX WAVE Geometry Linker: geometry type, update behaviour, broken links."""

    def __init__(self, source_label="", links=(), parent=None):
        super().__init__("WAVE Geometry Linker", parent)
        self.update_link = None
        section = self.add_section("Geometry")
        section.add_row("Source", QtWidgets.QLabel(source_label or "(selected)"))
        self.type_combo = QtWidgets.QComboBox(self)
        self.type_combo.setObjectName("nxWaveType")
        for key, text in core.WAVE_TYPES:
            self.type_combo.addItem(text, key)
        section.add_row("Geometry Type", self.type_combo)
        self.update_combo = QtWidgets.QComboBox(self)
        self.update_combo.setObjectName("nxWaveUpdate")
        for key, text in core.WAVE_UPDATE:
            self.update_combo.addItem(text, key)
        section.add_row("Update", self.update_combo)
        section = self.add_section("Links in this part")
        self.links_list = QtWidgets.QListWidget(self)
        self.links_list.setObjectName("nxWaveLinks")
        for link in links:
            text = (f"{link['label']} — {link['type']} from {link['source_label']}"
                    f" ({link['update']})")
            if link.get("broken"):
                text += f"  BROKEN: {link['broken']}"
            item = QtWidgets.QListWidgetItem(text, self.links_list)
            if link.get("update") == "frozen" and not link.get("broken"):
                item.setData(Qt.UserRole, link.get("name"))
        if not links:
            self.links_list.addItem("No WAVE links yet")
        section.add_widget(self.links_list)
        self.update_button = QtWidgets.QPushButton("Update WAVE Link", self)
        self.update_button.setObjectName("nxWaveUpdateLink")
        self.update_button.setAutoDefault(False)
        self.update_button.setEnabled(False)
        self.update_button.setToolTip("Select an update-on-demand link")
        self.update_button.clicked.connect(self._update_selected)
        self.links_list.currentItemChanged.connect(
            lambda item, _old=None: self.update_button.setEnabled(
                item is not None and bool(item.data(Qt.UserRole))))
        section.add_widget(self.update_button)
        self.finish("Update on demand keeps the copied geometry until Update "
                    "WAVE Link is run; Detached drops the link. There is no "
                    "timestamp comparison against the source part.")

    def _update_selected(self):
        item = self.links_list.currentItem()
        if item is not None and item.data(Qt.UserRole):
            self.update_link = item.data(Qt.UserRole)
            self.accept()


class ExplodedViewDialog(_Dialog):
    """NX Exploded View: distance field, tracelines, apply/restore/drawing."""

    def __init__(self, steps=(), distance=0.0, parent=None, views=()):
        super().__init__("Exploded View", parent)
        self.action = None        # (verb, view name) for a saved view
        self._views = list(views)
        if self._views:
            self._add_saved_views()
        section = self.add_section("Explosion")
        self.distance = _spin("nxExplodedDistance", distance, lo=0.0)
        section.add_row("Distance", self.distance)
        self.tracelines = QtWidgets.QCheckBox("Tracelines", self)
        self.tracelines.setObjectName("nxExplodedTracelines")
        self.tracelines.setChecked(True)
        section.add_widget(self.tracelines)
        self.steps_list = QtWidgets.QListWidget(self)
        self.steps_list.setObjectName("nxExplodedSteps")
        for label, vector in steps:
            self.steps_list.addItem(
                f"{label}: ({vector[0]:g}, {vector[1]:g}, {vector[2]:g}) mm")
        if not steps:
            self.steps_list.addItem("Select components to explode first")
        section.add_widget(self.steps_list)
        self.finish("Distance scales the longest step. While exploded, the "
                    "constraints are suppressed and restored afterwards. On a "
                    "drawing the explosion is a saved shape, not a live NX "
                    "explosion.")
        self.set_problems([] if steps else ["select components to explode first"])

    def _add_saved_views(self):
        section = self.add_section("Saved exploded views")
        self.view_combo = QtWidgets.QComboBox(self)
        self.view_combo.setObjectName("nxExplodedViews")
        for view in self._views:
            self.view_combo.addItem(
                view["label"] + (" (exploded)" if view["applied"] else ""),
                view["name"])
        applied = next((i for i, v in enumerate(self._views) if v["applied"]), 0)
        section.add_row("View", self.view_combo)
        self.view_buttons = {}
        for verb, text in (("explode", "Explode"), ("restore", "Restore Assembly"),
                           ("drawing", "Place on Drawing")):
            button = QtWidgets.QPushButton(text, self)
            button.setObjectName(f"nxExploded_{verb}")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _c=False, v=verb: self._act(v))
            section.add_widget(button)
            self.view_buttons[verb] = button
        self.view_combo.currentIndexChanged.connect(lambda *_: self._sync_buttons())
        self.view_combo.setCurrentIndex(applied)
        self._sync_buttons()

    def _sync_buttons(self):
        applied = self._views[self.view_combo.currentIndex()]["applied"]
        self.view_buttons["explode"].setEnabled(not applied)
        self.view_buttons["restore"].setEnabled(applied)

    def _act(self, verb):
        self.action = (verb, self.view_combo.currentData())
        self.accept()


# ------------------------------------------------------------------ commands
def _picks(asm=None):
    """[(component, sub, label)] from the current selection. A pick in the
    graphics window reports the assembly and a path ("Pin.Face1"): the
    component on that path is the pick, the rest is the sub-element."""
    import FreeCADGui as Gui
    from . import assembly_host as host
    comps = {c.Name: c for c in host.components(asm)} if asm is not None else {}
    out = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        for sub in sel.SubElementNames or [""]:
            obj = sel.Object
            path = sub.split(".")
            if obj.Name not in comps:
                for i, name in enumerate(path[:-1]):
                    if name in comps:
                        obj, sub = comps[name], ".".join(path[i + 1:])
                        break
            out.append((obj, sub, f"{obj.Label} {sub}".strip()))
    return out


def _pattern_dialog(doc, asm, comp):
    """Pattern Component for one component: (ok, problems); cancel is ok."""
    from . import assembly_host as host
    dialog = PatternComponentDialog(comp.Label, host.pattern_params(comp))
    if exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
        return True, []
    return host.apply_component_pattern(doc, asm, comp, dialog.values())


def _assembly_or_warn():
    import FreeCAD as App
    from . import assembly_host as host
    from .commands import show_information
    doc = App.ActiveDocument
    asm = host.active_assembly(doc) if doc is not None else None
    if asm is None:
        show_information("No assembly is open. Create an assembly first "
                         "(Assemblies tab, New Assembly).")
    return doc, asm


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


class _ConstraintCommand(_Command):
    MODE = "touch"

    def Activated(self):
        from . import assembly_host as host
        from .commands import show_information
        doc, asm = _assembly_or_warn()
        if asm is None:
            return
        picks = _picks(asm)
        dialog = ConstraintDialog(self.MODE, [p[2] for p in picks])
        if exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return
        if self.MODE == "touch":
            (c1, s1, _), (c2, s2, _) = picks[:2]
            _joint, notes = host.apply_touch_align(doc, asm, c1, s1, c2, s2)
        elif self.MODE == "fit":
            (c1, s1, _), (c2, s2, _) = picks[:2]
            seat1 = seat2 = None
            if dialog.seat.isChecked():
                # seat faces: the planar end faces of each component
                seat1 = _planar_end(c1)
                seat2 = _planar_end(c2)
            _joints, notes = host.apply_fit(doc, asm, c1, s1, c2, s2, seat1, seat2)
        else:
            (comp, sub, _), (b1, bs1, _), (b2, bs2, _) = picks[:3]
            _joint, notes = host.apply_center(doc, asm, comp, sub, b1, bs1, b2, bs2)
        if notes:
            show_information("\n".join(notes))
        _refresh_navigator()


def _planar_end(comp):
    shape = getattr(comp, "Shape", None)
    if shape is None:
        return None
    for i, face in enumerate(shape.Faces):
        if face.Surface.__class__.__name__ == "Plane":
            return f"Face{i + 1}"
    return None


def _refresh_navigator():
    from . import shell
    instance = shell.instance()
    if instance is not None and getattr(instance, "assembly_navigator", None):
        instance.assembly_navigator.refresh()


class TouchAlignCommand(_ConstraintCommand):
    MODE = "touch"
    MENU = "Touch/Align"
    TIP = "Touch or Align two planar faces (inferred from their normals)"
    ICON = "touch_align.svg"


class FitCommand(_ConstraintCommand):
    MODE = "fit"
    MENU = "Fit"
    TIP = "Fit a pin in a hole: centres the cylindrical faces, optionally seats them"
    ICON = "fit.svg"


class CenterCommand(_ConstraintCommand):
    MODE = "center"
    MENU = "Center"
    TIP = "Centre a component between two parallel faces"
    ICON = "center.svg"


class PatternComponentCommand(_Command):
    MENU = "Pattern Component"
    TIP = "Pattern a component instance, linear or circular, associatively"
    ICON = "pattern_component.svg"

    def Activated(self):
        from . import assembly_host as host
        from .commands import show_information
        doc, asm = _assembly_or_warn()
        if asm is None:
            return
        picks = _picks(asm)
        comp = picks[0][0] if picks else None
        if comp is None or comp not in host.components(asm):
            show_information("Select a component to pattern first.")
            return
        _ok, problems = _pattern_dialog(doc, asm, comp)
        if problems:
            show_information("\n".join(problems))
        _refresh_navigator()


class WaveLinkerCommand(_Command):
    MENU = "WAVE Geometry Linker"
    TIP = "Link geometry from another component (body/face/edge/sketch/datum)"
    ICON = "wave_linker.svg"

    def Activated(self):
        from . import assembly_host as host
        from .commands import show_information
        doc, asm = _assembly_or_warn()
        if asm is None:
            return
        picks = _picks(asm)
        source, sub, label = picks[0] if picks else (None, "", "")
        dialog = WaveLinkerDialog(label, host.wave_links(doc))
        if source is not None:
            dialog.type_combo.setCurrentIndex(max(
                dialog.type_combo.findData(core.wave_type(source.TypeId, sub)), 0))
        if exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return
        if dialog.update_link:
            _ok, problems = host.wave_update(doc, doc.getObject(dialog.update_link))
            if problems:
                show_information("\n".join(problems))
            _refresh_navigator()
            return
        if source is None:
            show_information("Select the geometry to link first.")
            return
        _binder, problems = host.wave_create(
            doc, source, sub, dialog.type_combo.currentData(),
            update=dialog.update_combo.currentData(), container=asm)
        if problems:
            show_information("\n".join(problems))
        _refresh_navigator()


class ExplodedViewCommand(_Command):
    MENU = "Exploded View"
    TIP = "Exploded view with a distance field and tracelines, saved in the assembly"
    ICON = "exploded_view.svg"

    def Activated(self):
        from . import assembly_host as host
        from .commands import show_information
        doc, asm = _assembly_or_warn()
        if asm is None:
            return
        comps = []
        for obj, _sub, _label in _picks(asm):
            # one step per component, however many of its faces are picked
            if obj in host.components(asm) and obj not in comps:
                comps.append(obj)
        # default explosion: away from the assembly centre, 20 mm
        steps = []
        if comps:
            shapes = [c.Shape for c in host.components(asm)
                      if getattr(c, "Shape", None) is not None
                      and not c.Shape.isNull()]
            centre = shapes[0].BoundBox.Center if shapes else None
            for comp in comps:
                delta = comp.Shape.BoundBox.Center - centre
                if delta.Length < 1e-6:
                    delta = comp.Shape.BoundBox.Center
                    delta = type(delta)(0, 0, 1)
                unit = delta.multiply(20.0 / delta.Length)
                steps.append((comp, (unit.x, unit.y, unit.z)))
        dialog = ExplodedViewDialog(
            [(c.Label, v) for c, v in steps], distance=20.0,
            views=[{"name": v.Name, "label": v.Label,
                    "applied": bool(v.NXExplodedApplied)}
                   for v in host.exploded_views(asm)])
        if exec_dialog(dialog) != QtWidgets.QDialog.Accepted:
            return
        if dialog.action:
            verb, name = dialog.action
            view = doc.getObject(name)
            if verb == "drawing":
                _page, problems = host.exploded_to_drawing(doc, asm, view)
            else:
                _ok, problems = host.exploded_apply(doc, view, verb == "explode")
            if problems:
                show_information("\n".join(problems))
            _refresh_navigator()
            return
        ev, problems = host.exploded_create(doc, asm, steps,
                                            distance=dialog.distance.value())
        if ev is None:
            show_information("\n".join(problems))
            return
        ev.NXTracelines = dialog.tracelines.isChecked()
        ok, problems = host.exploded_apply(doc, ev, True)
        if problems:
            show_information("\n".join(problems))
        _refresh_navigator()


COMMANDS = {
    "NXStyle_AssemblyNavigator": AssemblyNavigatorCommand(),
    "NXStyle_TouchAlign": TouchAlignCommand(),
    "NXStyle_Fit": FitCommand(),
    "NXStyle_Center": CenterCommand(),
    "NXStyle_PatternComponent": PatternComponentCommand(),
    "NXStyle_WaveLinker": WaveLinkerCommand(),
    "NXStyle_ExplodedView": ExplodedViewCommand(),
}
