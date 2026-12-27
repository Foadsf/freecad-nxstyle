# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Tube feature dialog (Block UI) over OCCT pipe sweeping.

Sweeps a solid circular rod or hollow circular pipe along selected edges or a sketch,
supporting Boolean None (new object), Unite, and Subtract in a single undo transaction.
"""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import tube_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets

_remembered: dict = {}


def _selected_path_edges():
    """Collect selected 3D edges or curves from a selected sketch/wire."""
    edges = []
    for sel in Gui.Selection.getSelectionEx("", 0):
        if sel.SubObjects:
            for sub in sel.SubObjects:
                if getattr(sub, "ShapeType", "") == "Edge":
                    edges.append(sub)
                elif getattr(sub, "ShapeType", "") == "Wire":
                    edges.extend(sub.Edges)
        else:
            shape = getattr(sel.Object, "Shape", None)
            if shape is not None and not shape.isNull() and shape.Edges:
                edges.extend(shape.Edges)
    return edges


def build_tube_shape(edges, outer_diameter: float, inner_diameter: float = 0.0, frenet: bool = False):
    """Build a solid or hollow circular tube along ``edges`` using OCCT makePipeShell."""
    import Part

    if not edges:
        raise ValueError("Tube requires at least one path edge")
    wires = Part.sortEdges(list(edges))
    if not wires:
        raise ValueError("Selected edges could not be ordered into a path wire")
    solids = []
    for group in wires:
        spine = Part.Wire(group)
        e0 = spine.Edges[0]
        p0 = e0.valueAt(e0.FirstParameter)
        t0 = e0.tangentAt(e0.FirstParameter)
        outer_circle = Part.Wire([Part.Circle(p0, t0, 0.5 * float(outer_diameter)).toShape()])
        outer_solid = spine.makePipeShell([outer_circle], True, bool(frenet))
        if inner_diameter > 0.0:
            inner_circle = Part.Wire([Part.Circle(p0, t0, 0.5 * float(inner_diameter)).toShape()])
            inner_solid = spine.makePipeShell([inner_circle], True, bool(frenet))
            tube_solid = outer_solid.cut(inner_solid)
        else:
            tube_solid = outer_solid
        solids.append(tube_solid)
    return solids[0] if len(solids) == 1 else Part.makeCompound(solids)


class TubePanel:
    def __init__(self, edges):
        self.edges = list(edges)
        self.doc = App.ActiveDocument
        dlg = BlockDialog("Tube")
        self.dialog = dlg
        self.form = dlg

        sec_path = dlg.add_section("Path")
        self.path_label = QtWidgets.QLabel(f"{len(self.edges)} edge(s) selected")
        sec_path.add_widget(self.path_label)

        sec_dim = dlg.add_section("Cross Section")
        self.outer = LengthField("nxTubeOuterDiameter", minimum=0.001)
        sec_dim.add_row("Outer Diameter", self.outer)
        self.inner = LengthField("nxTubeInnerDiameter", minimum=0.0)
        sec_dim.add_row("Inner Diameter", self.inner)
        self.wall_label = QtWidgets.QLabel("")
        sec_dim.add_row("Wall Thickness", self.wall_label)

        sec_bool = dlg.add_section("Boolean")
        self.boolean = QtWidgets.QComboBox()
        self.boolean.setObjectName("nxTubeBoolean")
        for key, label in core.BOOLEANS:
            self.boolean.addItem(label, key)
        sec_bool.add_row("Boolean", self.boolean)

        self.frenet = QtWidgets.QCheckBox("Frenet frame")
        self.frenet.setObjectName("nxTubeFrenet")
        sec_bool.add_widget(self.frenet)

        dlg.finish()
        params = core.merged(remembered=_remembered)
        self.outer.set_value_mm(params["outer_diameter"])
        self.inner.set_value_mm(params["inner_diameter"])
        self.boolean.setCurrentIndex(max(self.boolean.findData(params["boolean"]), 0))
        self.frenet.setChecked(bool(params["frenet"]))
        self.outer.changed.connect(self._update_wall)
        self.inner.changed.connect(self._update_wall)
        self._update_wall()

    def values(self) -> dict:
        return {
            "outer_diameter": self.outer.value_mm(),
            "inner_diameter": self.inner.value_mm(),
            "boolean": self.boolean.currentData(),
            "frenet": self.frenet.isChecked(),
        }

    def _update_wall(self):
        v = self.values()
        problems = core.validate(v, edge_count=len(self.edges))
        if problems:
            self.wall_label.setText(problems[0])
        elif v["inner_diameter"] > 0:
            wt = core.wall_thickness(v["outer_diameter"], v["inner_diameter"])
            self.wall_label.setText(f"{wt:.3f} mm (hollow)")
        else:
            self.wall_label.setText("Solid rod")

    def accept(self):
        v = self.values()
        problems = core.validate(v, edge_count=len(self.edges))
        if problems:
            QtWidgets.QMessageBox.warning(self.form, "Tube", "\n".join(problems))
            return False
        try:
            shape = build_tube_shape(
                self.edges, v["outer_diameter"], v["inner_diameter"], v["frenet"]
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Tube", str(exc))
            return False
        doc = self.doc
        doc.openTransaction("Tube")
        try:
            op = v["boolean"]
            target = None
            if op in ("unite", "subtract"):
                for obj in doc.Objects:
                    if hasattr(obj, "Shape") and not obj.Shape.isNull() and obj.Shape.Solids:
                        if getattr(obj, "ViewObject", None) is None or obj.ViewObject.Visibility:
                            target = obj
                            break
            if op == "unite" and target is not None:
                res = doc.addObject("Part::Feature", "TubeUnite")
                res.Label = "Tube (Unite)"
                res.Shape = target.Shape.fuse(shape)
                if getattr(target, "ViewObject", None) is not None:
                    target.ViewObject.Visibility = False
            elif op == "subtract" and target is not None:
                res = doc.addObject("Part::Feature", "TubeSubtract")
                res.Label = "Tube (Subtract)"
                res.Shape = target.Shape.cut(shape)
                if getattr(target, "ViewObject", None) is not None:
                    target.ViewObject.Visibility = False
            else:
                res = doc.addObject("Part::Feature", "Tube")
                res.Label = "Tube"
                res.Shape = shape
            doc.recompute()
            doc.commitTransaction()
        except Exception as exc:
            doc.abortTransaction()
            QtWidgets.QMessageBox.warning(self.form, "Tube", str(exc))
            return False
        _remembered.update(v)
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class TubeCommand:
    def GetResources(self):
        return {
            "MenuText": "Tube",
            "ToolTip": "Sweep a solid or hollow circular tube along selected path edges or a sketch (NX: Feature > More > Tube)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        edges = _selected_path_edges()
        if not edges:
            Gui.getMainWindow().statusBar().showMessage(
                "Tube: select one or more path edges or a sketch first", 4000
            )
            return None
        panel = TubePanel(edges)
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_Tube": TubeCommand(),
}
