# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX ISO 10303-42 Analytical Clothoid (Euler Spiral) Curve feature with offset cusp guard."""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import clothoid_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets


def build_clothoid_shape(clothoid_constant: float, arc_length: float, samples: int = 41, offset_d: float = 0.0):
    """Build a smooth OCCT BSplineCurve clothoid (and optional curvature-checked 2D offset curve)."""
    import Part

    data = core.sample_clothoid_points(clothoid_constant, arc_length, samples=samples, offset_d=offset_d)
    bs = Part.BSplineCurve()
    bs.interpolate([App.Vector(*p) for p in data["points"]])
    base_edge = bs.toShape()
    if data["offset_points"]:
        bs_off = Part.BSplineCurve()
        bs_off.interpolate([App.Vector(*p) for p in data["offset_points"]])
        return Part.makeCompound([base_edge, bs_off.toShape()])
    return base_edge


class ParametricClothoidProxy:
    """Live parametric ISO 10303-42 Clothoid (Euler Spiral) curve feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "ClothoidConstant" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "ClothoidConstant", "Clothoid", "ISO 10303-42 clothoid constant A (mm)")
        if "ArcLength" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "ArcLength", "Clothoid", "Signed total arc length s (mm)")
        if "OffsetDistance" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "OffsetDistance", "Clothoid", "Optional 2D normal offset (0 = none; guarded < rho_min)")
        if "Samples" not in obj.PropertiesList:
            obj.addProperty("App::PropertyInteger", "Samples", "Clothoid", "Interpolation station count")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        obj.Shape = build_clothoid_shape(
            float(obj.ClothoidConstant),
            float(obj.ArcLength),
            samples=max(8, int(obj.Samples)),
            offset_d=float(obj.OffsetDistance),
        )


def create_parametric_clothoid(
    doc,
    clothoid_constant: float = 30.0,
    arc_length: float = 40.0,
    offset_d: float = 0.0,
    samples: int = 41,
):
    doc.openTransaction("Clothoid Curve")
    try:
        obj = doc.addObject("Part::FeaturePython", "ClothoidCurve")
        ParametricClothoidProxy(obj)
        obj.Label = "Clothoid (Euler Spiral)"
        obj.ClothoidConstant = float(clothoid_constant)
        obj.ArcLength = float(arc_length)
        obj.OffsetDistance = float(offset_d)
        obj.Samples = int(samples)
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Edges:
            raise ValueError("Clothoid Curve produced invalid geometry")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class ClothoidPanel:
    def __init__(self):
        self.doc = App.ActiveDocument
        dlg = BlockDialog("Clothoid (Euler Spiral)")
        self.form = dlg
        sec = dlg.add_section("ISO 10303-42 Clothoid")
        self.const_a = LengthField("nxClothoidA", minimum=0.5, maximum=1e6)
        self.const_a.set_value_mm(30.0)
        sec.add_row("Clothoid Constant A", self.const_a)
        self.arc_len = LengthField("nxClothoidLen", minimum=-1e6, maximum=1e6)
        self.arc_len.set_value_mm(40.0)
        sec.add_row("Arc Length s", self.arc_len)
        self.offset_d = LengthField("nxClothoidOffset", minimum=-1e5, maximum=1e5)
        self.offset_d.set_value_mm(0.0)
        sec.add_row("2D Offset (0 = none)", self.offset_d)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_clothoid(
                self.doc, self.const_a.value_mm(), self.arc_len.value_mm(), self.offset_d.value_mm()
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Clothoid Curve", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ClothoidCommand:
    def GetResources(self):
        return {
            "MenuText": "Clothoid (Euler Spiral)",
            "ToolTip": "Create a C2 curvature-linear ISO 10303-42 Clothoid (Euler Spiral) curve with curvature-bounded offset guard",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        panel = ClothoidPanel()
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_ClothoidCurve": ClothoidCommand(),
}
