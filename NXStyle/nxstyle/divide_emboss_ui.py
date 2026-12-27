# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Divide Face and Emboss features: live parametric OCCT B-rep operations.

- NXStyle_DivideFace: splits a face of a solid using a plane, sketch, or wire without
  cutting the solid apart (ideal for FEA boundary zones, localized PMI, and selective coatings).
- NXStyle_Emboss: projects a closed 2D profile onto a planar or curved target face and raises
  (pad) or recesses (pocket) it by a parametric depth with optional draft angle.
"""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import divide_emboss_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets


def _wire_plane_normal(wire) -> App.Vector:
    import Part
    try:
        face = Part.Face(wire)
        u0, u1, v0, v1 = face.ParameterRange
        n = face.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
        if n.Length > 1e-12:
            n.normalize()
            return n
    except Exception:
        pass
    pts = [v.Point for v in wire.Vertexes]
    if len(pts) >= 3:
        n = (pts[1] - pts[0]).cross(pts[2] - pts[0])
        if n.Length > 1e-12:
            n.normalize()
            return n
    return App.Vector(0, 0, 1)


def apply_divide_face(solid_shape, divider_shape, face_name: str | None = None):
    """Split face(s) of ``solid_shape`` along ``divider_shape`` while preserving a single manifold solid.

    ``divider_shape`` may be a planar/curved ``Face``, an ``Edge``/``Wire``/``Sketch`` curve,
    or a datum plane shape. The resulting solid preserves the exact original volume while
    imprinting clean sub-faces on the boundary shell.
    """
    import Part

    if solid_shape is None or solid_shape.isNull() or not solid_shape.Solids:
        raise ValueError("Divide Face requires a valid solid target")
    if divider_shape is None or divider_shape.isNull():
        raise ValueError("Divide Face requires a valid splitting curve or face")

    diag = max(solid_shape.BoundBox.DiagonalLength, 20.0)
    # Build a splitting sheet tool from divider_shape
    if divider_shape.Faces:
        tool = divider_shape
    else:
        # Extrude edges/wires through the target face along the target face normal (or wire plane normal)
        if face_name:
            tface = solid_shape.getElement(face_name)
            u0, u1, v0, v1 = tface.ParameterRange
            dir_v = tface.normalAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
            if dir_v.Length < 1e-12:
                dir_v = App.Vector(0, 0, 1)
            dir_v.normalize()
            # Keep cutter local to the target face so opposite faces are not accidentally split
            shift = -dir_v * 1.0
            span = dir_v * 2.0
            base_w = divider_shape.copy()
            # Project/place wire onto target face plane if offset along dir_v
            if tface.Surface.__class__.__name__ == "Plane":
                d_off = (tface.CenterOfMass - base_w.BoundBox.Center).dot(dir_v)
                base_w.translate(dir_v * d_off)
            base_w.translate(shift)
            tool = base_w.extrude(span)
        else:
            dir_v = App.Vector(0, 0, 1)
            if divider_shape.Wires:
                dir_v = _wire_plane_normal(divider_shape.Wires[0])
            base_w = divider_shape.copy()
            base_w.translate(-dir_v * diag)
            tool = base_w.extrude(dir_v * (2.0 * diag))

    # Split ONLY the outer shell faces (never splitting the interior solid into two solids)
    target_faces = list(solid_shape.Faces)
    if face_name:
        idx = int(face_name.replace("Face", "")) - 1
        tface = target_faces[idx]
        fused, _map = tface.generalFuse([tool])
        # Keep only pieces lying on tface (filter out tool faces by centroid/area projection)
        kept = []
        for f in fused.Faces:
            if f.Area < 1e-7:
                continue
            u0, u1, v0, v1 = f.ParameterRange
            pt = f.valueAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
            if tface.distToShape(Part.Vertex(pt))[0] < 1e-3:
                kept.append(f)
        if len(kept) <= 1:
            raise ValueError("Divider did not split the selected face into multiple regions")
        new_faces = [f for i, f in enumerate(target_faces) if i != idx] + kept
    else:
        shell = solid_shape.Shells[0]
        fused, _map = shell.generalFuse([tool])
        kept = []
        for f in fused.Faces:
            if f.Area < 1e-7:
                continue
            u0, u1, v0, v1 = f.ParameterRange
            pt = f.valueAt(0.5 * (u0 + u1), 0.5 * (v0 + v1))
            if shell.distToShape(Part.Vertex(pt))[0] < 1e-3:
                kept.append(f)
        if len(kept) <= len(target_faces):
            raise ValueError("Divider did not split any face of the solid")
        new_faces = kept

    new_shell = Part.Shell(new_faces)
    new_shell.sewShape()
    new_solid = Part.Solid(new_shell)
    if new_solid.Volume < 0.0:
        new_solid.reverse()
    if new_solid.isNull() or not new_solid.isValid():
        raise ValueError("Divide Face produced an invalid solid")
    return new_solid


def apply_emboss(
    solid_shape,
    profile_shape,
    depth: float,
    direction: tuple[float, float, float] | None = None,
    draft_angle_deg: float = 0.0,
    target_face=None,
):
    """Raise (``depth > 0``) or recess (``depth < 0``) a closed profile onto a planar or curved solid face."""
    import Part

    if solid_shape is None or solid_shape.isNull() or not solid_shape.Solids:
        raise ValueError("Emboss requires a valid target solid")
    if profile_shape is None or profile_shape.isNull():
        raise ValueError("Emboss requires a closed sketch/wire profile")

    wires = list(profile_shape.Wires)
    if not wires and profile_shape.Edges:
        wires = [Part.Wire(Part.__sortEdges__(profile_shape.Edges))]
    if not wires or not wires[0].isClosed():
        raise ValueError("Emboss profile must be a closed wire")
    wire = wires[0]

    if direction is None:
        n_vec = _wire_plane_normal(wire)
        dir_tuple = (float(n_vec.x), float(n_vec.y), float(n_vec.z))
    else:
        dir_tuple = tuple(float(c) for c in direction)

    problems = core.validate_emboss(depth, draft_angle_deg, dir_tuple)
    if problems:
        raise ValueError("; ".join(problems))

    d_vec = App.Vector(*dir_tuple)
    d_vec.normalize()
    dist = float(depth)
    is_raise = dist > 0.0
    h = abs(dist)

    # Curved target face path: constant-depth emboss following target_face curvature!
    if target_face is not None and target_face.Surface.__class__.__name__ != "Plane":
        diag = max(solid_shape.BoundBox.DiagonalLength, 20.0)
        pface = Part.Face(wire)
        # Ensure prism cuts cleanly across the target surface
        p_start = pface.copy()
        p_start.translate(-d_vec * diag)
        prism = p_start.extrude(d_vec * (2.0 * diag))
        # Determine outward normal sign of target_face so +depth raises outward and -depth recesses inward
        u0, u1, v0, v1 = target_face.ParameterRange
        um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
        fn = target_face.normalAt(um, vm)
        fn.normalize()
        pt = target_face.valueAt(um, vm)
        eps = max(min(diag * 1e-4, 0.05), 1e-4)
        outward_sign = -1.0 if solid_shape.isInside(pt + fn * eps, 1e-6, False) else 1.0
        off_dist = outward_sign * dist
        thick_shell = target_face.makeOffsetShape(off_dist, 1e-3, fill=True)
        emboss_solid = prism.common(thick_shell)
        if emboss_solid.isNull() or not emboss_solid.Solids:
            raise ValueError("Emboss profile did not intersect the curved target face")
        if len(emboss_solid.Solids) > 1:
            # Closed curved faces (e.g. full cylinder) intersect twice along a ray: keep near side facing profile
            p_ref = pface.CenterOfMass
            emboss_solid = min(emboss_solid.Solids, key=lambda s: (s.CenterOfMass - p_ref).Length)
        res = solid_shape.fuse(emboss_solid) if is_raise else solid_shape.cut(emboss_solid)
        res = res.removeSplitter()
        if res.isNull() or not res.Solids or not res.isValid():
            raise ValueError("Curved-face Emboss produced an invalid solid")
        return res

    # Planar target path (with optional draft via offset loft)
    eps = 0.05
    if abs(float(draft_angle_deg)) > 1e-4:
        off = core.emboss_taper_offset(h, draft_angle_deg)
        w0 = wire.copy()
        if is_raise:
            w0.translate(-d_vec * eps)
            w_tip = wire.makeOffset2D(off)
            w_tip.translate(d_vec * h)
        else:
            w0.translate(d_vec * eps)
            w_tip = wire.makeOffset2D(off)
            w_tip.translate(-d_vec * h)
        emboss_solid = Part.makeLoft([w0, w_tip], True, True)
    else:
        pface = Part.Face(wire)
        if is_raise:
            p0 = pface.copy()
            p0.translate(-d_vec * eps)
            emboss_solid = p0.extrude(d_vec * (h + eps))
        else:
            p0 = pface.copy()
            p0.translate(d_vec * eps)
            emboss_solid = p0.extrude(-d_vec * (h + eps))

    res = solid_shape.fuse(emboss_solid) if is_raise else solid_shape.cut(emboss_solid)
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Emboss produced an invalid solid")
    return res


class ParametricDivideFaceProxy:
    """Live parametric Divide Face feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "DivideFace", "Target solid to imprint")
        if "Divider" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Divider", "DivideFace", "Splitting plane, sketch, or curve")
        if "FaceName" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "FaceName", "DivideFace", "Optional target Face name (blank = whole shell)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or obj.Divider is None:
            return
        fname = obj.FaceName.strip() or None
        obj.Shape = apply_divide_face(obj.Base.Shape, obj.Divider.Shape, face_name=fname)


