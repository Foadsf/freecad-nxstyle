# SPDX-License-Identifier: LGPL-2.1-or-later
"""NX Synchronous Modeling UI and OCCT B-rep operations.

Provides direct face editing that works on both history-based PartDesign bodies
and history-free imported solids (.prt / STEP):
- NXStyle_PullFace     (Pull Face)
- NXStyle_OffsetRegion (Offset Region)
- NXStyle_ReplaceFace  (Replace Face)
- NXStyle_ResizeHole   (Resize Face / Hole)
"""

from __future__ import annotations

import FreeCAD as App
import FreeCADGui as Gui

from . import sync_core as core
from .block_ui import BlockDialog, LengthField
from .qt import QtWidgets


def _outward_plane_normal(shape, face):
    """Return unit outward normal of a planar ``face`` on ``shape``."""
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    n = face.normalAt(um, vm)
    if n.Length < 1e-12:
        raise ValueError("Degenerate face normal")
    n.normalize()
    pt = face.valueAt(um, vm)
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(pt + n * eps, 1e-6, False):
            n = n * -1.0
    except Exception:
        pass
    return n


def apply_pull_face(shape, faces, distance: float):
    """Extend (+distance) or recede (-distance) planar face(s) along outward normal."""
    if not faces:
        raise ValueError("Select at least one planar face")
    dist = float(distance)
    problems = core.validate_pull_face(dist, len(faces))
    if problems:
        raise ValueError("; ".join(problems))

    res = shape.copy()
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    for face in faces:
        if face.Surface.__class__.__name__ != "Plane":
            raise ValueError("Pull Face requires planar face(s)")
        n = _outward_plane_normal(shape, face)
        if dist > 0.0:
            prism = face.extrude(n * dist)
            res = res.fuse(prism)
        else:
            start_face = face.copy()
            start_face.translate(n * eps)
            prism = start_face.extrude(n * (dist - eps))
            res = res.cut(prism)
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Pull Face produced an invalid solid")
    return res


def apply_offset_region(shape, faces, distance: float):
    """Offset selected face(s) along their outward normals (planar or curved)."""
    if not faces:
        raise ValueError("Select at least one face")
    dist = float(distance)
    problems = core.validate_offset_region(dist, len(faces))
    if problems:
        raise ValueError("; ".join(problems))

    planar = [f for f in faces if f.Surface.__class__.__name__ == "Plane"]
    curved = [f for f in faces if f.Surface.__class__.__name__ != "Plane"]
    res = shape.copy()
    if planar:
        res = apply_pull_face(res, planar, dist)
    for face in curved:
        # Curved faces: build a solid shell thickness via OCCT makeOffsetShape
        thick = face.makeOffsetShape(dist, 1e-3, fill=True)
        res = res.fuse(thick) if dist > 0.0 else res.cut(thick)
        res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Offset Region produced an invalid solid")
    return res


