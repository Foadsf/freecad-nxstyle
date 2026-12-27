# SPDX-License-Identifier: LGPL-2.1-or-later
"""Arrangements: several positions of one assembly under names, in a window that stays open while the parts move."""

import FreeCAD as App

from . import icon_theme, modeless
from .qt import Qt, QtCore, QtWidgets


class ArrangementsDialog(QtWidgets.QDialog):
    """act: what the buttons do, by name: new(name), activate(name), rename(name, new), delete(name),
    default(name), each returning remarks; read() gives the store."""

    def __init__(self, read, act, parent=None):
        super().__init__(parent)
        self.setObjectName("NXArrangementsDialog")
        self.setWindowTitle("Assembly Arrangements")
        self.resize(420, 320)
        self.read, self.act = read, act
        self.seen = None
        lay = QtWidgets.QVBoxLayout(self)
        self.list = QtWidgets.QTreeWidget(self)
        self.list.setObjectName("nxArrangementsList")
        self.list.setHeaderLabels(["Arrangement", "Active", "Default"])
        self.list.setRootIsDecorated(False)
        self.list.setEditTriggers(QtWidgets.QAbstractItemView.EditKeyPressed)
        self.list.itemDoubleClicked.connect(lambda _i, _c: self.run("activate"))
        self.list.itemChanged.connect(self._renamed)
        self.list.itemSelectionChanged.connect(self._enable)
        lay.addWidget(self.list)
        self.buttons = {}
        row = QtWidgets.QHBoxLayout()
        for key, text, tip in (
                ("new", "New", "A copy of the active arrangement, which becomes the active one"),
                ("activate", "Activate", "Put the assembly as this arrangement has it (double click)"),
                ("rename", "Rename", "F2"),
                ("default", "Make Default", "The arrangement to use when none is asked for"),
                ("delete", "Delete", "The active arrangement cannot be deleted")):
            b = QtWidgets.QPushButton(text, self)
            b.setObjectName("nxArrangement_" + key)
            b.setToolTip(tip)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _on=False, k=key: self.run(k))
            row.addWidget(b)
            self.buttons[key] = b
        lay.addLayout(row)
        self.message = QtWidgets.QLabel(self)
        self.message.setObjectName("nxArrangementsMessage")
        self.message.setWordWrap(True)
        self.message.setText("Moves made now belong to the active arrangement.")
        lay.addWidget(self.message)
        close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close, self)
        close.rejected.connect(self.close)
        lay.addWidget(close)
        self.refresh()
        self.timer = QtCore.QTimer(self)                 # an undo changes the list too
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def refresh(self):
        store = self.read()
        if store is None:
            self.close()
            return
        now = (tuple(store.names()), store.active, store.default)
        if now == self.seen:
            return
        keep = self.chosen() if self.seen is not None else store.active
        self.seen = now
        self.list.blockSignals(True)
        self.list.clear()
        for name in store.names():
            item = QtWidgets.QTreeWidgetItem(self.list, [name, "✔" if name == store.active else "",
                                                         "✔" if name == store.default else ""])
            item.setData(0, Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsEditable)
            if name == keep:
                self.list.setCurrentItem(item)
        self.list.blockSignals(False)
        if self.list.currentItem() is None and self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self._enable()

    def chosen(self):
        item = self.list.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else ""

    def _enable(self):
        name, active = self.chosen(), self.seen[1] if self.seen else ""
        default = self.seen[2] if self.seen else ""
        for key, on in (("activate", name and name != active), ("delete", name and name != active),
                        ("default", name and name != default), ("rename", bool(name))):
            self.buttons[key].setEnabled(bool(on))

    def _renamed(self, item, _column):
        old, new = item.data(0, Qt.UserRole), item.text(0).strip()
        if new != old:
            self._do("rename", old, new)
            self.seen = None
            self.refresh()

    def run(self, key):
        name = self.chosen()
        if key == "rename":
            self.list.editItem(self.list.currentItem(), 0)
            return
        if key == "new":
            taken = set(self.read().names())
            name = next(n for n in (f"Arrangement {i}" for i in range(1, 1000)) if n not in taken)
        self._do(key, name)
        if key == "new":
            self.refresh()
            for i in range(self.list.topLevelItemCount()):
                if self.list.topLevelItem(i).data(0, Qt.UserRole) == name:
                    self.list.setCurrentItem(self.list.topLevelItem(i))
                    self.list.editItem(self.list.topLevelItem(i), 0)       # its name is typed at once

    def _do(self, key, *args):
        try:
            notes = self.act(key, *args)
        except (ValueError, KeyError) as e:
            notes = [str(e.args[0] if e.args else e)]
        self.message.setText("; ".join(notes) if notes else "Moves made now belong to the active arrangement.")
        self.refresh()


def _actions(doc, asm):
    from . import assembly_tools as tools

    def read():
        try:
            return tools.arrangements(asm) if asm in doc.Objects else None
        except ReferenceError:                             # the document is closed
            return None

    def act(key, name, new=None):
        def rename():
            store = tools.arrangements(asm)
            store.rename(name, new)
            tools.keep_arrangements(asm, store)

        def delete():
            store = tools.arrangements(asm)
            store.delete(name)
            tools.keep_arrangements(asm, store)

        def default():
            store = tools.arrangements(asm)
            store.get(name)
            store.default = name
            tools.keep_arrangements(asm, store)
        work = {"new": lambda: tools.new_arrangement(asm, name) and None, "activate": lambda: tools.activate(asm, name),
                "rename": rename, "delete": delete, "default": default}[key]
        doc.openTransaction({"new": "New Arrangement", "activate": f"Arrangement {name}"}.get(
            key, f"{key.capitalize()} Arrangement"))
        try:
            notes = work()
        except Exception:
            doc.abortTransaction()
            raise
        doc.commitTransaction()
        return notes or []
    return read, act


class ArrangementsCommand:
    def GetResources(self):
        path = icon_theme.asset_path("NXStyle_Arrangements")
        return {"MenuText": "Arrangements",
                "ToolTip": "Several positions of one assembly under names (open, closed, service): component places, "
                           "constraint values and what is suppressed",
                "Pixmap": str(path) if path else ""}

    def IsActive(self):
        from . import assembly_host as host
        return App.ActiveDocument is not None and host.active_assembly(App.ActiveDocument) is not None

    def Activated(self):
        from . import assembly_host as host
        doc = App.ActiveDocument
        asm = host.active_assembly(doc)
        return modeless.show("arrangements", lambda parent: ArrangementsDialog(*_actions(doc, asm), parent=parent),
                             doc.Name)


COMMANDS = {"NXStyle_Arrangements": ArrangementsCommand()}