class ParametricEmbossProxy:
    """Live parametric Emboss (pad or recess, planar or curved target face) feature."""

    def __init__(self, obj):
        obj.Proxy = self
        self._ensure_props(obj)

    @staticmethod
    def _ensure_props(obj):
        if "Base" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Base", "Emboss", "Target solid")
        if "Profile" not in obj.PropertiesList:
            obj.addProperty("App::PropertyLink", "Profile", "Emboss", "Closed sketch or wire profile")
        if "TargetFace" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "TargetFace", "Emboss", "Optional curved target face name on Base")
        if "Depth" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "Depth", "Emboss", "Signed depth (+ raise, - recess) in mm")
        if "DraftAngle" not in obj.PropertiesList:
            obj.addProperty("App::PropertyFloat", "DraftAngle", "Emboss", "Draft taper angle in degrees")
        if "Direction" not in obj.PropertiesList:
            obj.addProperty("App::PropertyVector", "Direction", "Emboss", "Projection direction (0,0,0 = profile normal)")

    def onDocumentRestored(self, obj):
        self._ensure_props(obj)

    def dumps(self):
        return None

    def loads(self, state):
        return None

    def execute(self, obj):
        if obj.Base is None or obj.Profile is None:
            return
        tface = obj.Base.Shape.getElement(obj.TargetFace) if obj.TargetFace.strip() else None
        dv = obj.Direction
        d_tup = (float(dv.x), float(dv.y), float(dv.z)) if dv.Length > 1e-9 else None
        obj.Shape = apply_emboss(
            obj.Base.Shape, obj.Profile.Shape, float(obj.Depth),
            direction=d_tup, draft_angle_deg=float(obj.DraftAngle), target_face=tface,
        )


