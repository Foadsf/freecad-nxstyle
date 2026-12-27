# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Variable-Radius Edge Blend: live parametric OCCT linear-taper fillet (R_start -> R_end)."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import var_blend_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets


def apply_variable_blend(shape, edges, start_radius: float, end_radius: float):
    """Apply a true OCCT linear variable-radius fillet (``start_radius -> end_radius``) to ``edges``."""
    problems = core.validate_variable_blend(start_radius, end_radius, len(edges))
    if problems:
        raise ValueError("; ".join(problems))
    r1 = float(start_radius)
    r2 = float(end_radius)
    res = shape.makeFillet(r1, r2, list(edges))
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Variable-Radius Blend produced an invalid solid")
    return res


class ParametricVariableBlendProxy:
    """Live parametric Variable-Radius Edge Blend feature (works on PartDesign bodies and STEP/.prt solids)."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "VariableBlend", "Source solid to blend")
        if "EdgeNames" not in obj.PropertiesList:
            obj.addProperty("App::PropertyStringList", "EdgeNames", "VariableBlend", "Target edge names on Base")
        if "StartRadius" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "StartRadius", "VariableBlend", "Blend radius at edge start (mm)")
        if "EndRadius" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "EndRadius", "VariableBlend", "Blend radius at edge end (mm)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or getattr(obj.Base, "Shape", None) is None or obj.Base.Shape.isNull():
            return
        if not obj.EdgeNames:
            return
        edges = [obj.Base.Shape.getElement(name) for name in obj.EdgeNames]
        obj.Shape = apply_variable_blend(obj.Base.Shape, edges, float(obj.StartRadius), float(obj.EndRadius))


def create_parametric_variable_blend(doc, base_obj, edge_names: list[str], start_radius: float, end_radius: float):
    doc.openTransaction("Variable-Radius Blend")
    try:
        obj = doc.addObject("Part::FeaturePython", "VariableBlend")
        ParametricVariableBlendProxy(obj)
        obj.Label = "Variable Blend"
        obj.Base = base_obj
        obj.EdgeNames = list(edge_names)
        obj.StartRadius = float(start_radius)
        obj.EndRadius = float(end_radius)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Variable-Radius Blend produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class VariableBlendPanel:
    def __init__(self, base_obj, edge_names: list[str]):
        self.doc = App.ActiveDocument
        self.base_obj = base_obj
        self.edge_names = list(edge_names)
        dlg = BlockDialog("Variable-Radius Blend")
        self.form = dlg
        sec = dlg.add_section("Variable Blend (Parametric)")
        sec.add_row("Edges", QtWidgets.QLabel(f"{base_obj.Label}: {', '.join(edge_names[:4])}"))
        self.r_start = LengthField("nxVarBlendStart", minimum=0.01, maximum=1e5)
        self.r_start.set_value_mm(1.0)
        sec.add_row("Start Radius", self.r_start)
        self.r_end = LengthField("nxVarBlendEnd", minimum=0.01, maximum=1e5)
        self.r_end.set_value_mm(4.0)
        sec.add_row("End Radius", self.r_end)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_variable_blend(
                self.doc, self.base_obj, self.edge_names,
                self.r_start.value_mm(), self.r_end.value_mm(),
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Variable-Radius Blend", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class VariableBlendCommand:
    def GetResources(self):
        return {
            "MenuText": "Variable-Radius Blend",
            "ToolTip": "Live parametric linear variable-radius edge fillet (Start Radius -> End Radius) on any solid",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        sel = Gui.Selection.getSelectionEx()
        edges = []
        owner = None
        for s in sel:
            e_subs = [sub for sub in (s.SubElementNames or []) if sub.startswith("Edge")]
            if e_subs:
                owner = s.Object
                edges = e_subs
                break
        if owner is None or not edges:
            Gui.getMainWindow().statusBar().showMessage(
                "Variable-Radius Blend: select one or more solid edges first", 4000
            )
            return None
        panel = VariableBlendPanel(owner, edges)
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_VariableBlend": VariableBlendCommand(),
}
