# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX 1-256 Layer Settings UI and FreeCAD document persistence (Ctrl+L)."""

from __future__ import annotations

from . import layers_core as core
from .qt import QtWidgets

_CONFIG_OBJ = "NXLayerSettingsStore"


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
    holder.LayerJson = mgr.to_json()


def object_layer(obj) -> int:
    if "NXLayer" in getattr(obj, "PropertiesList", []):
        return int(obj.NXLayer)
    return core.default_layer_for_type(getattr(obj, "TypeId", ""), getattr(obj, "Label", ""))


def set_object_layer(obj, layer: int) -> None:
    val = core.LayerManager._check_layer(layer)
    if "NXLayer" not in obj.PropertiesList:
        obj.addProperty("App::PropertyInteger", "NXLayer", "NXStyle", "Siemens NX layer number (1..256)")
    obj.NXLayer = val


def auto_assign_layers(doc) -> int:
    """Assign conventional NX layer numbers (Solids 1, Sketches 21, Datums 61, PMI 101...) to all objects."""
    count = 0
    for obj in doc.Objects:
        if obj.Name == _CONFIG_OBJ:
            continue
        if obj.isDerivedFrom("App::GeoFeature") or obj.TypeId == "App::Origin":
            set_object_layer(obj, core.default_layer_for_type(obj.TypeId, obj.Label))
            count += 1
    return count


def apply_layers_to_document(doc, mgr: core.LayerManager) -> int:
    """Apply visibility and selectability of ``mgr`` to every object in ``doc``."""
    updated = 0
    for obj in doc.Objects:
        if obj.Name == _CONFIG_OBJ:
            continue
        vo = getattr(obj, "ViewObject", None)
        if vo is None:
            continue
        if not (obj.isDerivedFrom("App::GeoFeature") or obj.TypeId == "App::Origin"):
            continue
        lay = object_layer(obj)
        vis = mgr.is_visible(lay)
        sel = mgr.is_selectable(lay)
        if bool(vo.Visibility) != vis:
            vo.Visibility = vis
            updated += 1
        if hasattr(vo, "Selectable") and bool(vo.Selectable) != sel:
            vo.Selectable = sel
    save_layers(doc, mgr)
    return updated


class LayerSettingsDialog(QtWidgets.QDialog):
    """Siemens NX 1-256 Layer Settings dialog (Ctrl+L)."""

    def __init__(self, mgr: core.LayerManager, on_apply=None, on_auto=None, parent=None):
        super().__init__(parent)
        self.setObjectName("NXLayerSettingsDialog")
        self.setWindowTitle("Layer Settings (1-256)")
        self.resize(520, 380)
        self.mgr = mgr
        self._on_apply = on_apply
        self._on_auto = on_auto

        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Work Layer (1-256):"))
        self.work_spin = QtWidgets.QSpinBox()
        self.work_spin.setObjectName("nxWorkLayerSpin")
        self.work_spin.setRange(core.MIN_LAYER, core.MAX_LAYER)
        self.work_spin.setValue(self.mgr.work_layer)
        self.work_spin.valueChanged.connect(self._on_work_changed)
        top.addWidget(self.work_spin)
        auto_btn = QtWidgets.QPushButton("Auto-Assign NX Layers")
        auto_btn.clicked.connect(self._auto_assign)
        top.addWidget(auto_btn)
        top.addStretch()
        lay.addLayout(top)

        self.table = QtWidgets.QTableWidget(len(self.mgr.categories), 3)
        self.table.setObjectName("nxLayerCategoryTable")
        self.table.setHorizontalHeaderLabels(["Category", "Layer Range", "State"])
        self._combos: dict[str, QtWidgets.QComboBox] = {}
        for r, (cat, (lo, hi)) in enumerate(self.mgr.categories.items()):
            self.table.setItem(r, 0, QtWidgets.QTableWidgetItem(cat))
            self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(f"{lo} - {hi}"))
            combo = QtWidgets.QComboBox()
            combo.addItem("Selectable", "selectable")
            combo.addItem("Visible Only", "visible_only")
            combo.addItem("Invisible", "invisible")
            cur_state = self.mgr.state_of(lo if lo != self.mgr.work_layer else min(lo + 1, hi))
            idx = combo.findData(cur_state)
            combo.setCurrentIndex(max(idx, 0))
            combo.currentIndexChanged.connect(lambda _i, c=cat, cb=combo: self._on_cat_changed(c, cb))
            self._combos[cat] = combo
            self.table.setCellWidget(r, 2, combo)
        lay.addWidget(self.table)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Apply | QtWidgets.QDialogButtonBox.Close)
        btns.button(QtWidgets.QDialogButtonBox.Apply).clicked.connect(self._apply)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _on_work_changed(self, val: int):
        self.mgr.set_work_layer(val)

    def _on_cat_changed(self, cat: str, combo: QtWidgets.QComboBox):
        self.mgr.set_category_state(cat, combo.currentData())

    def _auto_assign(self):
        if self._on_auto is not None:
            self._on_auto()

    def _apply(self):
        if self._on_apply is not None:
            self._on_apply(self.mgr)


class LayerSettingsCommand:
    def GetResources(self):
        return {
            "MenuText": "Layer Settings",
            "ToolTip": "Manage NX 1-256 layers, categories (Solids, Sketches, Datums, PMI), visibility and selectability (NX: Ctrl+L)",
            "Pixmap": "",
        }

    def IsActive(self):
        import FreeCAD as App
        return App.ActiveDocument is not None

    def Activated(self):
        import FreeCAD as App
        import FreeCADGui as Gui

        doc = App.ActiveDocument
        mgr = load_layers(doc)

        def _apply(m: core.LayerManager):
            doc.openTransaction("Layer Settings")
            apply_layers_to_document(doc, m)
            doc.commitTransaction()

        def _auto():
            doc.openTransaction("Auto-Assign NX Layers")
            auto_assign_layers(doc)
            apply_layers_to_document(doc, mgr)
            doc.commitTransaction()

        dlg = LayerSettingsDialog(mgr, on_apply=_apply, on_auto=_auto, parent=Gui.getMainWindow())
        dlg.exec()


COMMANDS = {
    "NXStyle_LayerSettings": LayerSettingsCommand(),
}