def create_parametric_divide_face(doc, base_obj, divider_obj, face_name: str = ""):
    doc.openTransaction("Divide Face")
    try:
        obj = doc.addObject("Part::FeaturePython", "DivideFace")
        ParametricDivideFaceProxy(obj)
        obj.Label = "Divide Face"
        obj.Base = base_obj
        obj.Divider = divider_obj
        obj.FaceName = str(face_name or "")
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Divide Face produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


def create_parametric_emboss(
    doc, base_obj, profile_obj, depth: float,
    draft_angle_deg: float = 0.0, target_face_name: str = "",
    direction: tuple[float, float, float] | None = None,
):
    doc.openTransaction("Emboss")
    try:
        obj = doc.addObject("Part::FeaturePython", "Emboss")
        ParametricEmbossProxy(obj)
        obj.Label = "Emboss"
        obj.Base = base_obj
        obj.Profile = profile_obj
        obj.TargetFace = str(target_face_name or "")
        obj.Depth = float(depth)
        obj.DraftAngle = float(draft_angle_deg)
        obj.Direction = App.Vector(*direction) if direction is not None else App.Vector(0, 0, 0)
        if getattr(base_obj, "ViewObject", None) is not None:
            base_obj.ViewObject.Visibility = False
        doc.recompute()
        if obj.Shape.isNull() or not obj.Shape.Solids or not obj.Shape.isValid():
            raise ValueError("Emboss produced an invalid solid")
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class DivideFaceCommand:
    def GetResources(self):
        return {
            "MenuText": "Divide Face",
            "ToolTip": "Split a face of a solid using a plane, sketch, or curve without cutting the solid apart (for FEA zones, PMI, or coatings)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        sel = Gui.Selection.getSelectionEx()
        if len(sel) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Divide Face: select target solid (or face) first, then splitting sketch/plane", 4000
            )
            return None
        base_obj = sel[0].Object
        face_name = next((s for s in (sel[0].SubElementNames or []) if s.startswith("Face")), "")
        divider_obj = sel[1].Object
        try:
            create_parametric_divide_face(App.ActiveDocument, base_obj, divider_obj, face_name=face_name)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(Gui.getMainWindow(), "Divide Face", str(exc))
            return None
        return True