def apply_replace_face(shape, source_face, target_face, offset: float = 0.0):
    """Trim or extend ``shape`` cleanly from planar ``source_face`` to planar ``target_face``."""
    import Part

    problems = core.validate_replace_face(offset, source_face is not None, target_face is not None)
    if problems:
        raise ValueError("; ".join(problems))
    if source_face.Surface.__class__.__name__ != "Plane":
        raise ValueError("Replace Face source face must be planar")
    if target_face.Surface.__class__.__name__ != "Plane":
        raise ValueError("Replace Face target face must be planar")

    n_s = _outward_plane_normal(shape, source_face)
    tu0, tu1, tv0, tv1 = target_face.ParameterRange
    n_t = target_face.normalAt(0.5 * (tu0 + tu1), 0.5 * (tv0 + tv1))
    n_t.normalize()
    if n_t.dot(n_s) < 0.0:
        n_t = n_t * -1.0
    p_t = target_face.valueAt(0.5 * (tu0 + tu1), 0.5 * (tv0 + tv1)) + n_t * float(offset)

    # Signed distances of source_face vertices relative to the target plane:
    # < 0 means vertex is behind target plane (needs extension);
    # > 0 means vertex is ahead of target plane (needs trimming).
    dists = [(v.Point - p_t).dot(n_t) for v in source_face.Vertexes]
    s_min = min(dists)
    s_max = max(dists)

    diag = max(shape.BoundBox.DiagonalLength, 100.0)
    margin = diag * 0.5 + abs(s_min) + abs(s_max) + 10.0
    eps = max(min(diag * 1e-4, 0.05), 1e-4)

    # Large half-space box on the +n_t side of the target plane
    ref = App.Vector(1, 0, 0) if abs(n_t.x) < 0.9 else App.Vector(0, 1, 0)
    u_ax = n_t.cross(ref)
    u_ax.normalize()
    v_ax = n_t.cross(u_ax)
    v_ax.normalize()
    span = diag * 4.0 + abs(s_min) + abs(s_max) + 20.0
    corners = [
        p_t + u_ax * (-span) + v_ax * (-span),
        p_t + u_ax * (span) + v_ax * (-span),
        p_t + u_ax * (span) + v_ax * (span),
        p_t + u_ax * (-span) + v_ax * (span),
    ]
    plane_wire = Part.makePolygon(corners + [corners[0]])
    plane_face = Part.Face(plane_wire)
    pos_half = plane_face.extrude(n_t * span)

    res = shape.copy()
    if s_min < -1e-6:
        ext_len = (-s_min) + margin
        add_prism = source_face.extrude(n_s * ext_len)
        add_solid = add_prism.cut(pos_half)
        if not add_solid.isNull() and add_solid.Solids:
            res = res.fuse(add_solid)
    if s_max > 1e-6:
        trim_len = s_max + margin
        start_face = source_face.copy()
        start_face.translate(n_s * eps)
        sub_prism = start_face.extrude(n_s * -(trim_len + eps))
        trim_solid = sub_prism.common(pos_half)
        if not trim_solid.isNull() and trim_solid.Solids:
            res = res.cut(trim_solid)

    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Replace Face produced an invalid solid")
    return res


def apply_resize_cylinder(shape, face, target_diameter: float):
    """Resize a cylindrical hole or boss directly on ``shape``."""
    import Part

    if face.Surface.__class__.__name__ != "Cylinder":
        raise ValueError("Resize Hole / Cylinder requires a cylindrical face")
    r_cur = float(face.Surface.Radius)
    cur_diam = 2.0 * r_cur
    problems = core.validate_resize_cylinder(cur_diam, float(target_diameter))
    if problems:
        raise ValueError("; ".join(problems))

    axis = App.Vector(face.Surface.Axis)
    axis.normalize()
    center = App.Vector(face.Surface.Center)

    # Determine whether this cylinder is a hole (normal points inward toward axis)
    u0, u1, v0, v1 = face.ParameterRange
    um, vm = 0.5 * (u0 + u1), 0.5 * (v0 + v1)
    p_mid = face.valueAt(um, vm)
    n_out = face.normalAt(um, vm)
    n_out.normalize()
    eps = max(min(shape.BoundBox.DiagonalLength * 1e-4, 0.05), 1e-4)
    try:
        if shape.isInside(p_mid + n_out * eps, 1e-6, False):
            n_out = n_out * -1.0
    except Exception:
        pass
    rel = p_mid - center
    radial = rel - axis * rel.dot(axis)
    is_hole = n_out.dot(radial) < 0.0

    # Axial extent of the cylindrical face
    t_vals = [(v.Point - center).dot(axis) for v in face.Vertexes]
    if not t_vals:
        t_vals = [v0, v1]
    t_min, t_max = min(t_vals), max(t_vals)
    height = t_max - t_min
    if height <= 1e-6:
        raise ValueError("Cylindrical face has zero axial height")

    op, r_in, r_out = core.cylinder_resize_action(cur_diam, float(target_diameter), is_hole)
    pad = eps if op == "cut" else 0.0
    base = center + axis * (t_min - pad)
    h = height + 2.0 * pad
    tool = Part.makeCylinder(r_out, h, base, axis)
    if r_in > 1e-9:
        inner = Part.makeCylinder(r_in, h + 2.0 * eps, base - axis * eps, axis)
        tool = tool.cut(inner)

    res = shape.fuse(tool) if op == "fuse" else shape.cut(tool)
    res = res.removeSplitter()
    if res.isNull() or not res.Solids or not res.isValid():
        raise ValueError("Resize Hole / Cylinder produced an invalid solid")
    return res


