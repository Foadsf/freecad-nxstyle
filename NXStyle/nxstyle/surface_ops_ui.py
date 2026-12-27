# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Surface Law Extension: extend a face boundary edge with linear length law, angle, and optional Thicken."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import surface_ops_core as core
from .block_ui import AngleField, BlockDialog, LengthField
from .qt import QtWidgets


def apply_law_extension(
    face,
    edge,
    length_start: float,
    length_end: float | None = None,
    angle_deg: float = 0.0,
    thickness: float = 0.0,
    samples: int = 16,
):
    """Build a ruled Law Extension surface from ``edge`` of ``face``, optionally thickened to a solid."""
    import Part

    l1 = float(length_start)
    l2 = l1 if length_end is None else float(length_end)
    problems = core.validate_law_extension(l1, l2, angle_deg, thickness)
    if problems:
        raise ValueError("; ".join(problems))

    u0, u1 = edge.ParameterRange
    f_com = face.CenterOfMass
    is_line = edge.Curve.__class__.__name__ == "Line"
    n_pts = 2 if is_line else max(4, int(samples))

    tip_pts = []
    for i in range(n_pts):
        s = i / float(n_pts - 1)
        u = u0 + s * (u1 - u0)
        pt = edge.valueAt(u)
        e_tan = edge.tangentAt(u)
        e_tan.normalize()
        uv = face.Surface.parameter(pt)
        f_norm = face.normalAt(uv[0], uv[1])
        f_norm.normalize()
        # Outward face tangent perpendicular to edge tangent, pointing away from face interior
        out_tan = e_tan.cross(f_norm)
        out_tan.normalize()
        if out_tan.dot(pt - f_com) < 0.0:
            out_tan = out_tan * -1.0
        ext_dir = App.Vector(*core.rotated_extension_direction(
            (out_tan.x, out_tan.y, out_tan.z),
            (f_norm.x, f_norm.y, f_norm.z),
            angle_deg,
        ))
        length_s = core.linear_law_length(s, l1, l2)
        tip_pts.append(pt + ext_dir * length_s)

    if is_line:
        tip_edge = Part.makeLine(tip_pts[0], tip_pts[-1])
    else:
        bs = Part.BSplineCurve()
        bs.interpolate(tip_pts)
        tip_edge = bs.toShape()

    sheet = Part.makeRuledSurface(edge, tip_edge)
    if sheet.isNull() or not sheet.isValid():
        raise ValueError("Law Extension failed to construct ruled surface")
    if float(thickness) > 1e-6:
        solid = sheet.makeOffsetShape(float(thickness), 1e-3, fill=True)
        if solid.isNull() or not solid.Solids or not solid.isValid():
            raise ValueError("Law Extension Thicken produced an invalid solid")
        return solid
    return sheet


class ParametricLawExtensionProxy:
    """Live parametric Surface Law Extension feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "LawExtension", "Parent object owning face and edge")
        if "FaceName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "FaceName", "LawExtension", "Reference face name on Base")
        if "EdgeName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "EdgeName", "LawExtension", "Boundary edge name on Base")
        if "LengthStart" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "LengthStart", "LawExtension", "Extension length at start (mm)")
        if "LengthEnd" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "LengthEnd", "LawExtension", "Extension length at end (mm)")
        if "AngleDeg" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "AngleDeg", "LawExtension", "Angle toward face normal (deg)")
        if "Thickness" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "Thickness", "LawExtension", "Optional Thicken thickness (0 = sheet)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or not obj.FaceName or not obj.EdgeName:
            return
        face = obj.Base.Shape.getElement(obj.FaceName)
        edge = obj.Base.Shape.getElement(obj.EdgeName)
        obj.Shape = apply_law_extension(
            face, edge, float(obj.LengthStart), float(obj.LengthEnd),
            angle_deg=float(obj.AngleDeg), thickness=float(obj.Thickness),
        )


def create_parametric_law_extension(
    doc, base_obj, face_name: str, edge_name: str,
    length_start: float, length_end: float | None = None,
    angle_deg: float = 0.0, thickness: float = 0.0,
):
    doc.openTransaction("Law Extension")
    try:
        obj = doc.addObject("Part::FeaturePython", "LawExtension")
        ParametricLawExtensionProxy(obj)
        obj.Label = "Law Extension"
        obj.Base = base_obj
        obj.FaceName = str(face_name)
        obj.EdgeName = str(edge_name)
        obj.LengthStart = float(length_start)
        obj.LengthEnd = float(length_start if length_end is None else length_end)
        obj.AngleDeg = float(angle_deg)
        obj.Thickness = float(thickness)
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.isValid():
            raise ValueError("Law Extension produced an invalid shape")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class LawExtensionPanel:
    def __init__(self, base_obj, face_name: str, edge_name: str):
        self.doc = App.ActiveDocument
        self.base_obj = base_obj
        self.face_name = face_name
        self.edge_name = edge_name
        dlg = BlockDialog("Law Extension")
        self.form = dlg
        sec = dlg.add_section("Surface Law Extension")
        sec.add_row("Reference", QtWidgets.QLabel(f"{base_obj.Label}.{face_name} / {edge_name}"))
        self.l1 = LengthField("nxLawExtL1", minimum=0.01, maximum=1e5)
        self.l1.set_value_mm(15.0)
        sec.add_row("Start Length", self.l1)
        self.l2 = LengthField("nxLawExtL2", minimum=0.01, maximum=1e5)
        self.l2.set_value_mm(15.0)
        sec.add_row("End Length", self.l2)
        self.ang = AngleField("nxLawExtAngle", minimum=-179.0, maximum=179.0)
        self.ang.set_value_deg(0.0)
        sec.add_row("Angle (0=Tangent, 90=Normal)", self.ang)
        self.thick = LengthField("nxLawExtThick", minimum=0.0, maximum=1e4)
        self.thick.set_value_mm(0.0)
        sec.add_row("Thicken Solid (0 = Sheet)", self.thick)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_law_extension(
                self.doc, self.base_obj, self.face_name, self.edge_name,
                self.l1.value_mm(), self.l2.value_mm(),
                angle_deg=self.ang.value_deg(), thickness=self.thick.value_mm(),
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Law Extension", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class LawExtensionCommand:
    def GetResources(self):
        return {
            "MenuText": "Law Extension",
            "ToolTip": "Extend a face boundary edge with linear length law, angle, and optional Thicken to solid",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        sel = Gui.Selection.getSelectionEx()
        owner = face_name = edge_name = None
        for s in sel:
            for sub in s.SubElementNames or []:
                if sub.startswith("Face") and face_name is None:
                    owner = s.Object
                    face_name = sub
                elif sub.startswith("Edge") and edge_name is None:
                    owner = owner or s.Object
                    edge_name = sub
        if owner is None or not face_name or not edge_name:
            Gui.getMainWindow().statusBar().showMessage(
                "Law Extension: select a reference face and one of its boundary edges first", 4000
            )
            return None
        panel = LawExtensionPanel(owner, face_name, edge_name)
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_LawExtension": LawExtensionCommand(),
}