class EmbossPanel:
    def __init__(self, base_obj, profile_obj, target_face_name: str = ""):
        self.doc = App.ActiveDocument
        self.base_obj = base_obj
        self.profile_obj = profile_obj
        self.target_face_name = target_face_name
        dlg = BlockDialog("Emboss")
        self.form = dlg
        sec = dlg.add_section("Emboss (Parametric)")
        sec.add_row("Target Solid", QtWidgets.QLabel(f"{base_obj.Label}" + (f".{target_face_name}" if target_face_name else "")))
        sec.add_row("Profile", QtWidgets.QLabel(profile_obj.Label))
        self.depth = LengthField("nxEmbossDepth", minimum=-1e5, maximum=1e5)
        self.depth.set_value_mm(2.0)
        sec.add_row("Depth (+ raise / - recess)", self.depth)
        self.draft = QtWidgets.QDoubleSpinBox()
        self.draft.setRange(-45.0, 45.0)
        self.draft.setValue(0.0)
        self.draft.setSuffix(" deg")
        sec.add_row("Draft Angle", self.draft)
        dlg.finish()

    def accept(self):
        try:
            create_parametric_emboss(
                self.doc, self.base_obj, self.profile_obj,
                depth=self.depth.value_mm(), draft_angle_deg=self.draft.value(),
                target_face_name=self.target_face_name,
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Emboss", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class EmbossCommand:
    def GetResources(self):
        return {
            "MenuText": "Emboss",
            "ToolTip": "Raise or recess a closed profile onto a planar or curved target face with optional draft angle",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        sel = Gui.Selection.getSelectionEx()
        if len(sel) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Emboss: select target solid (or curved face) first, then closed sketch/wire profile", 4000
            )
            return None
        base_obj = sel[0].Object
        tface = next((s for s in (sel[0].SubElementNames or []) if s.startswith("Face")), "")
        profile_obj = sel[1].Object
        panel = EmbossPanel(base_obj, profile_obj, target_face_name=tface)
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_DivideFace": DivideFaceCommand(),
    "NXStyle_Emboss": EmbossCommand(),
}