def _selected_object_and_faces():
    sels = Gui.Selection.getSelectionEx("", 0)
    faces = []
    owner = None
    for sel in sels:
        for sub in sel.SubObjects:
            if getattr(sub, "ShapeType", "") == "Face":
                faces.append((sel.Object, sub))
                if owner is None:
                    owner = sel.Object
    return owner, faces


def _commit_sync_result(doc, source_obj, new_shape, feature_name: str, label: str):
    doc.openTransaction(label)
    try:
        obj = doc.addObject("Part::Feature", feature_name)
        obj.Label = label
        obj.Shape = new_shape
        if getattr(source_obj, "ViewObject", None) is not None:
            source_obj.ViewObject.Visibility = False
        doc.recompute()
        doc.commitTransaction()
        return obj
    except Exception:
        doc.abortTransaction()
        raise


class PullFacePanel:
    def __init__(self, owner, faces, mode: str = "pull_face"):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.faces = list(faces)
        self.mode = mode
        title = "Offset Region" if mode == "offset_region" else "Pull Face"
        dlg = BlockDialog(title)
        self.form = dlg
        sec = dlg.add_section("Face")
        sec.add_widget(QtWidgets.QLabel(f"{owner.Label}: {len(self.faces)} face(s) selected"))
        sec_d = dlg.add_section("Distance")
        self.distance = LengthField("nxSyncDistance", minimum=-1e6, maximum=1e6)
        self.distance.set_value_mm(5.0)
        sec_d.add_row("Distance", self.distance)
        dlg.finish()

    def accept(self):
        dist = self.distance.value_mm()
        try:
            if self.mode == "offset_region":
                new_shape = apply_offset_region(self.owner.Shape, self.faces, dist)
                _commit_sync_result(self.doc, self.owner, new_shape, "OffsetRegion", "Offset Region")
            else:
                new_shape = apply_pull_face(self.owner.Shape, self.faces, dist)
                _commit_sync_result(self.doc, self.owner, new_shape, "PullFace", "Pull Face")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Synchronous Modeling", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ReplaceFacePanel:
    def __init__(self, owner, source_face, target_face):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.source_face = source_face
        self.target_face = target_face
        dlg = BlockDialog("Replace Face")
        self.form = dlg
        sec = dlg.add_section("Faces")
        sec.add_widget(QtWidgets.QLabel(f"Source solid: {owner.Label}"))
        sec.add_widget(QtWidgets.QLabel("Target: selected planar replacement face"))
        sec_o = dlg.add_section("Offset")
        self.offset = LengthField("nxReplaceOffset", minimum=-1e6, maximum=1e6)
        self.offset.set_value_mm(0.0)
        sec_o.add_row("Offset", self.offset)
        dlg.finish()

    def accept(self):
        try:
            new_shape = apply_replace_face(
                self.owner.Shape, self.source_face, self.target_face, self.offset.value_mm()
            )
            _commit_sync_result(self.doc, self.owner, new_shape, "ReplaceFace", "Replace Face")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Replace Face", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class ResizeHolePanel:
    def __init__(self, owner, face):
        self.doc = App.ActiveDocument
        self.owner = owner
        self.face = face
        cur_d = 2.0 * float(face.Surface.Radius)
        dlg = BlockDialog("Resize Face / Hole")
        self.form = dlg
        sec = dlg.add_section("Cylinder")
        sec.add_row("Current Diameter", QtWidgets.QLabel(f"{cur_d:.4f} mm"))
        self.diameter = LengthField("nxResizeDiameter", minimum=0.01, maximum=1e6)
        self.diameter.set_value_mm(cur_d + 2.0)
        sec.add_row("Target Diameter", self.diameter)
        dlg.finish()

    def accept(self):
        try:
            new_shape = apply_resize_cylinder(self.owner.Shape, self.face, self.diameter.value_mm())
            _commit_sync_result(self.doc, self.owner, new_shape, "ResizeHole", "Resize Hole")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self.form, "Resize Hole", str(exc))
            return False
        Gui.Control.closeDialog()
        return True

    def reject(self):
        Gui.Control.closeDialog()
        return True


