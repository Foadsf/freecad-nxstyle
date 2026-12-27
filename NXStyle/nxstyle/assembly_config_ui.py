# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Assembly Reference Sets and Assembly Arrangements UI + FreeCAD persistence.

- NXStyle_ReferenceSets: switch component or assembly visibility cleanly between
  Model (solids only), Entire Part (solids + datums + sketches), and Empty.
- NXStyle_Arrangements: capture, switch, diff, and persist named multi-configuration
  component placements inside one assembly document.
"""

from __future__ import annotations

from . import assembly_config_core as core
from .qt import QtWidgets

_STORE_OBJ = "NXArrangementsStore"


def apply_reference_set(doc, ref_set: str, objects=None) -> int:
    """Apply ``ref_set`` ('Model' / 'Entire Part' / 'Empty') to ``objects`` (or whole doc).

    Returns the number of objects whose visibility was updated.
    """
    if ref_set not in core.REFERENCE_SETS:
        raise ValueError(f"Unknown reference set {ref_set!r}")
    targets = list(objects) if objects else list(doc.Objects)
    # Expand container groups (App::Part / PartDesign::Body / Assembly::AssemblyObject)
    expanded = []
    seen = set()

    def _visit(o):
        if o.Name in seen:
            return
        seen.add(o.Name)
        expanded.append(o)
        for child in getattr(o, "Group", None) or []:
            _visit(child)

    for o in targets:
        _visit(o)

    changed = 0
    for o in expanded:
        vo = getattr(o, "ViewObject", None)
        if vo is None:
            continue
        if o.TypeId == "App::Origin":
            continue
        want = core.classify_for_reference_set(o.TypeId, ref_set)
        if bool(vo.Visibility) != want:
            vo.Visibility = want
            changed += 1
    return changed


def _placement_tuple(obj) -> list[float]:
    pl = obj.Placement
    b = pl.Base
    q = pl.Rotation.Q
    return [float(b.x), float(b.y), float(b.z), float(q[0]), float(q[1]), float(q[2]), float(q[3])]


def _set_placement(obj, vals: list[float]) -> None:
    import FreeCAD as App

    if len(vals) != 7:
        return
    obj.Placement = App.Placement(
        App.Vector(vals[0], vals[1], vals[2]),
        App.Rotation(vals[3], vals[4], vals[5], vals[6]),
    )


def load_arrangements(doc) -> core.ArrangementStore:
    holder = doc.getObject(_STORE_OBJ)
    if holder is None or "ArrangementJson" not in holder.PropertiesList:
        return core.ArrangementStore()
    return core.ArrangementStore.from_json(holder.ArrangementJson)


def save_arrangements(doc, store: core.ArrangementStore) -> None:
    holder = doc.getObject(_STORE_OBJ)
    if holder is None:
        holder = doc.addObject("App::FeaturePython", _STORE_OBJ)
        holder.Label = "Assembly Arrangements"
    if "ArrangementJson" not in holder.PropertiesList:
        holder.addProperty("App::PropertyString", "ArrangementJson", "NXStyle", "Named assembly arrangements JSON")
    holder.ArrangementJson = store.to_json()


def capture_arrangement(doc, name: str, store: core.ArrangementStore | None = None) -> core.ArrangementStore:
    """Capture current placements of movable objects in ``doc`` under ``name``."""
    st = store if store is not None else load_arrangements(doc)
    placements: dict[str, list[float]] = {}
    suppressed: list[str] = []
    for o in doc.Objects:
        if o.Name == _STORE_OBJ:
            continue
        if hasattr(o, "Placement") and o.isDerivedFrom("App::GeoFeature"):
            placements[o.Name] = _placement_tuple(o)
        if "Suppressed" in o.PropertiesList and bool(o.Suppressed):
            suppressed.append(o.Name)
    st.save(name, placements, suppressed=suppressed)
    save_arrangements(doc, st)
    return st


def restore_arrangement(doc, name: str, store: core.ArrangementStore | None = None) -> int:
    """Restore placements from arrangement ``name`` onto objects in ``doc``."""
    st = store if store is not None else load_arrangements(doc)
    entry = st.get(name)
    restored = 0
    sup_set = set(entry.get("suppressed") or [])
    for obj_name, vals in entry["placements"].items():
        obj = doc.getObject(obj_name)
        if obj is not None and hasattr(obj, "Placement"):
            _set_placement(obj, vals)
            restored += 1
        if obj is not None and "Suppressed" in obj.PropertiesList:
            obj.Suppressed = obj_name in sup_set
    st.active = name
    save_arrangements(doc, st)
    doc.recompute()
    return restored


class ReferenceSetsDialog(QtWidgets.QDialog):
    def __init__(self, on_apply=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXReferenceSetsDialog")
        self.setWindowTitle("Reference Sets")
        self.resize(340, 160)
        self._on_apply = on_apply

        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel("Apply Reference Set to selected components (or whole assembly):"))
        self.combo = QtWidgets.QComboBox()
        self.combo.setObjectName("nxReferenceSetCombo")
        for rs in core.REFERENCE_SETS:
            self.combo.addItem(rs, rs)
        lay.addWidget(self.combo)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Close)
        btns.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self._apply)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _apply(self):
        if self._on_apply is not None:
            self._on_apply(self.combo.currentData())


class ArrangementsDialog(QtWidgets.QDialog):
    def __init__(self, store: core.ArrangementStore, on_capture=None, on_restore=None, on_delete=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXArrangementsDialog")
        self.setWindowTitle("Assembly Arrangements")
        self.resize(440, 300)
        self.store = store
        self._on_capture = on_capture
        self._on_restore = on_restore
        self._on_delete = on_delete

        lay = QtWidgets.QVBoxLayout(self)
        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setObjectName("nxArrangementsList")
        lay.addWidget(self.list_widget)

        row = QtWidgets.QHBoxLayout()
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setPlaceholderText("Arrangement name (e.g. Open, Closed, Service)")
        row.addWidget(self.name_edit)
        cap_btn = QtWidgets.QPushButton("Capture Current")
        cap_btn.clicked.connect(self._capture)
        row.addWidget(cap_btn)
        lay.addLayout(row)

        bar = QtWidgets.QHBoxLayout()
        for label, slot in (("Activate", self._activate), ("Delete", self._delete)):
            b = QtWidgets.QPushButton(label)
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addStretch()
        close_btn = QtWidgets.QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        bar.addWidget(close_btn)
        lay.addLayout(bar)
        self._refresh()

    def _refresh(self):
        self.list_widget.clear()
        for name in self.store.names():
            suffix = "  [Active]" if name == self.store.active else ""
            self.list_widget.addItem(f"{name}{suffix}")

    def _selected_name(self) -> str:
        item = self.list_widget.currentItem()
        if item is None:
            return ""
        return item.text().replace("  [Active]", "").strip()

    def _capture(self):
        name = self.name_edit.text().strip()
        if not name:
            return
        if self._on_capture is not None:
            self._on_capture(name)
        else:
            self.store.save(name, {})
        self.name_edit.clear()
        self._refresh()

    def _activate(self):
        name = self._selected_name()
        if not name:
            return
        if self._on_restore is not None:
            self._on_restore(name)
        else:
            self.store.active = name
        self._refresh()

    def _delete(self):
        name = self._selected_name()
        if not name:
            return
        if self._on_delete is not None:
            self._on_delete(name)
        else:
            self.store.delete(name)
        self._refresh()


class ReferenceSetsCommand:
    def GetResources(self):
        return {
            "MenuText": "Reference Sets",
            "ToolTip": "Switch components between Model (solids only), Entire Part, and Empty (NX: Assemblies > Reference Sets)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui

        doc = App.ActiveDocument
        sel = Gui.Selection.getSelection()

        def _apply(ref_set: str):
            doc.openTransaction(f"Reference Set: {ref_set}")
            try:
                apply_reference_set(doc, ref_set, sel or None)
                doc.commitTransaction()
            except Exception:
                doc.abortTransaction()
                raise

        dlg = ReferenceSetsDialog(on_apply=_apply, parent=Gui.getMainWindow())
        dlg.exec()


class ArrangementsCommand:
    def GetResources(self):
        return {
            "MenuText": "Arrangements",
            "ToolTip": "Capture and switch named multi-configuration component placements in one assembly (NX: Assemblies > Arrangements)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui

        doc = App.ActiveDocument
        store = load_arrangements(doc)

        def _cap(name: str):
            doc.openTransaction(f"Capture Arrangement {name}")
            capture_arrangement(doc, name, store)
            doc.commitTransaction()

        def _res(name: str):
            doc.openTransaction(f"Activate Arrangement {name}")
            restore_arrangement(doc, name, store)
            doc.commitTransaction()

        def _del(name: str):
            doc.openTransaction(f"Delete Arrangement {name}")
            store.delete(name)
            save_arrangements(doc, store)
            doc.commitTransaction()

        dlg = ArrangementsDialog(store, _cap, _res, _del, parent=Gui.getMainWindow())
        dlg.exec()


COMMANDS = {
    "NXStyle_ReferenceSets": ReferenceSetsCommand(),
    "NXStyle_Arrangements": ArrangementsCommand(),
}
