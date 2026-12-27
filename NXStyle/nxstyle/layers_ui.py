# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX layers 1-256: every body, sketch, curve, datum and component is on one, and a layer is shown, shown but not
selectable, or hidden as a whole (Ctrl+L). New objects go on the work layer.

A feature inside a body is on no layer of its own: it belongs to its body, as in NX. What was hidden by hand stays
hidden when its layer is shown again.
"""

from __future__ import annotations

from . import layers_core as core, modeless
from .qt import Qt, QtCore, QtWidgets

_CONFIG_OBJ = "NXLayerSettingsStore"
EFFECT = "NXLayerEffect"          # what its layer did to the object: "", "hidden" or "locked"
KEY = "NXLayerSettingsDialog"


def load_layers(doc) -> core.LayerManager:
    holder = doc.getObject(_CONFIG_OBJ)
    if holder is None or "LayerJson" not in holder.PropertiesList:
        return core.LayerManager()
    return core.LayerManager.from_json(holder.LayerJson)


def save_layers(doc, mgr: core.LayerManager) -> None:
    holder = doc.getObject(_CONFIG_OBJ)
    if holder is None:
        holder = doc.addObject("App::FeaturePython", _CONFIG_OBJ)
        holder.Label = "NX Layer Settings"
    if "LayerJson" not in holder.PropertiesList:
        holder.addProperty("App::PropertyString", "LayerJson", "NXStyle", "NX 1-256 layer settings JSON")
    view = getattr(holder, "ViewObject", None)
    if view is not None and hasattr(view, "ShowInTree"):
        view.ShowInTree = False
    text = mgr.to_json()
    if holder.LayerJson != text:
        holder.LayerJson = text


def is_layered(obj) -> bool:
    """Whether the object is on a layer itself. A body's features follow the body; a container has its contents'."""
    if obj.Name == _CONFIG_OBJ:
        return False
    if obj.TypeId == "App::Origin":
        return True
    if not obj.isDerivedFrom("App::GeoFeature") and not obj.isDerivedFrom("App::Link"):
        return False
    if obj.TypeId in ("App::Part", "App::Plane", "App::Line", "App::Point") or obj.isDerivedFrom("Assembly::AssemblyObject"):
        return False
    owner = obj.getParentGeoFeatureGroup()
    if owner is not None and owner.isDerivedFrom("PartDesign::Body"):
        return not (obj.isDerivedFrom("PartDesign::Feature") or obj.isDerivedFrom("PartDesign::Body")) or (
            core.default_layer_for_type(obj.TypeId) == 61)
    return True


def layered(doc) -> list:
    return [o for o in doc.Objects if is_layered(o)]


def object_layer(obj) -> int:
    if "NXLayer" in getattr(obj, "PropertiesList", []):
        return int(obj.NXLayer)
    return core.default_layer_for_type(getattr(obj, "TypeId", ""), getattr(obj, "Label", ""))


def set_object_layer(obj, layer: int) -> None:
    val = core.LayerManager._check_layer(layer)
    if "NXLayer" not in obj.PropertiesList:
        obj.addProperty("App::PropertyInteger", "NXLayer", "NXStyle", "NX layer number (1..256)")
    if obj.NXLayer != val:
        obj.NXLayer = val


def layer_owner(obj):
    """What moves to another layer when obj is picked: itself, or the body it is a feature of."""
    while obj is not None and not is_layered(obj):
        obj = obj.getParentGeoFeatureGroup()
    return obj


def auto_assign_layers(doc) -> int:
    """Put everything on the layer its kind goes on by convention."""
    objects = layered(doc)
    for obj in objects:
        set_object_layer(obj, core.default_layer_for_type(obj.TypeId, obj.Label))
    return len(objects)


def _set_effect(obj, effect) -> None:
    if EFFECT not in obj.PropertiesList:
        if not effect:
            return
        obj.addProperty("App::PropertyString", EFFECT, "NXStyle", "What its layer did to it", 4)      # hidden
    if getattr(obj, EFFECT) != effect:
        setattr(obj, EFFECT, effect)


def _lock(obj, locked) -> None:
    for o in [obj, *(getattr(obj, "Group", None) or [])]:   # a body is picked through its features
        view = getattr(o, "ViewObject", None)
        if view is not None and hasattr(view, "Selectable") and bool(view.Selectable) == locked:
            view.Selectable = not locked


def apply_layers_to_document(doc, mgr: core.LayerManager) -> int:
    """Show, lock and hide what is on the layers. Returns how many objects appeared or went."""
    changed = 0
    for obj in layered(doc):
        layer, done = object_layer(obj), getattr(obj, EFFECT, "")
        want = "" if mgr.is_selectable(layer) else "locked" if mgr.is_visible(layer) else "hidden"
        if want == "hidden":
            if obj.Visibility:
                obj.Visibility = False
                _set_effect(obj, "hidden")
                changed += 1
            continue
        if done == "hidden":
            obj.Visibility = True
            changed += 1
        if want == "locked" or done == "locked":
            _lock(obj, want == "locked")
        _set_effect(obj, want)
    save_layers(doc, mgr)
    return changed


def move_to_layer(doc, objects, layer) -> list:
    """Move objects, a feature taking its body along. Returns what moved."""
    moved = []
    for obj in objects:
        owner = layer_owner(obj)
        if owner is not None and owner not in moved:
            set_object_layer(owner, layer)
            moved.append(owner)
    if moved:
        apply_layers_to_document(doc, load_layers(doc))
    return moved


# ------------------------------------------------------------------ new objects go on the work layer
class _NewObjects:
    def __init__(self):
        self.waiting = []

    def slotCreatedObject(self, obj):
        import FreeCAD as App
        doc = obj.Document
        if obj.Name == _CONFIG_OBJ or doc.getObject(_CONFIG_OBJ) is None or App.isRestoring() or doc.Restoring:
            return
        self.waiting.append((doc.Name, obj.Name))
        if len(self.waiting) == 1:
            QtCore.QTimer.singleShot(0, self.place)         # once it is in its body, and its type is settled

    def place(self):
        import FreeCAD as App
        waiting, self.waiting = self.waiting, []
        work = {}
        for name, obj_name in waiting:
            doc = App.listDocuments().get(name)
            obj = doc.getObject(obj_name) if doc is not None else None
            if obj is None or "NXLayer" in obj.PropertiesList or not is_layered(obj) or obj.TypeId == "App::Origin":
                continue
            if name not in work:
                work[name] = load_layers(doc).work_layer
            set_object_layer(obj, work[name])


_new_objects = None


def install() -> None:
    global _new_objects
    if _new_objects is None:
        import FreeCAD as App
        _new_objects = _NewObjects()
        App.addDocumentObserver(_new_objects)


# ------------------------------------------------------------------ Layer Settings
class LayerSettingsDialog(QtWidgets.QDialog):
    """read() gives (layer manager, {layer: number of objects}, [(label, layer)] selected);
    act(what, *args) does work(layer), state(layers, state), move(layer), arrange(), category(name, low, high),
    forget(name)."""

    HEAD = ("Layer", "Show", "Only show", "Objects", "Category")
    USED, ALL = "Layers with objects", "All layers"

    def __init__(self, read, act, parent=None):
        super().__init__(parent)
        self.setObjectName(KEY)
        self.setWindowTitle("Layer Settings")
        self.resize(480, 520)
        self.read, self.act = read, act
        self.seen = None
        lay = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.work_spin = QtWidgets.QSpinBox(self)
        self.work_spin.setObjectName("nxWorkLayerSpin")
        self.work_spin.setRange(core.MIN_LAYER, core.MAX_LAYER)
        self.work_spin.setKeyboardTracking(False)
        self.work_spin.setToolTip("New objects go on this layer. It cannot be hidden. Double-click a layer to make it the work layer.")
        self.work_spin.valueChanged.connect(lambda v: self.do("work", v))
        form.addRow("Work layer", self.work_spin)
        self.filter = QtWidgets.QComboBox(self)
        self.filter.setObjectName("nxLayerFilter")
        self.filter.currentIndexChanged.connect(lambda _i: self.refresh(True))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.filter, 1)
        self._button(row, "Add Category\u2026", self._add_category)
        self.forget = self._button(row, "Remove", lambda: self.do("forget", self.filter.currentData()))
        form.addRow("List", row)
        lay.addLayout(form)
        self.table = QtWidgets.QTableWidget(0, len(self.HEAD), self)
        self.table.setObjectName("nxLayerTable")
        self.table.setHorizontalHeaderLabels(list(self.HEAD))
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.itemChanged.connect(self._ticked)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.do("work", self._layer(r)))
        lay.addWidget(self.table, 1)
        move = QtWidgets.QHBoxLayout()
        self.selected = QtWidgets.QLabel(self)
        self.selected.setObjectName("nxLayerSelected")
        self.selected.setWordWrap(True)
        move.addWidget(self.selected, 1)
        self.target = QtWidgets.QSpinBox(self)
        self.target.setObjectName("nxLayerTarget")
        self.target.setRange(core.MIN_LAYER, core.MAX_LAYER)
        move.addWidget(self.target)
        self.move_button = self._button(move, "Move to Layer", lambda: self.do("move", self.target.value()))
        lay.addLayout(move)
        self.message = QtWidgets.QLabel(self)
        self.message.setObjectName("nxLayerMessage")
        self.message.setWordWrap(True)
        lay.addWidget(self.message)
        row = QtWidgets.QHBoxLayout()
        self._button(row, "Sort by Kind", lambda: self.do("arrange")).setToolTip(
            "Put everything on the layer its kind goes on by convention: solids on 1, sketches on 21, datums on 61")
        row.addStretch(1)
        self._button(row, "Close", self.close)
        lay.addLayout(row)
        self.refresh()
        self.timer = QtCore.QTimer(self)                    # selection, new objects and undo change it too
        self.timer.setInterval(400)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    def _button(self, row, text, act):
        b = QtWidgets.QPushButton(text, self)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _on=False: act())
        row.addWidget(b)
        return b

    def _layer(self, row):
        return self.table.item(row, 0).data(0x100)

    def do(self, what, *args):
        try:
            self.message.setText(self.act(what, *args) or "")
        except Exception as e:
            self.message.setText(str(e))
        self.refresh(True)

    def refresh(self, force=False):
        try:
            mgr, counts, chosen = self.read()
        except Exception:                                   # its document is being closed
            return
        now = (mgr.to_json(), sorted(counts.items()), chosen)
        if now == self.seen and not force:
            return
        fresh = self.seen is None or now[2] != self.seen[2]
        self.seen = now
        self.work_spin.blockSignals(True)
        self.work_spin.setValue(mgr.work_layer)
        self.work_spin.blockSignals(False)
        wanted = self.filter.currentData()
        names = [self.USED, self.ALL, *mgr.categories]
        if [self.filter.itemData(i) for i in range(self.filter.count())] != names:
            self.filter.blockSignals(True)
            self.filter.clear()
            for n in names:
                span = mgr.categories.get(n)
                self.filter.addItem(f"{n}  ({span[0]}-{span[1]})" if span else n, n)
            self.filter.setCurrentIndex(max(self.filter.findData(wanted), 0))
            self.filter.blockSignals(False)
        show = self.filter.currentData()
        self.forget.setEnabled(show in mgr.categories)
        if show in mgr.categories:
            layers = list(range(mgr.categories[show][0], mgr.categories[show][1] + 1))
        elif show == self.ALL:
            layers = list(range(core.MIN_LAYER, core.MAX_LAYER + 1))
        else:
            layers = sorted({mgr.work_layer, *counts, *(k for k in mgr.states if mgr.state_of(k) not in ("work", "selectable"))})
        self._fill(mgr, counts, layers, {layer for _n, layer in chosen} if fresh else None)
        if chosen:
            names = ", ".join(f"{label} ({layer})" for label, layer in chosen[:4])
            self.selected.setText(f"Selected: {names}{f' and {len(chosen) - 4} more' if len(chosen) > 4 else ''}")
        else:
            self.selected.setText("Select objects in the model or the tree to see their layer and move them.")
        self.move_button.setEnabled(bool(chosen))

    def _fill(self, mgr, counts, layers, find):
        t = self.table
        keep = {self._layer(i.row()) for i in t.selectionModel().selectedRows()} if not find else find
        at = t.verticalScrollBar().value()
        t.blockSignals(True)
        t.setRowCount(len(layers))
        for r, layer in enumerate(layers):
            state = mgr.state_of(layer)
            work = state == "work"
            for c, text in enumerate((f"{layer}  (work)" if work else str(layer), "", "", str(counts.get(layer, 0)),
                                      mgr.category_of(layer))):
                item = QtWidgets.QTableWidgetItem(text)
                item.setData(0x100, layer)
                flags = Qt.ItemIsSelectable | Qt.ItemIsEnabled
                if c in (1, 2):
                    item.setCheckState(Qt.Checked if (state != "invisible" if c == 1 else state == "visible_only")
                                       else Qt.Unchecked)
                    if not work:
                        flags |= Qt.ItemIsUserCheckable
                    else:
                        flags = Qt.ItemIsSelectable
                item.setFlags(flags)
                t.setItem(r, c, item)
        t.resizeColumnsToContents()
        t.clearSelection()
        mode = t.selectionMode()
        t.setSelectionMode(QtWidgets.QAbstractItemView.MultiSelection)
        for r, layer in enumerate(layers):
            if layer in keep:
                t.selectRow(r)
        t.setSelectionMode(mode)
        t.verticalScrollBar().setValue(at)
        t.blockSignals(False)

    def _ticked(self, item):
        layer, on = item.data(0x100), item.checkState() == Qt.Checked
        rows = {self._layer(i.row()) for i in self.table.selectionModel().selectedRows()}
        layers = sorted(rows) if layer in rows else [layer]     # a tick on one of several chosen rows is for all
        if item.column() == 1:
            state = "selectable" if on else "invisible"
        elif item.column() == 2:
            state = "visible_only" if on else "selectable"
        else:
            return
        # not from inside the table's own change
        QtCore.QTimer.singleShot(0, lambda: self.do("state", layers, state))

    def _add_category(self):
        text, ok = QtWidgets.QInputDialog.getText(self, "Add Category", "Name and layers, for example  Fixtures 141-160")
        if ok and text.strip():
            self.add_category(text)

    def add_category(self, text):
        import re
        m = re.fullmatch(r"\s*(.+?)\s+(\d+)\s*(?:-\s*(\d+))?\s*", text)
        if m is None:
            self.message.setText("Give a name and a layer or a range: Fixtures 141-160")
            return
        self.do("category", m[1], int(m[2]), int(m[3] or m[2]))


def _reader(name):
    import FreeCAD as App

    def read():
        doc = App.getDocument(name)
        counts: dict[int, int] = {}
        for obj in layered(doc):
            if obj.TypeId != "App::Origin":
                counts[object_layer(obj)] = counts.get(object_layer(obj), 0) + 1
        chosen = []
        for obj in _selected(name):
            owner = layer_owner(obj)
            if owner is not None and (owner.Label, object_layer(owner)) not in chosen:
                chosen.append((owner.Label, object_layer(owner)))
        return load_layers(doc), counts, chosen
    return read


def _selected(name):
    import FreeCADGui as Gui
    return [s.Object for s in Gui.Selection.getSelectionEx(name) if s.Object is not None]


def _actor(name):
    import FreeCAD as App

    def act(what, *args):
        doc = App.getDocument(name)
        mgr = load_layers(doc)
        text = ""
        if what == "work":
            mgr.set_work_layer(args[0])
        elif what == "state":
            layers, state = args
            for layer in layers:
                if layer != mgr.work_layer:
                    mgr.set_state(layer, state)
        elif what == "category":
            mgr.add_category(*args)
        elif what == "forget":
            mgr.remove_category(args[0])
        doc.openTransaction("Move to Layer" if what == "move" else "Layer Settings")
        try:
            if what == "move":
                moved = move_to_layer(doc, _selected(name), args[0])
                text = f"{len(moved)} moved to layer {args[0]}."
                if not mgr.is_visible(args[0]):
                    text += " That layer is hidden."
            elif what == "arrange":
                text = f"{auto_assign_layers(doc)} objects sorted by kind."
            apply_layers_to_document(doc, load_layers(doc) if what == "move" else mgr)
        except Exception:
            doc.abortTransaction()
            raise
        doc.commitTransaction()
        return text
    return act


def open_layers(moving=False):
    import FreeCAD as App
    doc = App.ActiveDocument
    dialog = modeless.show(KEY, lambda parent: LayerSettingsDialog(_reader(doc.Name), _actor(doc.Name), parent), doc.Name)
    if moving:
        dialog.target.setFocus()
        dialog.target.selectAll()
    return dialog


class LayerSettingsCommand:
    def GetResources(self):
        return {
            "MenuText": "Layer Settings",
            "ToolTip": "Show, lock or hide whole layers (1-256), choose the work layer and see what is on each (NX: Ctrl+L)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        return open_layers()


class MoveToLayerCommand(LayerSettingsCommand):
    def GetResources(self):
        return {
            "MenuText": "Move to Layer",
            "ToolTip": "Put the selected bodies, sketches, datums or components on another layer",
            "Pixmap": "",
        }

    def Activated(self):
        return open_layers(moving=True)


COMMANDS = {
    "NXStyle_LayerSettings": LayerSettingsCommand(),
    "NXStyle_MoveToLayer": MoveToLayerCommand(),
}