class PullFaceCommand:
    def GetResources(self):
        return {
            "MenuText": "Pull Face",
            "ToolTip": "Direct-edit planar face(s) along their outward normal on any solid (NX: Synchronous Modeling > Pull Face)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, pairs = _selected_object_and_faces()
        faces = [f for o, f in pairs if o is owner]
        if owner is None or not faces:
            Gui.getMainWindow().statusBar().showMessage("Pull Face: select one or more planar faces first", 4000)
            return None
        panel = PullFacePanel(owner, faces, mode="pull_face")
        Gui.Control.showDialog(panel)
        return panel


class OffsetRegionCommand:
    def GetResources(self):
        return {
            "MenuText": "Offset Region",
            "ToolTip": "Offset selected face region(s) along outward normals (NX: Synchronous Modeling > Offset Region)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, pairs = _selected_object_and_faces()
        faces = [f for o, f in pairs if o is owner]
        if owner is None or not faces:
            Gui.getMainWindow().statusBar().showMessage("Offset Region: select one or more faces first", 4000)
            return None
        panel = PullFacePanel(owner, faces, mode="offset_region")
        Gui.Control.showDialog(panel)
        return panel


class ReplaceFaceCommand:
    def GetResources(self):
        return {
            "MenuText": "Replace Face",
            "ToolTip": "Extend or trim a solid face to a target replacement plane (NX: Synchronous Modeling > Replace Face)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, pairs = _selected_object_and_faces()
        if len(pairs) < 2:
            Gui.getMainWindow().statusBar().showMessage(
                "Replace Face: select the source face first, then the target replacement face", 4000
            )
            return None
        panel = ReplaceFacePanel(pairs[0][0], pairs[0][1], pairs[1][1])
        Gui.Control.showDialog(panel)
        return panel


class ResizeHoleCommand:
    def GetResources(self):
        return {
            "MenuText": "Resize Face / Hole",
            "ToolTip": "Directly change the diameter of a cylindrical hole or boss (NX: Synchronous Modeling > Resize Face)",
            "Pixmap": "",
        }

    def IsActive(self):
        return App.ActiveDocument is not None and not Gui.Control.activeDialog()

    def Activated(self):
        owner, pairs = _selected_object_and_faces()
        cyl = [(o, f) for o, f in pairs if f.Surface.__class__.__name__ == "Cylinder"]
        if not cyl:
            Gui.getMainWindow().statusBar().showMessage(
                "Resize Face / Hole: select a cylindrical hole or boss face first", 4000
            )
            return None
        panel = ResizeHolePanel(cyl[0][0], cyl[0][1])
        Gui.Control.showDialog(panel)
        return panel


COMMANDS = {
    "NXStyle_PullFace": PullFaceCommand(),
    "NXStyle_OffsetRegion": OffsetRegionCommand(),
    "NXStyle_ReplaceFace": ReplaceFaceCommand(),
    "NXStyle_ResizeHole": ResizeHoleCommand(),
}
