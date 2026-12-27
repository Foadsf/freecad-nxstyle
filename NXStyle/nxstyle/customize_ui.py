# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Customise dialog (NX: Tools > Customize, Ctrl+1): Quick Access Toolbar, ribbon,
keyboard, roles and theme, in one place. Changes apply as they are made and are saved to
the profile straight away (customize_core.ShellStore); there is no hand-edited JSON step.

The dialog is fed plain data and callbacks by the shell, so it runs (and is tested)
without FreeCAD: commands [(name, label)], the current application's ribbon tabs as
expanded JSON specs, shortcut entries [(name, default key, context)], and callbacks
qat_changed / ribbon_changed / shortcuts_changed / role_applied(name, role) /
theme_changed(mode) / current_layout() -> role dict for "Save Current as Role".
"""

from . import customize_core as core
from .qt import QtGui, QtWidgets, Qt

MARGIN, SPACING = 12, 8          # the shell dialogs' shared rhythm (tranche 9 polish pass)


def polish(dialog, first=None):
    """Consistent spacing, focus order and keyboard reach for a shell dialog."""
    layout = dialog.layout()
    if layout is not None:
        layout.setContentsMargins(MARGIN, MARGIN, MARGIN, MARGIN)
        layout.setSpacing(SPACING)
    focusable = [w for w in dialog.findChildren(QtWidgets.QWidget)
                 if w.focusPolicy() != Qt.NoFocus and w.isVisibleTo(dialog)]
    for a, b in zip(focusable, focusable[1:]):
        dialog.setTabOrder(a, b)
    if first is not None:
        first.setFocus()
    return dialog


def _list_widget(name, tip):
    w = QtWidgets.QListWidget()
    w.setObjectName(name)
    w.setAccessibleName(tip)
    w.setToolTip(tip)
    return w


def _button(text, tip, slot):
    b = QtWidgets.QPushButton(text)
    b.setToolTip(tip)
    b.setAccessibleName(text)
    b.clicked.connect(slot)
    return b


class CustomizeDialog(QtWidgets.QDialog):
    def __init__(self, store, commands=(), ribbon_tabs=(), app_id="", shortcut_entries=(),
                 callbacks=None, parent=None, theme_default="light"):
        super().__init__(parent)
        self.theme_default = theme_default        # nxstyle.json's, until one is chosen here
        self.store = store
        self.commands = list(commands)
        self.labels = dict(self.commands)
        self.ribbon_tabs = list(ribbon_tabs)
        self.app_id = app_id
        self.shortcut_entries = list(shortcut_entries)
        self.callbacks = callbacks or {}
        self.setObjectName("NXCustomizeDialog")
        self.setWindowTitle("Customize")
        self.resize(720, 520)
        root = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget(self)
        self.tabs.setAccessibleName("Customize sections")
        root.addWidget(self.tabs)
        self.tabs.addTab(self._qat_tab(), "Quick Access")
        self.tabs.addTab(self._ribbon_tab(), "Ribbon")
        self.tabs.addTab(self._keyboard_tab(), "Keyboard")
        self.tabs.addTab(self._roles_tab(), "Roles")
        self.tabs.addTab(self._theme_tab(), "Theme")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(_button("Reset All to Defaults",
                              "Quick Access, ribbon, keyboard and theme back to the shipped defaults; saved roles are kept",
                              self._reset_all))
        row.addStretch(1)
        close = _button("Close", "Changes are already applied and saved", self.accept)
        close.setDefault(True)
        row.addWidget(close)
        root.addLayout(row)
        polish(self, self.tabs)

    def _call(self, name, *args):
        fn = self.callbacks.get(name)
        if fn is not None:
            fn(*args)

    def show_tab(self, name):
        for i in range(self.tabs.count()):
            if self.tabs.tabText(i) == name:
                self.tabs.setCurrentIndex(i)
                return True
        return False

    # ---------------------------------------------------------- Quick Access
    def _qat_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(page)
        left = QtWidgets.QVBoxLayout()
        self.qat_search = QtWidgets.QLineEdit()
        self.qat_search.setPlaceholderText("Search commands")
        self.qat_search.setAccessibleName("Search commands")
        self.qat_search.textChanged.connect(self._fill_available)
        left.addWidget(self.qat_search)
        self.qat_available = _list_widget("NXCustomizeAvailable", "Commands that can join the Quick Access Toolbar")
        self.qat_available.itemDoubleClicked.connect(lambda _i: self._qat_add())
        left.addWidget(self.qat_available)
        lay.addLayout(left, 1)
        mid = QtWidgets.QVBoxLayout()
        mid.addStretch(1)
        mid.addWidget(_button("Add →", "Add the selected command to the Quick Access Toolbar", self._qat_add))
        mid.addWidget(_button("← Remove", "Remove the selected Quick Access command", self._qat_remove))
        mid.addStretch(1)
        lay.addLayout(mid)
        right = QtWidgets.QVBoxLayout()
        self.qat_list = _list_widget("NXCustomizeQat", "Quick Access Toolbar commands, in order")
        right.addWidget(self.qat_list)
        moves = QtWidgets.QHBoxLayout()
        moves.addWidget(_button("Move Up", "Move the selected command earlier", lambda: self._qat_move(-1)))
        moves.addWidget(_button("Move Down", "Move the selected command later", lambda: self._qat_move(1)))
        moves.addWidget(_button("Reset", "Back to the shipped Quick Access Toolbar", self._qat_reset))
        right.addLayout(moves)
        lay.addLayout(right, 1)
        self._fill_available()
        self._fill_qat()
        return page

    def _fill_available(self, text=""):
        self.qat_available.clear()
        needle = (text or "").lower()
        for name, label in self.commands:
            if needle and needle not in label.lower() and needle not in name.lower():
                continue
            item = QtWidgets.QListWidgetItem(f"{label}  ({name})")
            item.setData(Qt.UserRole, name)
            self.qat_available.addItem(item)

    def _fill_qat(self, select=None):
        self.qat_list.clear()
        for name in self.store.effective_qat:
            item = QtWidgets.QListWidgetItem(f"{self.labels.get(name, name)}  ({name})")
            item.setData(Qt.UserRole, name)
            self.qat_list.addItem(item)
            if name == select:
                self.qat_list.setCurrentItem(item)

    def _qat_changed(self, qat, select=None):
        self.store.set_effective_qat(qat)
        self._fill_qat(select)
        self._call("qat_changed")

    def _qat_add(self):
        item = self.qat_available.currentItem()
        if item is not None:
            name = item.data(Qt.UserRole)
            self._qat_changed(core.qat_add(self.store.effective_qat, name), select=name)

    def _qat_remove(self):
        item = self.qat_list.currentItem()
        if item is not None:
            self._qat_changed(core.qat_remove(self.store.effective_qat,
                                              item.data(Qt.UserRole)))

    def _qat_move(self, delta):
        item = self.qat_list.currentItem()
        if item is not None:
            name = item.data(Qt.UserRole)
            self._qat_changed(core.qat_move(self.store.effective_qat, name, delta),
                              select=name)

    def _qat_reset(self):
        self.store.reset_effective_qat()
        self._fill_qat()
        self._call("qat_changed")

    # ---------------------------------------------------------- ribbon
    def _ribbon_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        note = QtWidgets.QLabel("Tick what the ribbon shows; Move Up/Down reorders tabs, groups "
                                "and commands. The Application tab always stays.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.ribbon_tree = QtWidgets.QTreeWidget()
        self.ribbon_tree.setObjectName("NXCustomizeRibbon")
        self.ribbon_tree.setAccessibleName("Ribbon tabs, groups and commands")
        self.ribbon_tree.setHeaderLabels(["Tab / group / command"])
        self.ribbon_tree.itemChanged.connect(lambda _i, _c: self._ribbon_changed())
        lay.addWidget(self.ribbon_tree, 1)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(_button("Move Up", "Move the selected tab, group or command earlier",
                              lambda: self._ribbon_move(-1)))
        row.addWidget(_button("Move Down", "Move the selected tab, group or command later",
                              lambda: self._ribbon_move(1)))
        row.addStretch(1)
        row.addWidget(_button("Reset Ribbon", "Show everything, in the shipped order", self._ribbon_reset))
        lay.addLayout(row)
        self._fill_ribbon()
        return page

    def _tree_item(self, parent, text, kind, key, checked):
        item = QtWidgets.QTreeWidgetItem(parent, [text])
        item.setData(0, Qt.UserRole, (kind, key))
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        return item

    def _fill_ribbon(self):
        custom = self.store.ribbon_customisation(self.app_id)
        hidden_tabs = set(custom.get("hidden_tabs") or [])
        hidden_groups = set(custom.get("hidden_groups") or [])
        hidden_commands = set(custom.get("hidden_commands") or [])
        self.ribbon_tree.blockSignals(True)
        self.ribbon_tree.clear()
        # show the shipped spec in the user's order, hidden entries included so they can return
        shown = core.apply_ribbon_customisation(
            self.ribbon_tabs, {**custom, "hidden_tabs": [], "hidden_groups": [],
                               "hidden_commands": []})
        names = {t["name"] for t in shown}
        # in the user's order: the next tick saves the order the tree shows
        for ordered in shown + [t for t in self.ribbon_tabs if t["name"] not in names]:
            name = ordered["name"]
            t_item = self._tree_item(self.ribbon_tree, name, "tab", name, name not in hidden_tabs)
            if name == "Application":
                t_item.setFlags(t_item.flags() & ~Qt.ItemIsUserCheckable)
                t_item.setToolTip(0, "Always shown: it is the way back to the other applications")
            for group in ordered.get("groups") or []:
                gname = group["name"]
                g_item = self._tree_item(t_item, gname, "group", f"{name}/{gname}",
                                         f"{name}/{gname}" not in hidden_groups)
                for entry in group.get("items") or []:
                    key = core.item_key(entry)
                    label = entry.get("label") or entry.get("dropdown") or key
                    self._tree_item(g_item, label, "command", key, key not in hidden_commands)
            t_item.setExpanded(True)
        self.ribbon_tree.blockSignals(False)

    def _ribbon_customisation_from_tree(self):
        custom = {"hidden_tabs": [], "tab_order": [], "hidden_groups": [], "group_order": {},
                  "hidden_commands": [], "command_order": {}}
        root = self.ribbon_tree.invisibleRootItem()
        for i in range(root.childCount()):
            t_item = root.child(i)
            _kind, tab = t_item.data(0, Qt.UserRole)
            custom["tab_order"].append(tab)
            if t_item.checkState(0) != Qt.Checked:
                custom["hidden_tabs"].append(tab)
            custom["group_order"][tab] = []
            for j in range(t_item.childCount()):
                g_item = t_item.child(j)
                _kind, gkey = g_item.data(0, Qt.UserRole)
                custom["group_order"][tab].append(gkey.split("/", 1)[1])
                if g_item.checkState(0) != Qt.Checked:
                    custom["hidden_groups"].append(gkey)
                custom["command_order"][gkey] = []
                for k in range(g_item.childCount()):
                    c_item = g_item.child(k)
                    _kind, ckey = c_item.data(0, Qt.UserRole)
                    custom["command_order"][gkey].append(ckey)
                    if c_item.checkState(0) != Qt.Checked:
                        custom["hidden_commands"].append(ckey)
        return custom

    def _ribbon_changed(self):
        self.store.set_ribbon_customisation(self.app_id, self._ribbon_customisation_from_tree())
        self._call("ribbon_changed")

    def _ribbon_move(self, delta):
        item = self.ribbon_tree.currentItem()
        if item is None:
            return
        parent = item.parent() or self.ribbon_tree.invisibleRootItem()
        i = parent.indexOfChild(item)
        j = i + delta
        if not 0 <= j < parent.childCount():
            return
        self.ribbon_tree.blockSignals(True)
        parent.takeChild(i)
        parent.insertChild(j, item)
        self.ribbon_tree.blockSignals(False)
        self.ribbon_tree.setCurrentItem(item)
        self._ribbon_changed()

    def _ribbon_reset(self):
        self.store.set_ribbon_customisation(self.app_id, {})
        self._fill_ribbon()
        self._call("ribbon_changed")

    # ---------------------------------------------------------- keyboard
    def _keyboard_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        note = QtWidgets.QLabel("Click a Custom cell and press the new key; clear it to unbind. "
                                "A key another command already uses in the same context is refused "
                                "and named.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.key_table = QtWidgets.QTableWidget(len(self.shortcut_entries), 3)
        self.key_table.setObjectName("NXCustomizeKeys")
        self.key_table.setAccessibleName("Keyboard shortcuts")
        self.key_table.setHorizontalHeaderLabels(["Command", "Default", "Custom"])
        self.key_table.verticalHeader().setVisible(False)
        self.key_editors = {}
        overrides = self.store.shortcut_overrides
        for row, (name, default, _context) in enumerate(self.shortcut_entries):
            label = QtWidgets.QTableWidgetItem(name)
            label.setFlags(label.flags() & ~Qt.ItemIsEditable)
            self.key_table.setItem(row, 0, label)
            shown = QtWidgets.QTableWidgetItem(default)
            shown.setFlags(shown.flags() & ~Qt.ItemIsEditable)
            self.key_table.setItem(row, 1, shown)
            editor = QtWidgets.QKeySequenceEdit()
            editor.setAccessibleName(f"Shortcut for {name}")
            editor.setToolTip(f"Press the new key for {name}; clear to unbind")
            editor.setKeySequence(QtGui.QKeySequence(overrides.get(name, default)))
            editor.editingFinished.connect(lambda n=name, e=editor: self._key_edited(n, e))
            self.key_table.setCellWidget(row, 2, editor)
            self.key_editors[name] = editor
        self.key_table.resizeColumnsToContents()
        lay.addWidget(self.key_table, 1)
        self.key_status = QtWidgets.QLabel("")
        self.key_status.setObjectName("NXCustomizeKeyStatus")
        self.key_status.setWordWrap(True)
        lay.addWidget(self.key_status)
        row = QtWidgets.QHBoxLayout()
        row.addStretch(1)
        row.addWidget(_button("Reset Keyboard", "Back to the NX default keys", self._keys_reset))
        lay.addLayout(row)
        return page

    def _key_edited(self, name, editor):
        seq = editor.keySequence().toString()
        key = core.normalize_key(seq)
        default = next(d for n, d, _c in self.shortcut_entries if n == name)
        if key is None:
            self.key_status.setText(f"{seq!r} is not a single key chord NXStyle can bind; "
                                    f"{name} keeps its key.")
            editor.setKeySequence(QtGui.QKeySequence(
                self.store.shortcut_overrides.get(name, default)))
            return
        overrides = self.store.shortcut_overrides
        if key == core.normalize_key(default):
            overrides.pop(name, None)
        else:
            overrides[name] = key
        conflicts = core.key_conflicts(self.shortcut_entries, overrides)
        if conflicts:
            taken = "; ".join(f"{k} is already used by {', '.join(names)}"
                              for k, names in conflicts)
            self.key_status.setText(f"Refused: {taken}.")
            editor.setKeySequence(QtGui.QKeySequence(
                self.store.shortcut_overrides.get(name, default)))
            return
        self.key_status.setText(f"{name}: {key or 'unbound'}.")
        self.store.set_shortcut_overrides(overrides)
        self._call("shortcuts_changed")

    def _keys_reset(self):
        self.store.reset("shortcuts")
        for name, default, _c in self.shortcut_entries:
            self.key_editors[name].setKeySequence(QtGui.QKeySequence(default))
        self.key_status.setText("NX default keys restored.")
        self._call("shortcuts_changed")

    # ---------------------------------------------------------- roles
    def _roles_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        note = QtWidgets.QLabel("A role is a named layout: application, front tab, hidden tabs, "
                                "navigator and Quick Access. Applying one switches the shell; "
                                "your ribbon customisation is kept.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.role_list = _list_widget("NXCustomizeRoles", "Roles")
        self.role_list.itemDoubleClicked.connect(lambda _i: self._role_apply())
        lay.addWidget(self.role_list, 1)
        self.role_status = QtWidgets.QLabel("")
        self.role_status.setWordWrap(True)
        lay.addWidget(self.role_status)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(_button("Apply Role", "Switch the shell to the selected role", self._role_apply))
        self.role_name = QtWidgets.QLineEdit()
        self.role_name.setPlaceholderText("New role name")
        self.role_name.setAccessibleName("New role name")
        row.addWidget(self.role_name, 1)
        row.addWidget(_button("Save Current as Role", "Save the current layout under the typed name",
                              self._role_save))
        lay.addLayout(row)
        row2 = QtWidgets.QHBoxLayout()
        row2.addWidget(_button("Export Role…", "Write the selected role to a file", self._role_export))
        row2.addWidget(_button("Import Role…", "Read a role from a file", self._role_import))
        row2.addStretch(1)
        row2.addWidget(_button("Delete Role", "Delete the selected user role (a shipped role returns)",
                               self._role_delete))
        lay.addLayout(row2)
        self._fill_roles()
        return page

    def _fill_roles(self, select=None):
        self.role_list.clear()
        user = set(self.store.data["roles"])
        for name, role in self.store.roles().items():
            marks = []
            if name == self.store.active_role:
                marks.append("active")
            marks.append("yours" if name in user else "shipped")
            item = QtWidgets.QListWidgetItem(
                f"{name} — {role['application']}"
                + (f", {role['first_tab']} tab" if role["first_tab"] else "")
                + f" ({', '.join(marks)})")
            item.setData(Qt.UserRole, name)
            self.role_list.addItem(item)
            if name == (select or self.store.active_role):
                self.role_list.setCurrentItem(item)

    def _selected_role(self):
        item = self.role_list.currentItem()
        return item.data(Qt.UserRole) if item is not None else None

    def _role_apply(self):
        name = self._selected_role()
        if name:
            self.store.set_active_role(name)
            self._fill_roles(name)
            self.role_status.setText(f"Role {name} applied.")
            self._call("role_applied", name, self.store.role(name))
            self._fill_qat()

    def _role_save(self):
        name = self.role_name.text().strip()
        layout = self.callbacks.get("current_layout")
        if not name:
            self.role_status.setText("Type a name for the new role first.")
            return
        if layout is None:
            self.role_status.setText("The current layout cannot be read here.")
            return
        if not self._may_overwrite(name):
            return
        try:
            self.store.save_role(name, layout())
        except ValueError as e:
            self.role_status.setText(str(e))
            return
        self.role_name.clear()
        self._fill_roles(name)
        self.role_status.setText(f"Role {name} saved.")

    def _may_overwrite(self, name):
        """True when no saved role has this name, or the user says to replace it."""
        name = str(name).strip()
        if name not in self.store.data["roles"]:
            return True
        yes, no = QtWidgets.QMessageBox.Yes, QtWidgets.QMessageBox.No
        if QtWidgets.QMessageBox.question(self, "Replace Role", f"You already have a role named {name}. "
                                          "Replace it?", yes | no, no) == yes:
            return True
        self.role_status.setText(f"Role {name} kept as it was.")
        return False

    def export_role_to(self, path):
        name = self._selected_role()
        if not name:
            return False
        with open(path, "w", encoding="utf-8") as f:
            f.write(core.export_role(name, self.store.role(name)))
        self.role_status.setText(f"Role {name} exported to {path}.")
        return True

    def import_role_from(self, path):
        with open(path, encoding="utf-8") as f:
            name, role = core.import_role(f.read())
        if not self._may_overwrite(name):
            return None
        self.store.save_role(name, role)
        self._fill_roles(name)
        self.role_status.setText(f"Role {name} imported.")
        return name

    def _role_export(self):
        name = self._selected_role()
        if not name:
            self.role_status.setText("Select a role to export first.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Role", f"{name}.nxrole.json", "NXStyle role (*.json)")
        if path:
            self.export_role_to(path)

    def _role_import(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Import Role", "", "NXStyle role (*.json)")
        if not path:
            return
        try:
            self.import_role_from(path)
        except (OSError, ValueError) as e:
            self.role_status.setText(f"Import refused: {e}")

    def _role_delete(self):
        name = self._selected_role()
        if name and self.store.delete_role(name):
            self._fill_roles()
            self.role_status.setText(f"Role {name} deleted.")
        elif name:
            self.role_status.setText(f"{name} is a shipped role; it cannot be deleted.")

    # ---------------------------------------------------------- theme
    def _theme_tab(self):
        page = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(page)
        lay.addWidget(QtWidgets.QLabel("Theme"))
        self.theme_buttons = {}
        group = QtWidgets.QButtonGroup(page)
        current = self.store.theme_mode or self.theme_default
        for mode, label, tip in (
                ("light", "Light", "The NX light theme"),
                ("dark", "Dark", "The NX dark theme: ribbon, dialogs, navigators and cue line"),
                ("system", "Follow system", "Light or dark with the operating system's colour scheme")):
            b = QtWidgets.QRadioButton(label)
            b.setToolTip(tip)
            b.setAccessibleName(label)
            b.setChecked(mode == current)
            b.toggled.connect(lambda on, m=mode: on and self._theme_changed(m))
            group.addButton(b)
            self.theme_buttons[mode] = b
            lay.addWidget(b)
        note = QtWidgets.QLabel("The graphics background is separate (View > Background); "
                                "the dark theme does not change model colours.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addStretch(1)
        return page

    def _theme_changed(self, mode):
        self.store.set_theme_mode(mode)
        self._call("theme_changed", mode)

    def _reset_all(self):
        self.store.reset()
        self._fill_qat()
        self._fill_ribbon()
        self._keys_reset()
        self._fill_roles()
        shipped = self.theme_buttons.get(self.theme_default, self.theme_buttons["light"])
        shipped.blockSignals(True)          # show it without saving it as a choice
        shipped.setChecked(True)
        shipped.blockSignals(False)
        self._call("qat_changed")
        self._call("ribbon_changed")
        self._call("theme_changed", "")
